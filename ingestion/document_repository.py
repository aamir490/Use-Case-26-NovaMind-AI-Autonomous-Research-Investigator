"""Owner-scoped document listing with fresh lifecycle authorization."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any
from uuid import UUID

from ingestion.deletion import can_request, is_pending, request_deletion
from ingestion.dynamodb_lifecycle import _record
from ingestion.lifecycle import DocumentLifecycleRecord, DocumentLifecycleState
from rag.models import TrustedAccessContext

INDEX_NAME = "TenantOwnerIndex"
MAX_PAGE_SIZE = 20


def tenant_owner_key(context: TrustedAccessContext) -> str:
    if not isinstance(context, TrustedAccessContext):
        raise ValueError("Trusted access context is required.")
    return json.dumps(
        [context.tenant_id, context.owner_id],
        ensure_ascii=True,
        separators=(",", ":"),
    )


class DocumentRepository:
    """Query owner keys and verify current base-table records."""

    def __init__(self, *, client: Any, table_name: str) -> None:
        if not table_name:
            raise ValueError("Document table name is required.")
        self._client = client
        self._table_name = table_name

    def get_document_status(
        self,
        *,
        context: TrustedAccessContext,
        document_id: str,
    ) -> dict[str, Any] | None:
        """Return fresh, owner-authorized document processing status."""

        owner_key = tenant_owner_key(context)

        if (
            not isinstance(document_id, str)
            or not document_id
        ):
            raise ValueError("Invalid document identifier.")
        try:
            if str(UUID(document_id)) != document_id:
                raise ValueError("Invalid document identifier.")
        except (ValueError, AttributeError):
            raise ValueError("Invalid document identifier.") from None

        response = self._client.get_item(
            TableName=self._table_name,
            Key={"document_id": {"S": document_id}},
            ConsistentRead=True,
        )

        if not isinstance(response, Mapping):
            raise RuntimeError("Invalid document status response.")

        current = response.get("Item")

        if current is None:
            return None

        if not isinstance(current, Mapping):
            raise RuntimeError("Invalid document status record.")

        record = _record(current)

        if (
            record is None
            or record.document_id != document_id
            or record.tenant_id != context.tenant_id
            or record.owner_id != context.owner_id
            or self._string(current, "tenant_owner_key") != owner_key
            or record.state in {
                DocumentLifecycleState.REVOKED,
                DocumentLifecycleState.DELETION_PENDING,
                DocumentLifecycleState.DELETED,
            }
        ):
            return None

        return {
            "document_id": record.document_id,
            "filename": self._string(current, "filename"),
            "content_type": self._string(current, "content_type"),
            "size_bytes": self._size(current),
            "state": record.state.value,
            "version": record.version,
            "created_at": self._string(current, "created_at"),
            "updated_at": self._string(current, "updated_at"),
            "uploaded_at": self._string(current, "uploaded_at"),
        }


    def get_owned_access_record(
        self, *, context: TrustedAccessContext, document_id: str,
    ) -> tuple[DocumentLifecycleRecord, str | None, str | None] | None:
        """Return only a fresh authorized record belonging to this exact owner."""
        owner_key = tenant_owner_key(context)
        try:
            if str(UUID(document_id)) != document_id:
                raise ValueError("Invalid document identifier.")
        except (ValueError, AttributeError, TypeError):
            raise ValueError("Invalid document identifier.") from None
        response = self._client.get_item(
            TableName=self._table_name,
            Key={"document_id": {"S": document_id}},
            ConsistentRead=True,
        )
        item = response.get("Item")
        if not isinstance(item, Mapping):
            return None
        record = _record(item)
        if (
            record is None
            or record.document_id != document_id
            or record.tenant_id != context.tenant_id
            or record.owner_id != context.owner_id
            or self._string(item, "tenant_owner_key") != owner_key
            or record.state is not DocumentLifecycleState.AUTHORIZED
        ):
            return None
        return (
            record,
            self._string(item, "legacy_source_version"),
            self._string(item, "legacy_source_sha256"),
        )

    def request_deletion(self, *, context: TrustedAccessContext, document_id: str) -> dict[str, Any]:
        return request_deletion(self._client, self._table_name, context=context, document_id=document_id)

    def list_documents(
        self,
        *,
        context: TrustedAccessContext,
        limit: int = MAX_PAGE_SIZE,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        if type(limit) is not int or not 1 <= limit <= MAX_PAGE_SIZE:
            raise ValueError("Invalid page size.")

        owner_key = tenant_owner_key(context)
        request: dict[str, Any] = {
            "TableName": self._table_name,
            "IndexName": INDEX_NAME,
            "KeyConditionExpression": "#owner = :owner",
            "ExpressionAttributeNames": {
                "#owner": "tenant_owner_key",
            },
            "ExpressionAttributeValues": {
                ":owner": {"S": owner_key},
            },
            "Limit": limit,
        }

        if cursor is not None:
            if not isinstance(cursor, str) or not cursor:
                raise ValueError("Invalid document cursor.")
            try:
                if str(UUID(cursor)) != cursor:
                    raise ValueError("Invalid document cursor.")
            except (ValueError, AttributeError):
                raise ValueError("Invalid document cursor.") from None
            request["ExclusiveStartKey"] = {
                "tenant_owner_key": {"S": owner_key},
                "document_id": {"S": cursor},
            }

        response = self._client.query(**request)
        documents: list[dict[str, Any]] = []

        for entry in response.get("Items", []):
            document_id = self._string(entry, "document_id")

            if not document_id:
                continue

            current = self._client.get_item(
                TableName=self._table_name,
                Key={"document_id": {"S": document_id}},
                ConsistentRead=True,
            ).get("Item")

            if not isinstance(current, Mapping):
                continue

            record = _record(current)

            if (
                record is None
                or record.document_id != document_id
                or record.tenant_id != context.tenant_id
                or record.owner_id != context.owner_id
                or self._string(current, "tenant_owner_key") != owner_key
                or record.state in {DocumentLifecycleState.REVOKED, DocumentLifecycleState.DELETED}
                or (record.state is DocumentLifecycleState.DELETION_PENDING and not is_pending(current, record))
            ):
                continue

            documents.append(
                {
                    "document_id": record.document_id,
                    "filename": self._string(current, "filename"),
                    "content_type": self._string(current, "content_type"),
                    "size_bytes": self._size(current),
                    "uploaded_at": self._string(current, "uploaded_at"),
                    "state": record.state.value,
                    **({"deletion_available": True} if can_request(current, record) else {}),
                    **({"cleanup_blocked": bool(self._string(current, "deletion_error")) and
                         not self._string(current, "ingestion_work_pk")} if is_pending(current, record) else {}),
                }
            )

        last_key = response.get("LastEvaluatedKey", {})
        next_cursor = None

        if last_key:
            if self._string(last_key, "tenant_owner_key") != owner_key:
                raise RuntimeError("Invalid pagination response.")

            next_cursor = self._string(last_key, "document_id")
            if not next_cursor:
                raise RuntimeError("Invalid pagination response.")
            try:
                if str(UUID(next_cursor)) != next_cursor:
                    raise RuntimeError("Invalid pagination response.")
            except (ValueError, AttributeError):
                raise RuntimeError("Invalid pagination response.") from None

        return {
            "documents": documents,
            "next_cursor": next_cursor,
        }

    @staticmethod
    def _string(item: Mapping[str, Any], name: str) -> str | None:
        attribute = item.get(name, {})
        value = attribute.get("S") if isinstance(attribute, Mapping) else None
        return value if isinstance(value, str) and value.strip() else None

    @staticmethod
    def _size(item: Mapping[str, Any]) -> int | None:
        attribute = item.get("size_bytes", {})
        value = attribute.get("N") if isinstance(attribute, Mapping) else None
        if isinstance(value, str) and value.isdecimal():
            return int(value)
        return None
