"""Writing a file only when its contents change.

ninja decides what to rebuild from file times. A step that leaves an unchanged output alone therefore saves every step
after it.
"""
from __future__ import annotations

from pathlib import Path


def write_if_changed(path: Path, contents: str | bytes) -> None:
    if isinstance(contents, str):
        contents = contents.encode("utf-8")
    if not path.is_file() or path.read_bytes() != contents:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(contents)
