"""`kiloflop match compare` and `kiloflop match try`: how far a function is from the ROM's, and which form of it is
nearer. trial.py compiles, score.py counts, and forms.py says what to compile."""
from __future__ import annotations

import os
import signal
import sys
from collections.abc import Iterator
from concurrent.futures import ProcessPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from kiloflop.diff import function_listing
from kiloflop.errors import UserError
from kiloflop.files import write_if_changed
from kiloflop.game import Game
from kiloflop.matching.definition import find_definition
from kiloflop.matching.forms import Forms, first_form, search
from kiloflop.matching.rom import Rom
from kiloflop.matching.score import KINDS, Score, exchanged, score
from kiloflop.matching.trial import Trial, Wanted

BATCH = 16                              # forms, before the search looks at what it has
SHOWN = 10
STOPPED = 130                           # how a program that Ctrl-C ended tells a shell so
BEST = "build/match"                    # where `try` leaves the best form
# What to do about each kind. docs/matching.md has more on each.
ADVICE = {
    "instructions": "Look at the first one: what comes after it may only follow from it.",
    "order": "Exchange statements, or give a value to a local variable earlier or later.",
    "names": "The source calls or reads something else there, or symbols.txt has another name for it.",
    "numbers": "Look for a wrong constant, or a member at another offset.",
    "stack": "The locals that live on the stack have another order: they get their places as they are declared.",
    "registers": "The declarations of the locals decide the registers. Try them all: kiloflop match try {} {} --locals",
}
_trial: Trial | None = None             # one for each process that compiles


def show_comparison(game: Game, source: Path, function: str) -> None:
    name = path_of_source(game, source)
    rom = Rom(game)
    wanted = Wanted.parse(rom, function, name)
    with prepared(rom, name, wanted) as trial:
        original, yours = trial.pair()
    print(function_listing(original, yours))
    found = score(original, yours)
    if not found.total:
        return
    print(f"\nWhat differs, by its kind: {found}")
    if pairs := exchanged(original, yours)[:SHOWN]:
        print("  the ROM's registers and yours: "
              + ", ".join(f"{one} is {other} ({count})" for one, other, count in pairs))
    worst = next(kind for kind, count in zip(KINDS, found.counts, strict=True) if count)
    print(ADVICE[worst].format(name, function))


def path_of_source(game: Game, source: Path) -> str:
    name = game.path_inside(source)
    if not (game.root / name).is_file():
        raise UserError(f"There is no {name}.", "Make the source first. It can have nothing but this function.")
    return name


@contextmanager
def prepared(rom: Rom, source: str, wanted: Wanted) -> Iterator[Trial]:
    """A Trial with its folder, which goes away afterwards."""
    game = rom.game
    os.chdir(game.root)
    game.build.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=game.build) as folder:
        yield Trial(rom, source, wanted, Path(folder))


def try_forms(game: Game, source: Path, function: str, file: Path | None, move_locals: bool, most: int, jobs: int,
              keep: bool) -> None:
    if file is None and not move_locals:
        raise UserError("There is nothing to try.",
                        "Give a file with the function and choices in it, or --locals. See: kiloflop match try --help")
    if file and not file.is_file():
        raise UserError(f"There is no {file}.", "It is the text of the function, with choices in it.")
    name = path_of_source(game, source)
    rom = Rom(game)
    wanted = Wanted.parse(rom, function, name)
    text = (game.root / name).read_text(encoding="utf-8")
    own = file.read_text(encoding="utf-8").strip() if file else None
    place = find_definition(text, wanted.name, own and first_form(own))
    forms = Forms(own or text[place.start:place.end], move_locals)

    def whole(form) -> str:
        return text[:place.start] + forms.write(form) + text[place.end:]

    if forms.count > most:
        print(f"{most} of {forms.count} forms of {wanted.name}")
    else:
        print(f"All {sum(1 for _ in forms.all())} forms of {wanted.name}")
    scores, stopped = {}, False
    with prepared(rom, name, wanted) as trial, ProcessPoolExecutor(jobs, initializer=start, initargs=(trial,)) as pool:
        try:
            for group, results in search(forms, most, BATCH):
                for form, result in zip(group, pool.map(attempt, map(whole, group)), strict=True):
                    scores[form] = result
                    results[form] = result.order if isinstance(result, Score) else (1 << 30,)
                best = min(results, key=results.__getitem__)
                if isinstance(scores[best], Score) and not scores[best].total:
                    break
        except KeyboardInterrupt:
            pool.shutdown(cancel_futures=True)
            print(f"Stopped after {len(scores)}.")
            stopped = True
    report(game, name, wanted, forms, scores, whole if keep else None)
    if stopped:
        sys.exit(STOPPED)


def start(trial: Trial) -> None:
    global _trial
    _trial = trial
    signal.signal(signal.SIGINT, signal.SIG_IGN)            # after Ctrl-C the command still says what it has found


def attempt(text: str) -> Score | str:
    try:
        return score(*_trial.pair(text))
    except UserError as error:
        return str(error)


def report(game: Game, source: str, wanted: Wanted, forms: Forms, scores: dict, whole) -> None:
    good = sorted((form for form, result in scores.items() if isinstance(result, Score)),
                  key=lambda form: scores[form].order)
    bad = [form for form, result in scores.items() if isinstance(result, str)]
    for form in good[:SHOWN]:
        print(f"{scores[form].total:5}  {scores[form]}   {forms.describe(form)}")
    if len(good) > SHOWN:
        print(f"       and {len(good) - SHOWN} more that are no better")
    if bad:
        print(f"{len(bad)} of them gave nothing to compare. The first, {forms.describe(bad[0])}:\n{scores[bad[0]]}")
    if not good:
        raise UserError("No form could be compared.")
    best = good[0]
    if whole and not scores[best].total:
        (game.root / source).write_text(whole(best), encoding="utf-8", newline="\n")
        print(f"It matches, and is in {source} now.")
        return
    path = game.root / BEST / f"{wanted.function.address:08x}.cpp"
    write_if_changed(path, forms.write(best) + "\n")
    print(f"The {'form that matches' if not scores[best].total else 'nearest one'} is in {game.path_inside(path)}.")
