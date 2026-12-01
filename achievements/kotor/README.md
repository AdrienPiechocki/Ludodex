# Star Wars: Knights of the Old Republic — no mod required

> ⚠️ **Untested, and based on an assumption** about the format of
> `[Movies Shown]` in `swkotor.ini`. Never checked in game.

KOTOR remembers which cinematics you have seen (to unlock them in the Movies
menu) in `swkotor.ini`, in the game folder:

```
[Movies Shown]
Movie 0=0
…
Movie10=0
```

The pack reads each value as an 8-bit mask over the rows of `movies.2da`,
in table order: row N is bit `N % 8` of `Movie N/8` (row 0 = Tatooine vision,
row 5 = escape pod, row 11 = destruction of Taris, row 54 = destruction of the
Star Forge…). The row numbers come from the Steam version's `movies.2da`.

```
python3 picker.py repo install kotor --game "Knights of the Old Republic" --log "<Steam>/steamapps/common/swkotor/swkotor.ini"
```

The game rewrites the file whole (`snapshot: true`), probably only when it
saves its options or quits: achievements show up after you leave the game.

**Checking the assumption:** after a session, compare the `Movie N` values with
the cinematics listed in the Movies menu of the main menu. If they do not
line up, the bit layout differs and the patterns need fixing.
