# The game's data files

A ROM holds more than code: texts, prices, maps, pictures and sounds, each in a format of its own. With a tool that
turns such a file into text, people can read it and change it. Kiloflop has the formats that many DS games share, in
[`codecs/`](../kiloflop/codecs/__init__.py). The game's own formats belong in the game's repository.

The `data` check proves them: it decodes every file of the unpacked ROM, builds it again, and compares the bytes. So
nothing in a file can be overlooked. It needs a Python package with three things in it, which `data_formats` in
[`kiloflop.toml`](config.md#what-the-checks-need) names:

| Name | What it is |
| --- | --- |
| `round_trip(path, data)` | Decodes a file, builds it again and returns the bytes. `path` is its place under `files/` in the unpacked ROM. It raises a `ValueError` that says what is wrong with a file that it can't decode |
| `layout_problems()` | A list of lines about formats that are not as the game's headers say. Without such a comparison, an empty list |
| `READS` | Patterns for the files in the repository that the formats read, so that the check is run again when one changes |

This is a whole package, for a game whose shop has a list of prices:

```python
"""tools/farm_data/__init__.py: the game's data files as text."""
import struct

import yaml
from kiloflop.codecs import yamlout
from kiloflop.codecs.base import Codec, DataError, items_of

READS = ()


class Prices(Codec):
    """Numbers of 16 bits, one for each item."""
    name = "prices"

    def decode(self, data):
        if len(data) % 2:
            raise DataError("half a price at the end")
        return {"format": self.name, "prices": [price for price, in struct.iter_unpack("<H", data)]}, {}

    def encode(self, doc, files):
        prices = items_of(doc, "prices")
        return struct.pack(f"<{len(prices)}H", *prices)


CODECS = {"shop/prices.bin": Prices()}


def round_trip(path, data):
    codec = CODECS.get(path)
    if codec is None:
        return data                         # no format yet. Raise a ValueError here once every file has one
    doc, files = codec.decode(data)
    return codec.encode(yaml.safe_load(yamlout.dump(doc)), files)


def layout_problems():
    return []
```

`decode` returns the document and the files that belong beside it, such as pictures. `encode` gets both back.
[`base.py`](../kiloflop/codecs/base.py) describes this, and [`record.py`](../kiloflop/codecs/record.py) helps with
tables that have several values in a row.
