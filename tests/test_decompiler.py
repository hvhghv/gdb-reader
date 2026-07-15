import pathlib
import tempfile
import unittest
from unittest import mock

from gdb_reader import decompiler
from gdb_reader.decompiler import _extract_ghidra_c, _normalize_tool, decompiler_status, external_decompile
from gdb_reader.mi import GdbError


class DecompilerTests(unittest.TestCase):
    def test_extract_ghidra_marked_output(self) -> None:
        output = "\n".join(
            [
                "INFO analysis",
                "GDB_READER_DECOMPILE_BEGIN",
                "void main(void) {",
                "  return;",
                "}",
                "GDB_READER_DECOMPILE_END",
            ]
        )
        self.assertEqual(_extract_ghidra_c(output), "void main(void) {\n  return;\n}")

    def test_extract_ghidra_error_marker(self) -> None:
        with self.assertRaises(GdbError):
            _extract_ghidra_c("GDB_READER_DECOMPILE_ERROR: function not found")

    def test_normalize_tool_aliases(self) -> None:
        self.assertEqual(_normalize_tool("ghidra-headless"), "ghidra")
        self.assertEqual(_normalize_tool("r2-ghidra"), "r2ghidra")
        self.assertEqual(_normalize_tool("builtin"), "internal")

    def test_internal_status_has_no_external_candidates(self) -> None:
        status = decompiler_status("internal")
        self.assertEqual(status["requested_tool"], "internal")
        self.assertIsNone(status["selected"])
        self.assertEqual(status["tools"], [])
        self.assertIn("engine_root", status)

    def test_external_decompile_requires_local_binary(self) -> None:
        with self.assertRaises(GdbError):
            external_decompile("", "0x1000", "main", tool="internal")

    def test_project_local_ghidra_candidate_takes_priority(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            engine_root = pathlib.Path(tmp)
            local = engine_root / "ghidra" / "support" / "analyzeHeadless.bat"
            local.parent.mkdir(parents=True)
            local.write_text("", encoding="utf-8")

            with mock.patch.object(decompiler, "ENGINES_ROOT", engine_root):
                candidates = decompiler._ghidra_candidates()

        self.assertGreaterEqual(len(candidates), 1)
        self.assertEqual(candidates[0], str(local))

    def test_project_local_ghidra_prefers_posix_launcher_on_posix(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            engine_root = pathlib.Path(tmp)
            posix = engine_root / "ghidra" / "support" / "analyzeHeadless"
            batch = engine_root / "ghidra" / "support" / "analyzeHeadless.bat"
            posix.parent.mkdir(parents=True)
            posix.write_text("", encoding="utf-8")
            batch.write_text("", encoding="utf-8")

            with (
                mock.patch.object(decompiler, "ENGINES_ROOT", engine_root),
                mock.patch.object(decompiler.os, "name", "posix"),
            ):
                candidates = decompiler._ghidra_candidates()

        self.assertGreaterEqual(len(candidates), 2)
        self.assertEqual(candidates[0], str(posix))

    def test_find_executable_prefers_fixed_candidate_before_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            local = pathlib.Path(tmp) / "analyzeHeadless.bat"
            local.write_text("", encoding="utf-8")

            with mock.patch.object(decompiler, "resolve_executable", return_value="C:\\system\\analyzeHeadless.bat"):
                resolved = decompiler._find_executable("ghidra", "", ["analyzeHeadless.bat"], [str(local)])

        self.assertEqual(resolved, str(local))

    def test_relative_explicit_path_resolves_under_repo_root(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            headless = root / "engines" / "ghidra" / "support" / "analyzeHeadless.bat"
            headless.parent.mkdir(parents=True)
            headless.write_text("", encoding="utf-8")

            with mock.patch.object(decompiler, "ROOT", root):
                resolved = decompiler._resolve_explicit_path(
                    "ghidra",
                    "engines/ghidra",
                    decompiler._ghidra_script_names(),
                )

        self.assertEqual(resolved, str(headless))


if __name__ == "__main__":
    unittest.main()
