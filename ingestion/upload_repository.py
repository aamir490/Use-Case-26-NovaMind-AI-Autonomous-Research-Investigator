"""Conditional lifecycle writes for private document uploads."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from ingestion.document_repository import tenant_owner_key
from ingestion.dynamodb_lifecycle import _record
from ingestion.lifecycle import (
    DocumentLifecycleRecord,
    DocumentLifecycleState,
    create_document,
    transition_document,
)
from ingestion.models import ValidatedDocument
from ingestion.work import WORK_INDEX_PARTITION_KEY, IngestionWork, utc_timestamp
from rag.models import TrustedAccessContext


class UploadRepositoryError(RuntimeError):
    """Sanitized upload persistence failure."""


class UploadConflictError(RuntimeError):
    """Upload request identifier conflicts with an existing document."""


class UploadRepository:
    """Persist upload milestones without granting retrieval authorization."""

    def __init__(
        self,
        *,
        client: Any,
        table_name: str,
        durable_ingestion_work_enabled: bool = False,
    ) -> None:
        if not isinstance(table_name, str) or not table_name.strip():
            raise ValueError("Lifecycle table name is required.")
        self._client = client
        self._table_name = table_name
        self._durable_ingestion_work_enabled = durable_ingestion_work_enabled

    def reserve(
        self,
        *,
        document: ValidatedDocument,
        context: TrustedAccessContext,
    ) -> DocumentLifecycleRecord:
        if not isinstance(context, TrustedAccessContext):
            raise ValueError("Trusted access context is required.")

        if str(UUID(document.document_id)) != document.document_id:
            raise ValueError("Document identifier is invalid.")

        record = replace(
            create_document(
                access_context=context,
                document_id_factory=lambda: document.document_id,
            ),
            filename=document.normalized_filename,
            content_type=document.content_type,
            size_bytes=document.size_bytes,
        )

        timestamp = datetime.now(UTC).isoformat().replace("+00:00", "Z")
        checksum = hashlib.sha256(document.content).hexdigest()

        item = {
            "document_id": {"S": record.document_id},
            "tenant_id": {"S": record.tenant_id},
            "owner_id": {"S": record.owner_id},
            "tenant_owner_key": {"S": tenant_owner_key(context)},
            "state": {"S": record.state.value},
            "version": {"N": str(record.version)},
            "filename": {"S": document.normalized_filename},
            "content_type": {"S": document.content_type},
            "size_bytes": {"N": str(document.size_bytes)},
            "content_sha256": {"S": checksum},
            "created_at": {"S": timestamp},
            "updated_at": {"S": timestamp},
            "source_deleted": {"BOOL": False},
            "metadata_deleted": {"BOOL": False},
            "vectors_synchronized": {"BOOL": False},
            "retrieval_absence_confirmed": {"BOOL": False},
        }

        try:
            self._client.put_item(
                TableName=self._table_name,
                Item=item,
                ConditionExpression="attribute_not_exists(document_id)",
            )
        except Exception as exc:
            raise UploadRepositoryError("Document reservation could not be confirmed.") from exc

        return record

    def find_existing(
        self,
        *,
        document: ValidatedDocument,
        context: TrustedAccessContext,
    ) -> DocumentLifecycleRecord | None:
        """Read and verify an existing idempotent upload reservation."""

        if not isinstance(context, TrustedAccessContext):
            raise ValueError("Trusted access context is required.")

        if str(UUID(document.document_id)) != document.document_id:
            raise ValueError("Document identifier is invalid.")

        try:
            response = self._client.get_item(
                TableName=self._table_name,
                Key={"document_id": {"S": document.document_id}},
                ConsistentRead=True,
            )
        except Exception as exc:
            raise UploadRepositoryError("Existing upload status is unavailable.") from exc

        if not isinstance(response, Mapping):
            raise UploadRepositoryError("Existing upload status is invalid.")

        item = response.get("Item")

        if item is None:
            return None

        if not isinstance(item, Mapping):
            raise UploadRepositoryError("Existing upload record is invalid.")

        record = _record(item)

        if record is None:
            raise UploadRepositoryError("Existing upload lifecycle is invalid.")

        if (
            record.document_id != document.document_id
            or record.tenant_id != context.tenant_id
            or record.owner_id != context.owner_id
            or item.get("tenant_owner_key") != {"S": tenant_owner_key(context)}
        ):
            raise UploadConflictError("Upload request conflicts with an existing document.")

        expected = {
            "filename": {"S": document.normalized_filename},
            "content_type": {"S": document.content_type},
            "size_bytes": {"N": str(document.size_bytes)},
            "content_sha256": {"S": hashlib.sha256(document.content).hexdigest()},
        }

        if any(item.get(key) != value for key, value in expected.items()):
            raise UploadConflictError("Upload request conflicts with an existing document.")

        if record.state in {
            DocumentLifecycleState.REVOKED,
            DocumentLifecycleState.DELETION_PENDING,
            DocumentLifecycleState.DELETED,
        }:
            raise UploadConflictError("Upload request cannot be reused.")

        return record

    def confirm_upload(
        self,
        *,
        record: DocumentLifecycleRecord,
        context: TrustedAccessContext,
        staging_key: str,
        staging_version: str,
        content_sha256: str,
    ) -> DocumentLifecycleRecord:
        if not isinstance(context, TrustedAccessContext):
            raise ValueError("Trusted access context is required.")

        if (
            record.tenant_id != context.tenant_id
            or record.owner_id != context.owner_id
            or record.state is not DocumentLifecycleState.CREATED
            or record.version != 1
        ):
            raise ValueError("Document upload confirmation is invalid.")

        expected_prefix = (
            f"novamind-staging/tenants/{context.tenant_id}/"
            f"owners/{context.owner_id}/documents/{record.document_id}/"
        )

        if (
            not staging_key.startswith(expected_prefix)
            or not staging_version
            or staging_version == "null"
            or len(content_sha256) != 64
            or any(c not in "0123456789abcdef" for c in content_sha256)
        ):
            raise ValueError("Document storage confirmation is invalid.")

        updated = transition_document(
            record,
            DocumentLifecycleState.UPLOAD_ACCEPTED,
            expected_version=record.version,
        )

        timestamp = datetime.now(UTC).isoformat().replace("+00:00", "Z")
        accepted = replace(
            updated,
            staging_key=staging_key,
            staging_version=staging_version,
            content_sha256=content_sha256,
            uploaded_at=timestamp,
        )
        work = (
            IngestionWork.from_lifecycle(
                accepted,
                next_attempt_at=utc_timestamp(datetime.fromisoformat(timestamp)),
            )
            if self._durable_ingestion_work_enabled
            else None
        )
        if work is not None:
            accepted = replace(
                accepted,
                ingestion_operation_id=work.operation_id,
                ingestion_client_token=work.client_token,
                ingestion_attempt_count=work.attempt_count,
                ingestion_next_attempt_at=work.next_attempt_at,
            )
        update_expression = (
            "SET #state = :accepted, #version = :next_version, "
            "staging_key = :staging_key, "
            "staging_version = :staging_version, "
            "uploaded_at = :timestamp, updated_at = :timestamp"
        )
        expression_values = {
            ":accepted": {"S": updated.state.value},
            ":created": {"S": record.state.value},
            ":current_version": {"N": str(record.version)},
            ":next_version": {"N": str(updated.version)},
            ":tenant": {"S": context.tenant_id},
            ":owner": {"S": context.owner_id},
            ":owner_key": {"S": tenant_owner_key(context)},
            ":checksum": {"S": content_sha256},
            ":staging_key": {"S": staging_key},
            ":staging_version": {"S": staging_version},
            ":timestamp": {"S": timestamp},
        }
        if work is not None:
            update_expression += (
                ", ingestion_work_pk = :work_pk, ingestion_work_sk = :work_sk, "
                "ingestion_operation_id = :operation_id, "
                "ingestion_client_token = :client_token, "
                "ingestion_attempt_count = :attempt_count, "
                "ingestion_next_attempt_at = :next_attempt"
            )
            expression_values.update(
                {
                    ":work_pk": {"S": WORK_INDEX_PARTITION_KEY},
                    ":work_sk": {"S": work.index_sort_key},
                    ":operation_id": {"S": work.operation_id},
                    ":client_token": {"S": work.client_token},
                    ":attempt_count": {"N": "0"},
                    ":next_attempt": {"S": work.next_attempt_at},
                }
            )

        try:
            self._client.update_item(
                TableName=self._table_name,
                Key={"document_id": {"S": record.document_id}},
                UpdateExpression=update_expression,
                ConditionExpression=(
                    "#state = :created AND #version = :current_version "
                    "AND tenant_id = :tenant AND owner_id = :owner "
                    "AND tenant_owner_key = :owner_key "
                    "AND content_sha256 = :checksum "
                    "AND attribute_not_exists(staging_key) "
                    "AND attribute_not_exists(staging_version) "
                    "AND attribute_not_exists(uploaded_at)"
                ),
                ExpressionAttributeNames={
                    "#state": "state",
                    "#version": "version",
                },
                ExpressionAttributeValues=expression_values,
            )
        except Exception as exc:
            raise UploadRepositoryError("Document upload confirmation is unavailable.") from exc

        return accepted
