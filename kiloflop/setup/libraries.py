"""Fetch the public source of each library into `vendor/`, at the commit libraries.toml names."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from kiloflop.errors import CONNECTION_ADVICE, UserError
from kiloflop.game import LIBRARIES_FILE, Game, Library
from kiloflop.setup.folders import delete_folder, is_current, new_folder

# Whatever the user's own settings are: the files as they were committed, and never a question for a password.
GIT = ["git", "-c", "core.autocrlf=false", "-c", "core.eol=lf"]
GIT_ENVIRONMENT = {"GIT_TERMINAL_PROMPT": "0"}


def fetch_libraries(game: Game) -> None:
    waiting = [library for library in game.libraries if not is_current(folder_of(game, library), version(library))]
    if waiting and not shutil.which("git"):
        raise UserError("Setup needs git to fetch the libraries, and there is no `git` command.",
                        "Install it from https://git-scm.com or with your system's package manager, open a new "
                        "terminal, and run `kiloflop setup` again.")
    with ThreadPoolExecutor() as pool:
        for _ in pool.map(lambda library: fetch(library, folder_of(game, library)), waiting):
            pass


def folder_of(game: Game, library: Library) -> Path:
    return game.root / "vendor" / library.name


def version(library: Library) -> str:
    """Everything that decides what is in the library's folder."""
    return " ".join([library.commit, library.folder, *library.sparse, *library.generate]).strip()


def fetch(library: Library, folder: Path) -> None:
    print(f"Fetching {library.name}")
    patterns = library.sparse or ([f"/{library.folder}/"] if library.folder else [])
    with new_folder(folder, version(library)) as new:
        checkout = new / ".checkout"
        git(library, new, "init", "--quiet", str(checkout))
        git(library, checkout, "remote", "add", "origin", library.repository)
        if patterns:
            git(library, checkout, "sparse-checkout", "set", "--no-cone", *patterns)
        git(library, checkout, "fetch", "--quiet", "--depth", "1", "--filter=blob:none", "origin", library.commit)
        git(library, checkout, "checkout", "--quiet", "FETCH_HEAD")
        for path in (checkout / library.folder).iterdir():
            if path.name != ".git":
                path.rename(new / path.name)
        delete_folder(checkout)
        if library.generate:
            run([sys.executable, *library.generate], new, f"The script of {library.name} that writes a header failed",
                f"`generate` in {LIBRARIES_FILE} has the script and its arguments. Correct them if they are wrong, and "
                "run `kiloflop setup` again.")


def git(library: Library, folder: Path, *arguments: str) -> None:
    run([*GIT, *arguments], folder, f"Could not fetch {library.name} from {library.repository}", CONNECTION_ADVICE)


def run(command: list[str], folder: Path, problem: str, fix: str) -> None:
    result = subprocess.run(command, cwd=folder, env={**os.environ, **GIT_ENVIRONMENT}, capture_output=True, text=True,
                            errors="replace")
    if result.returncode:
        raise UserError(f"{problem}:\n{(result.stderr or result.stdout).strip()}", fix)
