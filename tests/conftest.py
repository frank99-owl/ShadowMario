"""Shared pytest fixtures."""

import os
import sys
from pathlib import Path

import pygame
import pytest


os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


@pytest.fixture(scope="session", autouse=True)
def _pygame_session(tmp_path_factory):
    # A fresh data folder alone would still import a real legacy save from
    # beside the code. Only migration tests opt in with an explicit file.
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("SHADOW_MARIO_DATA_DIR", str(tmp_path_factory.mktemp("saves")))
        patch.setenv("SHADOW_MARIO_TELEMETRY", "0")
        patch.setattr("shadow_mario.save.LEGACY_SAVE_PATH", None)
        pygame.init()
        pygame.display.set_mode((1, 1))
        yield
        pygame.quit()
