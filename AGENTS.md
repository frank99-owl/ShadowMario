# Working on Shadow Mario

Maintain the existing Python and Pygame platformer. Preserve the four levels,
controls, assets and game rules unless Frank explicitly requests a change.

## Local environments

- Desktop development uses Python 3.13 in `.venv`. The oldest CI test target
  is 3.11. Web packaging and smoke tests use Python 3.12 in `.venv-web`.
- On a fresh checkout, use `uv venv --python 3.13 .venv`, then
  `uv pip install --python .venv/bin/python -r requirements.txt -r requirements-dev.txt`.
- Check the selected executable with `mise exec -- python -c "import sys; print(sys.executable)"`.
- `mise run web-setup` prepares the separate web environment. Install a
  missing test browser with `.venv-web/bin/python -m playwright install chromium-headless-shell`.

## Change boundaries

- Keep the fixed simulation step, seeded replay behavior and scene lifecycle
  intact. Keep per-player effects separate from cached sprite surfaces.
- For manual tests, use a clean copy with no legacy save file, a temporary
  `SHADOW_MARIO_DATA_DIR` and `SHADOW_MARIO_TELEMETRY=0`. Never read a real save.
- Preserve compatible fields, recoverable progress and existing backups.
  Never overwrite a save after a read or backup failure.
- Preserve assets, reference runs in `tests/replays/` and historical bundles.
  Never regenerate references just to accept a changed outcome.

## Validation

- Run `mise run check` for Ruff, byte compilation and pytest on Python 3.13.
  Run `mise run check-311` to exercise the other desktop CI target.
- For web changes, use `mise run web-build` then `mise run web-smoke`.
  Build in a clean copy if current outputs need preserving. The build replaces
  its staging and web outputs. Only a cold build downloads the locked runtime.
- Smoke tests must boot both loaders without external requests. Verify save
  recovery, music and mute controls. Keep packaging separate from publishing.
