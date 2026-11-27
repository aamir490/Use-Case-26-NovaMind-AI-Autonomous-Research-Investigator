"""Offline handler guard tests for the future EventBridge ingestion worker."""

from __future__ import annotations

import lambda_ingestion_worker
from config import Settings


def test_handler_is_disabled_without_composing_aws_clients(monkeypatch) -> None:
    monkeypatch.setattr(
        lambda_ingestion_worker,
        "SETTINGS",
        Settings(durable_ingestion_worker_enabled=False),
    )
    monkeypatch.setattr(
        lambda_ingestion_worker,
        "_create_worker",
        lambda _: (_ for _ in ()).throw(AssertionError("AWS composition must remain disabled")),
    )

    result = lambda_ingestion_worker.handler({}, object())

    assert result["enabled"] is False
