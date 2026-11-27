"""Offline contracts for immutable, tenant-bound direct-ingestion sources."""

from __future__ import annotations

import base64
import hashlib
import io
import json
from dataclasses import replace
from typing import Any

import pytest

from ingestion.immutable_source import (
    MAX_SOURCE_BYTES,
    ImmutableSourcePreparer,
    SourceIntegrityConflict,
    SourcePreparationUnavailable,
)
from ingestion.lifecycle import DocumentLifecycleState
from ingestion.work import IngestionWork

TENANT = "tenant-a"
OWNER = "owner-a"
DOCUMENT_ID = "00dc745b-8676-53ae-80e1-647e990bdb65"
WORKER = "worker-a"
ACCOUNT = "357001292388"
BUCKET = "ai-agent-novamind-documents-357001292388-dev"
BODY = b"trusted document content"
NOW = "2026-11-25T00:00:00Z"


class _S3Error(RuntimeError):
    def __init__(self, code: str) -> None:
        self.response = {"Error": {"Code": code}}
        super().__init__(code)


class _S3:
    def __init__(self) -> None:
        self.objects: dict[tuple[str, str], dict[str, Any]] = {}
        self.current: dict[str, str] = {}
        self.put_requests: list[dict[str, Any]] = []
        self.fail_staging_head = False
        self.race_body: dict[str, tuple[bytes, str]] = {}
        self._counter = 0

    def add(self, *, key: str, version: str, body: bytes, content_type: str) -> None:
        self.objects[(key, version)] = {
            "Body": body,
            "ContentType": content_type,
            "VersionId": version,
            "ContentLength": len(body),
            "ChecksumSHA256": _sha256_b64(body),
            "ServerSideEncryption": "AES256",
        }
        self.current[key] = version

    def head_object(self, **kwargs: Any) -> dict[str, Any]:
        key = kwargs["Key"]
        if self.fail_staging_head and key.startswith("novamind-staging/"):
            raise _S3Error("500")
        version = kwargs.get("VersionId") or self.current.get(key)
        response = self.objects.get((key, version)) if version else None
        if response is None:
            raise _S3Error("404")
        return self._headers(response)

    def get_object(self, **kwargs: Any) -> dict[str, Any]:
        key = kwargs["Key"]
        version = kwargs.get("VersionId") or self.current.get(key)
        response = self.objects.get((key, version)) if version else None
        if response is None:
            raise _S3Error("NoSuchKey")
        return {**self._headers(response), "Body": io.BytesIO(response["Body"])}

    def put_object(self, **kwargs: Any) -> dict[str, Any]:
        self.put_requests.append(kwargs)
        key = kwargs["Key"]
        if key in self.race_body:
            body, content_type = self.race_body.pop(key)
            self.add(key=key, version="raced", body=body, content_type=content_type)
            raise _S3Error("PreconditionFailed")
        if kwargs.get("IfNoneMatch") == "*" and key in self.current:
            raise _S3Error("PreconditionFailed")
        self._counter += 1
        version = f"generated-{self._counter}"
        self.add(
            key=key,
            version=version,
            body=kwargs["Body"],
            content_type=kwargs["ContentType"],
        )
        return {"VersionId": version}

    @staticmethod
    def _headers(response: dict[str, Any]) -> dict[str, Any]:
        return {
            "ResponseMetadata": {"HTTPStatusCode": 200},
            "VersionId": response["VersionId"],
            "ContentLength": response["ContentLength"],
            "ContentType": response["ContentType"],
            "ChecksumSHA256": response["ChecksumSHA256"],
            "ServerSideEncryption": response["ServerSideEncryption"],
        }


def _sha256_hex(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _sha256_b64(value: bytes) -> str:
    return base64.b64encode(hashlib.sha256(value).digest()).decode("ascii")


def _work(**overrides: Any) -> IngestionWork:
    values = {
        "document_id": DOCUMENT_ID,
        "tenant_id": TENANT,
        "owner_id": OWNER,
        "lifecycle_state": DocumentLifecycleState.INDEXING,
        "lifecycle_version": 4,
        "staging_key": (
            f"novamind-staging/tenants/{TENANT}/owners/{OWNER}/documents/{DOCUMENT_ID}/report.txt"
        ),
        "staging_version": "staging-v1",
        "content_sha256": _sha256_hex(BODY),
        "filename": "report.txt",
        "content_type": "text/plain",
        "size_bytes": len(BODY),
        "uploaded_at": NOW,
        "operation_id": "d3-index-operation-1",
        "client_token": "a" * 64,
        "attempt_count": 1,
        "next_attempt_at": NOW,
        "lease_owner": WORKER,
        "lease_expires_at": "2026-11-25T00:05:00Z",
    }
    values.update(overrides)
    return IngestionWork(**values)


def _client_with_staging(work: IngestionWork, body: bytes = BODY) -> _S3:
    client = _S3()
    client.add(
        key=work.staging_key,
        version=work.staging_version,
        body=body,
        content_type=work.content_type,
    )
    return client


def _preparer(client: _S3) -> ImmutableSourcePreparer:
    return ImmutableSourcePreparer(client=client, bucket_name=BUCKET, account_id=ACCOUNT)


def test_prepares_verified_immutable_source_and_metadata_first() -> None:
    work = _work()
    client = _client_with_staging(work)

    evidence = _preparer(client).prepare(work=work, worker_id=WORKER)

    assert evidence.source_key == (
        f"novamind-documents/tenants/{TENANT}/owners/{OWNER}/documents/{DOCUMENT_ID}/"
        f"immutable/{work.operation_id}/{work.content_sha256}/report.txt"
    )
    assert evidence.source_uri == f"s3://{BUCKET}/{evidence.source_key}"
    assert [request["Key"] for request in client.put_requests] == [
        evidence.metadata_key,
        evidence.source_key,
    ]
    assert all(request["IfNoneMatch"] == "*" for request in client.put_requests)
    assert all(request["ExpectedBucketOwner"] == ACCOUNT for request in client.put_requests)
    assert all(request["ServerSideEncryption"] == "AES256" for request in client.put_requests)
    metadata = client.objects[(evidence.metadata_key, evidence.metadata_version)]["Body"]
    assert not metadata.startswith(b"\xef\xbb\xbf")
    assert json.loads(metadata) == {
        "metadataAttributes": {
            "tenant_id": TENANT,
            "owner_id": OWNER,
            "document_id": DOCUMENT_ID,
            "document_status": "authorized",
            "title": "report.txt",
            "upload_timestamp": "2026-11-25T00:00:00+00:00",
            "document_type": "txt",
        }
    }


@pytest.mark.parametrize(
    "replacement",
    [
        "novamind-staging/tenants/other/owners/owner-a/documents/id/report.txt",
        "novamind-staging/tenants/tenant-a/owners/other/documents/id/report.txt",
    ],
)
def test_rejects_untrusted_staging_tenant_or_owner(replacement: str) -> None:
    work = _work(staging_key=replacement)

    with pytest.raises(SourceIntegrityConflict):
        _preparer(_S3()).prepare(work=work, worker_id=WORKER)


def test_rejects_wrong_staging_version_and_checksum() -> None:
    work = _work()
    client = _client_with_staging(work)

    with pytest.raises(SourceIntegrityConflict):
        _preparer(client).prepare(work=replace(work, staging_version="wrong-version"), worker_id=WORKER)
    with pytest.raises(SourceIntegrityConflict):
        _preparer(client).prepare(work=replace(work, content_sha256="b" * 64), worker_id=WORKER)


def test_rejects_oversized_content_and_invalid_source_path() -> None:
    work = _work(size_bytes=MAX_SOURCE_BYTES)
    client = _client_with_staging(work, b"x" * (MAX_SOURCE_BYTES + 1))

    with pytest.raises(SourceIntegrityConflict):
        _preparer(client).prepare(work=work, worker_id=WORKER)
    with pytest.raises(SourceIntegrityConflict):
        _preparer(_S3()).prepare(work=replace(_work(), filename="bad/name.txt"), worker_id=WORKER)


def test_reuses_exact_objects_for_idempotent_and_partial_write_recovery() -> None:
    work = _work()
    client = _client_with_staging(work)
    preparer = _preparer(client)

    first = preparer.prepare(work=work, worker_id=WORKER)
    second = preparer.prepare(work=work, worker_id=WORKER)

    assert second == first
    assert len(client.put_requests) == 4
    assert all(request["IfNoneMatch"] == "*" for request in client.put_requests)

    recovered = _client_with_staging(work)
    metadata = client.objects[(first.metadata_key, first.metadata_version)]
    recovered.add(
        key=first.metadata_key,
        version="existing-metadata",
        body=metadata["Body"],
        content_type="application/json",
    )
    evidence = _preparer(recovered).prepare(work=work, worker_id=WORKER)

    assert evidence.metadata_version == "existing-metadata"
    assert [request["Key"] for request in recovered.put_requests] == [
        evidence.metadata_key,
        evidence.source_key,
    ]
    assert all(request["IfNoneMatch"] == "*" for request in recovered.put_requests)


def test_conditional_conflicts_reuse_only_exact_content() -> None:
    work = _work()
    client = _client_with_staging(work)
    expected_key = (
        f"novamind-documents/tenants/{TENANT}/owners/{OWNER}/documents/{DOCUMENT_ID}/"
        f"immutable/{work.operation_id}/{work.content_sha256}/report.txt"
    )
    client.race_body[expected_key] = (b"conflicting content", "text/plain")

    with pytest.raises(SourceIntegrityConflict):
        _preparer(client).prepare(work=work, worker_id=WORKER)


def test_temporary_s3_failures_remain_retryable() -> None:
    work = _work()
    client = _client_with_staging(work)
    client.fail_staging_head = True

    with pytest.raises(SourcePreparationUnavailable):
        _preparer(client).prepare(work=work, worker_id=WORKER)


# ---------------------------------------------------------------------------
# Regression test: D3 live indexing failure — uploaded_at with +00:00 suffix
# ---------------------------------------------------------------------------


def test_parse_timestamp_accepts_plus00_offset_form() -> None:
    """
    Regression for the D3 live indexing failure (2026-11-25).

    upload_repository.py stores uploaded_at as datetime.now(UTC).isoformat()
    which produces "2026-11-25T10:42:45.139568+00:00" (microseconds, +00:00
    suffix).  _parse_timestamp previously called
    value.removesuffix("Z") + "+00:00", which left the value unchanged (no Z
    to strip) and then appended "+00:00", producing the double-suffixed string
    "2026-11-25T10:42:45.139568+00:00+00:00" — an invalid ISO format that
    raised ValueError, caught as SourceIntegrityConflict, causing _fail_terminal
    instead of a retry.
    """
    from ingestion.immutable_source import _parse_timestamp

    # Timestamps produced by datetime.now(UTC).isoformat() — microseconds + +00:00
    ts_plus = "2026-11-25T10:42:45.139568+00:00"
    result = _parse_timestamp(ts_plus)
    assert result.tzinfo is not None
    assert result.utcoffset().total_seconds() == 0  # type: ignore[union-attr]
    assert result.hour == 10
    assert result.minute == 42
    assert result.second == 45

    # Timestamps written by utc_timestamp() — Z suffix, seconds precision
    ts_z = "2026-11-25T10:42:45Z"
    result_z = _parse_timestamp(ts_z)
    assert result_z.hour == 10
    assert result_z.minute == 42
    assert result_z.second == 45

    # Both must parse to the same second
    assert result.replace(microsecond=0) == result_z


def test_parse_timestamp_rejects_invalid_values() -> None:
    """Non-timestamp strings must still raise SourceIntegrityConflict."""
    from ingestion.immutable_source import _parse_timestamp

    for bad in ("", "not-a-date", "2026-13-01T00:00:00Z", None):
        with pytest.raises((SourceIntegrityConflict, TypeError)):
            _parse_timestamp(bad)  # type: ignore[arg-type]


def test_metadata_preparation_accepts_uploaded_at_with_offset_suffix() -> None:
    work = _work(uploaded_at="2026-11-25T10:42:45.139568+00:00")
    client = _client_with_staging(work)

    evidence = _preparer(client).prepare(work=work, worker_id=WORKER)
    metadata = client.objects[(evidence.metadata_key, evidence.metadata_version)]["Body"]

    assert json.loads(metadata)["metadataAttributes"]["upload_timestamp"] == (
        "2026-11-25T10:42:45.139568+00:00"
    )
