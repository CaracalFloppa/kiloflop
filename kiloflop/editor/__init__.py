"""What the programs around the build need: objdiff, decomp.me and the code editor.

    objdiff.py              objdiff.json: how objdiff compares each source with the original, and builds it again
    compile_commands.py     compile_commands.json: how each source is compiled, for clangd in a code editor
    context.py              what a source includes, as one file, for decomp.me

`ninja` writes the first two at the top of the game's folder, where those programs look for them.
"""
