"""Serve only the standalone output on loopback and test cold boots and recovery."""

import argparse
from collections import Counter
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from threading import Thread
from time import monotonic, sleep
from zipfile import ZipFile

from playwright.sync_api import sync_playwright

from web_smoke import METER_JS, ROOT, check_audio, check_save_survives_reload

SITE = ROOT / "build" / "standalone"
# Verify an actual menu, including the highlighted button and inactive rows.
MENU = """()=>{const c=document.querySelector('canvas#canvas');
if (!c || c.width!==1024 || c.height!==768 || document.title!=='SHADOW MARIO') return false;
const g=document.createElement('canvas');g.width=1024;g.height=768;const x=g.getContext('2d');
x.drawImage(c,0,0);const a=x.getImageData(380,395,264,273).data;
let active=0,normal=0;for(let i=0;i<a.length;i+=4){
if(a[i]===60&&a[i+1]===60&&a[i+2]===100)active++;
if(a[i]===40&&a[i+1]===40&&a[i+2]===60)normal++;
}return active>5000 && normal>15000;}"""


class Server(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        path = Path(self.translate_path(self.path))
        if path.is_dir():
            path = path / "index.html"
        if not path.is_file() or not path.resolve().is_relative_to(
            Path(self.directory).resolve()
        ):
            return self.send_error(404)
        self.server.counts[path.name] += 1
        attempt = self.server.counts[path.name]
        fault = (
            self.server.fault
            if path.name.removesuffix(".br") == "shadowmario.apk"
            else None
        )
        if fault == "missing" and attempt == 1:
            return self.send_error(404)
        if (fault == "busy" and attempt == 1) or (
            fault == "exhausted" and attempt <= 3
        ):
            self.send_response(503)
            self.send_header("Retry-After", "1" if fault == "busy" else "0")
            self.end_headers()
            return
        if fault == "stall" and attempt == 1:
            sleep(9)
            return
        damaged = fault == "damage" and attempt == 1
        br = (
            "br" in self.headers.get("Accept-Encoding", "")
            and not damaged
            and Path(str(path) + ".br").is_file()
        )
        raw = Path(str(path) + ".br").read_bytes() if br else path.read_bytes()
        self.send_response(200)
        if br or path.suffix == ".br":
            self.send_header("Content-Encoding", "br")
        self.send_header("Content-Type", self.guess_type(str(path)))
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        if damaged:
            raw = bytes([raw[0] ^ 1]) + raw[1:]
        if fault == "cut" and attempt == 1:
            raw = raw[: len(raw) // 3]
        self.wfile.write(raw)


def boot(browser, server, fault, args):
    server.fault = fault
    server.counts = Counter()
    page = browser.new_page(viewport={"width": 1280, "height": 800})
    origin = f"http://127.0.0.1:{server.server_port}/"
    page.add_init_script(METER_JS)
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.on(
        "request",
        lambda r: (
            errors.append("external request")
            if r.url.startswith(("http:", "https:")) and not r.url.startswith(origin)
            else None
        ),
    )
    client = page.context.new_cdp_session(page)
    client.send("Network.enable")
    client.send("Emulation.setCPUThrottlingRate", {"rate": args.cpu})
    client.send("Network.setBlockedURLs", {"urls": ["https://*"]})
    client.send(
        "Network.emulateNetworkConditions",
        {
            "offline": False,
            "latency": args.latency,
            "downloadThroughput": args.mbps * 125000,
            "uploadThroughput": 1250000,
        },
    )
    start = monotonic()
    try:
        page.goto(origin, wait_until="domcontentloaded")
        page.mouse.click(640, 270)
        manual = fault in {"missing", "exhausted"}
        if manual:
            page.locator("#infobox button").click(timeout=45000)
        page.wait_for_function(MENU, timeout=45000)
        elapsed = monotonic() - start
        counts = server.counts.copy()
        expected = 4 if fault == "exhausted" else 2 if fault else 1
        assert (
            counts.pop("shadowmario.apk.br" if args.itch else "shadowmario.apk")
            == expected
        )
        assert max(counts.values()) == 1, counts
        print(
            f"{fault or 'clean'}: {elapsed:.2f}s, game requests: {expected}", flush=True
        )
        if args.check and not fault:
            page.wait_for_timeout(1100)
            failure = check_audio(page)
            if failure:
                raise RuntimeError(failure)
            page.reload(wait_until="load")
            page.mouse.click(640, 270)
            page.wait_for_function(MENU, timeout=45000)
            page.wait_for_timeout(1100)
            failure = check_save_survives_reload(page, 45)
            if failure:
                raise RuntimeError(failure)
            print("music, mute, unmute and save recovery OK")
        assert not errors, errors
        return elapsed
    finally:
        page.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mbps", type=float, default=10)
    parser.add_argument("--latency", type=int, default=150)
    parser.add_argument(
        "--cpu", type=float, default=1, help="Chromium CPU slowdown factor"
    )
    parser.add_argument("--runs", type=int, default=1)
    parser.add_argument(
        "--check", action="store_true", help="Include audio, save and failed downloads"
    )
    parser.add_argument(
        "--itch",
        action="store_true",
        help="Simulate itch.io Brotli headers on web-fast.zip",
    )
    args = parser.parse_args()
    if args.cpu < 1:
        parser.error("CPU slowdown must be at least 1")
    if args.runs < 1 or args.latency < 0 or args.mbps <= 0:
        parser.error(
            "Expected positive bandwidth and run count, and nonnegative latency"
        )
    if not (SITE / "index.html").exists():
        parser.error("Build the standalone site first")
    with TemporaryDirectory() as temp:
        site = SITE
        if args.itch:
            site = Path(temp)
            with ZipFile(SITE.parent / "web-fast.zip") as archive:
                archive.extractall(site)
        run_tests(args, site)


def run_tests(args, site):
    with ThreadingHTTPServer(
        ("127.0.0.1", 0), partial(Server, directory=site)
    ) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        try:
            with sync_playwright() as pw:
                browser = pw.chromium.launch(args=["--mute-audio"])
                runs = [boot(browser, server, None, args) for _ in range(args.runs)]
                print(
                    f"Median {median(runs):.2f}s, worst {max(runs):.2f}s, under 10s {sum(t < 10 for t in runs)}/{len(runs)}"
                )
                if args.check:
                    for fault in (
                        "busy",
                        "damage",
                        "cut",
                        "stall",
                        "exhausted",
                        "missing",
                    ):
                        boot(browser, server, fault, args)
                browser.close()
        finally:
            server.shutdown()


if __name__ == "__main__":
    main()
