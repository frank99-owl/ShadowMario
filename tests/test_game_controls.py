"""Interaction regressions through the real scenes, with isolated output paths."""

import asyncio
from types import SimpleNamespace

import pygame
import pytest

from shadow_mario import app
from shadow_mario.app_context import AppContext, hydrate_audio_settings
from shadow_mario.audio import AudioManager
from shadow_mario.config import GameConfig
from shadow_mario.runtime_config import get_runtime_config
from shadow_mario.save import SaveManager, default_data
from shadow_mario.scenes import GameScene, MenuScene, SceneManager, SettingsScene, game_scene
from shadow_mario.simulation import Replay
from shadow_mario.storage import FileStore


@pytest.fixture
def context(tmp_path, monkeypatch):
    monkeypatch.setattr(game_scene, "OUTPUT_ROOT", tmp_path)
    monkeypatch.setattr(AudioManager, "_instance", None)
    save = SaveManager(FileStore(tmp_path))
    audio = AudioManager()
    hydrate_audio_settings(save, audio)
    return AppContext(GameConfig(), save, audio, get_runtime_config())


def _keys(*keys):
    return [pygame.event.Event(pygame.KEYDOWN, key=key) for key in keys]


def test_replay_and_screenshot_are_only_written_once_on_request(context, tmp_path):
    scene = GameScene(context)
    scene.on_enter({"level": 1})
    scene.update(0.5)
    screen = pygame.Surface((1024, 768))
    scene.handle_events(_keys(pygame.K_F9))
    (path,) = (tmp_path / "replays").glob("*.json")
    assert Replay.load(path).tick_count == scene._runner.tick > 0
    scene.update(2.1)  # overshoot the notice timer
    scene.draw(screen)
    assert not (tmp_path / "screenshots").exists()

    scene.handle_events(_keys(pygame.K_F12))
    scene.draw(screen)
    (shot,) = (tmp_path / "screenshots").glob("*.png")
    assert pygame.image.load(shot).get_size() == screen.get_size()
    scene.update(2.1)
    scene.draw(screen)
    assert list((tmp_path / "screenshots").glob("*.png")) == [shot]


def test_unwritable_output_does_not_block_play_or_claim_success(context, tmp_path, monkeypatch):
    blocker = tmp_path / "file"
    blocker.touch()
    monkeypatch.setattr(game_scene, "OUTPUT_ROOT", blocker)
    scene = GameScene(context)
    scene.on_enter({"level": 2})
    scene.update(0.5)
    scene.handle_events(_keys(pygame.K_F9))
    assert "Could not save" in scene._notify_text
    scene.handle_events(_keys(pygame.K_F12))
    scene.draw(pygame.Surface((1024, 768)))
    assert "Could not save" in scene._notify_text


@pytest.mark.parametrize("mouse", [False, True])
def test_mute_and_reset_survive_reopening_settings(context, mouse):
    scene = SettingsScene(context)
    scene.on_enter()
    scene.handle_events(_keys(pygame.K_LEFT))
    if mouse:
        scene.handle_events([pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=scene._mute_rect.center)])
    else:
        scene.handle_events(_keys(pygame.K_DOWN, pygame.K_DOWN, pygame.K_DOWN, pygame.K_RETURN))
    saved = SaveManager(context.save.store).get_audio_settings()
    assert saved["muted"] and saved["master_volume"] < 1
    scene.handle_events(_keys(pygame.K_DOWN, pygame.K_RETURN))
    assert SaveManager(context.save.store).get_audio_settings() == default_data()["audio_settings"]
    assert not context.audio.is_muted() and scene._master_slider.value == 1


def test_settings_return_to_the_menu_or_the_same_paused_attempt(context, monkeypatch):
    manager = SceneManager(pygame.Surface((1024, 768)), context)
    monkeypatch.setattr(app, "build_app_context", lambda: context)
    monkeypatch.setattr(app, "SceneManager", lambda screen, ctx: manager)
    monkeypatch.setattr(pygame.time, "Clock", lambda: SimpleNamespace(tick=lambda fps: 500))
    monkeypatch.setattr(pygame, "quit", lambda: None)

    def events():
        yield _keys(pygame.K_DOWN, pygame.K_DOWN, pygame.K_RETURN)
        assert isinstance(manager.current_scene(), SettingsScene)
        yield _keys(pygame.K_ESCAPE)
        assert isinstance(manager.current_scene(), MenuScene)
        yield _keys(pygame.K_3)
        for _ in range(6):  # loading screen and fade-in
            yield []
        game = manager.current_scene()
        assert isinstance(game, GameScene) and game._level_number == 3
        runner, tick = game._runner, game._runner.tick
        assert tick > 0
        yield _keys(pygame.K_ESCAPE)
        # Queued keys after a selection must not undo or reroute the transition.
        yield _keys(pygame.K_DOWN, pygame.K_DOWN, pygame.K_RETURN, pygame.K_ESCAPE)
        assert isinstance(manager.current_scene(), SettingsScene)
        yield _keys(*([pygame.K_DOWN] * 5), pygame.K_RETURN, pygame.K_ESCAPE)
        assert manager.current_scene() is game and game._paused and game._attempt_open
        assert game._runner is runner and runner.tick == tick
        yield _keys(pygame.K_ESCAPE)
        assert not game._paused and runner.tick > tick
        yield _keys(pygame.K_ESCAPE)
        yield _keys(pygame.K_DOWN, pygame.K_DOWN, pygame.K_RETURN)
        assert isinstance(manager.current_scene(), SettingsScene)
        yield [pygame.event.Event(pygame.QUIT)]
        assert not game._attempt_open

    sequence = events()
    monkeypatch.setattr(pygame.event, "get", lambda: next(sequence))
    assert asyncio.run(app.run_game()) == 0
    assert next(sequence, None) is None
