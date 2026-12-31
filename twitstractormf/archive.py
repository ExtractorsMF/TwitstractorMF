"""Opt-in download ledger, keyed by stable (post_id, carousel index).

The caller supplies a single archive root even when media lives in photos/
and videos/ subdirectories. No archive directory is created until a completed
download (or an explicitly adopted existing file) is recorded.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from threading import RLock

_LEDGER = ".archive/dedup.jsonl"


def ledger_path_for(dest: str | Path) -> Path:
    return Path(dest) / _LEDGER


class ArchiveError(Exception):
    """Archive path or persistence could not be trusted."""


class DownloadLedger:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.root = self.path.parent.parent.resolve()
        self._items: dict[tuple[str, int], Path] = {}
        self._loaded = False
        self._lock = RLock()

    def _safe_target(self, path: Path) -> Path:
        # Reject symlinks instead of trusting their resolved destination.
        if path.is_symlink() or any(
            parent.is_symlink() for parent in path.parents if parent != self.root
        ):
            raise ArchiveError("archive target is a symlink")
        resolved = path.resolve()
        if not resolved.is_relative_to(self.root):
            raise ArchiveError("archive target is outside the destination root")
        return resolved

    def _check_ledger(self) -> None:
        if self.path.parent.is_symlink() or self.path.is_symlink():
            raise ArchiveError("archive ledger is a symlink")
        if self.path.exists() and not self.path.is_file():
            raise ArchiveError("archive ledger is not a regular file")

    def load(self) -> None:
        """Read valid JSONL records; malformed/torn lines do not certify a file."""
        with self._lock:
            if self._loaded:
                return
            self._check_ledger()
            if self.path.exists():
                try:
                    with self.path.open("r", encoding="utf-8") as stream:
                        for line in stream:
                            try:
                                item = json.loads(line)
                                post_id, index, relative = (
                                    item["post_id"], item["index"], item["path"]
                                )
                                if (
                                    not isinstance(post_id, str)
                                    or not post_id
                                    or type(index) is not int
                                    or index < 1
                                    or not isinstance(relative, str)
                                ):
                                    continue
                                candidate = self.root / relative
                                self._safe_target(candidate)
                                self._items[(post_id, index)] = candidate
                            except (ValueError, KeyError, TypeError, ArchiveError):
                                continue
                except OSError as exc:
                    raise ArchiveError("cannot read archive ledger") from exc
            self._loaded = True

    def existing(self, post_id: str, index: int) -> Path | None:
        with self._lock:
            self.load()
            candidate = self._items.get((post_id, index))
            if candidate is None:
                return None
            self._safe_target(candidate)
            return candidate if candidate.is_file() else None

    def record(self, post_id: str, index: int, path: str | Path) -> None:
        if not post_id or index < 1:
            raise ArchiveError("invalid media identity")
        with self._lock:
            self.load()
            target = self._safe_target(Path(path))
            if not target.is_file():
                raise ArchiveError("cannot archive a missing media file")
            self._check_ledger()
            if self._items.get((post_id, index)) == target:
                return
            relative = target.relative_to(self.root).as_posix()
            item = json.dumps(
                {"post_id": post_id, "index": index, "path": relative, "t": int(time.time())}
            ) + "\n"
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self._check_ledger()
                flags = os.O_CREAT | os.O_WRONLY | os.O_APPEND
                if hasattr(os, "O_NOFOLLOW"):
                    flags |= os.O_NOFOLLOW
                fd = os.open(self.path, flags, 0o600)
                with os.fdopen(fd, "a", encoding="utf-8") as stream:
                    stream.write(item)
                self._items[(post_id, index)] = target
            except OSError as exc:
                raise ArchiveError("cannot write archive ledger") from exc
