"""How Kiloflop stops when something the user can fix is wrong."""
from __future__ import annotations

import sys
from collections.abc import Callable

CONNECTION_ADVICE = ("Check your connection, and run `kiloflop setup` again. It keeps what it already has. If your "
                     "connection is fine, that address may be gone: please report it.")


class UserError(Exception):
    """A problem to explain without a stack trace: what is wrong and where, then `fix`, what to do about it."""

    def __init__(self, problem: str, fix: str = ""):
        super().__init__(f"{problem}\n{fix}".rstrip())


def run(step: Callable[[], None]) -> None:
    """Run a step of the build, or a command. A UserError ends the program with its message alone."""
    try:
        step()
    except UserError as error:
        sys.exit(str(error))
