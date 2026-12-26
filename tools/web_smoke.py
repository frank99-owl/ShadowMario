"""Boot the built browser bundle in headless Chromium and fail on a broken start.

    tools/build_web.sh && python tools/web_smoke.py

Two checks, each must reach the game's menu:

- `build/web` as built (the page unpacks `shadowmario.tar.gz`), and
- `build/web.zip`, the upload that unpacks `shadowmario.apk`. Serve its
  unmodified page locally with itch.io's gzip handling.

The first check also proves the save survives a reload: it changes a setting
(the game saves on change) and requires the save in localStorage, then plants
a coin total in that save, reloads, and requires the menu to show it.

Both run on loopback. Block external requests and check that large files
download once per cold start, with the runtime and game fetched in parallel.
"""

from __future__ import annotations

import argparse
import functools
import http.server
import io
import json
import sys
import tempfile
import threading
import time
import zipfile
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
SAVE_KEY = "shadowmario/save.json"
# Observe the game's output inside this disposable tab. No system audio is
# recorded. An analyser on a side branch leaves the original graph intact.
METER_JS = """(() => {
    const meters = [];
    const connect = AudioNode.prototype.connect;
    AudioNode.prototype.connect = function (...args) {
        const result = connect.apply(this, args);
        if (args[0] === this.context.destination) {
            const meter = this.context.createAnalyser();
            connect.call(this, meter);
            meters.push(meter);
        }
        return result;
    };
    window.gameHasAudio = () => meters.some(meter => {
        const data = new Float32Array(meter.fftSize);
        meter.getFloatTimeDomainData(data);
        return data.some(v => Math.abs(v) > 0.0001);
    });
})()"""
# The menu draws "COINS: n" in this yellow, bottom left, only when the save has coins.
COINS_YELLOW_JS = """() => { const c = document.querySelector('canvas#canvas');
    const g = document.createElement('canvas'); g.width = c.width; g.height = c.height;
    const x = g.getContext('2d'); x.drawImage(c, 0, 0);
    const d = x.getImageData(0, 690, 330, 78).data; let n = 0;
    for (let i = 0; i < d.length; i += 4)
        if (d[i] > 230 && d[i + 1] > 190 && d[i + 1] < 235 && d[i + 2] < 60) n++;
    return n; }"""


class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    def end_headers(self):
        path = Path(self.translate_path(self.path))
        if path.name == "main.data" and path.is_file():
            with path.open("rb") as stream:
                if stream.read(2) == b"\x1f\x8b":
                    self.send_header("Content-Encoding", "gzip")
        super().end_headers()

    def log_message(self, format, *args):
        pass


def serve(directory: Path) -> tuple[http.server.ThreadingHTTPServer, int]:
    handler = functools.partial(_QuietHandler, directory=str(directory))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, server.server_address[1]


def unpack_as_itch(archive: Path, target: Path) -> None:
    """Verify audio and unpack the same zip served to visitors."""
    with zipfile.ZipFile(archive) as zf:
        # The menu can boot silently when the packer rewrites only the audio
        # paths. Check the actual nested upload before starting a browser.
        with zipfile.ZipFile(io.BytesIO(zf.read("shadowmario.apk"))) as apk:
            sounds = sorted((ROOT / "res" / "sounds").glob("*.wav"))
            if not sounds:
                raise RuntimeError("Expected WAV files in res/sounds")
            for source in [ROOT / "shadow_mario" / "audio.py", *sounds]:
                name = "assets/" + source.relative_to(ROOT).as_posix()
                if name not in apk.namelist() or apk.read(name) != source.read_bytes():
                    raise RuntimeError(f"Audio file missing or changed in web build: {name}")
        zf.extractall(target)


def wait_for_menu(page, timeout: float) -> str | None:
    """Return a failure message, or None once the game's menu is up."""
    started = time.monotonic()
    # A fast cached boot can reach the menu before the old 3-second click.
    # Click above its buttons to allow Web Audio without selecting an item.
    page.mouse.click(640, 270)
    while time.monotonic() - started < timeout:
        size = page.evaluate("() => { const c = document.querySelector('canvas#canvas');"
                             " return c ? [c.width, c.height] : null; }")
        if size == [1024, 768] and page.title() == "SHADOW MARIO":
            page.wait_for_timeout(1500)  # let the menu render a few frames
            return None
        page.wait_for_timeout(500)
    return f"game did not reach its menu within {timeout:.0f}s"


def _press(page, key: str) -> None:
    page.keyboard.down(key)
    page.wait_for_timeout(80)
    page.keyboard.up(key)
    page.wait_for_timeout(150)


def check_audio(page) -> str | None:
    def signal():
        for _ in range(15):
            page.wait_for_timeout(100)
            if page.evaluate("window.gameHasAudio()"):
                return True
        return False

    if not signal():
        return "no menu music"
    for key in ("ArrowDown", "ArrowDown", "Enter"):
        _press(page, key)
    page.wait_for_timeout(900)
    for key in ("ArrowDown", "ArrowDown", "ArrowDown", "Enter"):
        _press(page, key)
    page.wait_for_timeout(500)
    if signal():
        return "mute did not silence music"
    _press(page, "Enter")
    if not signal():
        return "unmute did not restore music"
    return None


def check_save_survives_reload(page, timeout: float) -> str | None:
    # Menu order: START GAME, LEVEL SELECT, SETTINGS, QUIT.
    _press(page, "ArrowDown")
    _press(page, "ArrowDown")
    _press(page, "Enter")
    page.wait_for_timeout(1200)
    _press(page, "ArrowLeft")  # master volume 1.0 -> 0.95, saved on change
    page.wait_for_timeout(500)
    raw = page.evaluate("(k) => localStorage.getItem(k)", SAVE_KEY)
    if raw is None:
        return "changing a setting wrote no save to localStorage"
    data = json.loads(raw)
    volume = data.get("audio_settings", {}).get("master_volume")
    if not (isinstance(volume, (int, float)) and volume < 1.0):
        return f"the saved master volume is {volume!r}, expected below 1.0 after one step down"

    data["total_coins"] = 4242
    page.evaluate("([k, v]) => localStorage.setItem(k, v)", [SAVE_KEY, json.dumps(data)])
    page.reload(wait_until="load")
    failure = wait_for_menu(page, timeout)
    if failure:
        return "after reload: " + failure
    yellow = page.evaluate(COINS_YELLOW_JS)
    if yellow < 200:
        return f"a save planted in localStorage did not show on the menu after reload ({yellow} px)"
    return None


def boot(web_dir: Path, timeout: float, screenshot: Path,
         check_save: bool = False) -> tuple[str | None, float]:
    """Return (failure or None, seconds taken)."""
    server, port = serve(web_dir)
    started = time.monotonic()
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(args=["--mute-audio"])
            page = browser.new_page(viewport={"width": 1280, "height": 800})
            origin = f"http://127.0.0.1:{port}/"
            errors = []
            requests = []

            def local_only(route):
                url = route.request.url
                if not url.startswith(origin):
                    errors.append("unexpected external request: " + str(urlsplit(url).hostname))
                    route.abort()
                    return
                requests.append(urlsplit(url).path)
                route.continue_()

            def check_console(message):
                if "Traceback (most recent call last)" in message.text:
                    errors.append("Python traceback in console")

            page.route("**/*", local_only)
            if not check_save:
                page.add_init_script(METER_JS)
            page.on("console", check_console)
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            page.on("response", lambda r: errors.append(f"HTTP {r.status}: {urlsplit(r.url).path}")
                    if r.status >= 400 else None)
            started_load = time.monotonic()
            page.goto(origin, wait_until="load", timeout=timeout * 1000)
            failure = wait_for_menu(page, timeout)
            if not failure:
                print(f"  cold menu including render check: {time.monotonic() - started_load:.1f}s")
            for suffix in ("main.data", "main.wasm", ".whl", ".tar.gz" if check_save else ".apk"):
                count = sum(path.endswith(suffix) for path in requests)
                if count != 1:
                    errors.append(f"expected one request for {suffix}, saw {count}")
            if failure is None:
                failure = check_save_survives_reload(page, timeout) if check_save else check_audio(page)
            if errors:
                failure = "; ".join(dict.fromkeys(errors)) + (f"; {failure}" if failure else "")
            page.screenshot(path=str(screenshot))
            browser.close()
    finally:
        server.shutdown()
        server.server_close()
    return failure, time.monotonic() - started


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dir", default=str(ROOT / "build" / "web"),
                        help="built bundle folder (tar.gz loader); empty string skips it")
    parser.add_argument("--zip", default=str(ROOT / "build" / "web.zip"),
                        help="itch.io archive (.apk loader); empty string skips it")
    parser.add_argument("--timeout", type=float, default=60.0)
    parser.add_argument("--screenshot-dir", default=str(ROOT / "build"))
    args = parser.parse_args(argv)

    shots = Path(args.screenshot_dir)
    shots.mkdir(parents=True, exist_ok=True)
    checks: list[tuple[str, Path, bool]] = []
    with tempfile.TemporaryDirectory() as tmp:
        if args.dir:
            web_dir = Path(args.dir)
            if not (web_dir / "index.html").exists():
                print(f"no bundle at {web_dir}; run tools/build_web.sh first", file=sys.stderr)
                return 2
            checks.append(("web", web_dir, True))
        if args.zip:
            archive = Path(args.zip)
            if not archive.exists():
                print(f"no archive at {archive}; run tools/build_web.sh first", file=sys.stderr)
                return 2
            itch_dir = Path(tmp) / "itch"
            unpack_as_itch(archive, itch_dir)
            checks.append(("itch-zip", itch_dir, False))

        failed = False
        for name, directory, check_save in checks:
            screenshot = shots / f"web-smoke-{name}.png"
            failure, elapsed = boot(directory, args.timeout, screenshot, check_save)
            if failure:
                failed = True
                print(f"FAIL [{name}] after {elapsed:.1f}s: {failure}", file=sys.stderr)
            else:
                what = "menu reached, save survived a reload" if check_save else "menu music, mute and unmute"
                print(f"ok [{name}]: {what} in {elapsed:.1f}s; screenshot {screenshot}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
