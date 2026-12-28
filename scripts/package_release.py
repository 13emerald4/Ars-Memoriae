"""Release Packaging Utility for Ars Memoriae.

Builds the frontend for production, collects all required runtime assets,
and generates a clean, lightweight zip archive ready to distribute to friends
or upload to GitHub Releases.
"""

from __future__ import annotations

import os
import subprocess
import sys
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def build_frontend() -> bool:
    print("[1/3] Building frontend production bundle...")
    frontend_dir = REPO_ROOT / "frontend"
    npm_cmd = "npm.cmd" if sys.platform == "win32" else "npm"

    try:
        subprocess.run([npm_cmd, "run", "build"], cwd=frontend_dir, check=True)
        print("  [OK] Frontend compiled successfully into frontend/dist")
        return True
    except (subprocess.CalledProcessError, FileNotFoundError) as e:
        print(f"  [WARN] Could not run npm run build ({e}). Checking if frontend/dist already exists...")
        if (frontend_dir / "dist" / "index.html").is_file():
            print("  [OK] Existing frontend/dist bundle found. Proceeding with existing build.")
            return True
        else:
            print("  [ERROR] frontend/dist not found and build failed.")
            return False


ALLOWLIST_DIRS = (
    Path("backend/app"),
    Path("backend/alembic"),
    Path("scripts"),
    Path("public"),
    Path("frontend/dist"),
    Path("server"),
)

ALLOWLIST_FILES = (
    Path("README.md"),
    Path("package.json"),
    Path("server.ts"),
    Path("tsconfig.server.json"),
    Path("start_mac.sh"),
    Path("start_windows.bat"),
    Path("backend/alembic.ini"),
    Path("backend/pyproject.toml"),
    Path("backend/README.md"),
    Path("frontend/package.json"),
)

EXCLUDED_DIR_NAMES = {
    ".git",
    ".venv",
    "node_modules",
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
    "tests",
    "release",
    "tmp",
}

EXCLUDED_FILE_NAMES = {
    ".env",
    ".env.local",
    ".secret_key",
    ".ide_bridge_token",
    ".ide_live_context.json",
    "dev.db",
    "dev.db-shm",
    "dev.db-wal",
    "dev.db-journal",
    "memorization.db",
    ".DS_Store",
}


def create_release_zip() -> Path:
    print("[2/3] Preparing release archive...")
    output_dir = REPO_ROOT / "release"
    output_dir.mkdir(parents=True, exist_ok=True)
    zip_path = output_dir / "Ars-Memoriae-Release.zip"

    print(f"[3/3] Packaging files into: {zip_path.name}...")
    file_count = 0
    seen: set[Path] = set()

    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for rel_file in ALLOWLIST_FILES:
            abs_file = REPO_ROOT / rel_file
            if abs_file.is_file() and rel_file not in seen:
                zf.write(abs_file, str(Path("Ars-Memoriae") / rel_file))
                seen.add(rel_file)
                file_count += 1

        for rel_dir in ALLOWLIST_DIRS:
            base_dir = REPO_ROOT / rel_dir
            if not base_dir.is_dir():
                continue
            for root, dirs, files in os.walk(base_dir):
                root_path = Path(root)
                rel_root = root_path.relative_to(REPO_ROOT)
                dirs[:] = [
                    d
                    for d in dirs
                    if d not in EXCLUDED_DIR_NAMES
                    and not any(ex in rel_root.parts for ex in EXCLUDED_DIR_NAMES)
                ]
                for file in files:
                    if file in EXCLUDED_FILE_NAMES or file.endswith((".pyc", ".pyo", ".mp4")):
                        continue
                    abs_file = root_path / file
                    rel_file = abs_file.relative_to(REPO_ROOT)
                    if rel_file in seen:
                        continue
                    zf.write(abs_file, str(Path("Ars-Memoriae") / rel_file))
                    seen.add(rel_file)
                    file_count += 1

    size_mb = zip_path.stat().st_size / (1024 * 1024)
    print(f"  [OK] Packaged {file_count} files ({size_mb:.2f} MB)")
    print()
    print("===================================================================")
    print(f"  [SUCCESS] Release archive ready: {zip_path}")
    print("===================================================================")
    return zip_path


def main() -> None:
    if not build_frontend():
        sys.exit(1)
    create_release_zip()


if __name__ == "__main__":
    main()
