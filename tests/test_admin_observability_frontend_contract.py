"""Offline contract checks for the Admin observability dashboard."""

from __future__ import annotations

from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def test_admin_dashboard_uses_local_chartjs_and_controlled_refresh() -> None:
    document = (PROJECT_ROOT / "frontend" / "admin.html").read_text(encoding="utf-8")
    script = (PROJECT_ROOT / "frontend" / "admin.js").read_text(encoding="utf-8")

    assert 'src="vendor/chart.umd.min.js"' in document
    assert document.index("vendor/chart.umd.min.js") < document.index('src="admin.js"')
    assert 'value="1h"' in document
    assert 'value="6h"' in document
    assert 'value="24h"' in document
    assert 'value="30"' in document
    assert 'value="60"' in document
    assert "detail=observability" in script
    assert "document.hidden" in script
    assert "refreshInFlight" in script
    assert "existing.destroy()" in script
    assert "innerHTML" not in script
    assert "Not configured" in document
