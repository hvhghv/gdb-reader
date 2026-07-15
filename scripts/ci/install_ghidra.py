from __future__ import annotations

import json
import os
import re
import shutil
import sys
import urllib.request
import zipfile
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[2]
BUILD_DIR = ROOT / "build" / "ci"
ENGINES_DIR = ROOT / "engines"
GHIDRA_DEST = ENGINES_DIR / "ghidra"
REPO_API = "https://api.github.com/repos/NationalSecurityAgency/ghidra"


def main() -> int:
    if has_headless(GHIDRA_DEST):
        ensure_ghidra_executables(GHIDRA_DEST)
        print(f"Ghidra already installed at {GHIDRA_DEST}")
        return 0

    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    ENGINES_DIR.mkdir(parents=True, exist_ok=True)
    release = fetch_release()
    asset = select_ghidra_asset(release)
    archive = BUILD_DIR / asset["name"]
    download(asset["browser_download_url"], archive)
    install_from_archive(archive)
    if not has_headless(GHIDRA_DEST):
        raise RuntimeError(f"installed Ghidra is missing support/analyzeHeadless: {GHIDRA_DEST}")
    ensure_ghidra_executables(GHIDRA_DEST)
    print(f"Installed Ghidra {release.get('tag_name', '')} into {GHIDRA_DEST}")
    return 0


def fetch_release() -> dict[str, Any]:
    tag = os.environ.get("GHIDRA_RELEASE_TAG", "").strip()
    endpoint = f"{REPO_API}/releases/tags/{tag}" if tag else f"{REPO_API}/releases/latest"
    request = urllib.request.Request(endpoint, headers=github_headers())
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.loads(response.read().decode("utf-8"))


def github_headers() -> dict[str, str]:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "gdb-reader-ci",
    }
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def select_ghidra_asset(release: dict[str, Any]) -> dict[str, str]:
    assets = release.get("assets", [])
    pattern = re.compile(r"^ghidra_.+_PUBLIC_.+\.zip$")
    for asset in assets:
        name = str(asset.get("name", ""))
        if pattern.match(name) and asset.get("browser_download_url"):
            return {
                "name": name,
                "browser_download_url": str(asset["browser_download_url"]),
            }
    names = ", ".join(str(asset.get("name", "")) for asset in assets)
    raise RuntimeError(f"could not find a public Ghidra zip asset in release; assets: {names}")


def download(url: str, destination: Path) -> None:
    if destination.exists() and destination.stat().st_size > 0:
        print(f"Using cached download {destination}")
        return
    print(f"Downloading {url}")
    request = urllib.request.Request(url, headers=github_headers())
    with urllib.request.urlopen(request, timeout=60) as response, open(destination, "wb") as out:
        shutil.copyfileobj(response, out)


def install_from_archive(archive: Path) -> None:
    extract_dir = BUILD_DIR / "ghidra-extract"
    if extract_dir.exists():
        shutil.rmtree(extract_dir)
    extract_dir.mkdir(parents=True)

    with zipfile.ZipFile(archive) as zf:
        zf.extractall(extract_dir)

    source = find_ghidra_root(extract_dir)
    if GHIDRA_DEST.exists():
        shutil.rmtree(GHIDRA_DEST)
    shutil.copytree(source, GHIDRA_DEST)


def find_ghidra_root(extract_dir: Path) -> Path:
    for candidate in [extract_dir, *extract_dir.iterdir()]:
        if candidate.is_dir() and has_headless(candidate):
            return candidate
    raise RuntimeError(f"could not locate Ghidra root under {extract_dir}")


def has_headless(path: Path) -> bool:
    return (path / "support" / "analyzeHeadless").is_file() or (path / "support" / "analyzeHeadless.bat").is_file()


def ensure_executable(path: Path) -> None:
    if path.exists():
        path.chmod(path.stat().st_mode | 0o111)


def ensure_ghidra_executables(root: Path) -> None:
    for relative in (
        "ghidraRun",
        "support/analyzeHeadless",
        "support/launch.sh",
        "server/ghidraSvr",
        "server/svrAdmin",
    ):
        ensure_executable(root / relative)
    for script in root.rglob("*.sh"):
        ensure_executable(script)
    decompiler_os = root / "Ghidra" / "Features" / "Decompiler" / "os"
    if decompiler_os.is_dir():
        for native in decompiler_os.rglob("*"):
            if native.is_file():
                ensure_executable(native)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"install_ghidra.py: {exc}", file=sys.stderr)
        raise
