"""Run the real ComfyUI routes against a loopback Topaz stand-in."""
import asyncio
import sys
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from topaz_api import TopazAPIExtension, history, video, video_cancel, video_jobs

RID = "6c74a4d0-d9fc-4969-8122-d4999c73217c"
OTHER = "5c74a4d0-d9fc-4969-8122-d4999c73217c"
CANCEL = "/topaz-api/video/cancel"
PREVIEW = CANCEL + "-estimate"
ESTIMATE = dict(requestId=RID, status="processing", progress=25, cancelable=True,
                creditsReserved=10, creditsToCommit=3, creditsToRefund=7, message="private")
GET = ("GET", f"/video/{RID}/cancel-estimate")
DELETE = ("DELETE", f"/video/{RID}")


@asynccontextmanager
async def servers(monkeypatch, responses):
    calls = []

    async def topaz(request):
        calls.append((request.method, request.path_qs))
        assert request.headers["X-API-Key"] == "host-key"
        assert not await request.read()
        reply = responses.pop(0)
        if callable(reply):
            return await reply(request)
        if isinstance(reply, int):
            return web.Response(status=reply, headers={"Location": "/private"}, text="private")
        return web.json_response(reply)

    monkeypatch.setenv("TOPAZ_API_KEY", "host-key")
    monkeypatch.delenv("TOPAZ_API_DISABLE_VIDEO_CANCEL", raising=False)
    monkeypatch.setattr(video_cancel, "_reviews", {})
    routes = web.RouteTableDef()
    monkeypatch.setitem(sys.modules, "server", SimpleNamespace(PromptServer=SimpleNamespace(
        instance=SimpleNamespace(routes=routes))))
    await TopazAPIExtension().on_load()
    app = web.Application()
    app.add_routes(routes)
    service = web.Application()
    service.router.add_route("*", "/{tail:.*}", topaz)
    async with TestServer(service) as stub, TestClient(TestServer(app)) as client:
        monkeypatch.setattr(video, "API", str(stub.make_url("/video")))
        yield client, calls


async def post(client, token=None, rid=RID):
    body = {"request_id": rid}
    if token is not None:
        body["confirmation"] = token
    response = await client.post(PREVIEW if token is None else CANCEL, json=body)
    assert "no-store" in response.headers["Cache-Control"]
    text = await response.text()
    assert "private" not in text and "host-key" not in text
    return await response.json()


@pytest.mark.parametrize("status,result", [(200, "submitted"), (204, "canceling")])
def test_preview_and_recheck_then_cancel_only_the_reviewed_job(monkeypatch, status, result):
    async def run():
        replies = [ESTIMATE, dict(ESTIMATE, progress=27), status]
        async with servers(monkeypatch, replies) as (client, calls):
            entry = await history.record("host-key", "video", RID, "Proteus")
            await entry.update("processing")
            target, other = video_jobs.cancellation_event(RID), video_jobs.cancellation_event(OTHER)
            review = await post(client, rid=" " + RID.upper() + " ")
            token = review.pop("confirmation")
            assert review == dict(status="processing", progress=25, creditsReserved=10,
                                  creditsToCommit=3, creditsToRefund=7, changed=False)
            assert calls == [GET] and not target.is_set()
            assert await post(client, token, OTHER) == {"error": "expired"}
            assert await post(client, token + "x") == {"error": "expired"}
            assert calls == [GET]
            assert await post(client, token) == {"status": result}
            assert history.entries(entry.scope)[0]["status"] == "canceling"
            assert target.is_set() and not other.is_set()
            assert await post(client, token) == {"error": "expired"}
            assert calls == [GET, GET, DELETE]

    asyncio.run(run())


def test_credit_change_needs_another_confirmation(monkeypatch):
    async def run():
        updated = dict(ESTIMATE, creditsToCommit=4, creditsToRefund=6)
        async with servers(monkeypatch, [ESTIMATE, updated, updated, 200]) as (client, calls):
            first = await post(client)
            second = await post(client, first["confirmation"])
            assert second["changed"] and second["creditsToCommit"] == 4 and second["creditsToRefund"] == 6
            assert await post(client, first["confirmation"]) == {"error": "expired"}
            assert calls == [GET, GET]
            assert await post(client, second["confirmation"]) == {"status": "submitted"}
            assert calls == [GET, GET, GET, DELETE]

    asyncio.run(run())


def test_unstarted_upload_can_be_reviewed_for_a_full_refund(monkeypatch):
    async def run():
        initial = dict(ESTIMATE, status="accepted", progress=0, creditsToCommit=0, creditsToRefund=10)
        async with servers(monkeypatch, [initial]) as (client, calls):
            review = await post(client)
            assert review["creditsToCommit"] == 0 and review["creditsToRefund"] == review["creditsReserved"] == 10
            monkeypatch.setenv("TOPAZ_API_DISABLE_VIDEO_CANCEL", "1")
            assert await post(client, review["confirmation"]) == {"error": "disabled"}
            assert calls == [GET]

    asyncio.run(run())


def test_invalid_inputs_and_host_disable_never_reach_topaz(monkeypatch):
    async def run():
        async with servers(monkeypatch, []) as (client, calls):
            for path in (PREVIEW, CANCEL):
                assert (await client.get(path)).status == 405
                assert (await client.post(path, data={"request_id": RID})).status == 415
                for body in [None, [], {}, {"request_id": RID + "/status"}, {"request_id": RID, "confirmation": False},
                             {"request_id": RID, "key": "browser"}, {"request_id": RID, "url": "https://other/"}]:
                    response = await client.post(path, json=body, headers={"Content-Type": "application/json"})
                    assert response.status == 400
            assert (await client.post(CANCEL, json={"request_id": RID})).status == 400
            monkeypatch.setenv("TOPAZ_API_DISABLE_VIDEO_CANCEL", "1")
            assert await post(client) == {"error": "disabled"}
            assert await post(client, "token") == {"error": "disabled"}
            assert not calls

    asyncio.run(run())


def test_replaced_expired_or_different_key_cannot_confirm(monkeypatch):
    async def run():
        async with servers(monkeypatch, [ESTIMATE] * 3) as (client, calls):
            first, second = await post(client), await post(client)
            assert await post(client, first["confirmation"]) == {"error": "expired"}
            monkeypatch.setenv("TOPAZ_API_KEY", "other")
            assert await post(client, second["confirmation"]) == {"error": "expired"}
            monkeypatch.setenv("TOPAZ_API_KEY", "host-key")
            monkeypatch.setattr(video_cancel, "REVIEW_SECONDS", -1)
            expired = await post(client)
            assert await post(client, expired["confirmation"]) == {"error": "expired"}
            assert calls == [GET] * 3

    asyncio.run(run())


@pytest.mark.parametrize("changes", [
    {"requestId": OTHER}, {"status": "private"}, {"progress": 101}, {"progress": False},
    {"creditsToCommit": -1}, {"creditsToCommit": "3"}, {"creditsReserved": 9}, {"creditsToRefund": 7.0},
    {"cancelable": 1}, {"cancelable": False}, {"status": "complete"}, {"status": "requested"},
    {"status": "canceling"}, {"status": "canceled"}, {"status": "failed"},
])
def test_unusable_estimate_on_recheck_never_cancels(monkeypatch, changes):
    async def run():
        async with servers(monkeypatch, [ESTIMATE, dict(ESTIMATE, **changes)]) as (client, calls):
            token = (await post(client))["confirmation"]
            assert "confirmation" not in await post(client, token)
            assert await post(client, token) == {"error": "expired"}
            assert calls == [GET, GET]

    asyncio.run(run())


@pytest.mark.parametrize("status,code", [(400, "unavailable"), (401, "key"), (403, "denied"), (404, "missing"),
                                         (429, "rate_limited"), (500, "estimate"), (302, "estimate")])
def test_estimate_errors_are_redacted_and_never_follow_redirects(monkeypatch, status, code):
    async def run():
        async with servers(monkeypatch, [status]) as (client, calls):
            assert await post(client) == {"error": code}
            assert calls == [GET]

    asyncio.run(run())


async def disconnect(request):
    request.transport.close()
    return web.Response()


@pytest.mark.parametrize("failure", [307, 400, 429, 503, disconnect])
def test_lost_or_rejected_delete_never_replays_or_signals_upload(monkeypatch, failure):
    async def run():
        async with servers(monkeypatch, [ESTIMATE, ESTIMATE, failure]) as (client, calls):
            uploading = video_jobs.cancellation_event(RID)
            token = (await post(client))["confirmation"]
            result = await post(client, token)
            assert result == {"error": "declined" if failure in (400, 429) else "unconfirmed"}
            assert await post(client, token) == {"error": "expired"}
            assert calls == [GET, GET, DELETE] and not uploading.is_set()

    asyncio.run(run())


def test_simultaneous_confirmation_cannot_send_two_deletes(monkeypatch):
    async def run():
        entered, release = asyncio.Event(), asyncio.Event()

        async def block(request):
            entered.set()
            await release.wait()
            return web.Response(status=204)

        async with servers(monkeypatch, [ESTIMATE, ESTIMATE, block]) as (client, calls):
            token = (await post(client))["confirmation"]
            task = asyncio.create_task(post(client, token))
            await asyncio.wait_for(entered.wait(), timeout=3)
            try:
                assert await post(client, token) == {"error": "busy"}
                assert await post(client) == {"error": "busy"}
            finally:
                release.set()
            assert await task == {"status": "canceling"}
            assert calls == [GET, GET, DELETE]

    asyncio.run(run())


def test_accepted_cancellation_ends_a_live_wait_without_downloading_or_resubmitting(monkeypatch, tmp_path):
    async def run():
        started = asyncio.Event()

        async def wait_for_job(*args):
            started.set()
            await asyncio.Future()

        monkeypatch.setattr(video_jobs, "_interrupted", lambda: False)
        monkeypatch.setattr(video_jobs, "_poll", wait_for_job)
        async with servers(monkeypatch, [ESTIMATE, ESTIMATE, 200]) as (client, calls):
            waiting = asyncio.create_task(video_jobs.receive(None, video.API, RID, tmp_path / "clip", recovering=True))
            await asyncio.wait_for(started.wait(), timeout=3)
            token = (await post(client))["confirmation"]
            assert not waiting.done()
            assert await post(client, token) == {"status": "submitted"}
            with pytest.raises(video.comfy.model_management.InterruptProcessingException, match="accepted cancellation"):
                await asyncio.wait_for(waiting, timeout=3)
            assert calls == [GET, GET, DELETE] and not list(tmp_path.iterdir())

    asyncio.run(run())
