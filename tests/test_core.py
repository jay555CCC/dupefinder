"""Tests for the scanning/deletion core (stdlib unittest, no dependencies)."""

from __future__ import annotations

import hashlib
import os
import tempfile
import unittest
from pathlib import Path

from dupefinder.core import (
    delete_duplicates,
    find_duplicates,
    format_size,
    hash_file,
    iter_files,
    parse_size,
)


def write(path: Path, data: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


class ParseSizeTests(unittest.TestCase):
    def test_plain_bytes(self) -> None:
        self.assertEqual(parse_size("512"), 512)
        self.assertEqual(parse_size("0"), 0)
        self.assertEqual(parse_size(" 42 "), 42)

    def test_units_are_binary(self) -> None:
        cases = {
            "1b": 1,
            "1K": 1024,
            "1KB": 1024,
            "1KiB": 1024,
            "1.5M": 1572864,
            "2G": 2 * 1024**3,
            "1T": 1024**4,
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(parse_size(text), expected)

    def test_invalid_values(self) -> None:
        for text in ("", "-1", "abc", "M", "1.2.3M", "10MB!"):
            with self.subTest(text=text):
                with self.assertRaises(ValueError):
                    parse_size(text)


class FormatSizeTests(unittest.TestCase):
    def test_bytes(self) -> None:
        self.assertEqual(format_size(0), "0 B")
        self.assertEqual(format_size(1023), "1023 B")

    def test_larger_units(self) -> None:
        self.assertEqual(format_size(1024), "1.0 KiB")
        self.assertEqual(format_size(1536), "1.5 KiB")
        self.assertEqual(format_size(1024**2), "1.0 MiB")
        self.assertEqual(format_size(int(1.5 * 1024**3)), "1.5 GiB")

    def test_negative_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            format_size(-1)


class HashFileTests(unittest.TestCase):
    def test_known_digest(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = write(Path(tmp) / "hello.txt", b"hello world")
            self.assertEqual(hash_file(path), hashlib.sha256(b"hello world").hexdigest())

    def test_small_chunks_match(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = write(Path(tmp) / "big.bin", b"x" * 5000)
            self.assertEqual(hash_file(path, chunk_size=7), hash_file(path))


class ScanTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.a = write(self.root / "a.txt", b"same content")
        self.b = write(self.root / "b.txt", b"same content")
        self.c = write(self.root / "nested" / "c.txt", b"same content")
        self.d = write(self.root / "d.txt", b"different!")

    def test_groups_identical_files(self) -> None:
        result = find_duplicates([self.root])

        self.assertEqual(len(result.groups), 1)
        group = result.groups[0]
        self.assertEqual(group.size, 12)
        self.assertEqual(group.count, 3)
        self.assertEqual(group.wasted_bytes, 24)
        self.assertEqual(group.digest, hashlib.sha256(b"same content").hexdigest())
        self.assertEqual(group.paths, (self.a, self.b, self.c))
        self.assertEqual(result.files_scanned, 4)
        self.assertEqual(result.bytes_scanned, 12 * 3 + 10)
        self.assertEqual(result.duplicate_files, 2)
        self.assertEqual(result.wasted_bytes, 24)

    def test_min_size_filters_small_files(self) -> None:
        result = find_duplicates([self.root], min_size=13)
        self.assertEqual(result.groups, [])
        self.assertEqual(result.files_scanned, 0)

    def test_exclude_directory(self) -> None:
        result = find_duplicates([self.root], exclude=["nested"])
        self.assertEqual(len(result.groups), 1)
        self.assertEqual(result.groups[0].paths, (self.a, self.b))

    def test_exclude_glob(self) -> None:
        result = find_duplicates([self.root], exclude=["*.txt"])
        self.assertEqual(result.groups, [])
        self.assertEqual(result.files_scanned, 0)

    def test_iter_files_deduplicates_overlapping_roots(self) -> None:
        files = list(iter_files([self.root, self.root / "nested"]))
        self.assertEqual(sorted(files), sorted([self.a, self.b, self.c, self.d]))

    def test_scanning_a_single_file(self) -> None:
        result = find_duplicates([self.a])
        self.assertEqual(result.files_scanned, 1)
        self.assertEqual(result.groups, [])

    def test_missing_root_raises(self) -> None:
        with self.assertRaises(FileNotFoundError):
            find_duplicates([self.root / "does-not-exist"])

    def test_negative_min_size_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            find_duplicates([self.root], min_size=-1)

    def test_hard_links_count_once(self) -> None:
        link = self.root / "link.txt"
        try:
            os.link(self.a, link)
        except OSError:
            self.skipTest("hard links are not supported on this filesystem")
        result = find_duplicates([self.root])
        self.assertEqual(result.files_scanned, 4)
        self.assertEqual(len(result.groups), 1)
        # a.txt and its hard link share one inode, so only one of them is counted.
        self.assertEqual(result.groups[0].count, 3)


class DeleteTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.a = write(self.root / "a.txt", b"hello")
        self.b = write(self.root / "b.txt", b"hello")
        self.c = write(self.root / "c.txt", b"hello")

    def test_keeps_first_by_default(self) -> None:
        groups = find_duplicates([self.root]).groups
        result = delete_duplicates(groups)

        self.assertTrue(self.a.exists())
        self.assertFalse(self.b.exists())
        self.assertFalse(self.c.exists())
        self.assertEqual(result.deleted, [self.b, self.c])
        self.assertEqual(result.freed_bytes, 10)
        self.assertEqual(result.errors, [])

    def test_keep_oldest(self) -> None:
        os.utime(self.a, (1_000_000, 1_000_000))
        os.utime(self.b, (2_000_000, 2_000_000))
        os.utime(self.c, (3_000_000, 3_000_000))
        groups = find_duplicates([self.root]).groups

        delete_duplicates(groups, keep="oldest")

        self.assertTrue(self.a.exists())
        self.assertFalse(self.b.exists())
        self.assertFalse(self.c.exists())

    def test_keep_newest(self) -> None:
        os.utime(self.a, (1_000_000, 1_000_000))
        os.utime(self.b, (2_000_000, 2_000_000))
        os.utime(self.c, (3_000_000, 3_000_000))
        groups = find_duplicates([self.root]).groups

        delete_duplicates(groups, keep="newest")

        self.assertTrue(self.c.exists())
        self.assertFalse(self.a.exists())
        self.assertFalse(self.b.exists())

    def test_missing_file_is_reported_not_raised(self) -> None:
        groups = find_duplicates([self.root]).groups
        self.c.unlink()

        result = delete_duplicates(groups)

        self.assertEqual(result.deleted, [self.b])
        self.assertEqual(result.freed_bytes, 5)
        self.assertEqual(len(result.errors), 1)
        self.assertEqual(result.errors[0][0], self.c)

    def test_invalid_keep_is_rejected(self) -> None:
        groups = find_duplicates([self.root]).groups
        with self.assertRaises(ValueError):
            delete_duplicates(groups, keep="latest")


if __name__ == "__main__":
    unittest.main()
