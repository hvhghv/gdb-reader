import unittest

from gdb_reader.updater import (
    is_newer_version,
    normalize_repository,
    normalize_version,
    select_latest_release,
    version_parts,
)


class UpdaterTests(unittest.TestCase):
    def test_normalize_repository(self) -> None:
        self.assertEqual(normalize_repository("hvhghv/gdb-reader"), "hvhghv/gdb-reader")
        self.assertEqual(normalize_repository("https://github.com/hvhghv/gdb-reader.git"), "hvhghv/gdb-reader")
        self.assertEqual(normalize_repository("git@github.com:hvhghv/gdb-reader.git"), "hvhghv/gdb-reader")

    def test_version_normalization_and_compare(self) -> None:
        self.assertEqual(normalize_version("v1.2.3"), "1.2.3")
        self.assertEqual(version_parts("1.2.3-beta1"), [1, 2, 3])
        self.assertTrue(is_newer_version("1.2.4", "1.2.3"))
        self.assertFalse(is_newer_version("1.2.3", "1.2.3"))

    def test_select_latest_release_skips_draft_and_prerelease(self) -> None:
        releases = [
            {"tag_name": "v2.0.0", "draft": True},
            {"tag_name": "v1.9.0", "prerelease": True},
            {"tag_name": "v1.8.0"},
        ]
        self.assertEqual(select_latest_release(releases, include_prerelease=False)["tag_name"], "v1.8.0")
        self.assertEqual(select_latest_release(releases, include_prerelease=True)["tag_name"], "v1.9.0")


if __name__ == "__main__":
    unittest.main()
