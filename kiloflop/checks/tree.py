"""What a check sees of the game's folder, and the record of what it looked at."""
from __future__ import annotations

import re
import subprocess
from fnmatch import fnmatchcase
from functools import cached_property
from pathlib import Path, PurePosixPath

from kiloflop.checks import Skipped
from kiloflop.game import Game
from kiloflop.setup.sources import all_recipes

SOURCES = (".c", ".cpp", ".h", ".hpp")


class Tree:
    def __init__(self, game: Game):
        self.game = game
        self.seen: set[str] = set()     # files and folders. A folder changes when a file is added or taken away

    def read(self, path: str) -> str:
        self.seen.add(path)
        return (self.game.root / path).read_text(encoding="utf-8", errors="replace")

    def files(self, *patterns: str) -> list[str]:
        """The files of the repository that match one of the patterns. The check reads them, so all are in `seen`."""
        found = [path for path in self._all_files if any(fnmatchcase(path, pattern) for pattern in patterns)]
        self.seen.update(found)
        # A new file in one of these folders could match too.
        starts = [re.split(r"[^/]*[*?\[]", pattern)[0] for pattern in patterns]        # "src/ui/*" can match in src/ui/
        self.seen.update(folder for folder in self._all_folders if folder == "." or any(
            start.startswith(f"{folder}/") or f"{folder}/".startswith(start) for start in starts))
        return found

    def own_code(self) -> list[str]:
        """The sources and headers that the project wrote itself: `own_code` in the game's config."""
        return [path for path in self.files(*self.game.checks.own_code) if path.endswith(SOURCES)]

    @cached_property
    def _all_folders(self) -> set[str]:
        return {folder.as_posix() for path in self._all_files for folder in PurePosixPath(path).parents}

    @cached_property
    def _all_files(self) -> list[str]:
        """What git has or would add. Files that setup makes from a library are left out: whether git ignores them
        differs from one clone to another."""
        result = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
                                cwd=self.game.root, capture_output=True, text=True, encoding="utf-8")
        if result.returncode:
            raise Skipped("needs a git clone, and this folder is not one")
        made = {recipe.path for _, recipe in all_recipes(self.game)}
        paths = set(result.stdout.split("\0")) - made - {""}
        return sorted(path for path in paths if (self.game.root / path).is_file() and not path.startswith("build/"))


def path_in(game: Game, path: Path) -> str:
    """A path from the config as `Tree` takes it."""
    return path.relative_to(game.root).as_posix()
