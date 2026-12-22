"""Do the links between the documents work, and did every merge get finished?"""
from __future__ import annotations

import os
import re
from pathlib import PurePosixPath
from urllib.parse import unquote

from kiloflop.checks import Report
from kiloflop.checks.text import line_of
from kiloflop.checks.tree import Tree

CODE = re.compile(r"^(\s*)(```|~~~).*?^\1\2|`[^`\n]+`", re.M | re.S)     # a link in there is only text
LINK = re.compile(r"\[[^\]]*\]\(<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\)|^\[[^\]]+\]:\s+(\S+)", re.M)
UNFINISHED_MERGE = re.compile(r"^(?:<{7}|>{7}|\|{7})(?: |$)", re.M)


def check(tree: Tree) -> Report:
    files = tree.files("*")
    exist = {*files, *(folder.as_posix() for path in files for folder in PurePosixPath(path).parents)}
    problems, links = [], 0
    for path in files:
        if b"\0" in (tree.game.root / path).open("rb").read(8000):      # git's own test for a file that isn't text
            continue
        text = tree.read(path)
        for mark in UNFINISHED_MERGE.finditer(text):
            problems.append(f"{path}:{line_of(text, mark.start())}: finish this merge, and take out the marks")
        if not path.endswith(".md"):
            continue
        prose = CODE.sub(lambda code: re.sub(r"[^\n]", " ", code[0]), text)
        for link in LINK.finditer(prose):
            target = unquote((link[1] or link[2]).partition("#")[0])
            if target and not re.match(r"[a-z]+:", target):
                links += 1
                if os.path.normpath(PurePosixPath(path).parent / target).replace("\\", "/") not in exist:
                    problems.append(f"{path}:{line_of(text, link.start())}: there is no {target} in the repository")
    return Report(f"{links} links, {len(files)} files", problems)
