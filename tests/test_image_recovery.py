"""Retrieve Image must work with just process IDs, even without the original ComfyUI session."""
import asyncio
import json
import sys
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import aiohttp
import numpy as np
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from PIL import Image

from topaz_api import history, image

ONE = "1bb2813c-ff40-43e9-87c3-2375273eb101"
TWO = "c52fb7c2-1baf-4a8f-86bb-45536cd09856"
KEY = "local-test-key"
SECRET = "https://storage.example/secret?signature=PRIVATE"


@pytest.fixture(autouse=True)
def recovery(monkeypatch):
    monkeypatch.setenv("TOPAZ_API_KEY", KEY)
    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace(from_numpy=lambda a: a))
    monkeypatch.setattr(image.io, "NodeOutput", lambda *a, **kw: (*a, kw["ui"]))
    monkeypatch.setattr(image, "_interrupted", lambda: False)
    monkeypatch.setattr(image, "_recent", {})
    monkeypatch.setattr(image, "_submit", AsyncMock(side_effect=AssertionError("unexpected submission")))
    monkeypatch.setattr(image, "_cancel", AsyncMock(side_effect=AssertionError("unexpected cancellation")))
    yield
    assert not image._recent and not image._active
    image._submit.assert_not_awaited()
    image._cancel.assert_not_awaited()


def retrieve(ids=ONE):
    return asyncio.run(image.TopazRetrieveImage.execute(ids))


def test_recovers_in_pasted_order_after_restart_with_separate_storage_and_only_gets(monkeypatch):
    # Only one ID is in history. The other comes from a log on another machine.
    asyncio.run(history.record(KEY, "image", ONE, "Bloom 2", (40, 20), (1, 1)))
    calls, transfers = [], []
    progress = MagicMock()
    monkeypatch.setattr(image.comfy.utils, "ProgressBar", lambda count: progress)
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())
    monkeypatch.setattr(image, "_https", lambda url, what: url)

    async def storage(request):
        pid = request.match_info["pid"]
        assert request.method == "GET" and "X-API-Key" not in request.headers
        transfers.append(pid)
        if len(transfers) == 1:
            return web.Response(status=503)
        png = BytesIO()
        Image.new("RGB", (39, 20), (255 if pid == ONE else 0, 128, 1)).save(png, format="PNG")
        return web.Response(body=png.getvalue(), content_type="image/png")

    async def run():
        bucket = web.Application()
        bucket.router.add_get("/{pid}", storage)
        async with TestServer(bucket) as files:
            async def topaz(request):
                calls.append((request.method, request.path))
                assert request.headers["X-API-Key"] == KEY and not await request.read()
                pid = request.match_info["pid"]
                if request.match_info["action"] == "download":
                    return web.json_response({"download_url": str(files.make_url("/" + pid + "?sig=PRIVATE"))})
                if len(calls) == 1:
                    return web.Response(status=503)
                if len(calls) == 2:
                    return web.json_response(dict(status="Processing", progress=50, credits=123))
                return web.json_response(dict(process_id=pid, status="Completed", credits=2 if pid == ONE else None,
                                              options_json=SECRET))

            api = web.Application()
            api.router.add_route("*", "/{action}/{pid}", topaz)
            async with TestServer(api) as service:
                monkeypatch.setattr(image, "API", str(service.make_url("/")).rstrip("/"))
                return await image.TopazRetrieveImage.execute(f" {TWO}\r\n {ONE} ")

    pixels, report, metadata, ui = asyncio.run(run())
    data = json.loads(metadata)
    assert data["operation"] == "retrieve" and data["input"] is data["model"] is None
    assert data["credits"]["reported"] is None and data["credits"]["estimated_max"] is None
    assert data["items"][1] == dict(id=ONE, reused=True, model="Bloom 2", estimated_credits=1, reported_credits=2)
    assert "PRIVATE" not in metadata and KEY not in metadata
    assert calls == [("GET", f"/status/{TWO}")] * 3 + [("GET", f"/download/{TWO}")] * 2 + [
        ("GET", f"/status/{ONE}"), ("GET", f"/download/{ONE}")]
    assert transfers == [TWO, TWO, ONE]
    assert pixels.shape == (2, 20, 39, 3) and pixels.dtype == np.float32
    np.testing.assert_allclose(pixels[:, 0, 0], [[0, 128 / 255, 1 / 255], [1, 128 / 255, 1 / 255]])
    assert [c.args[0] for c in progress.update_absolute.call_args_list] == [50, 100, 200]
    assert "39×20" in report and "No new job" in report and "2 (1 unknown)" in report
    assert report.splitlines()[-2:] == [TWO, ONE] and ui["text"] == (report,)
    assert "PRIVATE" not in report and KEY not in report
    row, = history.entries(history.owner(KEY, "default"))
    assert (row["id"], row["status"], row["credits"], row["delivered_width"]) == (ONE, "complete", 2, 39)


@pytest.mark.parametrize("bad", [None, 42, "", " ", "abc/1", "id?foo", "../wrong", SECRET, f"{ONE},", f"{ONE}\n{TWO} !"])
def test_validates_every_id_before_key_or_network(monkeypatch, bad):
    monkeypatch.setattr(image, "api_key", lambda: pytest.fail("must validate first"))
    with pytest.raises(ValueError, match="process ID"):
        retrieve(bad)


@pytest.mark.parametrize("status,reason", [
    ({"status": "Failed", "message": SECRET}, "failed"),
    ({"status": "Cancelled"}, "canceled"),
    ({"status": "expired"}, "expired"),
    ({"status": "deleted"}, "deleted"),
    ({"status": SECRET}, "check status"),
    ({"status": "complete", "process_id": TWO}, "check status"),
])
def test_unavailable_status_never_downloads_or_discloses_details(monkeypatch, status, reason):
    monkeypatch.setattr(image, "_json", AsyncMock(return_value=status))
    with pytest.raises(RuntimeError, match=reason) as exc:
        retrieve()
    assert ONE in str(exc.value) and "PRIVATE" not in str(exc.value)
    assert image._json.await_count == 1 and image._json.await_args.args[1:] == ("GET", f"{image.API}/status/{ONE}")


@pytest.mark.parametrize("code", [401, 403, 404, 410, 429, 500])
def test_status_http_failure_is_actionable_and_private(monkeypatch, code):
    monkeypatch.setattr(image, "_json", AsyncMock(side_effect=image.TopazHTTPError("GET", "/status", code, SECRET)))
    with pytest.raises(RuntimeError) as exc:
        retrieve()
    text = str(exc.value)
    assert ONE in text and "PRIVATE" not in text
    assert ("expired" if code in (404, 410) else f"HTTP {code}") in text


def test_history_disabled_still_accepts_manual_id_and_zero_credits(monkeypatch, _history_directory):
    monkeypatch.setenv("TOPAZ_API_DISABLE_HISTORY", "1")
    monkeypatch.setattr(image, "_json", AsyncMock(return_value={"status": "complete", "credits": 0}))
    monkeypatch.setattr(image, "_download", AsyncMock(return_value=np.zeros((2, 3, 3), np.uint8)))
    pixels, report, _, _ = retrieve()
    assert "Original Topaz credits: 0" in report and pixels.shape == (1, 2, 3, 3)
    assert not list(_history_directory.iterdir())


def test_repeated_ids_preserve_slots_but_count_each_original_job_once(monkeypatch):
    monkeypatch.setattr(image, "_json", AsyncMock(return_value={"status": "complete", "credits": 2}))
    data = np.full((3, 5, 3), 255, dtype=np.uint8)
    monkeypatch.setattr(image, "_download", AsyncMock(side_effect=[data, data * 0]))
    pixels, report, metadata, _ = retrieve(f"{ONE},{TWO},{ONE}")
    data = json.loads(metadata)
    assert [item["id"] for item in data["items"]] == [ONE, TWO, ONE]
    assert data["credits"]["reported"] == 4
    assert pixels[:, 0, 0, 0].tolist() == [1, 0, 1] and image._download.await_count == 2
    assert "Original Topaz credits: 4" in report


def test_mixed_downloads_keep_native_transparency_and_promote_opaque_frames(monkeypatch):
    def png(img, **kwargs):
        buffer = BytesIO()
        img.save(buffer, format="PNG", **kwargs)
        return buffer.getvalue()

    palette = Image.new("P", (3, 2))
    palette.putpalette([10, 20, 30])
    files = [
        png(Image.new("RGB", (3, 2), (255, 0, 0))),
        png(Image.new("RGBA", (3, 2), (0, 255, 0, 127))),
        png(Image.new("RGBA", (3, 2), (0, 0, 255, 255))),
        png(palette, transparency=0),
    ]
    monkeypatch.setattr(image, "_json", AsyncMock(return_value={"status": "complete", "download_url": SECRET}))
    monkeypatch.setattr(image, "_fetch_png", AsyncMock(side_effect=files))
    pixels, report, _, _ = retrieve("first,second,third,fourth,second")
    assert pixels.shape == (5, 2, 3, 4) and "RGBA" in report
    np.testing.assert_allclose(pixels[:, 0, 0] * 255, [
        [255, 0, 0, 255], [0, 255, 0, 127], [0, 0, 255, 255], [10, 20, 30, 0], [0, 255, 0, 127],
    ])
    assert image._fetch_png.await_count == 4


def test_size_mismatch_names_the_job_and_does_not_return_a_partial_batch(monkeypatch):
    monkeypatch.setattr(image, "_json", AsyncMock(return_value={"status": "complete"}))
    monkeypatch.setattr(image, "_download", AsyncMock(side_effect=[np.zeros((5, w, 3), np.uint8) for w in (8, 9)]))
    with pytest.raises(RuntimeError, match=rf"image 2/2.*{TWO}.*9×5 with 8×5.*separately"):
        retrieve(f"{ONE}, {TWO}")


def test_stop_during_download_ends_only_the_local_wait(monkeypatch):
    closed = []

    async def pending(*args):
        monkeypatch.setattr(image, "_interrupted", lambda: True)
        try:
            await asyncio.Future()
        finally:
            closed.append(True)

    monkeypatch.setattr(image, "_json", AsyncMock(return_value={"status": "completed"}))
    monkeypatch.setattr(image, "_download", pending)
    with pytest.raises(image.comfy.model_management.InterruptProcessingException):
        retrieve()
    assert closed == [True]


def test_poll_timeout_does_not_cancel_the_remote_job(monkeypatch):
    monkeypatch.setattr(image, "_json", AsyncMock(return_value={"status": "Pending"}))
    monkeypatch.setattr(image, "TIMEOUT_SECONDS", 0.05)
    with pytest.raises(RuntimeError, match=f"{ONE}.*Timed out"):
        retrieve()
    assert image._json.await_count == 1


def test_unavailable_download_cannot_leak_a_signed_url(monkeypatch):
    monkeypatch.setattr(image, "_json", AsyncMock(return_value={"status": "complete"}))
    monkeypatch.setattr(image, "_download", AsyncMock(side_effect=aiohttp.ClientError(SECRET)))
    with pytest.raises(RuntimeError, match="download") as exc:
        retrieve()
    assert "PRIVATE" not in str(exc.value) and ONE in str(exc.value)
