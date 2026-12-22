"""Folders that setup makes: complete or not there at all, and never made over something that isn't setup's.

Setup writes a small file, `.kiloflop`, into each folder it finishes, with the version it was made from. The next run
reads it to see whether the folder is still the right one.
"""
from __future__ import annotations

import os
import shutil
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from kiloflop.errors import UserError

STAMP = ".kiloflop"


def is_current(folder: Path, version: str) -> bool:
    stamp = folder / STAMP
    return stamp.is_file() and stamp.read_text(encoding="utf-8").strip() == version


@contextmanager
def new_folder(folder: Path, version: str) -> Iterator[Path]:
    """Give the caller an empty folder to fill, and put it in the place of `folder` when that is done."""
    if folder.exists() and any(folder.iterdir()) and not (folder / STAMP).is_file():     # ninja makes an empty one
        raise UserError(f"{folder} is in the way: `kiloflop setup` makes this folder, but it did not make that one.",
                        "Move it somewhere else, and run `kiloflop setup` again.")
    partial = folder.with_name(folder.name + ".partial")
    delete_folder(partial)
    partial.mkdir(parents=True)
    yield partial
    (partial / STAMP).write_text(version + "\n", encoding="utf-8")
    delete_folder(folder)
    partial.rename(folder)


def delete_folder(folder: Path) -> None:
    """Delete a folder that may hold read-only files, as git's do. Windows doesn't delete those as they are."""
    if folder.exists():
        for path in folder.rglob("*"):
            if not path.is_symlink():
                os.chmod(path, 0o700)
        shutil.rmtree(folder)
