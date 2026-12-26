# Shadow Mario (Python + Pygame)

Shadow Mario is a 2D platform game built with Python and Pygame.  
The project includes four playable levels, a scene-based UI flow, audio/save systems, and effect modules (particles, shake, transitions).

**Play it in the browser: [frank-owl.itch.io/shadowmario](https://frank-owl.itch.io/shadowmario)**

## Screenshots

| Menu | Level 1 |
| --- | --- |
| ![Main menu](docs/screenshots/menu.png) | ![Level 1 gameplay](docs/screenshots/level1.png) |

| Level 3 — boss stage | Level 4 — two-player race |
| --- | --- |
| ![Level 3 dual-layer boss stage](docs/screenshots/level3-boss.png) | ![Level 4 two-player race](docs/screenshots/level4-race.png) |

## Features

- Four levels with different gameplay pacing
- Level 2/3 platform behavior aligned with classic project logic
- Level 4 two-player race mode (P1 vs P2)
- Forgiving jump in levels 1-3: jump buffer, coyote time, and a variable height (tap for a hop, hold for the full jump)
- Impact feedback: hit-stop, squash and stretch, hurt flash
- Level 1 teaches the controls in-level, with hints that react to what the player does
- Fixed 60 Hz simulation with recorded input and a per-attempt seed for reproducible replays
- Scene-based architecture: menu, loading, gameplay, pause, settings, game-over
- Runtime configuration (`res/runtime_config.json`) for UI colors and sizes
- Save system for unlock state, highscores, best times, coins, achievements, and audio settings, kept in the user's data folder on desktop and in `localStorage` in the browser

## Gameplay Rules

- Level 1: tutorial-style single-player stage
- Level 2: single-layer moving-platform stage
- Level 3: dual-layer platform stage with boss combat
- Level 4 is a two-player race. At the flag the higher score wins. A knockout, fall or lagging too far behind can end the race earlier.
- End flag: reached once the player is level with or past its pole, in the air or on the ground (level 3 also needs the boss defeated)
- End-flag rule: no entities are spawned to the right of the end flag in stage data

## Requirements

- Python 3.11–3.13 (CI tests the desktop game on 3.11 and 3.13, and builds the web version on 3.12)
- pip
- A desktop environment (or SDL-compatible runtime for Pygame)

## Quick Start

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python3 main.py
```

Alternative launcher:

```bash
./run.sh
```

## Controls

### Global / Menu

- `Up` / `Down`: navigate menu
- `Enter` / `Space`: confirm
- `1` / `2` / `3` / `4`: quick start level from menu
- `Esc`: back/pause/quit depending on current scene
- Open Settings from the pause menu and press `Esc` to return to the same paused attempt.
- During a desktop level, press `F12` for a screenshot in `screenshots/` or `F9` to save the current replay in `replays/`.

### Levels 1-3 (Single Player)

- `Left` / `Right`: move
- `Up`: jump
- `S`: shoot when boss is inside activation range; projectile direction follows player facing (`left`/`right`)

### Level 4 (Two Players)

- `P1`: `W` / `A` / `D`
- `P2`: `Up` / `Left` / `Right`

## Project Structure

```text
ShadowMarioPython/
├── main.py                    # Primary entrypoint (script)
├── run.sh                     # Convenience launcher
├── requirements.txt
├── requirements-dev.txt       # Dev tooling (ruff, pytest)
├── requirements-web.txt       # Browser build + smoke test (pygbag, playwright)
├── Makefile                   # Unified local checks
├── res/                       # Assets and runtime data
│   ├── app.properties
│   ├── message_en.properties
│   ├── level1.csv ... level4.csv
│   ├── runtime_config.json
│   └── sounds/
├── shadow_mario/
│   ├── app.py                 # Canonical runtime loop
│   ├── app_context.py         # Shared injected services
│   ├── scene_payloads.py      # Typed transition payloads
│   ├── level.py               # Gameplay façade
│   ├── level_components.py    # Level collaborators
│   ├── storage.py             # Where saves live: user data folder or localStorage
│   ├── simulation.py          # Fixed-timestep clock, input recording and replay
│   ├── input.py               # Recordable per-tick key state
│   ├── telemetry.py           # Local playtest event log
│   ├── scenes/                # Scene implementations
│   └── entities/              # Game entities
├── tools/
│   ├── build_web.sh           # Browser (pygbag) bundle from a clean copy
│   ├── web_runtime.py         # Package the runtime pinned in web_runtime.lock
│   ├── web_smoke.py           # Boot the bundle and the itch.io zip in headless Chromium
│   ├── make_replays.py        # Regenerate tests/replays/
│   ├── replay.py              # Watch a saved attempt
│   └── playtest_report.py     # Telemetry summary and per-level heatmaps
├── docs/                      # FEEL_AUDIT, PLAYTEST, ASSETS, screenshots
├── tests/                     # incl. tests/replays/ reference runs
└── .github/workflows/
    ├── ci.yml                 # Checks on 3.11/3.13, web build + browser boot
    └── deploy-itch.yml        # Manual deploy to itch.io
```

## Development

Install development dependencies:

```bash
pip install -r requirements-dev.txt
```

Direct dependencies are pinned in `requirements*.txt`. Dependabot opens a monthly PR to
bump them, which CI tests before it can land, and CI also runs every Monday on
`main` so a breakage shows up even in a month with no pushes.

Run all checks:

```bash
make check
```

Individual commands:

```bash
make lint
make test
make compile
```

### Simulation, replays and frame rate

The simulation advances in 1/60 second steps, capped at five ticks per rendered
frame after a stall. CI checks all four level replays in `tests/replays/` at
30, 60 and 144 fps. A separate scene test runs the level 4 replay at 24, 30,
60 and 144 fps. The stationary second player leaves the camera before the first
player reaches the flag, so the scene ends earlier than the level-only replay.
If you intentionally change how a level plays, regenerate the reference runs and
say why in the commit:

```bash
python tools/make_replays.py
```

### Web build

To match CI with mise and uv, keep the desktop environment in `.venv` (3.13)
and the browser tools in `.venv-web` (3.12). Run `mise run check` for desktop
and `mise run check-311` for the oldest supported interpreter.

```bash
mise run web-setup
.venv-web/bin/python -m playwright install chromium-headless-shell
mise run web-build
mise run web-smoke
```

Without mise, run the following in a separate Python 3.12 environment
with `requirements.txt` installed.

```bash
pip install -r requirements-web.txt && python -m playwright install chromium-headless-shell
tools/build_web.sh          # build/web/ and build/web.zip, from a clean copy of the game
python tools/web_smoke.py   # boots build/web and the itch.io zip in headless Chromium
```

The first build downloads CPython, pygame-ce and the loader into
`build/runtime-cache/`. Each file must match its SHA-256 in
`tools/web_runtime.lock`. If an upstream file changes, review the source,
version and license before updating the lock. Keep the Python ABI and pygbag
template in sync with the loader in `tools/web_runtime.py`.

Serve `build/web/` from a local HTTP server. The separate `web.zip` targets
itch.io, which detects gzip on `main.data`. Both builds load their runtime
from the game's own directory. The smoke test blocks external requests,
checks for redundant downloads, reloads a temporary save and verifies
music, mute and unmute in a disposable browser.

CI tests both archives and keeps them as artifacts. The manual itch.io workflow
defaults to `fast` (`web-fast.zip`). Select `standard` (`web.zip`) to restore the
original loader. See [Browser startup](docs/WEB_STARTUP.md) for compression,
retry tests and optional standalone hosting.

### Playtesting

Desktop runs log hits, deaths and level outcomes locally to
`telemetry/events.jsonl` (nothing is sent anywhere; `SHADOW_MARIO_TELEMETRY=0`
turns it off). After a session:

```bash
python tools/playtest_report.py             # summary + per-level heatmaps in telemetry/report/
python tools/replay.py replays/<file>.json  # rewatch an attempt saved with F9
```

The test script and record sheet are in [docs/PLAYTEST.md](docs/PLAYTEST.md);
[docs/FEEL_AUDIT.md](docs/FEEL_AUDIT.md) records what was measured and changed,
and [docs/ASSETS.md](docs/ASSETS.md) where each asset came from.

## Troubleshooting

- Pygame display init errors:
  - Ensure a valid desktop/SDL environment is available.
- No sound:
  - Check OS mixer/device settings and `Settings` scene mute/volume values.
- Where is my save?
  - macOS `~/Library/Application Support/ShadowMario/save.json`, Windows `%APPDATA%\ShadowMario\save.json`, Linux `~/.local/share/shadow-mario/save.json`; set `SHADOW_MARIO_DATA_DIR` to use another folder. In the browser it is in `localStorage` (key `shadowmario/save.json`).
  - A `save.json` from before October 2026 (in the project folder) is copied there on first run and left in place.
- Damaged saves are backed up as `save.json.corrupt`, then `save.json.corrupt.1` and so on. The game keeps valid fields when possible.
- If the game cannot read or back up a save safely, changes last only for the session. Blocked or full browser storage also limits progress to the current page.

## Documentation

- Chinese version: [README_CN.md](README_CN.md)

## License

MIT. See [LICENSE](LICENSE).
