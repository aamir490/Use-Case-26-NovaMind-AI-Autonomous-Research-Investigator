"""Fresh, read-only DynamoDB lifecycle lookup for retrieval authorization."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Protocol

from ingestion.lifecycle import DocumentLifecycleRecord, DocumentLifecycleState


class LifecycleRepositoryError(RuntimeError):
    """The authoritative lifecycle store is unavailable or malformed."""


class DynamoDbLifecycleClient(Protocol):
    def get_item(
        self,
        *,
        TableName: str,
        Key: Mapping[str, Mapping[str, str]],
        ConsistentRead: bool,
    ) -> Mapping[str, Any]: ...


class DynamoDbLifecycleRepository:
    """Read one current lifecycle record by server-issued document identifier."""

    def __init__(self, *, client: DynamoDbLifecycleClient, table_name: str) -> None:
        if not isinstance(table_name, str) or not table_name.strip():
            raise ValueError("Lifecycle table name is required.")
        self._client = client
        self._table_name = table_name

    def get(self, document_id: str) -> DocumentLifecycleRecord | None:
        if not isinstance(document_id, str) or not document_id.strip() or len(document_id) > 256:
            return None
        try:
            response = self._client.get_item(
                TableName=self._table_name,
                Key={"document_id": {"S": document_id}},
                ConsistentRead=True,
            )
        except Exception as exc:
            raise LifecycleRepositoryError("Document authorization is unavailable.") from exc
        if not isinstance(response, Mapping):
            raise LifecycleRepositoryError("Document authorization returned invalid data.")
        item = response.get("Item")
        if item is None:
            return None
        if not isinstance(item, Mapping):
            raise LifecycleRepositoryError("Document authorization returned invalid data.")
        record = _record(item)
        if record is None or record.document_id != document_id:
            return None
        return record


def _record(item: Mapping[str, Any]) -> DocumentLifecycleRecord | None:
    document_id = _string(item, "document_id")
    tenant_id = _string(item, "tenant_id")
    owner_id = _string(item, "owner_id")
    state_value = _string(item, "state")
    version = _number(item, "version")
    if not document_id or not tenant_id or not owner_id or not state_value or version is None:
        return None
    try:
        state = DocumentLifecycleState(state_value)
        return DocumentLifecycleRecord(
            document_id=document_id,
            tenant_id=tenant_id,
            owner_id=owner_id,
            state=state,
            version=version,
            source_deleted=_boolean(item, "source_deleted"),
            metadata_deleted=_boolean(item, "metadata_deleted"),
            vectors_synchronized=_boolean(item, "vectors_synchronized"),
            retrieval_absence_confirmed=_boolean(item, "retrieval_absence_confirmed"),
            filename=_optional_string(item, "filename"),
            content_type=_optional_string(item, "content_type"),
            size_bytes=_optional_positive_number(item, "size_bytes"),
            uploaded_at=_optional_string(item, "uploaded_at"),
            staging_key=_optional_string(item, "staging_key"),
            staging_version=_optional_string(item, "staging_version"),
            content_sha256=_optional_string(item, "content_sha256"),
            immutable_source_key=_optional_string(item, "immutable_source_key"),
            immutable_source_version=_optional_string(item, "immutable_source_version"),
            immutable_source_sha256=_optional_string(item, "immutable_source_sha256"),
            immutable_metadata_key=_optional_string(item, "immutable_metadata_key"),
            immutable_metadata_version=_optional_string(item, "immutable_metadata_version"),
            immutable_metadata_sha256=_optional_string(item, "immutable_metadata_sha256"),
            ingestion_operation_id=_optional_string(item, "ingestion_operation_id"),
            ingestion_client_token=_optional_string(item, "ingestion_client_token"),
            ingestion_lease_owner=_optional_string(item, "ingestion_lease_owner"),
            ingestion_lease_expires_at=_optional_string(item, "ingestion_lease_expires_at"),
            ingestion_attempt_count=_optional_nonnegative_number(item, "ingestion_attempt_count"),
            ingestion_next_attempt_at=_optional_string(item, "ingestion_next_attempt_at"),
            ingestion_submission_started_at=_optional_string(item, "ingestion_submission_started_at"),
            ingestion_indexing_deadline_at=_optional_string(item, "ingestion_indexing_deadline_at"),
        )
    except (ValueError, TypeError):
        return None


def _string(item: Mapping[str, Any], name: str) -> str | None:
    value = item.get(name)
    text = value.get("S") if isinstance(value, Mapping) else None
    return text if isinstance(text, str) and text.strip() else None


def _number(item: Mapping[str, Any], name: str) -> int | None:
    value = item.get(name)
    text = value.get("N") if isinstance(value, Mapping) else None
    return int(text) if isinstance(text, str) and text.isdecimal() and int(text) >= 1 else None


def _optional_string(item: Mapping[str, Any], name: str) -> str | None:
    if name not in item:
        return None
    return _string(item, name)


def _optional_nonnegative_number(item: Mapping[str, Any], name: str) -> int:
    if name not in item:
        return 0
    value = item.get(name)
    text = value.get("N") if isinstance(value, Mapping) else None
    if not isinstance(text, str) or not text.isdecimal():
        raise ValueError("Lifecycle work attempt count is invalid.")
    return int(text)


def _optional_positive_number(item: Mapping[str, Any], name: str) -> int | None:
    if name not in item:
        return None
    return _number(item, name)


def _boolean(item: Mapping[str, Any], name: str) -> bool:
    if name not in item:
        return False
    value = item.get(name)
    boolean = value.get("BOOL") if isinstance(value, Mapping) else None
    if type(boolean) is not bool:
        raise ValueError("Lifecycle cleanup flag is malformed.")
    return boolean
