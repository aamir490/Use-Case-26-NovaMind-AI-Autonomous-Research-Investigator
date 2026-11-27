"""Build the full Python 3.12 Lambda ZIP from an approved local Linux wheelhouse."""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
LOCK_FILE = PROJECT_ROOT / "requirements-lambda.lock"
DEFAULT_OUTPUT = PROJECT_ROOT / "build" / "phase3-application"
ARCHIVE_NAME = "ai-agent-novamind-application-dev.zip"
MAX_UNCOMPRESSED_BYTES = 250 * 1024 * 1024
SOURCE_MODULES = (
    "admin_monitoring.py",
    "agentcore_contract.py",
    "agentcore_invoker.py",
    "agent.py",
    "bedrock.py",
    "config.py",
    "errors.py",
    "lambda_adapter.py",
    "lambda_application.py",
    "lambda_ingestion_worker.py",
    "logging_config.py",
    "main.py",
    "private_api.py",
    "research_state.py",
    "runtime_app.py",
    "schemas.py",
    "strands_runtime.py",
    "strands_tools.py",
    "tools.py",
    "url_safety.py",
)
SOURCE_PACKAGES = ("auth", "rag", "ingestion")
PROHIBITED_PARTS = frozenset({".env", ".git", ".venv", "tests", "frontend", "build", "__pycache__"})


def build_archive(wheelhouse: Path, output_directory: Path) -> tuple[Path, Path, Path]:
    """Install pinned Linux wheels locally, copy reviewed source, and create a ZIP."""

    wheelhouse = wheelhouse.resolve()
    output_directory = output_directory.resolve()
    _validate_inputs(wheelhouse)
    _validate_build_environment()
    output_directory.mkdir(parents=True, exist_ok=True)
    archive_path = output_directory / ARCHIVE_NAME
    checksum_path = archive_path.with_suffix(".zip.sha256")
    manifest_path = archive_path.with_suffix(".manifest.json")

    with tempfile.TemporaryDirectory(prefix="novamind-phase3-") as temporary:
        staging = Path(temporary) / "package"
        staging.mkdir()
        _install_linux_dependencies(wheelhouse, staging)
        _remove_dependency_test_suites(staging)
        _copy_sources(staging)
        _validate_staging(staging)
        _write_archive(staging, archive_path)

    digest = hashlib.sha256(archive_path.read_bytes()).hexdigest()
    checksum_path.write_text(f"{digest}  {archive_path.name}\n", encoding="utf-8")
    manifest = {
        "archive": archive_path.name,
        "sha256": digest,
        "handler": "lambda_application.handler",
        "python": "3.12",
        "architecture": "x86_64",
        "lock_sha256": _sha256(LOCK_FILE),
        "wheels": [
            {"name": wheel.name, "sha256": _sha256(wheel)}
            for wheel in sorted(wheelhouse.glob("*.whl"), key=lambda path: path.name.lower())
        ],
    }
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return archive_path, checksum_path, manifest_path


def _validate_inputs(wheelhouse: Path) -> None:
    if not LOCK_FILE.is_file():
        raise FileNotFoundError("Pinned Lambda dependency lock is missing.")
    if not wheelhouse.is_dir() or not any(wheelhouse.glob("*.whl")):
        raise FileNotFoundError("An approved local Linux wheelhouse is required.")
    for path in _source_paths():
        if not path.is_file() or PROHIBITED_PARTS.intersection(path.parts):
            raise RuntimeError("Application source inventory is invalid.")


def _validate_build_environment() -> None:
    """Require a real Lambda-compatible resolver environment for marker safety."""

    if sys.platform != "linux" or platform.machine().lower() != "x86_64":
        raise RuntimeError(
            "Build the Lambda artifact with Linux x86_64 Python 3.12, not a cross-platform host."
        )
    if sys.version_info[:2] != (3, 12):
        raise RuntimeError("Build the Lambda artifact with Python 3.12.")


def _install_linux_dependencies(wheelhouse: Path, staging: Path) -> None:
    command = [
        sys.executable,
        "-m",
        "pip",
        "install",
        "--disable-pip-version-check",
        "--no-index",
        "--find-links",
        str(wheelhouse),
        "--only-binary=:all:",
        "--platform=manylinux2014_x86_64",
        "--implementation=cp",
        "--python-version=3.12",
        "--abi=cp312",
        "--no-compile",
        "--target",
        str(staging),
        "--requirement",
        str(LOCK_FILE),
    ]
    subprocess.run(command, check=True)


def _copy_sources(staging: Path) -> None:
    for source in _source_paths():
        relative = source.relative_to(PROJECT_ROOT)
        destination = staging / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)


def _remove_dependency_test_suites(staging: Path) -> None:
    """Exclude third-party test suites from the temporary Lambda package staging area."""
    test_directories = sorted(
        (path for path in staging.rglob("tests") if path.is_dir()),
        key=lambda path: len(path.parts),
        reverse=True,
    )
    for test_directory in test_directories:
        if not test_directory.is_relative_to(staging):
            raise RuntimeError("Dependency test suite is outside Lambda package staging.")
        shutil.rmtree(test_directory)


def _source_paths() -> tuple[Path, ...]:
    sources = [PROJECT_ROOT / name for name in SOURCE_MODULES]
    for package in SOURCE_PACKAGES:
        sources.extend(
            path
            for path in (PROJECT_ROOT / package).rglob("*.py")
            if not PROHIBITED_PARTS.intersection(path.parts)
        )
    return tuple(sorted(sources, key=lambda path: str(path.relative_to(PROJECT_ROOT)).lower()))


def _validate_staging(staging: Path) -> None:
    files = [path for path in staging.rglob("*") if path.is_file()]
    if not files or not (staging / "lambda_application.py").is_file():
        raise RuntimeError("Lambda handler source is missing from the package.")
    if any(PROHIBITED_PARTS.intersection(path.relative_to(staging).parts) for path in files):
        raise RuntimeError("Prohibited content is present in the Lambda package.")
    if any(path.suffix.lower() in {".pyd", ".dll", ".exe"} for path in files):
        raise RuntimeError("Windows binaries are prohibited from the Linux Lambda package.")
    if any("win_amd64" in path.name.lower() or "win32" in path.name.lower() for path in files):
        raise RuntimeError("A Windows distribution was installed into the Lambda package.")
    total_size = sum(path.stat().st_size for path in files)
    if total_size > MAX_UNCOMPRESSED_BYTES:
        raise RuntimeError("Lambda package exceeds the uncompressed size limit.")


def _write_archive(staging: Path, archive_path: Path) -> None:
    with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for source in sorted(staging.rglob("*"), key=lambda path: str(path.relative_to(staging)).lower()):
            if not source.is_file():
                continue
            relative = source.relative_to(staging).as_posix()
            info = zipfile.ZipInfo(relative, date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            archive.writestr(info, source.read_bytes(), compresslevel=9)
    if archive_path.stat().st_size > MAX_UNCOMPRESSED_BYTES:
        raise RuntimeError("Lambda ZIP exceeds the reviewed artifact limit.")
    with zipfile.ZipFile(archive_path) as archive:
        if archive.testzip() is not None:
            raise RuntimeError("Lambda ZIP failed CRC validation.")


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wheelhouse", required=True, type=Path)
    parser.add_argument("--output-directory", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    archive, checksum, manifest = build_archive(args.wheelhouse, args.output_directory)
    print(f"Created local artifact: {archive}")
    print(f"Created checksum: {checksum}")
    print(f"Created provenance manifest: {manifest}")


if __name__ == "__main__":
    main()
