"""Pi games: games that run on the Raspberry Pi and show on the visor (64x32).

Two kinds:
- ROMs for old consoles (NES, Game Boy, ...), run by a libretro emulator core (retro.py).
- Game packs: small Python games written for the visor (packs.py, see docs/pi-games.md).

The bridge creates one PiGames (manager.py) and routes /api/pigames* to it.
"""

from .manager import PiGames, BUTTONS, UDP_PORT  # noqa: F401
