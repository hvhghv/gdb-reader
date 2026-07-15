from __future__ import annotations

import os
import re
import urllib.error
import urllib.request
import json
from typing import Any


DEFAULT_REPOSITORY = "hvhghv/gdb-reader"
GITHUB_API = "https://api.github.com"


def check_github_update(
    repository: str = DEFAULT_REPOSITORY,
    current_version: str = "",
    include_prerelease: bool = False,
) -> dict[str, Any]:
    repo = normalize_repository(repository)
    current = normalize_version(current_version)
    try:
        releases = fetch_releases(repo)
        latest = select_latest_release(releases, include_prerelease)
        if latest is None:
            return {
                "repository": repo,
                "current_version": current,
                "update_available": False,
                "latest": None,
                "error": "No GitHub Releases found.",
            }
        latest_version = normalize_version(str(latest.get("tag_name") or latest.get("name") or ""))
        return {
            "repository": repo,
            "current_version": current,
            "update_available": is_newer_version(latest_version, current),
            "latest": {
                "version": latest_version,
                "tag_name": latest.get("tag_name") or "",
                "name": latest.get("name") or "",
                "html_url": latest.get("html_url") or "",
                "published_at": latest.get("published_at") or "",
                "prerelease": bool(latest.get("prerelease")),
                "assets": [
                    {
                        "name": asset.get("name") or "",
                        "size": asset.get("size") or 0,
                        "browser_download_url": asset.get("browser_download_url") or "",
                    }
                    for asset in latest.get("assets", [])
                    if isinstance(asset, dict)
                ],
            },
            "error": "",
        }
    except Exception as exc:
        return {
            "repository": repo,
            "current_version": current,
            "update_available": False,
            "latest": None,
            "error": str(exc),
        }


def normalize_repository(value: str) -> str:
    text = (value or DEFAULT_REPOSITORY).strip()
    match = re.match(r"^https://github\.com/([^/]+)/([^/#?]+?)(?:\.git)?/?(?:[?#].*)?$", text)
    if match:
        return f"{match.group(1)}/{match.group(2)}"
    match = re.match(r"^git@github\.com:([^/]+)/(.+?)(?:\.git)?$", text)
    if match:
        return f"{match.group(1)}/{match.group(2)}"
    if re.match(r"^[^/\s]+/[^/\s]+$", text):
        return text.removesuffix(".git")
    raise ValueError(f"Invalid GitHub repository: {value}")


def fetch_releases(repository: str) -> list[dict[str, Any]]:
    url = f"{GITHUB_API}/repos/{repository}/releases?per_page=20"
    request = urllib.request.Request(url, headers=github_headers())
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            value = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        message = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"GitHub API returned HTTP {exc.code}: {message[:300]}") from exc
    if not isinstance(value, list):
        raise RuntimeError("GitHub API returned an unexpected releases payload.")
    return [item for item in value if isinstance(item, dict)]


def github_headers() -> dict[str, str]:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "gdb-reader-updater",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def select_latest_release(releases: list[dict[str, Any]], include_prerelease: bool) -> dict[str, Any] | None:
    for release in releases:
        if release.get("draft"):
            continue
        if release.get("prerelease") and not include_prerelease:
            continue
        return release
    return None


def normalize_version(value: str) -> str:
    text = (value or "").strip()
    return text[1:] if text.lower().startswith("v") else text


def is_newer_version(candidate: str, current: str) -> bool:
    candidate_parts = version_parts(candidate)
    current_parts = version_parts(current)
    if candidate_parts and current_parts:
        width = max(len(candidate_parts), len(current_parts))
        return candidate_parts + [0] * (width - len(candidate_parts)) > current_parts + [0] * (width - len(current_parts))
    return normalize_version(candidate) != normalize_version(current)


def version_parts(value: str) -> list[int]:
    text = normalize_version(value)
    if not re.match(r"^\d+(?:\.\d+)*(?:[-+].*)?$", text):
        return []
    head = re.split(r"[-+]", text, 1)[0]
    return [int(part) for part in head.split(".") if part.isdigit()]
