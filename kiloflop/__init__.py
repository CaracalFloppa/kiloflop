"""Kiloflop builds and checks matching decompilations of Nintendo DS games. README.md says where to start."""
import sys

# Checked here, before any other file is read, because an older Python stops at the first thing it doesn't know.
if sys.version_info < (3, 11):  # noqa: UP036
    sys.exit("Kiloflop needs Python 3.11 or later, and this is Python {}.{}.\n"
             "Install a newer one from https://python.org or with your system's package manager. Then delete the .venv "
             "folder and make it again with that one: python3.13 -m venv .venv".format(*sys.version_info))
