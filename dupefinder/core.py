"""Core scanning and deletion logic for dupefinder.

The module only uses the Python standard library, so the tool runs anywhere a
Python 3.9+ interpreter is available.
"""

from __future__ import annotations

import errno
import fnmatch
import hashlib
import os
import re
import stat as stat_module
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable, Iterator, Sequence, Union

PathLike = Union[str, os.PathLike]
ErrorHandler = Callable[[Path, OSError], None]

__all__ = [
    "DeleteResult",
    "DuplicateGroup",
    "ScanResult",
    "delete_duplicates",
    "find_duplicates",
    "format_size",
    "hash_file",
    "iter_files",
    "parse_size",
]

_CHUNK_SIZE = 1024 * 1024
_KEEP_CHOICES = ("first", "oldest", "newest")
_SIZE_PATTERN = re.compile(r"(\d+(?:\.\d+)?)([KMGTP]?I?B?)")
_SIZE_FACTORS = {
    "": 1,
    "B": 1,
    "K": 1024,
    "KB": 1024,
    "KIB": 1024,
    "M": 1024**2,
    "MB": 1024**2,
    "MIB": 1024**2,
    "G": 1024**3,
    "GB": 1024**3,
    "GIB": 1024**3,
    "T": 1024**4,
    "TB": 1024**4,
    "TIB": 1024**4,
    "P": 1024**5,
    "PB": 1024**5,
    "PIB": 1024**5,
}


@dataclass(frozen=True)
class DuplicateGroup:
    """A set of files that share the same size and SHA-256 digest."""

    size: int
    digest: str
    paths: tuple[Path, ...]

    @property
    def count(self) -> int:
        """Number of copies in this group."""
        return len(self.paths)

    @property
    def wasted_bytes(self) -> int:
        """Bytes that could be reclaimed by keeping a single copy."""
        return self.size * (self.count - 1)


@dataclass
class ScanResult:
    """Everything a scan found, plus a few counters for reporting."""

    groups: list[DuplicateGroup] = field(default_factory=list)
    files_scanned: int = 0
    bytes_scanned: int = 0

    @property
    def duplicate_files(self) -> int:
        """Number of redundant copies (every copy except the first in a group)."""
        return sum(group.count - 1 for group in self.groups)

    @property
    def wasted_bytes(self) -> int:
        """Total bytes held by redundant copies."""
        return sum(group.wasted_bytes for group in self.groups)


@dataclass
class DeleteResult:
    """Outcome of :func:`delete_duplicates`."""

    deleted: list[Path] = field(default_factory=list)
    freed_bytes: int = 0
    errors: list[tuple[Path, OSError]] = field(default_factory=list)


def parse_size(text: str) -> int:
    """Parse a human readable size such as ``"512"``, ``"1.5M"`` or ``"2GiB"``.

    Units are binary (1 KiB = 1024 B), matching what file managers report.
    Raises :class:`ValueError` for anything that is not a non-negative size.
    """
    cleaned = text.strip().upper().replace(" ", "")
    match = _SIZE_PATTERN.fullmatch(cleaned)
    if match is None:
        raise ValueError(f"invalid size: {text!r} (expected e.g. 512, 10K, 1.5M)")
    number, unit = match.groups()
    return int(float(number) * _SIZE_FACTORS[unit])


def format_size(num_bytes: int) -> str:
    """Format a byte count using binary units, e.g. ``1536`` -> ``"1.5 KiB"``."""
    if num_bytes < 0:
        raise ValueError("num_bytes must not be negative")
    if num_bytes < 1024:
        return f"{num_bytes} B"
    value = float(num_bytes)
    for unit in ("KiB", "MiB", "GiB", "TiB", "PiB"):
        value /= 1024
        if value < 1024 or unit == "PiB":
            return f"{value:.1f} {unit}"
    raise AssertionError("unreachable")  # pragma: no cover


def hash_file(path: PathLike, *, chunk_size: int = _CHUNK_SIZE) -> str:
    """Return the SHA-256 hex digest of *path*, reading it in chunks."""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(chunk_size), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _path_key(path: Path) -> str:
    return str(path).lower()


def _is_excluded(path: Path, patterns: Sequence[str]) -> bool:
    if not patterns:
        return False
    name = path.name
    text = str(path)
    return any(fnmatch.fnmatch(name, pattern) or fnmatch.fnmatch(text, pattern) for pattern in patterns)


def _report(path: Path, exc: OSError, handler: ErrorHandler | None) -> None:
    if handler is not None:
        handler(path, exc)


def _iter_entries(
    roots: Iterable[PathLike],
    *,
    min_size: int,
    exclude: Sequence[str],
    follow_symlinks: bool,
    on_error: ErrorHandler | None,
) -> Iterator[tuple[Path, int]]:
    """Yield ``(path, size)`` for every regular file that survives the filters.

    Files are de-duplicated by inode so overlapping roots and hard links are
    only counted once.
    """
    patterns = tuple(exclude)
    seen: set[tuple[int, int]] = set()

    def consider(path: Path) -> int | None:
        try:
            if path.is_symlink() and not follow_symlinks:
                return None
            info = path.stat()
        except OSError as exc:
            _report(path, exc, on_error)
            return None
        if not stat_module.S_ISREG(info.st_mode):
            return None
        if info.st_size < min_size:
            return None
        key = (info.st_dev, info.st_ino)
        if key in seen:
            return None
        seen.add(key)
        return info.st_size

    for root in roots:
        root_path = Path(root)
        if not root_path.exists() and not root_path.is_symlink():
            raise FileNotFoundError(errno.ENOENT, "no such file or directory", str(root_path))

        if not root_path.is_dir():
            size = consider(root_path)
            if size is not None:
                yield root_path, size
            continue

        def walk_error(exc: OSError, base: Path = root_path) -> None:
            filename = getattr(exc, "filename", None)
            _report(Path(filename) if filename else base, exc, on_error)

        for dirpath, dirnames, filenames in os.walk(
            root_path, followlinks=follow_symlinks, onerror=walk_error
        ):
            base = Path(dirpath)
            if not follow_symlinks:
                dirnames[:] = [name for name in dirnames if not (base / name).is_symlink()]
            dirnames[:] = sorted(
                name for name in dirnames if not _is_excluded(base / name, patterns)
            )
            for name in sorted(filenames):
                file_path = base / name
                if _is_excluded(file_path, patterns):
                    continue
                size = consider(file_path)
                if size is not None:
                    yield file_path, size


def iter_files(
    roots: Iterable[PathLike],
    *,
    min_size: int = 0,
    exclude: Iterable[str] = (),
    follow_symlinks: bool = False,
    on_error: ErrorHandler | None = None,
) -> Iterator[Path]:
    """Yield regular files under *roots* without reading their contents.

    * ``min_size``      skip files smaller than this many bytes.
    * ``exclude``       glob patterns matched against file/directory names and paths.
    * ``follow_symlinks``  follow symlinked directories (and files) while walking.
    * ``on_error``      optional callback for per-file/per-directory errors.
    """
    if min_size < 0:
        raise ValueError("min_size must not be negative")
    for path, _size in _iter_entries(
        roots,
        min_size=min_size,
        exclude=tuple(exclude),
        follow_symlinks=follow_symlinks,
        on_error=on_error,
    ):
        yield path


def find_duplicates(
    roots: Iterable[PathLike],
    *,
    min_size: int = 0,
    exclude: Iterable[str] = (),
    follow_symlinks: bool = False,
    on_error: ErrorHandler | None = None,
) -> ScanResult:
    """Scan *roots* and return every group of byte-identical files.

    Files are first bucketed by size; only files that share a size are hashed,
    which keeps large scans cheap. Groups are ordered by reclaimable bytes,
    largest first.
    """
    if min_size < 0:
        raise ValueError("min_size must not be negative")

    by_size: dict[int, list[Path]] = {}
    files_scanned = 0
    bytes_scanned = 0
    for path, size in _iter_entries(
        roots,
        min_size=min_size,
        exclude=tuple(exclude),
        follow_symlinks=follow_symlinks,
        on_error=on_error,
    ):
        files_scanned += 1
        bytes_scanned += size
        by_size.setdefault(size, []).append(path)

    groups: list[DuplicateGroup] = []
    for size, paths in sorted(by_size.items()):
        if len(paths) < 2:
            continue
        by_digest: dict[str, list[Path]] = {}
        for path in paths:
            try:
                digest = hash_file(path)
            except OSError as exc:
                _report(path, exc, on_error)
                continue
            by_digest.setdefault(digest, []).append(path)

        for digest, identical in sorted(by_digest.items()):
            if len(identical) > 1:
                groups.append(
                    DuplicateGroup(
                        size=size,
                        digest=digest,
                        paths=tuple(sorted(identical, key=_path_key)),
                    )
                )

    groups.sort(key=lambda group: (-group.wasted_bytes, -group.size, _path_key(group.paths[0])))
    return ScanResult(groups=groups, files_scanned=files_scanned, bytes_scanned=bytes_scanned)


def _mtime_ns(path: Path) -> int:
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return 0


def _pick_keeper(group: DuplicateGroup, keep: str) -> Path:
    if keep == "first":
        return min(group.paths, key=_path_key)
    if keep == "oldest":
        return min(group.paths, key=lambda path: (_mtime_ns(path), _path_key(path)))
    return min(group.paths, key=lambda path: (-_mtime_ns(path), _path_key(path)))


def delete_duplicates(
    groups: Iterable[DuplicateGroup],
    *,
    keep: str = "first",
    on_error: ErrorHandler | None = None,
) -> DeleteResult:
    """Delete redundant copies, keeping one file per group.

    *keep* selects the survivor: ``"first"`` (lexicographically smallest path),
    ``"oldest"`` or ``"newest"`` modification time. Errors are collected in the
    returned :class:`DeleteResult` instead of aborting the whole operation.
    """
    if keep not in _KEEP_CHOICES:
        raise ValueError(f"keep must be one of {_KEEP_CHOICES}, got {keep!r}")

    result = DeleteResult()
    for group in groups:
        keeper = _pick_keeper(group, keep)
        for path in group.paths:
            if path == keeper:
                continue
            try:
                size = path.stat().st_size
                path.unlink()
            except OSError as exc:
                result.errors.append((path, exc))
                _report(path, exc, on_error)
                continue
            result.deleted.append(path)
            result.freed_bytes += size
    return result
