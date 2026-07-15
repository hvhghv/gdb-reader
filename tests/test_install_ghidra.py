from __future__ import annotations

import importlib.util
import os
import stat
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
INSTALL_GHIDRA = ROOT / "scripts" / "ci" / "install_ghidra.py"


def load_install_ghidra():
    spec = importlib.util.spec_from_file_location("install_ghidra", INSTALL_GHIDRA)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"could not load {INSTALL_GHIDRA}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class InstallGhidraTests(unittest.TestCase):
    def test_ensure_executables_marks_native_decompiler(self) -> None:
        install_ghidra = load_install_ghidra()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            native = root / "Ghidra" / "Features" / "Decompiler" / "os" / "linux_x86_64" / "decompile"
            native.parent.mkdir(parents=True)
            native.write_text("#!/bin/sh\n", encoding="utf-8")
            native.chmod(stat.S_IRUSR | stat.S_IWUSR)

            install_ghidra.ensure_ghidra_executables(root)

            if os.name != "nt":
                self.assertTrue(native.stat().st_mode & stat.S_IXUSR)


if __name__ == "__main__":
    unittest.main()
