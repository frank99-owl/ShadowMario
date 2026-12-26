// Standalone bootstrap, embedded into the pygbag module by build_standalone.py.
// Keep the page's native fetch and the user's saved settings untouched.
const assets = new Map(Object.entries(/*ASSETS*/).map(([name, entry]) =>
    [new URL(name, location.href).href, entry]));
const pending = new Map();
const delay = ms => new Promise(resolve => setTimeout(resolve, ms));

// itch.io may serve decoded .br responses. Only that target carries a
// local decoder and transports packed bytes as ordinary binary assets.
const decoder = /*DECODER*/;
let decoderReady;
async function unpack(bytes) {
    if (!decoderReady) {
        decoderReady = (async () => {
            const binary = value => Uint8Array.from(atob(value), c => c.charCodeAt(0));
            const source = URL.createObjectURL(new Blob([binary(decoder.js)], {type: "text/javascript"}));
            try {
                const api = await import(source);
                await api.default({module_or_path: binary(decoder.wasm)});
                return api.decompress;
            } finally {
                URL.revokeObjectURL(source);
            }
        })().catch(error => {
            decoderReady = undefined;
            throw error;
        });
    }
    return (await decoderReady)(bytes);
}

async function verify(bytes, digest) {
    const hash = new Uint8Array(await crypto.subtle.digest("SHA-256", bytes));
    if (Array.from(hash, x => x.toString(16).padStart(2, "0")).join("") !== digest)
        throw Error("Unexpected file content");
}

async function download([path, digest, size, packedSize, packedHash]) {
    for (let attempt = 0; attempt < 3; attempt++) {
        const cancel = new AbortController();
        let timer;
        // A slow connection that is still making progress should not restart.
        function watch() {
            clearTimeout(timer);
            timer = setTimeout(() => cancel.abort(), 7000);
        }
        let retryAfter = 0;
        let retryable = true;
        try {
            watch();
            const reply = await window.fetch(path, {
                signal: cancel.signal, credentials: "omit",
                cache: attempt ? "reload" : "default"
            });
            if (!reply.ok) {
                retryable = [408, 429, 500, 502, 503, 504].includes(reply.status);
                const header = reply.headers.get("Retry-After");
                if (header) {
                    retryAfter = /^\d+$/.test(header) ? Number(header) * 1000 :
                        Math.max(0, Date.parse(header) - Date.now()) || 0;
                    if (retryAfter > 30000) retryable = false;
                }
                throw Error("HTTP " + reply.status);
            }
            const reader = reply.body.getReader();
            const bytes = new Uint8Array(packedSize ?? size);
            let offset = 0;
            watch();
            while (true) {
                const {done, value} = await reader.read();
                if (done) break;
                bytes.set(value, offset);
                offset += value.length;
                watch();
            }
            clearTimeout(timer);
            if (offset !== bytes.length) throw Error("Incomplete file");
            if (packedHash) await verify(bytes, packedHash);
            const decoded = packedHash ? await unpack(bytes) : bytes;
            if (decoded.length !== size) throw Error("Wrong decoded length");
            await verify(decoded, digest);
            return decoded;
        } catch (error) {
            clearTimeout(timer);
            cancel.abort();
            if (!retryable || attempt === 2) throw error;
            await delay(Math.max(retryAfter, 250 * 2 ** attempt + Math.random() * 125));
        }
    }
}

function prime(urls) {
    for (const url of urls) {
        pending.set(url, download(assets.get(url)).catch(() => null));
    }
}
const packages = [...assets.keys()].filter(url => /\.(apk|whl)$/.test(url));
prime([...assets.keys()].filter(url => !packages.includes(url)));

async function ready(urls) {
    while (true) {
        const results = await Promise.all(urls.map(url => pending.get(url)));
        const missing = urls.filter((url, i) => !results[i]);
        if (!missing.length) return;
        await new Promise(resolve => {
            const message = document.getElementById("infobox");
            const retry = document.createElement("button");
            retry.textContent = "Retry";
            retry.onclick = () => {
                message.textContent = "Loading, please wait ...";
                resolve();
            };
            message.replaceChildren("Game download interrupted. ", retry);
            retry.focus();
        });
        prime(missing);
    }
}

async function fetch(input, options) {
    const url = new URL(input, location.href);
    url.hash = "";
    if (!pending.has(url.href)) return window.fetch(input, options);
    await ready([url.href]);
    const response = await pending.get(url.href);
    pending.delete(url.href);
    return new Response(response);
}

async function startRuntime(runtime, loadScript) {
    await ready([...pending.keys()]);
    // Package reads happen late in CPython startup. Overlap them with
    // interpreter initialization instead of competing with the WASM download.
    prime(packages);
    const take = name => {
        const url = new URL(name, runtime.config.cdn).href;
        const item = pending.get(url);
        pending.delete(url);
        return item;
    };
    runtime.wasmBinary = await take("cpython312/main.wasm");
    const data = await take("cpython312/main.data");
    runtime.getPreloadedPackage = () => {
        delete runtime.getPreloadedPackage;
        return data.buffer;
    };
    const js = await take("cpython312/main.js");
    const source = URL.createObjectURL(new Blob([js], {type: "text/javascript"}));
    loadScript(source);
    const script = document.querySelector('script[src="' + source + '"]');
    script.addEventListener("load", () => URL.revokeObjectURL(source), {once: true});
}
