"""`ninja progress`: how much of the game matches, for people to see.

objdiff counts, and writes `build/progress/report.json`. That is the format of https://decomp.dev, which shows it
source by source. This step prints the totals and draws them as `build/progress/progress.svg`, a picture for a README.

Both are to be published, not committed: they change with every match, and would conflict in every merge.
"""
from __future__ import annotations

import argparse
import json

from kiloflop.build.arm7 import read_layout, size_of_gaps
from kiloflop.errors import run
from kiloflop.files import write_if_changed
from kiloflop.game import Game, load_for_step

KINDS = {"functions": "functions", "code": "bytes of code", "data": "bytes of data"}   # as the report calls them

WIDTH, HEADER, ROW, MARGIN = 640, 70, 34, 24
STYLE = """
  text { font: 14px system-ui, sans-serif; fill: #1f2328 }
  .title { font-size: 18px; font-weight: 600 }
  .number { text-anchor: end }
  .card { fill: #ffffff; stroke: #d1d9e0 }
  .empty { fill: #e6eaef }
  .full { fill: #2da44e }
  @media (prefers-color-scheme: dark) {
    text { fill: #f0f6fc }
    .card { fill: #0d1117; stroke: #3d444d }
    .empty { fill: #2a313c }
  }
"""


def figures(report: dict) -> list[tuple[str, int, int]]:
    """What was counted, how much of it matches, and how much there is."""
    rows = []
    for category in report["categories"]:
        for kind, words in KINDS.items():
            # The report leaves out what is 0, and writes large numbers as text.
            matched, total = (int(category["measures"].get(f"{key}_{kind}", 0)) for key in ("matched", "total"))
            if total:
                rows.append((f"{category['name']}: {words}", matched, total))
    return rows


def arm7_row(game: Game) -> list[tuple[str, int, int]]:
    """objdiff doesn't know the ARM7 program. Here every byte of it counts that doesn't come from the ROM."""
    if not game.arm7:
        return []
    size = game.original_arm7.stat().st_size
    return [("ARM7 program: bytes", size - size_of_gaps(read_layout(game.arm7.layout)), size)]


def percent(matched: int, total: int) -> str:
    """Rounded down: only a finished game says 100%."""
    return f"{matched * 10000 // total / 100:g}%"


def picture(title: str, rows: list[tuple[str, int, int]]) -> str:
    height = HEADER + ROW * len(rows)
    width = WIDTH - 2 * MARGIN
    lines = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{height}">', f"<style>{STYLE}</style>",
             f'<rect class="card" x="0.5" y="0.5" width="{WIDTH - 1}" height="{height - 1}" rx="8"/>',
             f'<text class="title" x="{MARGIN}" y="34">{escape(title)}</text>']
    for index, (words, matched, total) in enumerate(rows):
        y = HEADER + ROW * index
        lines += [f'<text x="{MARGIN}" y="{y}">{escape(words)}</text>',
                  f'<text class="number" x="{WIDTH - MARGIN}" y="{y}">{matched:,} of {total:,} '
                  f'({percent(matched, total)})</text>',
                  f'<rect class="empty" x="{MARGIN}" y="{y + 7}" width="{width}" height="6" rx="3"/>',
                  f'<rect class="full" x="{MARGIN}" y="{y + 7}" width="{width * matched / total:.1f}" height="6" '
                  'rx="3"/>']
    return "\n".join([*lines, "</svg>", ""])


def escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;")


def main() -> None:
    game, _ = load_for_step(argparse.ArgumentParser(description="Print the totals of build/progress/report.json."))
    folder = game.build / "progress"
    rows = figures(json.loads((folder / "report.json").read_text(encoding="utf-8"))) + arm7_row(game)
    write_if_changed(folder / "progress.svg", picture(game.title, rows))
    for words, matched, total in rows:
        print(f"{words:<30} {matched:>10,} of {total:>10,}   {percent(matched, total)}")
    print(f"\n{folder.relative_to(game.root).as_posix()}/ has report.json for decomp.dev, and progress.svg.")


if __name__ == "__main__":
    run(main)
