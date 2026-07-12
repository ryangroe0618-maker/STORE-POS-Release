from __future__ import annotations

import sys
import zipfile
from pathlib import PurePosixPath


REQUIRED_FILES = {
    "GROW_ERP_시작.vbs",
    "START_WINDOWS.cmd",
    "업데이트_확인.ps1",
    "GROW_ERP.exe",
}

BLOCKED_DIRECTORY_NAMES = {
    "objects-Debug",
    "objects-RelWithDebInfo",
    "logs",
    "cache",
    "temp",
    "backup",
    "backups",
    "export",
    ".launcher_logs",
}

BLOCKED_SUFFIXES = (
    ".db",
    ".sqlite",
    ".sqlite3",
    ".obj",
    ".pdb",
    ".ilk",
    ".exp",
    ".ipdb",
    ".iobj",
)

BLOCKED_FILE_NAMES = {
    "pos_sales.db",
    "출고_스캔.db",
    "pos_login_cache.json",
    ".grow_erp_version",
    ".grow_erp_manifest.json",
    "update_debug.log",
}

MAX_ZIP_PATH_LENGTH = 240


def ascii_text(value: str) -> str:
    return value.encode("ascii", "backslashreplace").decode("ascii")


def normalize_zip_name(name: str) -> PurePosixPath:
    return PurePosixPath(name.replace("\\", "/"))


def find_package_root(names: list[str]) -> PurePosixPath | None:
    directories = {PurePosixPath(".")}
    for name in names:
        path = normalize_zip_name(name)
        for parent in path.parents:
            directories.add(parent)

    best_root = None
    best_score = -1
    normalized_names = {str(normalize_zip_name(name)) for name in names}
    for directory in directories:
        prefix = "" if str(directory) == "." else f"{directory}/"
        score = sum(1 for filename in REQUIRED_FILES if f"{prefix}{filename}" in normalized_names)
        if score > best_score:
            best_root = directory
            best_score = score

    if best_root is not None and best_score > 0:
        return best_root
    return None


def is_blocked_entry(name: str) -> bool:
    path = normalize_zip_name(name)
    parts = set(path.parts)
    filename = path.name
    lower_filename = filename.lower()

    if parts.intersection(BLOCKED_DIRECTORY_NAMES):
        return True
    if any(part.startswith("objects-") for part in parts):
        return True
    if filename in BLOCKED_FILE_NAMES:
        return True
    if lower_filename.endswith("_cache.json"):
        return True
    if lower_filename.endswith(BLOCKED_SUFFIXES):
        return True
    if ".local." in lower_filename or ".user." in lower_filename:
        return True
    return False


def verify(zip_path: str) -> int:
    try:
        with zipfile.ZipFile(zip_path) as archive:
            names = archive.namelist()
    except FileNotFoundError:
        print(f"[ZIP verify] file not found: {ascii_text(zip_path)}", file=sys.stderr)
        return 1
    except zipfile.BadZipFile:
        print(f"[ZIP verify] invalid ZIP file: {ascii_text(zip_path)}", file=sys.stderr)
        return 1

    package_root = find_package_root(names)
    if package_root is None:
        print("[ZIP verify] failed: package root not found.", file=sys.stderr)
        return 1

    prefix = "" if str(package_root) == "." else f"{package_root}/"
    normalized_names = {str(normalize_zip_name(name)) for name in names}
    missing = [filename for filename in REQUIRED_FILES if f"{prefix}{filename}" not in normalized_names]
    if missing:
        print("[ZIP verify] failed: required files are missing.", file=sys.stderr)
        for filename in missing:
            print(f"  - {ascii_text(filename)}", file=sys.stderr)
        return 1

    blocked_entries = [name for name in names if is_blocked_entry(name)]
    if blocked_entries:
        print("[ZIP verify] failed: protected data or build artifacts were found.", file=sys.stderr)
        for filename in blocked_entries[:50]:
            print(f"  - {ascii_text(filename)}", file=sys.stderr)
        if len(blocked_entries) > 50:
            print(f"  ... and {len(blocked_entries) - 50} more", file=sys.stderr)
        return 1

    long_paths = [name for name in names if len(str(normalize_zip_name(name))) > MAX_ZIP_PATH_LENGTH]
    if long_paths:
        print("[ZIP verify] failed: ZIP paths are too long.", file=sys.stderr)
        print(f"[ZIP verify] max allowed path length: {MAX_ZIP_PATH_LENGTH}", file=sys.stderr)
        for filename in long_paths[:50]:
            normalized_name = str(normalize_zip_name(filename))
            print(f"  - {len(normalized_name)}: {ascii_text(filename)}", file=sys.stderr)
        if len(long_paths) > 50:
            print(f"  ... and {len(long_paths) - 50} more", file=sys.stderr)
        return 1

    print("[ZIP verify] OK")
    print(f"[ZIP verify] package root: {ascii_text(str(package_root))}")
    for filename in sorted(REQUIRED_FILES):
        print(f"  - {ascii_text(filename)}")
    return 0


def main() -> int:
    if len(sys.argv) != 2:
        print("Usage: python scripts/verify_release_package.py GROW_ERP_Windows.zip", file=sys.stderr)
        return 2
    return verify(sys.argv[1])


if __name__ == "__main__":
    raise SystemExit(main())
