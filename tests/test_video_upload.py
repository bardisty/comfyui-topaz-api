"""Exercise Topaz's upload contract against local storage, with small part boundaries."""
import asyncio
import logging
from unittest.mock import AsyncMock, MagicMock

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from topaz_api import video, video_upload as upload

RID = "48bb874a-949e-4947-842f-14350fb8efb3"
URLS = [f"https://storage.example/{part}?signature=PRIVATE" for part in range(1, 4)]


def test_prepared_mp4_size_boundaries():
    upload.check_size(1)
    upload.check_size(99_999_999_999)
    for size in (0, 100_000_000_000):
        with pytest.raises(upload.UploadSizeError, match="under 100 GB"):
            upload.check_size(size)


@pytest.mark.parametrize("size,count,length", [
    (500_000_001, 1, 500_000_001),  # A short clip can still get just one URL.
    (500_000_001, 2, 500_000_000),
    (1_000_000_000, 2, 500_000_000),
    (1_200_000_000, 3, 500_000_000),
    (75_000_000_000, 150, 500_000_000),
    (75_000_000_001, 150, 500_000_001),
    (99_999_999_999, 150, 666_666_667),
])
def test_byte_ranges_use_decimal_segments_and_the_returned_url_count(size, count, length):
    assert upload.part_size(size, count) == length
    assert 0 < size - length * (count - 1) <= length


@pytest.fixture
def source(monkeypatch, tmp_path):
    path = tmp_path / "clip.mp4"
    path.write_bytes(b"abcdefghijkl")
    monkeypatch.setattr(upload, "PART_BYTES", 5)
    monkeypatch.setattr(upload, "READ_BYTES", 2)
    monkeypatch.setattr(video, "_interrupted", lambda: False)
    return path


def test_storage_receives_exact_ranges_without_api_key_and_only_failed_part_retries(source, monkeypatch, caplog):
    payloads, events = [], []
    progress = MagicMock()
    monkeypatch.setattr(upload.comfy.utils, "ProgressBar", lambda total: progress)
    caplog.set_level(logging.INFO, logger="root")

    async def accept(request):
        events.append("accept")
        assert request.headers["X-API-Key"] == "test-key"
        return web.json_response({"urls": [f"http://{request.host}/part/{i}?sig=PRIVATE%2Fexample"
                                           for i in range(1, 4)]})

    async def put(request):
        part = int(request.match_info["number"])
        events.append(part)
        assert request.raw_path.endswith("?sig=PRIVATE%2Fexample")
        assert "X-API-Key" not in request.headers
        assert "Transfer-Encoding" not in request.headers
        assert request.content_type == "video/mp4"
        data = await request.read()
        assert request.content_length == len(data)
        payloads.append(data)
        if part == 2 and events.count(2) == 1:
            return web.Response(status=503, text="ignored storage error")
        return web.Response(headers={"ETag": f'"tag-{part}"'})

    async def complete(request):
        assert request.headers["X-API-Key"] == "test-key"
        events.append(await request.json())
        return web.json_response({})

    async def run():
        app = web.Application()
        app.router.add_patch(f"/video/{RID}/accept", accept)
        app.router.add_put("/part/{number}", put)
        app.router.add_patch(f"/video/{RID}/complete-upload/", complete)
        async with TestServer(app) as server:
            monkeypatch.setattr(video, "API", str(server.make_url("/video")))

            def local_only(url, what):
                assert url.startswith(str(server.make_url("/part/")))
                return url

            monkeypatch.setattr(upload, "_https", local_only)
            async with video._api_session("test-key") as session:
                await video.TopazVideoUpscale._submit(session, RID, source, source.stat())

    asyncio.run(run())
    assert payloads == [b"abcde", b"fghij", b"fghij", b"kl"]
    assert events == ["accept", 1, 2, 2, 3, {"uploadResults": [
        {"partNum": i, "eTag": f'"tag-{i}"'} for i in range(1, 4)
    ]}]
    values = [call.args[0] for call in progress.update_absolute.call_args_list]
    assert values == sorted(set(values)) and values[-1] == 100
    assert "retrying upload of part 2 of 3" in caplog.text
    assert not any("PRIVATE" in record.getMessage() for record in caplog.records if record.name == "root")


def submit(source, monkeypatch, urls, responses, *, original=None):
    monkeypatch.setattr(video, "_json", AsyncMock(side_effect=[{"urls": urls}, {}]))
    monkeypatch.setattr(upload, "_put", AsyncMock(side_effect=responses))
    asyncio.run(video.TopazVideoUpscale._submit(None, RID, source, original or source.stat()))


@pytest.mark.parametrize("tag", ['"original"', None])
def test_single_url_sends_the_whole_file_and_uses_the_single_part_fallback(source, monkeypatch, tag):
    submit(source, monkeypatch, URLS[:1], [(200, tag)])
    assert upload._put.await_args.args[3:5] == (0, 12)
    assert video._json.await_args.kwargs["json"] == {"uploadResults": [{"partNum": 1, "eTag": tag or "unused"}]}


@pytest.mark.parametrize("urls", [
    None, [], URLS[0], [URLS[0], None], [URLS[0], "http://host/PRIVATE"], [URLS[0]] * 2,
    [*URLS, "https://storage.example/4"], URLS * 51,
])
def test_invalid_plan_stops_before_any_put(source, monkeypatch, urls):
    with pytest.raises(RuntimeError) as error:
        submit(source, monkeypatch, urls, [])
    assert RID in str(error.value) and "PRIVATE" not in str(error.value)
    upload._put.assert_not_awaited()
    assert video._json.await_count == 1


@pytest.mark.parametrize("failure", [
    (200, None), (200, "  "), (307, "tag"), (403, None), (400, None),
    aiohttp.InvalidURL(URLS[1]), RuntimeError(URLS[1]),
])
def test_bad_part_never_confirms_or_exposes_storage_url(source, monkeypatch, failure):
    with pytest.raises(RuntimeError) as error:
        submit(source, monkeypatch, URLS, [(200, "one"), failure])
    assert RID in str(error.value) and "PRIVATE" not in str(error.value)
    assert upload._put.await_count == 2
    assert video._json.await_count == 1


def test_exhausted_retries_never_reaccept_or_confirm(source, monkeypatch):
    monkeypatch.setattr(upload.asyncio, "sleep", AsyncMock())
    with pytest.raises(RuntimeError, match="part 2 of 3") as error:
        submit(source, monkeypatch, URLS, [(200, "one"), (429, None), asyncio.TimeoutError(URLS[1]),
                                         aiohttp.ServerDisconnectedError(URLS[1])])
    assert "PRIVATE" not in str(error.value)
    assert [call.args[1] for call in upload._put.await_args_list] == [URLS[0], URLS[1], URLS[1], URLS[1]]
    assert video._json.await_count == 1


def test_changed_source_stops_before_acceptance_or_completion(source, monkeypatch):
    original = source.stat()
    source.write_bytes(b"abcdefghijklm")
    with pytest.raises(RuntimeError, match="changed"):
        submit(source, monkeypatch, URLS, [], original=original)
    video._json.assert_not_awaited()

    async def change(*args):
        source.write_bytes(b"short")
        return 200, "one"

    with pytest.raises(RuntimeError, match="changed"):
        submit(source, monkeypatch, URLS, change)
    upload._put.assert_awaited_once()
    assert video._json.await_count == 1


@pytest.mark.parametrize("count", [1, 3])
def test_stop_after_put_skips_remaining_parts_and_confirmation(source, monkeypatch, count):
    async def stop(*args):
        monkeypatch.setattr(video, "_interrupted", lambda: True)
        return 200, "one"

    with pytest.raises(video.comfy.model_management.InterruptProcessingException, match=RID):
        submit(source, monkeypatch, URLS[:count], stop)
    upload._put.assert_awaited_once()
    assert video._json.await_count == 1


def test_stop_cancels_a_pending_put_without_confirmation(source, monkeypatch):
    cancelled = False

    async def pending(*args):
        nonlocal cancelled
        monkeypatch.setattr(video, "_interrupted", lambda: True)
        try:
            await asyncio.wait_for(asyncio.Event().wait(), timeout=5)
        except asyncio.CancelledError:
            cancelled = True
            raise

    with pytest.raises(video.comfy.model_management.InterruptProcessingException, match=RID):
        submit(source, monkeypatch, URLS, pending)
    assert cancelled
    upload._put.assert_awaited_once()
    assert video._json.await_count == 1


def test_confirmed_cloud_cancellation_stops_upload_before_next_part(source, monkeypatch):
    async def canceled(*args):
        video.video_jobs.cancellation_event(RID).set()
        return 200, "tag"

    with pytest.raises(video.comfy.model_management.InterruptProcessingException, match="accepted cancellation"):
        submit(source, monkeypatch, URLS, canceled)
    upload._put.assert_awaited_once()
    assert video._json.await_count == 1
