"""Run one check, and write its result for report.py. This step never fails: a failed check is a result too."""
from __future__ import annotations

import argparse
import json
import traceback
from pathlib import Path

from kiloflop.build.compile import write_header_list
from kiloflop.checks import CHECKS, Check, Report, Skipped
from kiloflop.checks.tree import Tree
from kiloflop.errors import UserError, run
from kiloflop.game import load_for_step

RUN_AGAIN = "build/check/never-there"       # ninja runs a step every time while a file it read is missing


def result_of(check: Check, tree: Tree) -> tuple[str, Report]:
    if check.needs_rom and not tree.game.has_rom:
        return "skipped", Report(0, "needs your ROM")
    try:
        report = check.function()(tree)
    except Skipped as reason:
        return "skipped", Report(0, str(reason))
    except UserError as error:
        tree.seen.add(RUN_AGAIN)                # it stopped early, so what else it reads is not known
        report = Report(0, "", [str(error)])
    except Exception:
        tree.seen.add(RUN_AGAIN)
        return "broken", Report(0, "this is a fault in Kiloflop. Please report it, with the lines below",
                                [traceback.format_exc()])
    if report.problems:
        return "counted" if check.name in tree.game.checks.count_only else "failed", report
    if not report.looked_at:
        return "skipped", Report(0, f"needs {check.subject}, and found none")
    return "passed", report


def main() -> None:
    arguments = argparse.ArgumentParser(description=__doc__)
    arguments.add_argument("name", choices=[check.name for check in CHECKS])
    arguments.add_argument("result", type=Path)
    game, options = load_for_step(arguments)
    check = next(check for check in CHECKS if check.name == options.name)
    tree = Tree(game)
    outcome, report = result_of(check, tree)
    write_header_list(options.result.with_suffix(".d"), options.result, sorted(tree.seen))
    result = {"outcome": outcome, "summary": report.summary, "problems": report.problems}
    options.result.write_text(json.dumps(result, indent=1, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    run(main)
