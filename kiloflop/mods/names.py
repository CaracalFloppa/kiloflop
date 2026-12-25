"""The names of C++ functions, as they are in objects: `_ZN7Chicken3layEi` is `Chicken::lay(int)`.

The version of a replaced function that the game had is called `_native` from then on:

    _ZN7Chicken3layEi    Chicken::lay(int)     _ZN7Chicken10lay_nativeEi    Chicken::lay_native(int)
    _Z4feedv             feed()                _Z11feed_nativev             feed_native()
    OS_SetAlarm          a C function          OS_SetAlarm_native
"""
from __future__ import annotations

import re
from dataclasses import dataclass

NATIVE = "_native"
# A class can have its own way to get memory. `operator new` can't have `_native` behind it, operator_new can.
OPERATORS = {"nw": "operator new", "na": "operator new[]", "dl": "operator delete", "da": "operator delete[]"}


@dataclass(frozen=True)
class FunctionName:
    prefix: str                         # what comes before the function's own name: `_ZN7Chicken`
    owner: str                          # its class, or "" for none
    function: str                       # as the source writes it: `lay`, `operator new`
    suffix: str                         # what comes after: `Ei`

    @property
    def identifier(self) -> str:
        return self.function.replace("[]", " array").replace(" ", "_")

    @property
    def native(self) -> str:
        if not self.prefix:
            return self.function + NATIVE
        name = self.identifier + NATIVE
        return f"{self.prefix}{len(name)}{name}{self.suffix}"


def read_name(name: str) -> FunctionName:
    """Constructors, templates and other operators have no source name that `_native` fits behind. They are treated as
    names of C, which is enough to replace them."""
    if member := re.match(r"_ZNK?", name):
        prefix, position, parts = member[0], member.end(), []
        while part := read_part(name, position):
            parts.append((name[:position], part))
            position += len(str(len(part))) + len(part)
        operator = name[position:position + 2]
        if parts and operator in OPERATORS and name[position + 2:position + 3] == "E":
            return FunctionName(name[:position], parts[-1][1], OPERATORS[operator], name[position + 2:])
        if len(parts) > 1 and name[position:position + 1] == "E":
            prefix, function = parts[-1]
            return FunctionName(prefix, parts[-2][1], function, name[position:])
    elif name.startswith("_Z") and (function := read_part(name, 2)):
        return FunctionName("_Z", "", function, name[2 + len(str(len(function))) + len(function):])
    return FunctionName("", "", name, "")


def read_part(name: str, position: int) -> str | None:
    """The part of a name at a position: `3lay` is lay."""
    length = re.compile(r"\d+").match(name, position)
    part = length and name[length.end():length.end() + int(length[0])]
    return part if part and len(part) == int(length[0]) and part.isidentifier() else None


def native_name(name: str) -> str:
    return read_name(name).native


def plain_name(name: str) -> str:
    """What the source calls a `static`. GCC writes `count` as _ZL5count, or as _ZZ4feedvE5count inside feed()."""
    found = re.fullmatch(r"_ZL(\d+.*)|_ZZ.*?E(\d+[A-Za-z_]\w*?)(?:_\d+)?", name)
    if found:
        return read_part(found[1] or found[2], 0) or name
    return re.sub(r"\.\d+$", "", name)


def thunk_target(name: str) -> str | None:
    """A class with two base classes has a second entry for some functions, which moves `this` and jumps to them."""
    found = re.match(r"_ZThn?\d+_", name)
    return f"_Z{name[found.end():]}" if found else None


def vtable_name(class_name: str) -> str:
    """A class's table of virtual functions, which every object of the class points to."""
    return f"_ZTV{len(class_name)}{class_name}"


def name_in_namespace(namespace: str, name: str) -> str:
    return f"_ZN{len(namespace)}{namespace}{len(name)}{name}E"
