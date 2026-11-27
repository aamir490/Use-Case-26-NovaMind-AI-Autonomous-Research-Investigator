# Full local verification. Reuses the existing preflight, template validator and ZIP builder.
[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
$projectRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$python = Join-Path $projectRoot '.venv\Scripts\python.exe'
$ruff = Join-Path $projectRoot '.venv\Scripts\ruff.exe'

Push-Location $projectRoot
try {
    foreach ($script in Get-ChildItem -LiteralPath $PSScriptRoot -Filter '*.ps1') {
        $parseErrors = $null
        $null = [System.Management.Automation.Language.Parser]::ParseFile(
            $script.FullName, [ref]$null, [ref]$parseErrors
        )
        if ($parseErrors.Count -gt 0) { throw ($parseErrors -join [Environment]::NewLine) }
    }
    Write-Output 'PASS PowerShell syntax'

    & (Join-Path $PSScriptRoot 'Test-DeploymentPreflight.ps1')
    & (Join-Path $PSScriptRoot 'Test-InfrastructureContract.ps1')
    & (Join-Path $PSScriptRoot 'Test-FullApplicationContract.ps1')

    & $python -m pip check
    if ($LASTEXITCODE -ne 0) { throw 'Dependency check failed' }
    & $ruff check .
    if ($LASTEXITCODE -ne 0) { throw 'Ruff lint failed' }
    & $ruff format --check .
    if ($LASTEXITCODE -ne 0) { throw 'Ruff formatting failed' }

    $checks = @'
import hashlib
import importlib
import inspect
import json
import os
from pathlib import Path
import sys
import tomllib
from unittest.mock import patch
import zipfile

# Restrict this child process. TestClient's local event loop may use loopback sockets.
os.environ["AWS_EC2_METADATA_DISABLED"] = "true"
os.environ["OTEL_SDK_DISABLED"] = "true"
os.environ["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"

def deny_external_network(event, args):
    if event in {"socket.connect", "socket.sendto", "socket.getaddrinfo"}:
        address = args[0] if event == "socket.getaddrinfo" else args[1]
        host = address[0] if isinstance(address, tuple) else address
        if host not in {"127.0.0.1", "::1", "localhost"}:
            raise RuntimeError("Offline checks blocked external networking")

sys.addaudithook(deny_external_network)
import pytest
from botocore.client import BaseClient

root = Path.cwd()
sources = list(root.glob("*.py"))
for directory in ("auth", "rag", "ingestion", "scripts", "tests", "infra/cloudformation"):
    sources.extend((root / directory).rglob("*.py"))
for source in sources:
    compile(source.read_bytes(), str(source), "exec")
print(f"PASS Python compilation ({len(sources)} source files)", flush=True)

with patch.object(BaseClient, "_make_api_call", side_effect=RuntimeError("AWS calls forbidden offline")):
    configuration = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    modules = list(configuration["tool"]["setuptools"]["py-modules"])
    for package in ("auth", "rag", "ingestion"):
        for source in (root / package).rglob("*.py"):
            parts = list(source.relative_to(root).with_suffix("").parts)
            if parts[-1] == "__init__":
                parts.pop()
            modules.append(".".join(parts))
    for module in modules:
        importlib.import_module(module)
    from strands import Agent
    if "limits" not in inspect.signature(Agent.__call__).parameters:
        raise RuntimeError("Installed Strands lacks required invocation limits")
    print(f"PASS {len(modules)} application imports and installed Strands limits API", flush=True)

    result = pytest.main(["-o", "addopts=", "-q"])
    if result != 0:
        raise SystemExit(result)

    from scripts.build_phase_d1_smoke_lambda import build_archive
    archive_path, checksum_path = build_archive(root / "build" / "phase2-offline")
    digest = hashlib.sha256(archive_path.read_bytes()).hexdigest()
    expected_manifest = f"{digest}  {archive_path.name}\n"
    if checksum_path.read_text(encoding="utf-8") != expected_manifest:
        raise RuntimeError("Artifact checksum mismatch")
    with zipfile.ZipFile(archive_path) as archive:
        if archive.namelist() != ["lambda_health_handler.py"] or archive.testzip() is not None:
            raise RuntimeError("Artifact inventory or CRC mismatch")
        handler_source = archive.read("lambda_health_handler.py")
    if handler_source != (root / "lambda_health_handler.py").read_bytes():
        raise RuntimeError("Packaged handler differs from source")
    namespace = {"__name__": "packaged_health"}
    exec(compile(handler_source, "lambda_health_handler.py", "exec"), namespace)
    event = {"version": "2.0", "rawPath": "/health", "requestContext": {"http": {"method": "GET"}}}
    response = namespace["handler"](event, None)
    if response["statusCode"] != 200 or json.loads(response["body"]) != {"status": "ok"}:
        raise RuntimeError("Packaged health handler failed")
    print(f"PASS artifact inventory, source match, CRC, SHA-256 and packaged handler\n{archive_path}\n{digest}")
'@
    $checks | & $python -
    if ($LASTEXITCODE -ne 0) { throw 'Offline project checks failed' }
    Write-Output 'PASS offline checks. Live identity, approvals and full application integration remain pending.'
}
finally {
    Pop-Location
}
