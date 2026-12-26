"""Pin pygbag's browser dependencies at build time and ship them with the game."""

import gzip
import hashlib
import shutil
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from importlib.metadata import distribution
from pathlib import Path
from urllib.request import urlopen
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / "build" / "runtime-cache"
LOCK = ROOT / "tools" / "web_runtime.lock"
CDN = "https://pygame-web.github.io/cdn/0.9.3/"


def entries():
    for line in LOCK.read_text().splitlines():
        digest, name, url = line.split()
        yield digest, name, url


def fetch(entry):
    digest, name, url = entry
    path = CACHE / name
    if path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == digest:
        return
    for attempt in range(3):
        try:
            with urlopen(url, timeout=90) as response:
                data = response.read(32 * 1024 * 1024)
                if response.headers.get("Content-Encoding") == "gzip":
                    data = gzip.decompress(data)
            break
        except OSError:
            if attempt == 2:
                raise
            time.sleep(2 ** attempt)
    if hashlib.sha256(data).hexdigest() != digest:
        raise RuntimeError(f"Unexpected {name} from {url}. Review the runtime before updating the lock.")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def replace_once(text, old, new):
    if text.count(old) != 1:
        raise ValueError(f"Review the pygbag template, expected one occurrence of {old!r}")
    return text.replace(old, new)


def page(template, archive, wheel):
    # Pick the loader at build time, so even local tests boot the exact upload.
    template = replace_once(template, "if platform.window.location.host.find('.itch.zone')>0:",
                            f'if "{archive}".endswith(".apk"):')
    template = replace_once(template, 'data-os="vtx,snd,gui" async defer', 'data-os="snd,gui" defer')
    template = replace_once(template, f'<script src="{CDN}/browserfs.min.js"></script>', '')
    template = replace_once(template, f'src="{CDN}empty.html"', 'src="about:blank"')
    template = replace_once(template, f'cdn : "{CDN}"',
                            'cdn : new URL("./runtime/0.9.3/", location.href).href')
    template = template.replace(CDN, "./runtime/0.9.3/")
    links = [
        "runtime/0.9.3/cpython312/main.wasm",
        "runtime/0.9.3/cpython312/main.data",
        "runtime/0.9.3/cpythonrc.py",
        "runtime/index-0.9.3-cp312.json",
        f"runtime/{wheel}",
        archive,
    ]
    hints = "".join(f'<link rel="preload" as="fetch" crossorigin href="{url}">\n' for url in links)
    template = replace_once(template, '<script src="./runtime/0.9.3/pythons.js"',
                            hints + '<script src="./runtime/0.9.3/pythons.js"')
    # PYGPI is pygbag's package index override. Only the static files we
    # preloaded should use the matching request mode. Keep other fetches intact.
    hook = "async function custom_onload(debug_hidden) {"
    return replace_once(template, hook, hook + """
        const base = new URL("./runtime/", location.href)
        Module.PyConfig.orig_argv.push("PYGPI=" + base.href)
        const preloads = new Set(Array.from(document.querySelectorAll('link[as="fetch"]'), el => el.href))
        const open = window.cross_file
        window.cross_file = (url, store, flags) => {
            const asset = new URL(url, location.href)
            asset.hash = ""
            if (asset.origin === location.origin && preloads.has(asset.href)) {
                flags = {...flags, credentials: "same-origin"}
            }
            return open(url, store, flags)
        }
""")


def bundle(web):
    runtime = web / "runtime"
    files = []
    for digest, name, _ in entries():
        if name.endswith((".tmpl", "favicon.png")):
            continue
        source = CACHE / name
        if hashlib.sha256(source.read_bytes()).hexdigest() != digest:
            raise RuntimeError(f"Runtime cache changed: {name}")
        dest = runtime / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, dest)
        files.append(dest)
    pygbag = distribution("pygbag")
    license_path = next(f for f in pygbag.files if str(f).endswith("dist-info/licenses/LICENSE"))
    shutil.copyfile(pygbag.locate_file(license_path), runtime / "licenses/PYGBAG.txt")
    sources = """Shadow Mario Web runtime
CPython 3.12 and pygame-web browser builds: https://github.com/pygame-web/archives
Python WebAssembly build tools: https://github.com/pygame-web/python-wasm-sdk
pygbag 0.9.3: https://github.com/pygame-web/pygbag
pygame-ce 2.5.7 (LGPL-2.1-or-later): https://github.com/pygame-community/pygame-ce/tree/2.5.7
pygame-ce WebAssembly builds: https://github.com/pygame-web/pkg-porting-wasm
The pygame-ce wheel is shipped unmodified and separately replaceable.

SHA-256, relative file name and source URL:
"""
    (runtime / "licenses/sources.txt").write_text(sources + LOCK.read_text(), encoding="utf-8")
    files.extend([runtime / "licenses/PYGBAG.txt", runtime / "licenses/sources.txt"])
    wheel, = [p.relative_to(runtime).as_posix() for p in files if p.suffix == ".whl"]
    index = web / "index.html"
    template = index.read_text(encoding="utf-8")
    index.write_text(page(template, "shadowmario.tar.gz", wheel), encoding="utf-8")
    # itch.io recognizes gzip by magic bytes. It compresses JS and WASM
    # automatically but skips .data. Keep build/web/ usable on plain HTTP servers.
    with ZipFile(web.with_suffix(".zip"), "w", ZIP_DEFLATED) as z:
        z.writestr("index.html", page(template, "shadowmario.apk", wheel))
        for path in [web / "shadowmario.apk", web / "favicon.png", *files]:
            data = path.read_bytes()
            if path.name == "main.data":
                data = gzip.compress(data, compresslevel=6, mtime=0)
            z.writestr(path.relative_to(web).as_posix(), data)


if __name__ == "__main__":
    if sys.argv[1:] == ["fetch"]:
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(fetch, entries()))
    else:
        bundle(Path(sys.argv[1]))
