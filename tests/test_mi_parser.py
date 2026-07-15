import unittest

from gdb_reader.mi import normalize_mi_text, parse_mi_line, quote_mi


class MiParserTests(unittest.TestCase):
    def test_result_record(self) -> None:
        record = parse_mi_line(
            '7^done,bkpt={number="1",type="breakpoint",enabled="y",addr="0x401000",func="main"}'
        )
        self.assertIsNotNone(record)
        assert record is not None
        self.assertEqual(record.token, 7)
        self.assertEqual(record.record_type, "result")
        self.assertEqual(record.message, "done")
        self.assertEqual(record.payload["bkpt"]["number"], "1")

    def test_stream_record(self) -> None:
        record = parse_mi_line('~"0x401000 <main>:\\tpush %rbp\\n"')
        self.assertIsNotNone(record)
        assert record is not None
        self.assertEqual(record.record_type, "console")
        self.assertEqual(record.payload, "0x401000 <main>:\tpush %rbp\n")

    def test_list_of_results_preserves_repeated_keys(self) -> None:
        record = parse_mi_line('3^done,stack=[frame={level="0",func="main"},frame={level="1",func="start"}]')
        self.assertIsNotNone(record)
        assert record is not None
        self.assertEqual(record.payload["stack"][0]["frame"]["func"], "main")
        self.assertEqual(record.payload["stack"][1]["frame"]["func"], "start")

    def test_quote_mi(self) -> None:
        self.assertEqual(quote_mi('a "b"\\c'), '"a \\"b\\"\\\\c"')

    def test_normalizes_gbk_mi_text(self) -> None:
        mojibake = "ÕÒ²»µ½Ö÷»ú"
        self.assertEqual(normalize_mi_text(mojibake), "找不到主机")


if __name__ == "__main__":
    unittest.main()
