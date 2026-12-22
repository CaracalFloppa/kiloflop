"""Is every file that comes from a library's public source exactly what its recipe makes of that source?"""
from __future__ import annotations

from kiloflop.checks import Report
from kiloflop.checks.tree import Tree, path_in
from kiloflop.setup.folders import STAMP, is_current
from kiloflop.setup.libraries import folder_of, version
from kiloflop.setup.sources import all_recipes, made_from


def check(tree: Tree) -> Report:
    game, problems = tree.game, []
    for library in game.libraries:
        folder = folder_of(game, library)
        tree.seen.add(path_in(game, folder / STAMP))
        if library.sources:
            tree.seen.add(path_in(game, library.sources))
        if not is_current(folder, version(library)):
            problems.append(f"vendor/{library.name} is not the version that libraries.toml asks for. Run "
                            "`kiloflop setup`.")
    recipes = all_recipes(game)
    for library, recipe in recipes:
        path = game.root / recipe.path
        tree.seen |= {recipe.path, f"vendor/{library.name}/{recipe.original}"}
        if recipe.second:
            tree.seen.add(f"vendor/{recipe.second}")
        if not path.is_file():
            problems.append(f"{recipe.path} is not there. Run `kiloflop setup` to make it.")
        elif path.read_bytes() != made_from(game, library, recipe):
            problems.append(f"{recipe.path} is not what its recipe makes. If you meant to change it, record that with "
                            f"`kiloflop library {recipe.path}`. If not, delete it, and run `kiloflop setup`.")
    return Report(len(recipes), f"{len(recipes)} files from {len(game.libraries)} libraries", problems)
