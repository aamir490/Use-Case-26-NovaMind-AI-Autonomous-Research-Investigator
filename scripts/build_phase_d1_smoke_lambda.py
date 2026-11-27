"""Build a local-only ZIP and SHA-256 checksum for the D1 health Lambda.

This script has no AWS SDK, network, deployment, or upload behavior. It copies
only the dedicated handler into a caller-selected local output directory.
"""

from __future__ import annotations

import argparse
import hashlib
import zipfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
HANDLER_PATH = PROJECT_ROOT / "lambda_health_handler.py"
DEFAULT_OUTPUT = PROJECT_ROOT / "build" / "phase-d1"
ARCHIVE_NAME = "ai-agent-novamind-health-dev.zip"
SOURCE_FILES = (HANDLER_PATH,)


def build_archive(output_directory: Path) -> tuple[Path, Path]:
    """Create the local health-handler archive and its checksum."""

    output_directory = Path(output_directory).resolve()
    output_directory.mkdir(parents=True, exist_ok=True)
    archive_path = output_directory / ARCHIVE_NAME
    checksum_path = archive_path.with_suffix(f"{archive_path.suffix}.sha256")
    _validate_sources()

    with zipfile.ZipFile(archive_path, mode="w", compression=zipfile.ZIP_DEFLATED) as archive:
        for source_path in SOURCE_FILES:
            archive.write(source_path, arcname=source_path.name)

    digest = hashlib.sha256(archive_path.read_bytes()).hexdigest()
    checksum_path.write_text(f"{digest}  {archive_path.name}\n", encoding="utf-8")
    return archive_path, checksum_path


def _validate_sources() -> None:
    if tuple(path.name for path in SOURCE_FILES) != ("lambda_health_handler.py",):
        raise RuntimeError("The smoke archive source inventory is invalid.")
    if not HANDLER_PATH.is_file():
        raise FileNotFoundError("The dedicated health handler is missing.")
    for source_path in SOURCE_FILES:
        if any(part in {".env", ".git", "tests", "frontend"} for part in source_path.parts):
            raise RuntimeError("The smoke archive source inventory contains a prohibited path.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output-directory",
        type=Path,
        default=DEFAULT_OUTPUT,
        help="Local output directory for the ZIP and checksum.",
    )
    args = parser.parse_args()
    archive_path, checksum_path = build_archive(args.output_directory)
    print(f"Created local artifact: {archive_path}")
    print(f"Created checksum: {checksum_path}")


if __name__ == "__main__":
    main()
