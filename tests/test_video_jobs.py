import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from topaz_api import video, video_audio, video_jobs as jobs

RID = "1985e802-22d0-44c0-ac4c-59d3ae1356f6"
SIGNED = "https://storage.example/clip?signature=SENSITIVE"
DONE = {"status": "complete", "download": {"url": SIGNED}, "estimates": {"cost": [3, 5]}}


@pytest.fixture(autouse=True)
def isolate(tmp_path, monkeypatch):
    monkeypatch.setenv("TOPAZ_API_KEY", "local-only")
    monkeypatch.setattr(jobs, "POLL_SECONDS", 0)
    monkeypatch.setattr(jobs, "_interrupted", lambda: False)
    monkeypatch.setattr(video.folder_paths, "get_temp_directory", lambda: str(tmp_path))
    monkeypatch.setattr(video.folder_paths, "get_save_image_path", lambda *a: (str(tmp_path), "clip", 2, "video", ""))
    monkeypatch.setattr(video.InputImpl, "VideoFromFile", Path, raising=False)
    monkeypatch.setattr(video.io, "NodeOutput", lambda *args, **kwargs: (*args, kwargs["ui"]))
    monkeypatch.setattr(jobs, "media_info", lambda path: dict(width=1920, height=1080, container="mov", audio_codecs=("PCM",)))
    monkeypatch.setattr(video, "_json", AsyncMock(side_effect=AssertionError("unexpected submission")))
    monkeypatch.setattr(video.video_upload, "upload", AsyncMock(side_effect=AssertionError("unexpected upload")))


def retrieve(rid=RID):
    return asyncio.run(video.TopazRetrieveVideo.execute(rid))


@pytest.mark.parametrize("choice,source,delivered,warning", [
    ("Copy", ("AAC",), (), "no audio track"),
    ("Copy", ("AAC", "AC3"), ("AAC",), "fewer audio tracks"),
    ("Copy", ("AC3",), ("AAC",), "codecs differ"),
    ("Copy", ("Unknown",), ("AAC",), None),
    ("Copy", (), (), None),
    ("Copy", None, (), None),
    ("Convert to AC3", ("AAC",), ("AC3",), None),
    ("Convert to AAC", ("AC3",), ("PCM",), "requested AAC"),
    ("Remove", (), ("AAC",), "contains audio"),
    ("Remove", (), (), None),
])
def test_delivered_audio_checked_against_request(choice, source, delivered, warning):
    report = "\n".join(video_audio.saved_details(delivered, video_audio.fields(choice), source))
    assert "Saved audio:" in report
    assert ("WARNING" in report) == bool(warning)
    if warning:
        assert warning in report


@pytest.mark.parametrize("rid", ["", None, "not-an-id", RID + "/accept", RID + "?key=1", "../" + RID, SIGNED])
def test_only_request_ids_are_accepted(monkeypatch, rid):
    monkeypatch.setattr(video, "api_key", lambda: pytest.fail("must validate before accessing the key"))
    with pytest.raises(ValueError, match="request ID"):
        retrieve(rid)


def test_recovery_polls_existing_id_and_retries_without_any_paid_request(monkeypatch, tmp_path):
    calls = []
    responses = [
        web.Response(status=503), web.Response(text="{"), web.json_response({}),
        web.json_response({"status": "processing", "progress": 42}), web.json_response(DONE),
    ]

    async def status(request):
        calls.append((request.method, request.path, request.headers.get("X-API-Key")))
        return responses.pop(0)

    async def fetch(storage, url, path):
        assert "X-API-Key" not in storage.headers
        assert url == SIGNED
        Path(path).write_bytes(b"video")

    async def run():
        app = web.Application()
        app.router.add_route("*", "/{url:.*}", status)
        async with TestServer(app) as server:
            monkeypatch.setattr(video, "API", str(server.make_url("/video")))
            return await video.TopazRetrieveVideo.execute(" " + RID.upper() + " ")

    monkeypatch.setattr(jobs, "_fetch", fetch)
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())
    clip, report, metadata, ui = asyncio.run(run())
    data = json.loads(metadata)
    assert data["operation"] == "retrieve" and data["model"] is data["input"] is None
    assert data["items"] == [dict(id=RID, model=None, reused=True)]
    assert data["output"]["audio_codecs"] == ["PCM"] and data["output"]["filename"] == clip.name
    assert data["credits"] == dict(estimated_min=3, estimated_max=5, reported=None)
    assert "SENSITIVE" not in metadata and "local-only" not in metadata
    assert calls == [("GET", f"/video/{RID}/status", "local-only")] * 5
    assert clip.name == "clip_00002_.mov" and clip.read_bytes() == b"video"
    assert list(tmp_path.iterdir()) == [clip]
    assert ui["text"] == (report,) and "3–5 credits" in report and "1920×1080 MOV" in report
    assert "Saved audio: PCM" in report
    assert RID in report and "SENSITIVE" not in report


@pytest.mark.parametrize("status,reason", [
    ({"status": "failed", "errorCode": "PROCESSING_FAILURE", "message": SIGNED}, "PROCESSING_FAILURE"),
    ({"status": "canceled"}, "canceled"),
    ({"status": "canceling"}, "canceling"),
    ({"status": "requested"}, "unaccepted"),
    ({"status": "accepted", "urls": [SIGNED]}, "upload"),
    ({"status": "complete"}, "without a download"),
    ({"status": "complete", "download": {"url": SIGNED, "expiresAt": 1}}, "expired"),
    ({"status": "complete", "download": {"url": SIGNED.replace("https", "http")}}, "Retrieve Video"),
    ({"status": SIGNED}, "Retrieve Video"),
])
def test_unavailable_requests_do_not_resubmit_or_leak_urls(monkeypatch, status, reason, tmp_path):
    monkeypatch.setattr(jobs, "_json", AsyncMock(return_value=status))
    with pytest.raises(RuntimeError, match=reason) as exc:
        retrieve()
    assert RID in str(exc.value) and "SENSITIVE" not in str(exc.value)
    assert jobs._json.await_count == 1 and not list(tmp_path.iterdir())


@pytest.mark.parametrize("status", [401, 404, 410, 503])
def test_status_failure_includes_id_and_hides_response(monkeypatch, status):
    monkeypatch.setattr(jobs, "_json", AsyncMock(side_effect=jobs.TopazHTTPError("GET", "/status", status, SIGNED)))
    with pytest.raises(RuntimeError, match=RID) as exc:
        retrieve()
    assert "SENSITIVE" not in str(exc.value)


def test_stop_during_pending_status_cancels_only_the_local_wait(monkeypatch):
    done = []

    async def pending(*args, **kwargs):
        monkeypatch.setattr(jobs, "_interrupted", lambda: True)
        try:
            await asyncio.Future()
        finally:
            done.append("closed")

    monkeypatch.setattr(jobs, "_json", pending)
    with pytest.raises(jobs.comfy.model_management.InterruptProcessingException, match=RID):
        retrieve()
    assert done == ["closed"]


def test_timeout_does_not_cancel_the_remote_job(monkeypatch):
    monkeypatch.setattr(jobs, "_json", AsyncMock(return_value={"status": "processing"}))
    monkeypatch.setattr(jobs, "TIMEOUT_SECONDS", 0.01)
    with pytest.raises(RuntimeError, match=RID):
        retrieve()
    assert jobs._json.await_count and all(c.args[1] == "GET" for c in jobs._json.await_args_list)


def response(status, chunks=(), location="", length=None):
    async def stream(size):
        for chunk in chunks:
            if isinstance(chunk, Exception):
                raise chunk
            yield chunk

    context = MagicMock()
    context.__aenter__.return_value = SimpleNamespace(status=status, headers={"Location": location},
                                                     content=SimpleNamespace(iter_chunked=stream), content_length=length)
    return context


def test_transient_download_errors_restart_from_byte_zero(monkeypatch, tmp_path):
    monkeypatch.setattr(jobs, "_json", AsyncMock(return_value=DONE))
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())
    get = MagicMock(side_effect=[
        response(503), response(200, [b"a long partial video", aiohttp.ClientPayloadError(SIGNED)]),
        response(307, location="/result"), response(200, [b"video"], length=5),
    ])
    monkeypatch.setattr(aiohttp.ClientSession, "get", lambda _, *a, **kw: get(*a, **kw))
    clip, report, _, _ = retrieve()
    assert list(tmp_path.iterdir()) == [clip] and clip.read_bytes() == b"video"
    assert [c.args[0] for c in get.call_args_list] == [SIGNED] * 3 + ["https://storage.example/result"]
    assert all(c.kwargs == {"allow_redirects": False} for c in get.call_args_list)
    assert jobs._json.await_count == 1 and "SENSITIVE" not in report


@pytest.mark.parametrize("reply,count", [
    (response(302, location="http://other/unsafe"), 1), (response(403), 1), (response(206), 1),
    (response(200), 3), (response(200, [b"truncated"], length=99), 3), (response(429), 3),
])
def test_failed_download_discards_partial_output_and_redacts_url(monkeypatch, reply, count, tmp_path):
    monkeypatch.setattr(jobs, "_json", AsyncMock(return_value=DONE))
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())
    get = MagicMock(return_value=reply)
    monkeypatch.setattr(aiohttp.ClientSession, "get", lambda _, *a, **kw: get(*a, **kw))
    with pytest.raises(RuntimeError, match=RID) as exc:
        retrieve()
    assert "SENSITIVE" not in str(exc.value) and get.call_count == count
    assert not list(tmp_path.iterdir())


def test_save_failure_keeps_recovery_id(monkeypatch, tmp_path):
    monkeypatch.setattr(jobs, "_json", AsyncMock(return_value=DONE))
    monkeypatch.setattr(jobs, "_download", AsyncMock(side_effect=lambda _, path: Path(path).write_bytes(b"clip")))
    monkeypatch.setattr(video.folder_paths, "get_save_image_path", MagicMock(side_effect=OSError("read-only")))
    with pytest.raises(RuntimeError, match=RID):
        retrieve()
    assert not list(tmp_path.iterdir())


def test_request_is_announced_only_to_the_prompt_owner(monkeypatch):
    context = SimpleNamespace(node_id="37", prompt_id="one", list_index=0)
    extra = {"client_id": "owner", "extra_pnginfo": {"workflow": {"id": "active", "private": SIGNED}}}
    running = [(1, "two", {}, {"client_id": "wrong"}), (2, "one", {}, extra)]
    server = MagicMock(client_id="wrong")
    server.prompt_queue.get_current_queue_volatile.return_value = (running, [])
    monkeypatch.setitem(sys.modules, "server", SimpleNamespace(PromptServer=SimpleNamespace(instance=server)))
    monkeypatch.setitem(sys.modules, "comfy_execution.utils", SimpleNamespace(get_executing_context=lambda: context))
    jobs.announce(RID, 1920, 1080)
    running[1][3].clear()
    jobs.announce(RID, 1920, 1080)
    server.send_sync.assert_called_once_with("topaz-video-request", {
        "prompt_id": "one", "node_id": "37", "request_id": RID, "width": 1920, "height": 1080, "workflow_id": "active",
    }, "owner")
    assert SIGNED not in str(server.send_sync.call_args)



def test_steps_go_only_to_the_prompt_owner_and_name_the_list_item(monkeypatch):
    context = SimpleNamespace(node_id="4:2", prompt_id="one", list_index=3)
    server = MagicMock()
    server.prompt_queue.get_current_queue_volatile.return_value = ([(1, "one", {}, {"client_id": "owner"})], [])
    monkeypatch.setitem(sys.modules, "server", SimpleNamespace(PromptServer=SimpleNamespace(instance=server)))
    monkeypatch.setitem(sys.modules, "comfy_execution.utils", SimpleNamespace(get_executing_context=lambda: context))

    @jobs.live.tracked
    async def execute(fail):
        jobs.live.label("Image 2 of 5. ")
        await asyncio.to_thread(jobs.live.step, "Uploading", 250.5)
        jobs.live.step("Uploading", 99)
        if fail:
            raise RuntimeError("stop")

    jobs.live.step("Ignored outside a run")
    asyncio.run(execute(False))
    with pytest.raises(RuntimeError, match="stop"):
        asyncio.run(execute(True))
    where = {"prompt_id": "one", "node_id": "4:2", "item": 3}
    once = [("topaz-step", dict(where, text="Image 2 of 5. Uploading", percent=99, waiting=False), "owner"),
            ("topaz-step", dict(where, text=""), "owner")]
    assert [call.args for call in server.send_sync.call_args_list] == once * 2


@pytest.fixture
def steps(monkeypatch):
    seen = []
    monkeypatch.setattr(jobs.live, "send", lambda event, data: seen.append((data["text"], data.get("percent")))
                        if event == "topaz-step" else None)
    return seen


def test_retrieval_reports_each_step_once_and_download_progress(monkeypatch, steps, tmp_path):
    replies = [{"status": "queued", "progress": 0}, {"status": "queued", "progress": 0}, {"status": "processing", "progress": 12.7},
               {"status": "processing", "progress": 12.9}, {"status": "postprocessing", "progress": 100}, DONE]
    monkeypatch.setattr(jobs, "_json", AsyncMock(side_effect=replies))
    monkeypatch.setattr(jobs, "_https", lambda url, what: url)

    async def run():
        async def clip(request):
            return web.Response(body=b"x" * (3 << 20))

        app = web.Application()
        app.router.add_get("/clip", clip)
        async with TestServer(app) as server:
            fetch = jobs._download
            monkeypatch.setattr(jobs, "_download", lambda download, path: fetch({"url": str(server.make_url("/clip"))}, path))
            await video.TopazRetrieveVideo.execute(RID)

    asyncio.run(run())
    assert steps[:5] == [("Queued at Topaz", None), ("Processing at Topaz", 12), ("Finishing at Topaz", None),
                         ("Downloading the result", 0), steps[4]]
    downloads = [percent for text, percent in steps if text == "Downloading the result"]
    assert downloads == sorted(set(downloads)) and downloads[-1] == 99 and len(downloads) > 2
    assert steps[-1] == ("", None)
    assert not any(RID in text or "storage" in text or "clip" in text for text, _ in steps)
