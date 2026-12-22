import asyncio
import json
import sqlite3
import sys
from contextlib import asynccontextmanager
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from PIL import Image

from topaz_api import TopazAPIExtension, history, image, video

RID = "081c7820-7424-4eda-91f3-e9da4b3a7302"
KEY = "host-private-key"
SCOPE = history.owner(KEY, "default")
PATH = "/topaz-api/history"
SIGNED = "https://storage.example/result?token=private"


@asynccontextmanager
async def app(monkeypatch, responses=(), profiles=False):
    calls = []
    replies = iter(responses)

    async def topaz(request):
        calls.append((request.method, request.path_qs))
        assert request.method == "GET" and request.headers["X-API-Key"] == KEY
        item = next(replies)
        if isinstance(item, int):
            return web.Response(status=item, text=SIGNED)
        return web.json_response(item)

    def profile(request):
        return {"alice": "alice", "bob": "bob"}[request.headers["comfy-user"]]

    def register(handler):
        server.stamp = handler

    async def prompt(request):
        extra = server.stamp(await request.json())["extra_data"]
        running.append((0, len(running), {}, extra))
        return web.json_response({})

    server = SimpleNamespace(app=web.Application(), routes=web.RouteTableDef(), add_on_prompt_handler=register,
                             user_manager=SimpleNamespace(get_request_user_id=profile))
    running = []
    server.prompt_queue = SimpleNamespace(get_current_queue_volatile=lambda: (running, []))
    monkeypatch.setattr(sys.modules["comfy.cli_args"].args, "multi_user", profiles)
    monkeypatch.setattr(history, "_multi_user", profiles)
    monkeypatch.setitem(sys.modules, "server", SimpleNamespace(PromptServer=SimpleNamespace(instance=server)))
    monkeypatch.setenv("TOPAZ_API_KEY", KEY)
    await TopazAPIExtension().on_load()
    service = web.Application()
    service.router.add_route("*", "/{tail:.*}", topaz)
    server.app.add_routes(server.routes)
    server.app.router.add_post("/api/prompt", prompt)
    async with TestServer(service) as stub, TestClient(TestServer(server.app)) as browser:
        monkeypatch.setattr(video, "API", str(stub.make_url("/video")))
        monkeypatch.setattr(image, "API", str(stub.make_url("/image")))
        yield browser, calls


async def post(client, action="list", *, code=200, user=None, **data):
    headers = {"comfy-user": user} if user else {}
    response = await client.post(PATH, json=dict(action=action, **data), headers=headers)
    assert response.status == code and "no-store" in response.headers["Cache-Control"]
    assert "private" not in await response.text()
    return await response.json()


def test_reopen_and_refresh_by_local_id_never_stores_raw_responses(monkeypatch, _history_directory):
    entry = asyncio.run(history.record(KEY, "video", RID, "Proteus", (1920, 1080), (3, 5)))
    asyncio.run(entry.update("processing"))
    asyncio.run(history.record(KEY, "image", "one", "Bloom 2", (3840, 2160), (5, 5)))

    async def run():
        video_status = dict(status="complete", estimates={"cost": [4, 4]}, message=SIGNED, credits=42,
                            download={"url": SIGNED, "expiresAt": 1900000000000})
        image_status = dict(status="Completed", credits=0, options_json="private prompt", filename="private.jpg")
        async with app(monkeypatch, [video_status, image_status]) as (browser, calls):
            photo, clip = (await post(browser))["jobs"]
            assert calls == [] and (clip["low"], clip["high"]) == (3, 5)
            _, updated = (await post(browser, "refresh", seq=clip["seq"]))["jobs"]
            assert updated["credits"] is None and (updated["low"], updated["high"]) == (4, 4)
            assert updated["expires"] == 1900000000000 and updated["status"] == "complete"
            assert updated["created"] == clip["created"] and updated["updated"] >= clip["updated"]
            photo, _ = (await post(browser, "refresh", seq=photo["seq"]))["jobs"]
            assert photo["credits"] == 0 and photo["filename"] is None
            assert calls == [("GET", f"/video/{RID}/status"), ("GET", "/image/status/one")]

    asyncio.run(run())
    db = _history_directory / "__topaz_api" / "history.sqlite3"
    assert db.is_file() and b"private" not in db.read_bytes()


def test_download_only_a_completed_image_without_sending_the_key_to_storage(monkeypatch):
    async def run():
        source = BytesIO()
        Image.new("RGB", (30, 20)).save(source, format="PNG")

        async def fetch(storage, url):
            assert url == SIGNED and "X-API-Key" not in storage.headers
            return source.getvalue()

        monkeypatch.setattr(image, "_fetch_png", fetch)
        async with app(monkeypatch, [{"download_url": SIGNED}] * 2) as (browser, calls):
            job = await history.record(KEY, "image", "image_1", "Standard 2", (30, 20), (1, 1))
            seq = history.entries(SCOPE)[0]["seq"]
            await post(browser, "download", seq=seq, code=400)
            await job.update("complete")
            response = await browser.post(PATH, json={"action": "download", "seq": seq})
            assert response.content_type == "image/png" and await response.read() == source.getvalue()
            assert "no-store" in response.headers["Cache-Control"]
            assert history.entries(SCOPE)[0]["delivered_width"] == 30
            monkeypatch.setattr(image, "_fetch_png", AsyncMock(return_value=b"private invalid file"))
            await post(browser, "download", seq=seq, code=502)
            assert calls == [("GET", "/image/download/image_1")] * 2

    asyncio.run(run())


def test_profiles_follow_queued_prompt_and_never_fall_back_to_a_different_user(monkeypatch):
    async def run():
        async with app(monkeypatch, profiles=True) as (browser, calls):
            for user in ("alice", "bob", "unknown"):
                data = {"prompt": {"1": {"class_type": "TopazAPIImageUpscale"}}, "extra_data": {"topaz_profile": "alice"}}
                await browser.post("/api/prompt", json=data, headers={"comfy-user": user})
            context = SimpleNamespace(prompt_id=None)
            monkeypatch.setitem(sys.modules, "comfy_execution.utils",
                                SimpleNamespace(get_executing_context=lambda: context))
            for context.prompt_id in (1, 0, 2, 3):
                await history.record(KEY, "image", str(context.prompt_id), "Wonder 4")
            alice, = (await post(browser, user="alice"))["jobs"]
            bob, = (await post(browser, user="bob"))["jobs"]
            assert (alice["id"], bob["id"]) == ("0", "1")
            await post(browser, "refresh", user="bob", seq=alice["seq"], code=404)
            await post(browser, "remove", user="bob", rows=[alice["seq"]])
            assert (await post(browser, user="alice"))["jobs"] == [alice]
            await post(browser, user="unknown", code=400)
            monkeypatch.setenv("TOPAZ_API_KEY", "rotated")
            assert (await post(browser, user="alice"))["jobs"] == []
            await post(browser, "download", user="alice", seq=alice["seq"], code=404)
            assert not calls and not history.entries(SCOPE)

    asyncio.run(run())


def test_profile_stamp_handles_malformed_prompt_metadata(monkeypatch):
    async def run():
        async with app(monkeypatch, profiles=True) as (browser, calls):
            server = sys.modules["server"].PromptServer.instance
            stamp = server.stamp
            for invalid in (None, [], 1, "bad"):
                assert stamp(invalid) is invalid
                assert stamp({"prompt": invalid, "extra_data": {"topaz_profile": "spoof"}})["extra_data"] == {}
            prompt = {"1": {"class_type": "TopazAPIImageUpscale"}}
            assert stamp({"prompt": prompt, "extra_data": []})["extra_data"] == []
            response = await browser.post("/api/prompt", json={"prompt": prompt, "extra_data": None},
                                          headers={"comfy-user": "alice"})
            assert response.status == 200
            running, _ = server.prompt_queue.get_current_queue_volatile()
            assert running[0][3] == {"topaz_profile": "alice"}

    asyncio.run(run())


def test_late_updates_cannot_undo_cancellation_completion_or_clear(monkeypatch):
    async def run():
        async with app(monkeypatch) as (browser, calls):
            job = await history.record(KEY, "video", RID, "Astra 2")
            await job.update("canceling")
            await job.update("processing")
            assert history.entries(SCOPE)[0]["status"] == "canceling"
            await job.update("canceled")
            await job.update("submitted")
            assert history.entries(SCOPE)[0]["status"] == "canceled"
            duplicate = await history.record(KEY, "video", RID, "Astra 2")
            row, = history.entries(SCOPE)
            await history.record(KEY, "image", "new", "Wonder 4")
            keep, = (await post(browser, "remove", rows=[row["seq"]]))["jobs"]
            await duplicate.update("complete")
            assert keep["id"] == "new" and history.entries(SCOPE) == [keep] and not calls
            newer = history.Job(SCOPE, "image", "new")
            await newer.update("complete", credits=4)
            await newer.update("processing")
            assert history.entries(SCOPE)[0]["status"] == "complete"

    asyncio.run(run())


def test_only_confirmed_completions_survive_expiry_for_usage(monkeypatch):
    async def run():
        async with app(monkeypatch) as (browser, calls):
            clip = await history.record(KEY, "video", RID, "Proteus", estimate=(1, 5))
            await clip.observe({"status": "complete", "estimates": {"cost": [2, 4]}})
            original, = history.entries(SCOPE)
            recovered = await history.record(KEY, "video", RID, new=False)
            await recovered.observe({"status": "expired", "estimates": {"cost": [0, 0]}})
            image = await history.record(KEY, "image", "photo", estimate=(3, 3))
            await image.observe({"status": "completed", "credits": 0})
            await image.update("deleted")
            pending = await history.record(KEY, "image", "unknown", estimate=(6, 6))
            await pending.update("expired")

            unknown, photo, video = (await post(browser))["jobs"]
            assert not calls and not unknown["completed"]
            assert photo["completed"] and photo["status"] == "deleted" and photo["credits"] == 0
            assert video["completed"] and video["status"] == "expired"
            assert video["created"] == original["created"] and (video["low"], video["high"]) == (2, 4)

    asyncio.run(run())


def test_history_limits_are_per_key_and_enforced_on_read(monkeypatch):
    monkeypatch.setattr(history, "LIMIT", 2)
    clock = 12345678
    monkeypatch.setattr(history, "_now", lambda: clock)

    async def run():
        await history.record("second", "image", "other")
        for number in range(3):
            await history.record(KEY, "image", str(number))
        assert [job["id"] for job in history.entries(SCOPE)] == ["2", "1"]
        assert len(history.entries(history.owner("second", "default"))) == 1

    asyncio.run(run())
    clock += history.DAYS * 86400000 + 1
    assert history.entries(SCOPE) == []


def test_upgrade_keeps_old_entries_manual_and_clears_saved_matches_with_history(_history_directory):
    directory = _history_directory / "__topaz_api"
    directory.mkdir()
    with sqlite3.connect(directory / "history.sqlite3") as db:
        db.execute("""CREATE TABLE jobs (
            seq INTEGER PRIMARY KEY AUTOINCREMENT, owner BLOB NOT NULL, kind TEXT NOT NULL, id TEXT NOT NULL,
            created INTEGER NOT NULL, updated INTEGER NOT NULL, model TEXT, width INTEGER, height INTEGER,
            status TEXT NOT NULL, low INTEGER, high INTEGER, credits INTEGER, filename TEXT,
            delivered_width INTEGER, delivered_height INTEGER, expires INTEGER, UNIQUE(owner, kind, id))""")
        db.execute("""INSERT INTO jobs (owner, kind, id, created, updated, status)
                      VALUES (?, 'video', ?, ?, ?, 'complete')""", (SCOPE, RID, history._now(), history._now()))
        db.executemany("""INSERT INTO jobs (owner, kind, id, created, updated, status, low, high, credits, filename)
                          VALUES (?, ?, ?, ?, ?, 'expired', 3, 5, ?, ?)""", [
            (SCOPE, "image", "free", history._now(), history._now(), 0, None),
            (SCOPE, "video", "saved", history._now(), history._now(), None, "clip.mp4"),
            (SCOPE, "video", "quoted", history._now(), history._now(), None, None),
        ])
    db.close()
    token = b"private fingerprint"
    assert history.match(SCOPE, "video", token) is None
    quoted, saved, free, original = history.entries(SCOPE)
    assert not quoted["completed"] and saved["completed"] and free["completed"]
    assert original["id"] == RID and original["completed"] and original["settings"] is None
    history.entries(SCOPE, [quoted["seq"], saved["seq"], free["seq"]])
    asyncio.run(history.record(KEY, "image", "new", fingerprint=token))
    match = history.match(SCOPE, "image", token)
    assert match["id"] == "new"
    assert history.match(SCOPE, "video", token) is None
    assert history.match(history.owner("other", "default"), "image", token) is None
    assert history.match(history.owner(KEY, "other"), "image", token) is None
    latest, old = history.entries(SCOPE)
    assert "fingerprint" not in latest and old == original
    assert history.entries(SCOPE, [latest["seq"]]) == [original]
    assert history.match(SCOPE, "image", token) is None


def test_settings_are_returned_without_prompts_or_bulky_values(monkeypatch, _history_directory):
    async def run():
        async with app(monkeypatch) as (browser, calls):
            for i, settings in enumerate([dict(noise=0.25, audio="Copy", crop_to_fill=True, prompt="private words"),
                                          dict(prompt="private words"), dict(note="x" * 5000), dict(noise=float("nan")),
                                          dict(nested={"prompt": "private words"}, fps=24), None]):
                await history.record(KEY, "image", f"job{i}", "Bloom 2", settings=settings)
            return [job["settings"] for job in reversed((await post(browser))["jobs"])]

    assert asyncio.run(run()) == [dict(noise=0.25, audio="Copy", crop_to_fill=True), None, None, None, dict(fps=24), None]
    assert b"private words" not in (_history_directory / "__topaz_api" / "history.sqlite3").read_bytes()


def test_parallel_submissions_and_refreshes_keep_independent_entries():
    async def run():
        async def process(i):
            job = await history.record(KEY, "image", f"pic-{i}", "Wonder 4", (100, 200), (1, 1))
            await job.observe({"status": "Processing", "credits": 8})
            await job.observe({"status": "Completed", "credits": i})

        await asyncio.gather(*(process(i) for i in range(12)))

    asyncio.run(run())
    assert {r["id"]: r["credits"] for r in history.entries(SCOPE)} == {f"pic-{i}": i for i in range(12)}


def test_local_storage_disabled_or_broken_does_not_break_jobs(monkeypatch, _history_directory):
    async def run():
        async with app(monkeypatch) as (browser, calls):
            monkeypatch.setenv("TOPAZ_API_DISABLE_HISTORY", "1")
            job = await history.record(KEY, "image", "one")
            await job.update("complete")
            assert not list(_history_directory.iterdir())
            assert await post(browser, code=403) == {"error": "disabled"}
            monkeypatch.delenv("TOPAZ_API_DISABLE_HISTORY")
            (_history_directory / "__topaz_api").write_text("private")
            job = await history.record(KEY, "image", "two")
            await job.update("failed")
            assert await post(browser, code=503) == {"error": "storage"}
            assert not calls

    asyncio.run(run())


def test_refresh_only_expires_images_on_confirmed_status_loss(monkeypatch):
    async def run():
        async with app(monkeypatch, [404, 410, 404, 410]) as (browser, calls):
            job = await history.record(KEY, "image", "one")
            await job.update("complete", credits=2)
            row, = history.entries(SCOPE)
            cutoff = row["created"] + 7 * 86400000
            monkeypatch.setattr(history, "_now", lambda: cutoff - 1)
            assert await post(browser, "refresh", seq=row["seq"], code=502) == {"error": "gone"}
            monkeypatch.setattr(history, "_now", lambda: cutoff)
            assert await post(browser, "download", seq=row["seq"], code=502) == {"error": "gone"}
            assert history.entries(SCOPE) == [row]
            await post(browser, "refresh", seq=row["seq"])
            expired, = history.entries(SCOPE)
            assert expired["status"] == "expired" and expired["completed"] and expired["credits"] == 2
            await history.record(KEY, "image", "two")
            recent = history.entries(SCOPE)[0]
            await post(browser, "refresh", seq=recent["seq"])
            assert history.entries(SCOPE)[0]["status"] == "expired"
            assert len(calls) == 4

    asyncio.run(run())


def test_validation_and_upstream_errors_leave_last_observation_intact(monkeypatch):
    async def run():
        mismatch = {"requestId": "wrong", "status": "complete", "estimates": {"cost": [7, 8]}}
        async with app(monkeypatch, [403, 404, 429, {"status": SIGNED}, 503, mismatch]) as (browser, calls):
            job = await history.record(KEY, "video", RID, "Proteus")
            await job.update("complete", filename=r"C:\private\output\test.mp4")
            row, = history.entries(SCOPE)
            assert row["filename"] == "test.mp4"
            for bad in (None, [], {}, {"action": "refresh", "seq": True}, {"action": "list", "id": RID},
                        {"action": "remove", "rows": ["1"]}, {"action": "download", "seq": row["seq"]}):
                response = await browser.post(PATH, data=json.dumps(bad), headers={"Content-Type": "application/json"})
                assert response.status == 400
            assert (await browser.post(PATH, data="not JSON")).status == 415
            assert not calls
            for code in ("denied", "gone", "rate_limited", "unavailable", "unavailable", "unavailable"):
                assert await post(browser, "refresh", seq=row["seq"], code=502) == {"error": code}
            assert history.entries(SCOPE) == [row]

    asyncio.run(run())
