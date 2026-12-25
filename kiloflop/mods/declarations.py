"""What a mod's sources say about the game's code, with the macros of `mod.h`."""
from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, field

from kiloflop.errors import UserError
from kiloflop.mods.description import Source
from kiloflop.mods.names import name_in_namespace

DECLARATION = re.compile(r"\bMOD_(REPLACES|SUBCLASS|SHARES)\(\s*([\w.]+)\s*(?:,\s*([\w.]+)\s*)?\)")
COMMENT = re.compile(r"/\*.*?\*/|//[^\n]*|^[ \t]*#[ \t]*define[^\n]*", re.S | re.M)


@dataclass(frozen=True)
class Shared:
    """Something `static` in one of the game's files."""
    file: str | None                    # its name, where several files have a static of this name
    name: str

    @property
    def symbol(self) -> str:
        """What the mod can use it by."""
        return name_in_namespace(self.file.replace(".", "_"), self.name) if self.file else self.name


@dataclass
class Declarations:
    """Each with the sources that have it. A source can have one in an #if that is off: objects.py looks at what the
    compiler made to know which are real."""
    replaced: dict[str, list[Source]] = field(default_factory=dict)     # the function's name in objects
    shared: dict[Shared, list[Source]] = field(default_factory=dict)
    subclasses: dict[tuple[str, str], list[Source]] = field(default_factory=dict)       # (the mod's class, the game's)


def read_declarations(sources: list[Source]) -> Declarations:
    found = Declarations()
    for source in sources:
        for macro, first, second in declarations_in(source):
            if macro == "REPLACES":
                found.replaced.setdefault(first, []).append(source)
            elif macro == "SHARES":
                found.shared.setdefault(Shared(first, second) if second else Shared(None, first), []).append(source)
            else:
                found.subclasses.setdefault((first, second), []).append(source)
    return found


def declarations_in(source: Source) -> Iterator[tuple[str, str, str]]:
    text = source.path.read_text(encoding="utf-8", errors="replace")
    if source.path.suffix != ".s":              # there, a comment is the only place for a declaration
        text = COMMENT.sub("", text)
    for macro, first, second in DECLARATION.findall(text):
        if macro == "SUBCLASS" and not second:
            raise UserError(f"{source}: MOD_SUBCLASS({first}) names one class.",
                            "Write MOD_SUBCLASS(YourClass, TheGamesClass).")
        yield macro, first, second
