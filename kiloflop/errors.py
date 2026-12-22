"""How a command stops when something the user can fix is wrong."""
from __future__ import annotations


class UserError(Exception):
    """A problem to explain without a stack trace: what is wrong and where, then `fix`, what to do about it."""

    def __init__(self, problem: str, fix: str = ""):
        super().__init__(f"{problem}\n{fix}".rstrip())
