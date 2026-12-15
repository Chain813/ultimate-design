"""Offline contract for the actual authenticated download endpoint."""
import base64
import hashlib
import json
import os
from pathlib import Path

from fastapi.testclient import TestClient
import pytest
import requests

from desktop.backend.main import create_app

PATH = "/api/v1/gis-catalog/download/teaching-elevation"
GITHUB = "https://github.com/Chain813/ultimate-design-gis-data/releases/download/edu-dem-changchun-v1/UltimateDESIGN-Changchun-Teaching-Elevation-v1.zip"
RELAY = "https://www.jiyan.ink/ud-data/v1/changchun-elevation-v1.zip"
DIGEST = "45948080b75c129fcc5a082cd09fed92f491ca3c8c2d88646bcea751ce0c1b2f"
SIZE = 378897


class Reply:
    def __init__(self, payload=b"", status=200, **headers):
        self.status_code = status
        self.headers = headers
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def iter_content(self, chunk_size):
        for i in range(0, len(self.payload), chunk_size):
            yield self.payload[i:i + chunk_size]


@pytest.fixture
def download(monkeypatch):
    monkeypatch.setenv("UD_SESSION_TOKEN", "test-session")
    monkeypatch.delenv("UD_TEACHING_DEM_RELAY", raising=False)
    client = TestClient(create_app())
    calls = []
    responses = []

    def get(url, *, headers, **kwargs):
        assert kwargs["allow_redirects"] is False and kwargs["stream"] is True
        assert headers["Accept-Encoding"] == "identity"
        assert "test-session" not in str(headers)
        calls.append((url, headers.get("Range")))
        reply = responses.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr(requests, "get", get)
    assert client.post(PATH).status_code == 401
    assert not calls

    def run(*replies, enabled=False):
        if enabled:
            monkeypatch.setenv("UD_TEACHING_DEM_RELAY", "1")
        responses.extend(replies)
        response = client.post(PATH, headers={"X-UD-Token": "test-session"},
                               json={"url": "https://example.invalid", "relay": True})
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        events = [json.loads(s[6:]) for s in response.text.splitlines() if s.startswith("data: ")]
        return events, calls

    yield run
    client.close()


@pytest.fixture
def data(monkeypatch):
    from desktop.backend import teaching_elevation as dem
    assert dem.SHA256 == DIGEST and dem.SIZE == SIZE
    archive = os.getenv("UD_TEACHING_TEST_ZIP")
    if archive:
        payload = Path(archive).read_bytes()
        assert len(payload) == SIZE and hashlib.sha256(payload).hexdigest() == DIGEST
    else:
        payload = bytes(range(256)) * (SIZE // 256) + bytes(range(SIZE % 256))
        monkeypatch.setattr(dem, "SHA256", hashlib.sha256(payload).hexdigest())
    return payload


def completed(events, data):
    assert [e["type"] for e in events].count("verified") == 1
    assert events[-1]["type"] == "verified"
    assert base64.b64decode(events[-1]["zip"], validate=True) == data
    assert all("zip" not in e for e in events[:-1])


def test_default_no_relay(download):
    events, calls = download(requests.Timeout("hidden network detail"))
    assert calls == [(GITHUB, None)]
    assert events[-1]["type"] == "error" and "手动" in events[-1]["message"]
    assert "hidden" not in str(events)


@pytest.mark.parametrize("suffix", ["", "-123abc"])
def test_direct_redirect(download, data, suffix):
    location = f"https://release-assets.githubusercontent.com/github-production-release-asset{suffix}/123/test-id?temporary=hidden"
    events, calls = download(Reply(status=302, Location=location), Reply(data), enabled=True)
    completed(events, data)
    assert calls == [(GITHUB, None), (location, None)]
    assert "hidden" not in str(events)


def test_partial_direct_resume(download, data):
    offset = 65536
    part = Reply(data[offset:], 206, **{"Content-Range": f"bytes {offset}-{SIZE-1}/{SIZE}"})
    events, calls = download(Reply(data[:offset]), part, enabled=True)
    completed(events, data)
    assert calls == [(GITHUB, None), (RELAY, f"bytes={offset}-")]
    assert any(e.get("source") == "relay" and e["received"] == offset for e in events)


def test_direct_resume_without_relay(download, data):
    part = Reply(data[256:], 206, **{"Content-Range": f"bytes 256-{SIZE-1}/{SIZE}"})
    events, calls = download(Reply(data[:256]), part)
    completed(events, data)
    assert calls == [(GITHUB, None), (GITHUB, "bytes=256-")]


def test_transport_disconnect_continues_valid_prefix(download, data):
    class Broken(Reply):
        def iter_content(self, chunk_size):
            yield self.payload[:chunk_size]
            raise requests.ConnectionError("interrupted")

    part = Reply(data[16384:], 206, **{"Content-Range": f"bytes 16384-{SIZE-1}/{SIZE}"})
    events, calls = download(Broken(data), part, enabled=True)
    completed(events, data)
    assert calls == [(GITHUB, None), (RELAY, "bytes=16384-")]


def test_range_ignored_starts_over(download, data):
    events, calls = download(Reply(b"bad prefix"), Reply(data), enabled=True)
    completed(events, data)
    assert calls[-1] == (RELAY, "bytes=10-")


@pytest.mark.parametrize("location", [
    "https://example.invalid",
    "https://release-assets.githubusercontent.com/other",
    "https://release-assets.githubusercontent.com/github-production-release-asset/123/test-id#frag",
    "http://release-assets.githubusercontent.com/github-production-release-asset/123/test-id",
    "https://release-assets.githubusercontent.com:443/github-production-release-asset/123/test-id",
])
def test_refuse_unexpected_redirect(download, data, location):
    events, calls = download(Reply(status=302, Location=location), Reply(data), enabled=True)
    completed(events, data)
    assert calls == [(GITHUB, None), (RELAY, None)]


@pytest.mark.parametrize("wrong", [
    Reply(b"wrong", 206, **{"Content-Range": "bytes 13-378896/378897"}),
    Reply(b"wrong", 206, **{"Content-Range": "bytes 8-378896/999999"}),
    Reply(b"wrong", 206, **{"Content-Range": "bytes 8-12/378897"}),
    Reply(b"wrong", 206),
    Reply(status=416),
    Reply(b"oversized" * 50000),
    Reply(status=302, Location="https://example.invalid"),
])
def test_never_save_unverified(download, wrong):
    events, calls = download(Reply(b"original"), wrong, wrong, enabled=True)
    assert events[-1]["type"] == "error"
    assert all("zip" not in e for e in events)
    assert calls[1] == (RELAY, "bytes=8-")
    assert len(calls) <= 3 and all(url == RELAY for url, _ in calls[1:])


def test_wrong_hash_falls_back_clean(download, data):
    events, calls = download(Reply(bytes(SIZE)), Reply(data), enabled=True)
    completed(events, data)
    assert calls == [(GITHUB, None), (RELAY, None)]


def test_corrupt_prefix_is_not_kept(download, data):
    part = Reply(data[8:], 206, **{"Content-Range": f"bytes 8-{SIZE-1}/{SIZE}"})
    events, calls = download(Reply(b"badbytes"), part, Reply(data), enabled=True)
    completed(events, data)
    assert calls == [(GITHUB, None), (RELAY, "bytes=8-"), (RELAY, None)]


def test_fail_closed_on_checksum(download):
    events, calls = download(Reply(bytes(SIZE)))
    assert calls == [(GITHUB, None)]
    assert "校验" in events[-1]["message"] and events[-1]["type"] == "error"
    assert all("zip" not in e for e in events)
