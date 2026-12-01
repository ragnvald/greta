#!/usr/bin/env python3
"""GRETA's icon as PNG files, to look at or to use elsewhere.

    python tools/icon_art.py [folder]     (default: build/icon; nothing in the repository is written)

The drawing itself is in greta/icon_art.py, because the window draws its logo from it too. The two
builds import it through this file (`import icon_art`), so everything it has is passed on here.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from greta.icon_art import AMBER, LEAF, MAC_TILE, RED, SMALL_UP_TO, WINDOWS_TILE, at, draw, shown  # noqa: E402,F401


def main(argv=None) -> int:
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtGui import QGuiApplication
    app = QGuiApplication.instance() or QGuiApplication(["icon"])
    args = (argv if argv is not None else sys.argv[1:])
    out = Path(args[0]) if args else Path(__file__).resolve().parent.parent / "build" / "icon"
    out.mkdir(parents=True, exist_ok=True)
    made = []
    for name, tile in (("mac", MAC_TILE), ("windows", WINDOWS_TILE)):
        for kind, small in (("", False), ("-small", True)):
            draw(tile, small).save(str(out / f"greta-icon-{name}{kind}.png"))
            made.append(f"greta-icon-{name}{kind}.png")
        for pixels in (256, 64, 32, 16):
            at(pixels, tile).save(str(out / f"greta-icon-{name}-{pixels}.png"))
    print(f"wrote {', '.join(made)} and the sizes 256, 64, 32 and 16 of each in {out}")
    del app
    return 0


if __name__ == "__main__":
    sys.exit(main())
