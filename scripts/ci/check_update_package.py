from __future__ import annotations

import argparse
import hashlib
import tarfile
import zipfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate gdb-reader update package structure.")
    parser.add_argument("--dist", default="dist")
    args = parser.parse_args()

    dist = (ROOT / args.dist).resolve()
    release_dir = dist / "release"
    action_dir = dist / "action"
    release_packages = sorted([*release_dir.glob("*.zip"), *release_dir.glob("*.tar.gz")])
    if not release_packages:
        raise AssertionError(f"no release packages found under {release_dir}")

    for package in release_packages:
        check_release_package(package)

    action_dirs = sorted(path for path in action_dir.iterdir() if path.is_dir()) if action_dir.exists() else []
    if not action_dirs:
        raise AssertionError(f"no action artifact directories found under {action_dir}")
    for directory in action_dirs:
        check_action_artifact(directory)

    print(f"validated {len(release_packages)} release packages and {len(action_dirs)} action artifacts")
    return 0


def check_release_package(path: Path) -> None:
    names = archive_names(path)
    if path.suffix == ".zip":
        require(names, "github-update.ps1", path)
        require(names, "gdb-reader/install.ps1", path)
    else:
        require(names, "github-update.sh", path)
        require(names, "gdb-reader/install.sh", path)
    require(names, "gdb-reader/gdb_reader/server.py", path)
    require(names, "gdb-reader/web/index.html", path)


def check_action_artifact(directory: Path) -> None:
    archives = sorted([*directory.glob("*.zip"), *directory.glob("*.tar.gz")])
    archives = [path for path in archives if not path.name.endswith(".artifact.zip")]
    if len(archives) != 1:
        raise AssertionError(f"{directory} should contain one inner package archive, got {archives}")
    archive = archives[0]
    sha_file = directory / f"{archive.name}.sha256"
    if not sha_file.is_file():
        raise AssertionError(f"missing checksum file: {sha_file}")
    expected = sha_file.read_text(encoding="utf-8").split()[0].lower()
    actual = hashlib.sha256(archive.read_bytes()).hexdigest().lower()
    if expected != actual:
        raise AssertionError(f"checksum mismatch for {archive}")
    updater = "github-update.ps1" if archive.suffix == ".zip" else "github-update.sh"
    if not (directory / updater).is_file():
        raise AssertionError(f"missing updater {updater} in {directory}")
    check_release_package(archive)


def archive_names(path: Path) -> set[str]:
    if path.suffix == ".zip":
        with zipfile.ZipFile(path) as zf:
            return set(zf.namelist())
    with tarfile.open(path, "r:gz") as tf:
        return set(tf.getnames())


def require(names: set[str], name: str, archive: Path) -> None:
    if name not in names:
        raise AssertionError(f"{archive} missing {name}")


if __name__ == "__main__":
    raise SystemExit(main())
