"""`kiloflop setup`: get everything the build needs that a game's repository doesn't hold.

    the ROM         check your dump and copy it to its place             the path in kiloflop.toml
    libraries       fetch the public source of each library              vendor/<library>/
    programs        download dsd, wibo, objdiff and the compilers        toolchain/
    sources         write the files of the game that are made from it    src/lib/ and others
    unpack          let dsd unpack the ROM                               the path in dsd's config
    graph           write build.ninja

It is safe to run again: each part looks at what is there and does only what is missing or out of date. run.py goes
through the parts, and each of the longer ones has a file here.
"""
