# Shadow Mario browser startup

The build produces a standalone site and a compressed itch.io archive.
CI checks both the standard and compressed game archives. The manual itch.io
workflow publishes `fast` by default. Choose `standard` to publish `build/web.zip`
with the original loader. The standalone directory is never published by CI.

## Build and verify

Use a clean checkout with Python 3.12 and the normal web build prerequisites.
The desktop environment does not need the two compression libraries.

```sh
mise run web-build
mise exec -- uv run --no-project --python 3.12 --with-requirements requirements-standalone.txt python tools/build_standalone.py
mise exec -- .venv-web/bin/python tools/standalone_smoke.py --mbps 10 --latency 150 --runs 5
mise exec -- .venv-web/bin/python tools/standalone_smoke.py --mbps 10 --latency 150 --cpu 4 --runs 5
mise exec -- .venv-web/bin/python tools/standalone_smoke.py --check
mise exec -- .venv-web/bin/python tools/standalone_smoke.py --itch --check
```

The standard web build replaces staging and web outputs. To preserve them, skip
the first command and pass `--archive path/to/current/web.zip` to the builder.
The input must be a trusted project build matching `tools/web_runtime.lock`.
Browser checks require the Playwright Chromium headless shell. They do not
use an existing browser profile. Fault tests simulate a busy server, a corrupt
response, a truncated body, a stalled request, repeated failures and a 404.

The timer starts at navigation and ends when the title, 1024×768 canvas and
selected and unselected menu buttons are visible. Each sample uses a fresh
context. A network budget applies to the whole page. Test with a representative
device and traffic from players' regions before adopting a public target.

## Direct hosting

Serve only `build/standalone/`. With Caddy installed, preview over loopback.

```sh
mise exec -- sh -c 'cd build/standalone && caddy run --config Caddyfile'
```

The default binds to `http://127.0.0.1:8080`. A public host needs HTTPS for
the browser's SHA-256 API. The loader uses inline and blob scripts and
WebAssembly. Check the target host's policy before deploying. Keep the game
in its own origin and do not publish the repository or the build cache.

Caddy negotiates precompressed Brotli and gzip files. The HTML revalidates
and the asset URLs include a content hash. Publish versioned assets before
the HTML. Keep previous assets available during a rollout. Verify that
requests for the original filenames receive the correct Content-Encoding,
Vary and cache headers. A basic file server that ignores the compressed
sidecars can send many times more data. Check transfer bytes in the browser.

For a CDN in front of Caddy, keep the origin on loopback behind the proxy
or configure its address and bind interface explicitly. Retain the original
encoding and cache variants by Accept-Encoding. Do not cache missing files
or rewrite asset failures to the HTML entry page.

## Existing itch.io audience

`build/web-fast.zip` ships Brotli data as ordinary `.bin` files. The itch.io
page embeds a pinned brotli-dec-wasm decoder. The builder checks its archive
digest and includes its MIT license. The browser checks the length and SHA-256
of each file before and after decompression. The standalone site continues
to use HTTP compression.

After publishing, start with fresh browser profiles. Check the actual bytes
transferred for the embed HTML and all seven binary responses, including
retries. Compare them with the previous release. Verify menu music, mute,
level sounds and saved settings. Record failures separately from timings.
The outer page, embedding and upstream network add time beyond this test.
A separate host gets separate browser storage. Existing itch.io saves cannot
be assumed to follow users to that host. Keep the existing entry point until
a supported save transfer has been tested.

## Performance and compatibility

- ZIP members in the game and pygame wheel are stored without per-file
  deflate. Whole-file Brotli compresses repeated samples across longer
  distances. Each member is compared to its original, including all WAVs.
- The pinned SDK's LZ4 container is decoded at build time. The unused SDK
  FreeSerif font is omitted and 364 other virtual files are checked after
  offset adjustment. The game uses its bundled FSO8BITR.TTF. The WebAssembly
  binary stays unchanged. Revisit the loader hooks, tables and checksums on
  any SDK update. Do not regenerate expected hashes just to pass a build.
- Download interpreter files first. Fetch the game and pygame in parallel
  while CPython initializes. Each asset has a size and
  SHA-256 check. The loader retries transient errors twice, with backoff,
  jitter and a seven-second inactivity timer. Progress resets the timer.
  A long Retry-After, a permanent failure or exhausted retries offers a
  manual retry. Successful downloads remain in memory until consumed.
- A failed transfer restarts that asset from byte zero. The bootstrap cannot
  retry an HTML request that never reached the browser. Neither bandwidth
  shortfalls nor long server delays can be hidden by retry logic.

See [Caddy file server](https://caddyserver.com/docs/caddyfile/directives/file_server),
[itch.io HTML upload compression](https://itch.io/docs/creators/html5#compression),
[origin and localStorage](https://developer.mozilla.org/en-US/docs/Web/API/Window/localStorage).
