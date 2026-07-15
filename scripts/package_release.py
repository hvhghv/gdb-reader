from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import stat
import tarfile
import zipfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PACKAGE_DIR_NAME = "gdb-reader"
DEFAULT_PLATFORMS = ("windows-x64", "linux-x64", "macos-x64")


def main() -> int:
    parser = argparse.ArgumentParser(description="Build gdb-reader update packages.")
    parser.add_argument("--version", default="", help="Package version. Defaults to gdb_reader.__version__.")
    parser.add_argument("--output", default="dist", help="Output directory.")
    parser.add_argument("--platform", action="append", choices=DEFAULT_PLATFORMS, help="Platform to package.")
    args = parser.parse_args()

    version = normalize_version(args.version or read_version())
    output = (ROOT / args.output).resolve()
    release_dir = output / "release"
    action_dir = output / "action"
    staging_dir = output / "staging"
    reset_dir(output)
    release_dir.mkdir(parents=True)
    action_dir.mkdir(parents=True)
    staging_dir.mkdir(parents=True)

    for platform in args.platform or list(DEFAULT_PLATFORMS):
        package_root = staging_dir / platform / PACKAGE_DIR_NAME
        build_package_tree(package_root, platform)
        if platform == "windows-x64":
            archive = release_dir / f"gdb-reader-{platform}-{version}.zip"
            create_release_zip(archive, package_root, ROOT / "updater" / "ps1" / "github-update.ps1")
            updater = ROOT / "updater" / "ps1" / "github-update.ps1"
        else:
            archive = release_dir / f"gdb-reader-{platform}-{version}.tar.gz"
            create_release_tar(archive, package_root, ROOT / "updater" / "sh" / "github-update.sh")
            updater = ROOT / "updater" / "sh" / "github-update.sh"
        create_action_artifact(action_dir / f"gdb-reader-{platform}", archive, updater)
        print(f"built {archive.relative_to(ROOT)}")
    return 0


def read_version() -> str:
    namespace: dict[str, str] = {}
    exec((ROOT / "gdb_reader" / "__init__.py").read_text(encoding="utf-8"), namespace)
    return str(namespace.get("__version__", "0.0.0"))


def normalize_version(value: str) -> str:
    text = value.strip()
    if text.startswith("refs/tags/"):
        text = text.removeprefix("refs/tags/")
    return text or "0.0.0"


def reset_dir(path: Path) -> None:
    if path.exists():
        shutil.rmtree(path)
    path.mkdir(parents=True)


def build_package_tree(package_root: Path, platform: str) -> None:
    package_root.mkdir(parents=True)
    copy_file(ROOT / "README.md", package_root / "README.md")
    copy_file(ROOT / "LICENSE", package_root / "LICENSE")
    copy_file(ROOT / "pyproject.toml", package_root / "pyproject.toml")
    copy_tree(ROOT / "gdb_reader", package_root / "gdb_reader")
    copy_tree(ROOT / "web", package_root / "web")

    scripts_root = package_root / "scripts"
    scripts_root.mkdir()
    copy_file(ROOT / "scripts" / "install-local-engine.ps1", scripts_root / "install-local-engine.ps1")
    copy_tree(ROOT / "scripts" / "ghidra", scripts_root / "ghidra")

    build_engines_skeleton(package_root / "engines")

    if platform == "windows-x64":
        copy_file(ROOT / "packaging" / "install.ps1", package_root / "install.ps1")
        copy_file(ROOT / "packaging" / "start.ps1", package_root / "start.ps1")
    else:
        copy_file(ROOT / "packaging" / "install.sh", package_root / "install.sh", executable=True)
        copy_file(ROOT / "packaging" / "start.sh", package_root / "start.sh", executable=True)


def copy_tree(source: Path, destination: Path) -> None:
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc", ".pytest_cache", ".mypy_cache", ".ruff_cache")
    if destination.exists():
        shutil.rmtree(destination)
    shutil.copytree(source, destination, ignore=ignore)


def build_engines_skeleton(destination: Path) -> None:
    destination.mkdir(parents=True)
    for name in ("README.md", ".gitignore"):
        source = ROOT / "engines" / name
        if source.exists():
            copy_file(source, destination / name)
    for name in ("ghidra", "radare2", "rizin"):
        folder = destination / name
        folder.mkdir(parents=True, exist_ok=True)
        (folder / ".gitkeep").write_text("", encoding="utf-8")


def copy_file(source: Path, destination: Path, executable: bool = False) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination)
    if executable:
        make_executable(destination)


def make_executable(path: Path) -> None:
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def create_release_zip(archive: Path, package_root: Path, updater: Path) -> None:
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.write(updater, "github-update.ps1")
        for path in sorted(package_root.rglob("*")):
            if path.is_file():
                zf.write(path, package_arcname(package_root, path))


def create_release_tar(archive: Path, package_root: Path, updater: Path) -> None:
    with tarfile.open(archive, "w:gz") as tf:
        tf.add(updater, "github-update.sh", filter=tar_filter)
        for path in sorted(package_root.rglob("*")):
            tf.add(path, package_arcname(package_root, path), filter=tar_filter)


def tar_filter(info: tarfile.TarInfo) -> tarfile.TarInfo:
    if info.name.endswith(".sh") or info.name == "github-update.sh":
        info.mode |= 0o755
    return info


def package_arcname(package_root: Path, path: Path) -> str:
    return str(Path(PACKAGE_DIR_NAME) / path.relative_to(package_root)).replace(os.sep, "/")


def create_action_artifact(directory: Path, archive: Path, updater: Path) -> None:
    directory.mkdir(parents=True)
    target_archive = directory / archive.name
    shutil.copy2(archive, target_archive)
    sha = hashlib.sha256(target_archive.read_bytes()).hexdigest()
    (directory / f"{archive.name}.sha256").write_text(f"{sha}  {archive.name}\n", encoding="utf-8")
    shutil.copy2(updater, directory / updater.name)


if __name__ == "__main__":
    raise SystemExit(main())
