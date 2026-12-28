"""Replace a file on disk right after its first read, for the record writers'
read-once tests: what a record judged, named and retained must be the bytes
of that one read, whatever lands on the path afterwards."""

from __future__ import annotations

import os
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch


@contextmanager
def replaced_after_first_read(path: Path, text: str):
    """While active, the first read of ``path`` through ``Path.read_text`` or
    ``Path.read_bytes`` returns what is on disk and then replaces the file
    with ``text`` atomically; later reads see the replacement. Yields a list
    that receives the bytes that first read returned."""
    path = Path(path)
    read_text, read_bytes = Path.read_text, Path.read_bytes
    first: list[bytes] = []

    def swap(read: Path, data: bytes) -> None:
        if read == path and not first:
            first.append(data)
            staged = read.with_name(read.name + ".replacement")
            staged.write_text(text)
            os.replace(staged, read)

    def text_then_swap(read, *args, **kwargs):
        result = read_text(read, *args, **kwargs)
        swap(read, result.encode("utf-8"))
        return result

    def bytes_then_swap(read):
        result = read_bytes(read)
        swap(read, result)
        return result

    with patch.object(Path, "read_text", text_then_swap), patch.object(Path, "read_bytes", bytes_then_swap):
        yield first
