"""Print the results of all checks, and fail if one failed. ninja runs this every time, because an old answer is still
an answer that you want to see."""
from __future__ import annotations

import json
import sys
from pathlib import Path

from kiloflop.checks import CHECKS

SHOWN = 20                              # problems of one check. Its file in build/check has all of them


def main() -> None:
    table, details, skipped = [], [], []
    for check in CHECKS:
        path = Path("build") / "check" / f"{check.name}.json"
        result = json.loads(path.read_text(encoding="utf-8"))
        problems = result["problems"]
        count = [f"{len(problems)} problem{'s' * (len(problems) > 1)}"] if problems else []
        table.append(f"{check.name:<11}{result['outcome']:<9}{', '.join(filter(None, [result['summary'], *count]))}")
        if result["outcome"] == "skipped":
            skipped.append(f"{check.name} ({result['summary']})")
        if result["outcome"] in ("failed", "broken"):
            details += ["", f"{check.name} {result['outcome']}. When it passes: {check.sentence}", *problems[:SHOWN]]
            if len(problems) > SHOWN:
                details.append(f"... and {len(problems) - SHOWN} more: see {path.as_posix()}")
    if skipped:
        skipped = ["", f"Skipped, so nobody looked: {', '.join(skipped)}."]
    print("\n".join([*table, *details, *skipped]))
    sys.exit(bool(details))


if __name__ == "__main__":
    main()
