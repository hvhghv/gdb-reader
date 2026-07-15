import unittest

from gdb_reader.mi import GdbError
from gdb_reader.session import (
    SessionConfig,
    build_disassemble_command,
    build_target_select_command,
    normalize_remote_target,
    parse_disassembly_lines,
    parse_symbol_lines,
    pseudo_c_from_instructions,
)


class SessionCommandTests(unittest.TestCase):
    def test_target_select_does_not_quote_host_port(self) -> None:
        self.assertEqual(
            build_target_select_command("remote", "192.0.2.10:2345"),
            "-target-select remote tcp:192.0.2.10:2345",
        )

    def test_target_select_strips_accidental_quotes(self) -> None:
        self.assertEqual(
            build_target_select_command("remote", '"192.0.2.10:2345"'),
            "-target-select remote tcp:192.0.2.10:2345",
        )

    def test_target_select_preserves_explicit_transport(self) -> None:
        self.assertEqual(
            build_target_select_command("extended-remote", "tcp:192.0.2.10:2345"),
            "-target-select extended-remote tcp:192.0.2.10:2345",
        )

    def test_normalize_remote_target_local_port(self) -> None:
        self.assertEqual(normalize_remote_target(":2345"), "tcp:localhost:2345")

    def test_target_select_rejects_spaces(self) -> None:
        with self.assertRaises(GdbError):
            build_target_select_command("remote", "192.0.2.10:2345 extra")

    def test_parse_symbol_lines(self) -> None:
        symbols = parse_symbol_lines(
            [
                "All defined functions:",
                "File tests/fixtures/debuggee.c:",
                "23: int main(int, char **);",
                "Non-debugging symbols:",
                "0x00004898  _init",
                "0x000048b4  svp_acl_mdl_get_num_inputs@plt",
            ]
        )
        self.assertEqual(symbols[0]["address"], "")
        self.assertEqual(symbols[0]["name"], "main")
        self.assertEqual(symbols[0]["line"], "23")
        self.assertEqual(symbols[0]["section"], "File tests/fixtures/debuggee.c")
        self.assertEqual(symbols[1]["address"], "0x00004898")
        self.assertEqual(symbols[1]["name"], "_init")
        self.assertEqual(symbols[1]["section"], "Non-debugging symbols")
        self.assertEqual(symbols[2]["name"], "svp_acl_mdl_get_num_inputs@plt")

    def test_session_config_reads_restart_fields(self) -> None:
        config = SessionConfig.from_mapping(
            {
                "remote_mode": "extended-remote",
                "remote_executable": "/root/app",
                "arguments": "--profile test 1",
            }
        )
        self.assertEqual(config.remote_mode, "extended-remote")
        self.assertEqual(config.remote_executable, "/root/app")
        self.assertEqual(config.arguments, "--profile test 1")

    def test_build_disassemble_command_forward_and_backward(self) -> None:
        self.assertEqual(build_disassemble_command("0x1000", 32), "x/32i 0x1000")
        self.assertEqual(build_disassemble_command("0x1000", 32, "backward"), "x/-32i 0x1000")

    def test_parse_disassembly_lines(self) -> None:
        instructions = parse_disassembly_lines(
            [
                "=> 0x00004898 <_init>: push {r3, lr}",
                "   0x0000489a <_init+2>: mov r0, r1",
            ]
        )
        self.assertEqual(instructions[0]["address"], "0x00004898")
        self.assertEqual(instructions[0]["mnemonic"], "push")
        self.assertEqual(instructions[0]["operands"], ["{r3, lr}"])
        self.assertEqual(instructions[1]["address"], "0x0000489a")
        self.assertEqual(instructions[1]["instruction"], "mov r0, r1")

    def test_parse_disassembly_lines_strips_opcode_bytes(self) -> None:
        instructions = parse_disassembly_lines(
            [
                "   0x00008474 <main+0>: e92d4800 push {fp, lr}",
                "   0x00008478 <main+4>: e1a0b00d mov fp, sp",
            ]
        )
        self.assertEqual(instructions[0]["instruction"], "push {fp, lr}")
        self.assertEqual(instructions[1]["mnemonic"], "mov")
        self.assertEqual(instructions[1]["operands"], ["fp", "sp"])

    def test_pseudo_c_from_instructions_keeps_asm_and_control_flow(self) -> None:
        instructions = parse_disassembly_lines(
            [
                "   0x00001000 <main+0>: push {fp, lr}",
                "   0x00001004 <main+4>: cmp r0, #0",
                "   0x00001008 <main+8>: beq 0x00001014 <main+20>",
                "   0x0000100c <main+12>: bl 0x00002000 <worker>",
                "   0x00001010 <main+16>: pop {fp, pc}",
                "   0x00001014 <main+20>: mov r0, #1",
            ]
        )
        pseudo = pseudo_c_from_instructions(instructions, "main")
        self.assertIn("void main(void)", pseudo)
        self.assertIn("if (r0 == 0) goto loc_00001014;", pseudo)
        self.assertIn("worker();", pseudo)
        self.assertIn("// 0x00001004: cmp r0, #0", pseudo)
        self.assertIn("loc_00001014:", pseudo)


if __name__ == "__main__":
    unittest.main()
