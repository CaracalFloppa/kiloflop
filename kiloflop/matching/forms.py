"""The forms of a function that `kiloflop match try` goes through.

You write the function with choices in it. `@{`, `@|` and `@}` are not C++, so they can stand anywhere, around a word or
around several lines:

    void Chicken::lay(@{int@|short@} count)
    {
        @{nest->eggs += count;@|nest->eggs = nest->eggs + count;@}
    }

Choices with the same name go together: `@type{int@|short@}` in two places is always the same one. A choice can stand
inside another.

With `--locals` the search also moves the function's local variables. It is what decides most about registers: the
compiler gives them out in the order of the declarations. A variable can be declared where it gets its value, or at the
top of the function, and those at the top can stand in any order. The statements keep their order, so the function does
the same in each form.
"""
from __future__ import annotations

import itertools
import math
import random
import re
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field
from textwrap import shorten

from kiloflop.checks.text import without_comments
from kiloflop.errors import UserError

MARK = re.compile(r"@(\w*)\{|@\||@\}")
# Only what has no constructor may be declared apart from its value.
PLAIN_TYPE = (r"(?:(?:unsigned|signed|int|char|short|long|bool|float|double|BOOL|[us](?:8|16|32|64)|u?int\d+_t"
              r"|fx\d+)\b[ ]*)+|(?:const[ ]+)?[A-Za-z_][\w:]*[ ]*\*[* ]*")
BARE = re.compile(rf"^[ \t]+({PLAIN_TYPE})(\w+(?:\[\w+\])*);[ \t]*\n", re.M)
WITH_VALUE = re.compile(rf"^([ \t]+)({PLAIN_TYPE})(\w+)(?= = )", re.M)
# Any declaration, also in a `for` or among the parameters. `a *b` is one, and `a * b` is not.
DECLARED = re.compile(r"(?:^|[(,;{])[ \t]*(?:const[ ]+)?(?!(?:return|else|goto|case|delete|new)\b)[\w:<>]+(?:[ ]+\w+)?"
                      r"(?:[ ]+[*&]*|[*&]+[ ]*)(\w+)(?=\s*[=;,)\[:])", re.M)
SHOWN = 60                              # characters of an option
SEED = 1                                # the same search each time


@dataclass(frozen=True)
class Choice:
    name: str
    options: tuple[tuple[str | Choice, ...], ...]


Text = tuple[str | Choice, ...]


@dataclass(frozen=True)
class Local:
    name: str
    type: str
    is_bare: bool                       # declared without a value, so it has to stay at the top


@dataclass(frozen=True)
class Form:
    picks: tuple[int, ...]              # an option for each name of a choice
    top: tuple[int, ...]                # the locals that are declared at the top, in this order


Results = dict[Form, tuple[int, ...]]   # of each form that was compiled, the order of its score


@dataclass
class Forms:
    text: str
    move_locals: bool = False
    choices: dict[str, int] = field(init=False)             # each name, and how many options it has
    locals: list[Local] = field(init=False, default_factory=list)

    def __post_init__(self):
        self.parts = parse(self.text)
        self.choices = {}
        for choice in all_choices(self.parts):
            if self.choices.setdefault(choice.name, len(choice.options)) != len(choice.options):
                raise UserError(f"The choices with the name {choice.name} don't have the same number of options.")
        if self.move_locals:
            self.locals = find_locals(self.chosen(self.first))
            if not self.locals:
                raise UserError("--locals finds no local variable that it could move.",
                                "It knows numbers and pointers that are declared one on a line.")

    @property
    def first(self) -> Form:
        """The function as it stands: the first option of each choice."""
        return Form((0,) * len(self.choices), tuple(index for index, each in enumerate(self.locals) if each.is_bare))

    @property
    def count(self) -> int:
        """How many forms there are, or a few more: those that only differ in a choice that they don't have."""
        with_value = sum(not each.is_bare for each in self.locals)
        bare = len(self.locals) - with_value
        orders = sum(math.comb(with_value, moved) * math.factorial(bare + moved) for moved in range(with_value + 1))
        return math.prod(self.choices.values()) * orders

    def chosen(self, form: Form) -> str:
        picks = dict(zip(self.choices, form.picks, strict=True))

        def write(parts: Text) -> str:
            return "".join(part if isinstance(part, str) else write(part.options[picks[part.name]]) for part in parts)

        return write(self.parts)

    def write(self, form: Form) -> str:
        text = self.chosen(form)
        return with_locals(text, self.locals, form.top) if self.locals else text

    def describe(self, form: Form) -> str:
        """What sets this form apart from the first, on one line."""
        first, found = self.first, []
        options = {choice.name: choice.options for choice in all_choices(self.parts)}
        for (name, _), pick, usual in zip(self.choices.items(), form.picks, first.picks, strict=True):
            if pick != usual:
                shown = "".join(part if isinstance(part, str) else "..." for part in options[name][pick])
                text = shorten(shown, SHOWN)
                found.append(f"{name}: {text or '(nothing)'}")
        if form.top != first.top:
            found.append(f"at the top: {', '.join(self.locals[index].name for index in form.top)}")
        return " | ".join(found) or "as it is"

    def all(self) -> Iterator[Form]:
        """Every form, the first one first."""
        bare = self.first.top
        others = [index for index, each in enumerate(self.locals) if not each.is_bare]
        for picks in itertools.product(*(range(count) for count in self.choices.values())):
            if self.settled(picks) != picks:
                continue
            for size in range(len(others) + 1):
                for moved in itertools.combinations(others, size):
                    for top in itertools.permutations((*bare, *moved)):
                        yield Form(picks, top)

    def neighbor(self, form: Form, chance: random.Random) -> Form:
        """The form with one to three changes."""
        picks, top = list(form.picks), list(form.top)
        varied = [index for index, count in enumerate(self.choices.values()) if count > 1]
        for _ in range(chance.choice((1, 1, 1, 2, 3))):
            if varied and (not self.locals or chance.random() < 0.5):
                index = chance.choice(varied)
                picks[index] = chance.randrange(list(self.choices.values())[index])
            elif self.locals:
                index = chance.randrange(len(self.locals))
                if index in top:
                    top.remove(index)
                    if not self.locals[index].is_bare and chance.random() < 0.3:
                        continue
                top.insert(chance.randrange(len(top) + 1), index)
        return Form(self.settled(tuple(picks)), tuple(top))

    def settled(self, picks: tuple[int, ...]) -> tuple[int, ...]:
        """With the first option for each choice that stands inside an option that wasn't taken."""
        picked, reached = dict(zip(self.choices, picks, strict=True)), set()

        def look(parts: Text) -> None:
            for part in parts:
                if isinstance(part, Choice):
                    reached.add(part.name)
                    look(part.options[picked[part.name]])

        look(self.parts)
        return tuple(pick if name in reached else 0 for name, pick in picked.items())


def first_form(text: str) -> str:
    """The text with the first option of each choice."""
    forms = Forms(text)
    return forms.write(forms.first)


def parse(text: str) -> Text:
    """The text between choices, and the choices. One without a name gets a number."""
    stack: list[tuple[str, list[list[str | Choice]]]] = [("", [[]])]
    position, unnamed = 0, itertools.count(1)
    for mark in MARK.finditer(text):
        stack[-1][1][-1].append(text[position:mark.start()])
        position = mark.end()
        if mark[0].endswith("{"):
            stack.append((mark[1] or str(next(unnamed)), [[]]))
        elif len(stack) == 1:
            raise UserError(f"Line {text.count(chr(10), 0, mark.start()) + 1} has a {mark[0]} without a @{{ before it.")
        elif mark[0] == "@|":
            stack[-1][1].append([])
        else:
            name, options = stack.pop()
            stack[-1][1][-1].append(Choice(name, tuple(map(tuple, options))))
    if len(stack) > 1:
        raise UserError("A @{ has no @} after it.")
    stack[0][1][0].append(text[position:])
    return tuple(stack[0][1][0])


def all_choices(parts: Text) -> Iterator[Choice]:
    for part in parts:
        if isinstance(part, Choice):
            yield part
            for option in part.options:
                yield from all_choices(option)


def bare_declarations(text: str) -> tuple[int, int, list[Local]]:
    """Where the lines without a value at the top of the function are, and what they declare."""
    start = text.index("{") + 1
    start = text.index("\n", start) + 1
    end, found = start, []
    while line := BARE.match(text, end):
        found.append(Local(line[2], line[1].strip(), True))
        end = line.end()
    return start, end, found


def find_locals(text: str) -> list[Local]:
    """Those that can move. One whose name is declared twice stays: the two can be of different blocks."""
    code = without_comments(text)
    _, end, found = bare_declarations(code)
    declared = Counter(DECLARED.findall(code))
    return found + [Local(line[3], line[2].strip(), False) for line in WITH_VALUE.finditer(code, end)
                    if declared[line[3]] == 1]


def with_locals(text: str, locals: list[Local], top: tuple[int, ...]) -> str:
    """The same function with these locals declared at its top."""
    start, end, bare = bare_declarations(text)
    known = {each.name for each in locals}
    kept = [each for each in bare if each.name not in known]        # a choice brought it in
    head, rest = text[:start], text[end:]
    lines = [declaration(locals[index]) for index in top] + [declaration(each) for each in kept]
    for index in top:
        if not locals[index].is_bare:
            rest = re.sub(rf"^([ \t]+){re.escape(locals[index].type)}[ ]*{locals[index].name}(?= = )",
                          rf"\1{locals[index].name}", rest, count=1, flags=re.M)
    return head + "".join(lines) + rest


def declaration(local: Local) -> str:
    return f"    {local.type}{'' if local.type.endswith('*') else ' '}{local.name};\n"


def search(forms: Forms, most: int, batch: int) -> Iterator[tuple[list[Form], Results]]:
    """Batches of forms to compile. The caller puts the order of each result into the dictionary that comes with them.
    All forms, if there are at most `most`. Otherwise the search goes on from the best ones it has found."""
    results: Results = {}
    if forms.count <= most:
        everything = forms.all()
        while group := list(itertools.islice(everything, batch)):
            yield group, results
        return
    chance = random.Random(SEED)
    group = [forms.first]
    while group and len(results) < most:
        yield group, results
        best = sorted(results, key=results.__getitem__)[:max(batch // 2, 4)]
        group = []
        for _ in range(batch * 20):
            form = forms.neighbor(chance.choice(best), chance)
            if form not in results and form not in group:
                group.append(form)
            if len(group) == min(batch, most - len(results)):
                break

