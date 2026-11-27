"""D5 owner-scoped deletion requests and durable, exact-version cleanup."""
from __future__ import annotations

import hashlib
import json
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from ingestion.dynamodb_lifecycle import _record
from ingestion.lifecycle import DocumentLifecycleRecord, DocumentLifecycleState
from ingestion.work import stable_operation_identifiers, utc_timestamp
from rag.models import TrustedAccessContext

QUEUE = "D5-DELETE"
INDEX = "PendingIngestionIndex"
MAX_ATTEMPTS = 10
PHASES = ("staging", "source", "metadata", "vectors", "verify", "complete")
SEGMENT = re.compile(r"[A-Za-z0-9_-]{1,256}")
HEX = re.compile(r"[0-9a-f]{64}")


class DeleteNotFound(RuntimeError):
    pass


class DeleteConflict(RuntimeError):
    pass


class CleanupConflict(RuntimeError):
    pass


def enabled() -> bool:
    return os.environ.get("NOVAMIND_DOCUMENT_DELETION_ENABLED") == "true"


def _s(item: Mapping[str, Any], key: str) -> str | None:
    value = item.get(key)
    text = value.get("S") if isinstance(value, Mapping) else None
    return text if isinstance(text, str) and text else None


def _n(item: Mapping[str, Any], key: str) -> int:
    value = item.get(key)
    text = value.get("N") if isinstance(value, Mapping) else None
    if not isinstance(text, str) or not text.isascii() or not text.isdecimal():
        raise CleanupConflict("Invalid cleanup counter.")
    return int(text)


def _owner_key(context: TrustedAccessContext) -> str:
    return json.dumps([context.tenant_id, context.owner_id], ensure_ascii=True, separators=(",", ":"))


def _uuid(value: str) -> None:
    if not isinstance(value, str) or str(UUID(value)) != value:
        raise ValueError("Invalid document identifier.")


@dataclass(frozen=True, slots=True)
class DeletionPlan:
    staging_prefix: str
    source_prefix: str
    staging_key: str
    source_key: str
    metadata_key: str
    staging_version: str
    source_version: str
    metadata_version: str

    @property
    def versions(self) -> dict[str, str]:
        return {
            self.staging_key: self.staging_version,
            self.source_key: self.source_version,
            self.metadata_key: self.metadata_version,
        }


def plan_for(record: DocumentLifecycleRecord) -> DeletionPlan:
    """Only exact canonical D3 evidence is accepted; no latest-object fallback."""
    try:
        _uuid(record.document_id)
    except (ValueError, TypeError, AttributeError) as exc:
        raise DeleteConflict("Document source evidence is unavailable.") from exc
    name = record.filename
    if (
        not name or len(name) > 255 or name != name.strip() or name.startswith(".")
        or any(c in name for c in '/\\:*?"<>|') or any(not c.isprintable() for c in name)
        or name.rpartition(".")[2].lower() not in {"txt", "md", "pdf", "docx"}
        or not SEGMENT.fullmatch(record.tenant_id) or not SEGMENT.fullmatch(record.owner_id)
        or not record.size_bytes or record.size_bytes > 3_145_728
    ):
        raise DeleteConflict("Document source evidence is unavailable.")
    checksum = record.content_sha256
    metadata_sha = record.immutable_metadata_sha256
    versions = (record.staging_version, record.immutable_source_version, record.immutable_metadata_version)
    if (
        not checksum or not HEX.fullmatch(checksum) or record.immutable_source_sha256 != checksum
        or not metadata_sha or not HEX.fullmatch(metadata_sha)
        or any(not v or v == "null" for v in versions)
    ):
        raise DeleteConflict("Document source evidence is unavailable.")
    assert record.staging_version and record.immutable_source_version and record.immutable_metadata_version
    op, token = stable_operation_identifiers(
        document_id=record.document_id, staging_version=record.staging_version, content_sha256=checksum,
    )
    if record.ingestion_operation_id != op or record.ingestion_client_token != token:
        raise DeleteConflict("Document source evidence is unavailable.")
    suffix = f"tenants/{record.tenant_id}/owners/{record.owner_id}/documents/{record.document_id}/"
    staging_prefix = "novamind-staging/" + suffix
    source_prefix = "novamind-documents/" + suffix
    source_key = f"{source_prefix}immutable/{op}/{checksum}/{name}"
    metadata_key = source_key + ".metadata.json"
    staging_key = staging_prefix + name
    if (
        record.staging_key != staging_key or record.immutable_source_key != source_key
        or record.immutable_metadata_key != metadata_key
        or any(len(k.encode("utf-8")) > 1024 for k in (source_key, metadata_key, staging_key))
    ):
        raise DeleteConflict("Document source evidence is unavailable.")
    return DeletionPlan(staging_prefix, source_prefix, staging_key, source_key, metadata_key,
                        record.staging_version, record.immutable_source_version, record.immutable_metadata_version)


def can_request(item: Mapping[str, Any], record: DocumentLifecycleRecord) -> bool:
    if not enabled() or record.state is not DocumentLifecycleState.AUTHORIZED:
        return False
    if any(key in item for key in (
        "ingestion_work_pk", "ingestion_work_sk", "ingestion_lease_owner", "ingestion_lease_expires_at",
        "ingestion_next_attempt_at", "deletion_requested_at", "deletion_phase", "deletion_lease_owner",
    )):
        return False
    try:
        plan_for(record)
    except DeleteConflict:
        return False
    return True


def is_pending(item: Mapping[str, Any], record: DocumentLifecycleRecord) -> bool:
    return record.state is DocumentLifecycleState.DELETION_PENDING and bool(_s(item, "deletion_requested_at"))


def _read(client: Any, table: str, document_id: str) -> Mapping[str, Any] | None:
    response = client.get_item(TableName=table, Key={"document_id": {"S": document_id}}, ConsistentRead=True)
    if not isinstance(response, Mapping):
        raise CleanupConflict("Lifecycle read unavailable.")
    item = response.get("Item")
    if item is not None and not isinstance(item, Mapping):
        raise CleanupConflict("Lifecycle read unavailable.")
    return item


def _record_condition(item: Mapping[str, Any]) -> tuple[str, dict[str, Any]]:
    # Compare server-authoritative evidence and version, never browser-supplied S3 keys.
    attrs = (
        "tenant_id", "owner_id", "tenant_owner_key", "filename", "content_type", "size_bytes",
        "staging_key", "staging_version", "content_sha256", "immutable_source_key",
        "immutable_source_version", "immutable_source_sha256", "immutable_metadata_key",
        "immutable_metadata_version", "immutable_metadata_sha256", "ingestion_operation_id",
        "ingestion_client_token",
    )
    values = {":v": item["version"], ":s": item["state"]}
    clauses = ["#version = :v", "#state = :s"]
    for idx, name in enumerate(attrs):
        key = f":e{idx}"
        values[key] = item[name]
        clauses.append(f"{name} = {key}")
    return " AND ".join(clauses), values


def request_deletion(client: Any, table: str, *, context: TrustedAccessContext, document_id: str) -> dict[str, Any]:
    """Atomically revoke and enqueue; repeat requests are safe and owner-scoped."""
    if not enabled():
        raise DeleteConflict("Document deletion is not enabled.")
    _uuid(document_id)
    if not isinstance(context, TrustedAccessContext):
        raise DeleteNotFound("Document not found.")
    item = _read(client, table, document_id)
    record = _record(item) if item is not None else None
    if (
        record is None or item is None or record.document_id != document_id
        or record.tenant_id != context.tenant_id or record.owner_id != context.owner_id
        or _s(item, "tenant_owner_key") != _owner_key(context)
    ):
        raise DeleteNotFound("Document not found.")
    if record.state in {DocumentLifecycleState.DELETION_PENDING, DocumentLifecycleState.DELETED} and _s(item, "deletion_requested_at"):
        return {"document_id": document_id, "state": record.state.value,
                "cleanup_blocked": bool(_s(item, "deletion_error")) and not _s(item, "ingestion_work_pk")}
    if not can_request(item, record):
        raise DeleteConflict("Document is not eligible for deletion.")
    now = utc_timestamp()
    condition, values = _record_condition(item)
    for name in ("ingestion_work_pk", "ingestion_work_sk", "ingestion_lease_owner", "ingestion_lease_expires_at",
                 "ingestion_next_attempt_at", "deletion_requested_at", "deletion_phase", "deletion_lease_owner"):
        condition += f" AND attribute_not_exists({name})"
    values.update({
        ":pending": {"S": "deletion_pending"}, ":next": {"N": str(record.version + 2)},
        ":now": {"S": now}, ":queue": {"S": QUEUE}, ":sort": {"S": f"{now}#{document_id}"},
        ":phase": {"S": "staging"}, ":zero": {"N": "0"},
    })
    try:
        client.update_item(
            TableName=table, Key={"document_id": {"S": document_id}},
            ConditionExpression=condition,
            ExpressionAttributeNames={"#state": "state", "#version": "version"},
            ExpressionAttributeValues=values,
            UpdateExpression=("SET #state = :pending, #version = :next, updated_at = :now, "
                              "deletion_requested_at = :now, deletion_phase = :phase, "
                              "deletion_attempt_count = :zero, ingestion_work_pk = :queue, ingestion_work_sk = :sort"),
        )
    except Exception as exc:
        if _error_code(exc) == "ConditionalCheckFailedException":
            raise DeleteConflict("Document changed. Refresh before retrying.") from exc
        raise
    return {"document_id": document_id, "state": "deletion_pending", "cleanup_blocked": False}


def _error_code(exc: Exception) -> str | None:
    response = getattr(exc, "response", None)
    if isinstance(response, Mapping) and isinstance(response.get("Error"), Mapping):
        return response["Error"].get("Code")
    return None


class DeletionWorker:
    """One leased cleanup stage per schedule; no unversioned deletion or full KB sync."""

    def __init__(self, *, ddb: Any, s3: Any, bedrock: Any, retrieval: Any, table: str,
                 bucket: str, account: str, kb: str, data_source: str) -> None:
        if not table or not bucket or not re.fullmatch(r"[0-9]{12}", account) or not kb or not data_source:
            raise ValueError("Cleanup configuration unavailable.")
        self.ddb, self.s3, self.bedrock, self.retrieval = ddb, s3, bedrock, retrieval
        self.table, self.bucket, self.account, self.kb, self.data_source = table, bucket, account, kb, data_source

    def _update(self, item: Mapping[str, Any], expression: str, values: dict[str, Any], *, extra: str = "") -> None:
        condition, expected = _record_condition(item)
        expected.update({":q": {"S": QUEUE}, ":sk": item["ingestion_work_sk"], ":p": item["deletion_phase"],
                         ":count": item["deletion_attempt_count"]})
        condition += " AND ingestion_work_pk = :q AND ingestion_work_sk = :sk AND deletion_phase = :p AND deletion_attempt_count = :count"
        if "deletion_lease_owner" in item:
            expected[":lease"] = item["deletion_lease_owner"]
            expected[":expiry"] = item["deletion_lease_expires_at"]
            condition += " AND deletion_lease_owner = :lease AND deletion_lease_expires_at = :expiry"
        else:
            condition += " AND attribute_not_exists(deletion_lease_owner) AND attribute_not_exists(deletion_lease_expires_at)"
        for index, field in enumerate(("deletion_requested_at", "source_deleted", "metadata_deleted",
                                       "vectors_synchronized", "retrieval_absence_confirmed")):
            if field in item:
                token = f":flag{index}"
                expected[token] = item[field]
                condition += f" AND {field} = {token}"
            else:
                condition += f" AND attribute_not_exists({field})"
        if extra:
            condition += " AND " + extra
        expected.update(values)
        self.ddb.update_item(TableName=self.table, Key={"document_id": item["document_id"]},
                             ConditionExpression=condition, UpdateExpression=expression,
                             ExpressionAttributeNames={"#version": "version", "#state": "state"},
                             ExpressionAttributeValues=expected)

    def _claim(self, item: Mapping[str, Any], worker_id: str, now: datetime) -> Mapping[str, Any] | None:
        record = _record(item)
        if record is None or not is_pending(item, record) or _s(item, "ingestion_work_pk") != QUEUE:
            return None
        plan_for(record)
        if _s(item, "tenant_owner_key") != json.dumps([record.tenant_id, record.owner_id], ensure_ascii=True, separators=(",", ":")):
            raise CleanupConflict("Invalid deletion ownership.")
        phase = _s(item, "deletion_phase")
        if phase not in PHASES or any(key in item for key in ("ingestion_lease_owner", "ingestion_lease_expires_at", "ingestion_next_attempt_at")):
            raise CleanupConflict("Invalid deletion phase.")
        expected_flags = (PHASES.index(phase) >= 2, PHASES.index(phase) >= 3,
                          PHASES.index(phase) >= 4, PHASES.index(phase) >= 5)
        actual_flags = (record.source_deleted, record.metadata_deleted, record.vectors_synchronized, record.retrieval_absence_confirmed)
        if actual_flags != expected_flags:
            raise CleanupConflict("Invalid deletion progress.")
        now_text = utc_timestamp(now)
        sort = _s(item, "ingestion_work_sk")
        if not sort or not sort.endswith("#" + record.document_id) or sort > f"{now_text}~":
            return None
        expiry = _s(item, "deletion_lease_expires_at")
        if bool(expiry) != bool(_s(item, "deletion_lease_owner")) or (expiry and expiry > now_text):
            return None
        count = _n(item, "deletion_attempt_count")
        if count >= MAX_ATTEMPTS:
            self._finish(item, error="attempt_limit", park=True, now=now)
            return None
        expires = utc_timestamp(now + timedelta(seconds=180))
        self._update(item,
                     "SET #version = :next, updated_at = :now, deletion_lease_owner = :worker, "
                     "deletion_lease_expires_at = :expires, deletion_attempt_count = :attempt, ingestion_work_sk = :new_sk",
                     {":next": {"N": str(record.version + 1)}, ":now": {"S": now_text}, ":worker": {"S": worker_id},
                      ":expires": {"S": expires}, ":attempt": {"N": str(count + 1)},
                      ":new_sk": {"S": f"{expires}#{record.document_id}"}})
        fresh = _read(self.ddb, self.table, record.document_id)
        if (fresh is None or _s(fresh, "deletion_lease_owner") != worker_id
                or _n(fresh, "version") != record.version + 1 or _s(fresh, "deletion_lease_expires_at") != expires):
            raise CleanupConflict("Deletion claim was not confirmed.")
        return fresh

    def _finish(self, item: Mapping[str, Any], *, now: datetime, next_phase: str | None = None,
                error: str | None = None, park: bool = False, complete: bool = False) -> None:
        record = _record(item)
        if record is None:
            raise CleanupConflict("Invalid cleanup record.")
        values: dict[str, Any] = {":next": {"N": str(record.version + 1)}, ":now": {"S": utc_timestamp(now)}}
        sets = ["#version = :next", "updated_at = :now"]
        removes = ["deletion_lease_owner", "deletion_lease_expires_at"]
        if next_phase:
            values.update({":phase": {"S": next_phase}, ":zero": {"N": "0"}})
            sets += ["deletion_phase = :phase", "deletion_attempt_count = :zero"]
            removes.append("deletion_error")
            flag = {"metadata": "source_deleted", "vectors": "metadata_deleted", "verify": "vectors_synchronized",
                    "complete": "retrieval_absence_confirmed"}.get(next_phase)
            if flag:
                sets.append(flag + " = :yes")
                values[":yes"] = {"BOOL": True}
        if error:
            sets.append("deletion_error = :err")
            values[":err"] = {"S": error}
        if complete:
            if not all((record.source_deleted, record.metadata_deleted, record.vectors_synchronized,
                        record.retrieval_absence_confirmed)):
                raise CleanupConflict("Cleanup not confirmed.")
            sets += ["#state = :deleted", "deletion_completed_at = :now"]
            values[":deleted"] = {"S": "deleted"}
            removes.append("deletion_error")
        if park or complete:
            removes += ["ingestion_work_pk", "ingestion_work_sk"]
        else:
            due = utc_timestamp(now + timedelta(seconds=30 if error else 0))
            sets.append("ingestion_work_sk = :due")
            values[":due"] = {"S": f"{due}#{record.document_id}"}
        expression = "SET " + ", ".join(sets) + " REMOVE " + ", ".join(removes)
        self._update(item, expression, values)

    def _inventory(self, plan: DeletionPlan) -> dict[str, str]:
        observed = {}
        for prefix in (plan.staging_prefix, plan.source_prefix):
            result = self.s3.list_object_versions(Bucket=self.bucket, Prefix=prefix, MaxKeys=20,
                                                  ExpectedBucketOwner=self.account)
            if result.get("IsTruncated") is not False or result.get("DeleteMarkers") or result.get("CommonPrefixes"):
                raise CleanupConflict("Unexpected document object inventory.")
            for obj in result.get("Versions", []):
                key, version = obj.get("Key"), obj.get("VersionId")
                if key not in plan.versions or plan.versions[key] != version or key in observed:
                    raise CleanupConflict("Unexpected document object inventory.")
                observed[key] = version
        return observed

    def _status(self, plan: DeletionPlan) -> str:
        uri = f"s3://{self.bucket}/{plan.source_key}"
        result = self.bedrock.get_knowledge_base_documents(knowledgeBaseId=self.kb, dataSourceId=self.data_source,
            documentIdentifiers=[{"dataSourceType": "S3", "s3": {"uri": uri}}])
        details = result.get("documentDetails")
        if not isinstance(details, list) or len(details) != 1:
            raise CleanupConflict("Knowledge Base document status unavailable.")
        detail = details[0]
        if (detail.get("knowledgeBaseId") != self.kb or detail.get("dataSourceId") != self.data_source
                or detail.get("identifier") != {"dataSourceType": "S3", "s3": {"uri": uri}}
                or not isinstance(detail.get("status"), str)):
            raise CleanupConflict("Knowledge Base document status unavailable.")
        return detail["status"]

    def _step(self, item: Mapping[str, Any], remaining: Any) -> str | None:
        record = _record(item)
        if record is None or not is_pending(item, record):
            raise CleanupConflict("Invalid deletion record.")
        plan = plan_for(record)
        phase = _s(item, "deletion_phase")
        if remaining() < 40_000 or (_s(item, "deletion_lease_expires_at") or "") <= utc_timestamp():
            raise RuntimeError("Cleanup time unavailable.")
        observed = self._inventory(plan)
        stages = {"staging": plan.staging_key, "source": plan.source_key, "metadata": plan.metadata_key}
        if phase in stages:
            key = stages[phase]
            prior = list(stages.values())[:PHASES.index(phase)]
            if any(k in observed for k in prior):
                raise CleanupConflict("Previously removed source reappeared.")
            if key in observed:
                self.s3.delete_object(Bucket=self.bucket, Key=key, VersionId=plan.versions[key],
                                      ExpectedBucketOwner=self.account)
                if key in self._inventory(plan):
                    raise RuntimeError("Exact version removal not confirmed.")
            return PHASES[PHASES.index(phase) + 1]
        if observed:
            raise CleanupConflict("Document storage remains present.")
        status = self._status(plan)
        if phase == "vectors":
            if status == "NOT_FOUND":
                return "verify"
            if status in {"DELETING", "DELETE_IN_PROGRESS", "PENDING", "STARTING", "IN_PROGRESS"}:
                return None
            if status not in {"INDEXED", "PARTIALLY_INDEXED", "FAILED", "METADATA_PARTIALLY_INDEXED", "METADATA_UPDATE_FAILED", "IGNORED"}:
                raise CleanupConflict("Unknown Knowledge Base status.")
            uri = f"s3://{self.bucket}/{plan.source_key}"
            token = hashlib.sha256(("novamind-d5-delete-v1\n" + uri + "\n" + plan.source_version).encode()).hexdigest()
            self.bedrock.delete_knowledge_base_documents(knowledgeBaseId=self.kb, dataSourceId=self.data_source,
                clientToken=token, documentIdentifiers=[{"dataSourceType": "S3", "s3": {"uri": uri}}])
            return None
        if status != "NOT_FOUND":
            raise CleanupConflict("Knowledge Base absence not confirmed.")
        if phase == "verify":
            filters = [{"equals": {"key": k, "value": v}} for k, v in (
                ("document_id", record.document_id), ("tenant_id", record.tenant_id), ("owner_id", record.owner_id))]
            result = self.retrieval.retrieve(knowledgeBaseId=self.kb, retrievalQuery={"text": record.filename},
                retrievalConfiguration={"vectorSearchConfiguration": {"numberOfResults": 1, "filter": {"andAll": filters}}})
            if result.get("retrievalResults") != [] or result.get("nextToken"):
                raise RuntimeError("Retrieval absence not confirmed.")
            return "complete"
        if phase == "complete":
            return "deleted"
        raise CleanupConflict("Invalid deletion phase.")

    def process_one(self, *, worker_id: str, remaining: Any) -> str:
        if not enabled() or remaining() < 70_000:
            return "disabled_or_no_time"
        now = datetime.now(UTC)
        result = self.ddb.query(TableName=self.table, IndexName=INDEX,
            KeyConditionExpression="ingestion_work_pk = :pk AND ingestion_work_sk <= :due",
            ExpressionAttributeValues={":pk": {"S": QUEUE}, ":due": {"S": utc_timestamp(now) + "~"}}, Limit=1)
        items = result.get("Items", [])
        if not items:
            return "idle"
        document_id = _s(items[0], "document_id")
        if not document_id:
            raise CleanupConflict("Invalid deletion queue item.")
        _uuid(document_id)
        item = _read(self.ddb, self.table, document_id)
        if item is None:
            return "stale"
        claimed = self._claim(item, worker_id, now)
        if claimed is None:
            return "not_claimed"
        try:
            stage = self._step(claimed, remaining)
        except CleanupConflict:
            self._finish(claimed, now=datetime.now(UTC), error="integrity_conflict", park=True)
            return "blocked"
        except Exception:
            self._finish(claimed, now=datetime.now(UTC), error="cleanup_unavailable",
                         park=_n(claimed, "deletion_attempt_count") >= MAX_ATTEMPTS)
            return "retry_or_blocked"
        if stage == "deleted":
            self._finish(claimed, now=datetime.now(UTC), complete=True)
            return "deleted"
        if stage is None:
            self._finish(claimed, now=datetime.now(UTC), error="waiting_for_vectors",
                         park=_n(claimed, "deletion_attempt_count") >= MAX_ATTEMPTS)
            return "pending"
        self._finish(claimed, now=datetime.now(UTC), next_phase=stage)
        return "progressed"
