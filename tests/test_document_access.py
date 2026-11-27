"""D4 isolated tests: mocked storage only, no AWS or model calls."""
from __future__ import annotations

import base64
import hashlib
import io
import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from auth.dependencies import require_private_rag
from auth.models import AuthenticatedUser
from config import SETTINGS
from ingestion.document_access import (
    AccessNotFound,
    AccessUnavailable,
    DocumentAccessService,
    PreviewUnsupported,
)
from ingestion.document_repository import DocumentRepository, tenant_owner_key
from lambda_adapter import ApiGatewayV2Adapter
from private_api import create_private_router
from rag.models import TrustedAccessContext

DOC = "97f6e6cb-5bae-5d20-97e6-9bcea988a645"
OWNER = "owner-a"
TENANT = "tenant-a"
DATA = b"NovaCell Z9: 18.75 MWh, 93.6%\n<script>not HTML</script>"
VERSION = "version-123"
OP = "d3-index-" + "a" * 32


def fixture(data=DATA, filename="research.txt"):
    context = TrustedAccessContext(tenant_id=TENANT, principal_id=OWNER, owner_id=OWNER)
    user = MagicMock(spec=AuthenticatedUser)
    user.principal = SimpleNamespace(access_context=context)
    user.permits.return_value = True
    sha = hashlib.sha256(data).hexdigest()
    key = f"novamind-documents/tenants/{TENANT}/owners/{OWNER}/documents/{DOC}/immutable/{OP}/{sha}/{filename}"
    attrs = {
        "document_id": DOC, "tenant_id": TENANT, "owner_id": OWNER,
        "tenant_owner_key": tenant_owner_key(context), "state": "authorized",
        "filename": filename, "content_type": "text/plain", "content_sha256": sha,
        "staging_key": "staging", "staging_version": "staging-v1",
        "ingestion_operation_id": OP, "ingestion_client_token": "a" * 64,
        "immutable_source_key": key, "immutable_source_version": VERSION,
        "immutable_source_sha256": sha, "immutable_metadata_key": key + ".metadata.json",
        "immutable_metadata_version": "meta-v1", "immutable_metadata_sha256": "b" * 64,
    }
    item = {k: {"S": v} for k, v in attrs.items()}
    item.update(version={"N": "7"}, size_bytes={"N": str(len(data))})
    ddb = MagicMock()
    ddb.get_item.return_value = {"Item": item}
    storage = MagicMock()
    storage.get_object.return_value = {
        "Body": io.BytesIO(data), "VersionId": VERSION,
        "ContentLength": len(data), "ServerSideEncryption": "AES256",
    }
    repo = DocumentRepository(client=ddb, table_name="docs")
    service = DocumentAccessService(repository=repo, client=storage,
                                    bucket_name="private-bucket", account_id="123456789012")
    return service, user, ddb, storage, item, key


@pytest.mark.parametrize("preview", [True, False])
def test_exact_version_and_integrity(preview):
    service, user, ddb, s3, _, key = fixture()
    result = service.read(user=user, document_id=DOC, preview=preview)
    assert result.content == DATA
    assert s3.get_object.call_args.kwargs == {
        "Bucket": "private-bucket", "Key": key, "VersionId": VERSION,
        "ExpectedBucketOwner": "123456789012",
    }
    assert ddb.get_item.call_count == 2
    assert all(c.kwargs["ConsistentRead"] is True for c in ddb.get_item.call_args_list)
    assert s3.get_object.return_value["Body"].closed


@pytest.mark.parametrize("field,value", [
    ("owner_id", "other-owner"), ("tenant_id", "other-tenant"),
    ("tenant_owner_key", "other-key"), ("state", "created"),
    ("state", "upload_accepted"), ("state", "ingestion_pending"),
    ("state", "indexing"), ("state", "ingestion_failed"),
    ("state", "revoked"), ("state", "deletion_pending"), ("state", "deleted"),
])
def test_denial_before_storage(field, value):
    service, user, _, s3, item, _ = fixture()
    item[field] = {"S": value}
    with pytest.raises(AccessNotFound):
        service.read(user=user, document_id=DOC, preview=False)
    s3.get_object.assert_not_called()


def test_permission_denied_before_storage():
    service, user, _, s3, _, _ = fixture()
    user.permits.return_value = False
    with pytest.raises(AccessNotFound):
        service.read(user=user, document_id=DOC, preview=False)
    s3.get_object.assert_not_called()


@pytest.mark.parametrize("field,value", [
    ("VersionId", "wrong"), ("ContentLength", 1),
    ("ServerSideEncryption", "wrong"), ("Body", None),
])
def test_storage_mismatch(field, value):
    service, user, _, s3, _, _ = fixture()
    if field == "Body":
        value = io.BytesIO(b"x" * len(DATA))
    s3.get_object.return_value[field] = value
    with pytest.raises(AccessUnavailable):
        service.read(user=user, document_id=DOC, preview=False)


def test_revoke_during_storage_read():
    service, user, ddb, _, item, _ = fixture()
    ddb.get_item.side_effect = [
        {"Item": item}, {"Item": {**item, "state": {"S": "revoked"}}},
    ]
    with pytest.raises(AccessNotFound):
        service.read(user=user, document_id=DOC, preview=False)


@pytest.mark.parametrize("filename", ["../evil.txt", "bad\r\nname.txt", "bad\\name.txt", "bad.html"])
def test_unsafe_filename(filename):
    service, user, _, s3, _, _ = fixture(filename=filename)
    with pytest.raises(AccessUnavailable):
        service.read(user=user, document_id=DOC, preview=False)
    s3.get_object.assert_not_called()


def test_legacy_missing_evidence_fails_closed():
    service, user, _, s3, item, _ = fixture()
    for key in list(item):
        if key.startswith(("immutable_", "ingestion_", "staging_")) or key == "content_sha256":
            del item[key]
    with pytest.raises(AccessUnavailable):
        service.read(user=user, document_id=DOC, preview=False)
    s3.get_object.assert_not_called()


def test_verified_legacy_text_version():
    service, user, _, s3, item, _ = fixture()
    for key in list(item):
        if key.startswith(("immutable_", "ingestion_", "staging_")) or key == "content_sha256":
            del item[key]
    item["legacy_source_version"] = {"S": VERSION}
    item["legacy_source_sha256"] = {"S": hashlib.sha256(DATA).hexdigest()}
    assert service.read(user=user, document_id=DOC, preview=True).content == DATA
    assert s3.get_object.call_args.kwargs["Key"] == (
        f"novamind-documents/tenants/{TENANT}/owners/{OWNER}/documents/{DOC}/research.txt"
    )
    assert s3.get_object.call_args.kwargs["VersionId"] == VERSION


def test_unsupported_preview_and_binary_download():
    service, user, _, s3, _, _ = fixture(data=b"%PDF-1.7\x00\xff", filename="test.pdf")
    with pytest.raises(PreviewUnsupported):
        service.read(user=user, document_id=DOC, preview=True)
    s3.get_object.assert_not_called()
    assert service.read(user=user, document_id=DOC, preview=False).content == b"%PDF-1.7\x00\xff"


def test_route_and_adapter_maximum_payload():
    data = b"\x00\xff" * (3_145_728 // 2)
    service, user, _, _, _, _ = fixture(data=data, filename="test.docx")
    app = FastAPI()
    app.include_router(create_private_router(SETTINGS))
    app.state.private_document_access_service = service
    app.dependency_overrides[require_private_rag] = lambda: user
    event = {
        "version": "2.0", "rawPath": f"/private/documents/{DOC}/download",
        "headers": {"host": "example.test"},
        "requestContext": {"http": {"method": "GET"}},
    }
    result = ApiGatewayV2Adapter(app)(event, None)
    assert result["statusCode"] == 200
    assert result["isBase64Encoded"] is True
    assert base64.b64decode(result["body"]) == data
    assert len(json.dumps(result).encode()) < 6_000_000
    assert "no-store" in result["headers"]["cache-control"]
    assert result["headers"]["content-disposition"].startswith("attachment;")


def test_missing_auth_never_reads_storage():
    service, _, _, storage, _, _ = fixture()
    app = FastAPI()
    app.include_router(create_private_router(SETTINGS))
    app.state.private_document_access_service = service
    response = TestClient(app).get(f"/private/documents/{DOC}/download")
    assert response.status_code in {401, 403, 503}
    storage.get_object.assert_not_called()
