"""Build-time checks that do not require Playwright or a network connection."""

import gzip
import hashlib
from io import BytesIO
from unittest.mock import Mock

import pytest

from tools import web_runtime


def test_download_and_cache_are_verified(tmp_path, monkeypatch):
    monkeypatch.setattr(web_runtime, "CACHE", tmp_path)
    payload = b"expected runtime"
    entry = (hashlib.sha256(payload).hexdigest(), "runtime/main.wasm", "https://example.invalid/")
    response = BytesIO(gzip.compress(payload))
    response.headers = {"Content-Encoding": "gzip"}
    download = Mock(return_value=response)
    monkeypatch.setattr(web_runtime, "urlopen", download)

    web_runtime.fetch(entry)
    web_runtime.fetch(entry)
    download.assert_called_once()
    cached = tmp_path / entry[1]
    assert cached.read_bytes() == payload

    cached.write_bytes(b"broken cache")
    response = BytesIO(b"changed upstream")
    response.headers = {}
    download.return_value = response
    with pytest.raises(RuntimeError, match="Unexpected runtime/main.wasm"):
        web_runtime.fetch(entry)
    assert cached.read_bytes() == b"broken cache"


@pytest.mark.parametrize("template", ["missing hook", "hook() and hook()"])
def test_template_drift_stops_packaging(template):
    with pytest.raises(ValueError, match="template"):
        web_runtime.replace_once(template, "hook()", "loader()")
