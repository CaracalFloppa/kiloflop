"""Read and change dsd's YAML files. dsd splits a long value over two lines and puts quotes around some, so nothing may
handle these files line by line."""
from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

import yaml

from kiloflop.errors import UserError


@dataclass(frozen=True)
class Tagged:
    """A value with a type before it, such as `!Unknown 2`."""
    tag: str
    text: str


class Loader(getattr(yaml, "CSafeLoader", yaml.SafeLoader)):
    pass


class Dumper(yaml.SafeDumper):
    def choose_scalar_style(self) -> str:
        """PyYAML would write `!Unknown '2'`, and for dsd that is not a number."""
        return "" if (self.event.tag or "").startswith("!") else super().choose_scalar_style()


Loader.add_multi_constructor("!", lambda _, name, node: Tagged(f"!{name}", node.value))
Dumper.add_representer(Tagged, lambda dumper, value: dumper.represent_scalar(value.tag, value.text))


def read_yaml(path: Path) -> dict:
    try:
        return yaml.load(path.read_text(encoding="utf-8"), Loader=Loader)
    except yaml.YAMLError as error:
        raise UserError(f"{path} is not a YAML file that dsd writes: {error}",
                        "Correct it. If there is a mark that git left in a merge, finish the merge.") from None


def yaml_text(contents: dict) -> str:
    return yaml.dump(contents, Dumper=Dumper, sort_keys=False, allow_unicode=True, width=math.inf)


def write_yaml(path: Path, contents: dict) -> None:
    path.write_text(yaml_text(contents), encoding="utf-8", newline="\n")
