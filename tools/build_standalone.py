"""Package a direct-play site from an existing web.zip, without changing itch.io."""

import argparse
import base64
import tarfile
import gzip
import hashlib
import io
import json
import re
import shutil
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from zipfile import ZIP_STORED, ZipFile

import brotli
import lz4.block

from web_runtime import CACHE, ROOT, entries, fetch, replace_once

OUT = ROOT / "build" / "standalone"
PY = "runtime/0.9.3/cpython312/"


def stored_zip(data):
    """Expose repeated PCM to Brotli. Keep every member's name and bytes intact."""
    out = io.BytesIO()
    with ZipFile(io.BytesIO(data)) as src, ZipFile(out, "w", ZIP_STORED) as dst:
        for item in src.infolist():
            # Rebuilding an unchanged game should not invalidate its cache key.
            item.date_time = (1980, 1, 1, 0, 0, 0)
            dst.writestr(item, src.read(item), compress_type=ZIP_STORED)
    with ZipFile(out) as check, ZipFile(io.BytesIO(data)) as src:
        if check.namelist() != src.namelist() or any(
            check.read(n) != src.read(n) for n in src.namelist()
        ):
            raise ValueError("Archive content changed")
    return out.getvalue()


def unpack_stdlib(js, data):
    """Use Emscripten's raw block path so Brotli can see across 2 KiB chunks."""
    begin = js.index("var compressedData={data:null,cachedOffset:")
    end = js.index('compressedData["data"]=byteArray;', begin)
    header = js[begin:end]

    def table(key):
        numbers = re.search(key + r":(\[[0-9,e+]+\])", header)
        if not numbers:
            raise ValueError("Review Emscripten block metadata")
        return [int(n) for n in json.loads(numbers[1])]

    chunks = []
    for offset, size, encoded in zip(
        table("offsets"), table("sizes"), table("successes"), strict=True
    ):
        part = data[offset : offset + size]
        chunks.append(
            lz4.block.decompress(part, uncompressed_size=2048) if encoded else part
        )
    raw = b"".join(chunks)
    if (
        any(len(c) != 2048 for c in chunks[:-1])
        or hashlib.sha256(raw).hexdigest()
        != "c0eaa48cd5f44fe06d433989d5308df7b299421f2908c3cc9ea9ee8eaeff6ee4"
    ):
        raise ValueError("Unexpected CPython 3.12 file layout")
    # This particular SDK includes an unused FreeSerif copy. All game fonts
    # come from res/FSO8BITR.TTF. Retain pygame's default freesansbold as well.
    first, last = 811656, 4115244
    font = (
        '{filename:"/data/data/org.python/assets/site-packages/pygame/FreeSerif.ttf",'
        "start:811656,end:4115244},"
    )
    js = replace_once(js, font, "")
    trimmed = raw[:first] + raw[last:]

    def rebase(match):
        a, b = (int(float(v)) for v in match.groups())
        shift = last - first if a >= last else 0
        if trimmed[a - shift : b - shift] != raw[a:b]:
            raise ValueError("Unexpected file boundaries in CPython runtime")
        return f"start:{a - shift},end:{b - shift}"

    js, count = re.subn(r"start:([0-9.e+]+),end:([0-9.e+]+)", rebase, js)
    if count != 364:
        raise ValueError("Unexpected runtime file table")
    raw = trimmed
    plain = (
        "var compressedData={data:null,cachedOffset:0,cachedIndexes:[],cachedChunks:[],"
        f"offsets:Array.from({{length:{(len(raw) + 2047) // 2048}}},(_,i)=>i*2048),"
        "sizes:[],successes:[]};"
    )
    js = replace_once(
        js[:begin] + plain + js[end:],
        f"remote_package_size:{len(data)}",
        f"remote_package_size:{len(raw)}",
    )
    return js.encode(), raw


def encode(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    compressed = Path(str(path) + ".br")
    fallback = Path(str(path) + ".gz")
    if (
        path.is_file()
        and compressed.is_file()
        and fallback.is_file()
        and path.read_bytes() == data
    ):
        if (
            brotli.decompress(compressed.read_bytes()) == data
            and gzip.decompress(fallback.read_bytes()) == data
        ):
            return
    path.write_bytes(data)
    encoded = brotli.compress(data, quality=11)
    if brotli.decompress(encoded) != data:
        raise ValueError(f"Brotli verification failed: {path.name}")
    compressed.write_bytes(encoded)
    fallback.write_bytes(gzip.compress(data, compresslevel=9, mtime=0))
    print(f"{path.name:55} {len(data):>9} -> {len(encoded):>8}")


def decoder_files():
    """Fetch the pinned MIT-licensed decoder at build time, without npm install scripts."""
    name = "brotli-dec-wasm-2.3.2.tgz"
    url = "https://registry.npmjs.org/brotli-dec-wasm/-/" + name
    digest = "5006ea904407e2f44ad6616100de196c39af591b772f764ba66fdd720b5d2ab5"
    fetch((digest, name, url))
    with tarfile.open(CACHE / name, "r:gz") as package:
        decoder = {}
        for key, filename in (
            ("js", "brotli_dec_wasm.js"),
            ("wasm", "brotli_dec_wasm_bg.wasm"),
        ):
            blob = package.extractfile("package/pkg/" + filename).read()
            decoder[key] = base64.b64encode(blob).decode("ascii")
        license_text = package.extractfile("package/LICENSE-MIT.txt").read()
    return decoder, url.encode() + b"\n" + license_text


def make_html(html, loader, spec, decoder=None):
    # Keep the stock Python site block, but start downloads from our inline
    # module. Make a failed resource retryable before the interpreter starts.
    html = html[html.index('<script src="./runtime/0.9.3/pythons.js"') :]
    html = replace_once(
        html,
        'src="./runtime/0.9.3/pythons.js" type=module',
        'type="text/plain" data-src="./runtime/0.9.3/pythons.js"',
    )
    loader = replace_once(
        loader,
        "(script.type == 'module') && (script.src.search(module_name) >= 0)",
        'script.id === "site"',
    )
    loader = replace_once(
        loader,
        "url : script.src,",
        "url : new URL(script.dataset.src, location.href).href,",
    )
    loader = replace_once(
        loader, "jsimport(config.executable)", "await startRuntime(vm, jsimport)"
    )
    # Only this module's fetch binding sees our preloaded files.
    bootstrap = Path(__file__).with_name("standalone.js").read_text()
    bootstrap = replace_once(bootstrap, "/*DECODER*/", json.dumps(decoder))
    code = (
        "const {fetch, startRuntime} = (() => {\n"
        + bootstrap.replace("/*ASSETS*/", json.dumps(spec))
        + "\nreturn {fetch, startRuntime};\n})();\n"
        + loader
    )
    if "</script" in code.lower():
        raise ValueError("Unexpected closing script tag")
    return (
        '<html lang="en-us"><meta charset="utf-8"><script type="module">\n'
        + code
        + "\n</script>\n"
        + html
    ).encode()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, default=ROOT / "build/web.zip")
    args = parser.parse_args()
    with ZipFile(args.archive) as archive:
        files = {n: archive.read(n) for n in archive.namelist()}
    if "runtime/0.9.3/pythons.js" not in files:
        parser.error(
            "Expected a current web.zip with a pinned runtime. Run mise run web-build in a clean copy."
        )
    if any(Path(n).is_absolute() or ".." in Path(n).parts for n in files):
        raise ValueError("Unsafe member in web archive")
    data = PY + "main.data"
    js = PY + "main.js"
    files[data] = gzip.decompress(files[data])
    for digest, name, _ in entries():
        if name.endswith(".tmpl"):
            continue
        key = "favicon.png" if name.endswith("favicon.png") else "runtime/" + name
        if hashlib.sha256(files[key]).hexdigest() != digest:
            raise ValueError(f"Unexpected runtime file {key}")
    files[js], files[data] = unpack_stdlib(files[js].decode(), files[data])
    for key in files:
        if key.endswith((".apk", ".whl")):
            files[key] = stored_zip(files[key])
    html = files.pop("index.html").decode()
    loader = files.pop("runtime/0.9.3/pythons.js").decode()
    sources = "runtime/licenses/sources.txt"
    files[sources] = files[sources].replace(
        b"The pygame-ce wheel is shipped unmodified and separately replaceable.",
        b"Wheel members are unchanged. The ZIP container is repacked for HTTP compression.",
    ) + (
        b"\nStandalone build: local loader hooks, raw CPython data blocks, unused "
        b"SDK FreeSerif omitted. The original game font and WAV files are intact.\n"
    )
    spec = {}
    with ThreadPoolExecutor(max_workers=3) as pool:
        jobs = []
        for name, blob in files.items():
            if name.startswith("runtime/licenses/") or name == "favicon.png":
                target = OUT / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(blob)
                continue
            digest = hashlib.sha256(blob).hexdigest()
            url = f"assets/{digest[:20]}/{name.rsplit('/', 1)[-1]}"
            spec[name] = [url, digest, len(blob)]
            jobs.append(pool.submit(encode, OUT / url, blob))
        for job in jobs:
            job.result()
    encode(OUT / "index.html", make_html(html, loader, spec))
    shutil.copyfile(ROOT / "tools/Caddyfile", OUT / "Caddyfile")
    # Keep transport independent of edge decompression or codec negotiation.
    decoder, license_text = decoder_files()
    with ZipFile(OUT.parent / "web-fast.zip", "w", ZIP_STORED) as z:
        direct = {}
        for key, (url, digest, size) in spec.items():
            packed = (OUT / (url + ".br")).read_bytes()
            direct[key] = [
                url + ".bin",
                digest,
                size,
                len(packed),
                hashlib.sha256(packed).hexdigest(),
            ]
            z.writestr(url + ".bin", packed)
        for name in files:
            if name not in spec:
                z.write(OUT / name, name)
        z.writestr("runtime/licenses/BROTLI-DEC-WASM.txt", license_text)
        z.writestr("index.html", make_html(html, loader, direct, decoder))


if __name__ == "__main__":
    main()
