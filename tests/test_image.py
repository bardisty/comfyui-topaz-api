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

from topaz_api import client, comfy_entrypoint, duplicates, history, image, live

POLL = image._poll


def test_guide_covers_every_priced_image_model_once():
    assert [item["model"] for item in image.MODEL_GUIDE] == list(image.MP_PER_CREDIT)
    assert all(item["goal"] and item["tip"] for item in image.MODEL_GUIDE)


@pytest.mark.parametrize("model,scale,cost", [
    ("Standard 2", 4, 1), ("Wonder 4", 4, 3), ("Bloom 2", 4, 9),
    ("Standard 2", 1, 1), ("Wonder 4", 2, 1), ("Bloom 2", 2, 3),
])
def test_price_rounds_up_each_image(model, scale, cost):
    size = 1024 * scale
    assert image.plan_batch((3, 1024, 1024, 3), model, scale, 0) == (size, size, 3 * cost)


@pytest.mark.parametrize("width,height,expected", [
    (0, 0, (2560, 1440)), (1920, 0, (1920, 1080)), (0, 1080, (1920, 1080)),
    (1000, 0, (1000, 563)), (1501, 1501, (1501, 1501)), (1, 0, (1, 1)),
])
def test_custom_image_targets_override_scale_and_price_each_output(width, height, expected):
    w, h = expected
    each = (w * h + 1_999_999) // 2_000_000
    assert image.plan_batch((3, 720, 1280, 3), "Bloom 2", 2, 0, width, height) == (w, h, 3 * each)
    assert image.plan_batch((3, 1280, 720, 3), "Bloom 2", 2, 0, height, width) == (h, w, 3 * each)


@pytest.mark.parametrize("width,height", [(-1, 0), (True, 0), (0, 20.5), (0, "50"), (None, 1),
                                          (32001, 1), (0, 32000), (20000, 20000)])
def test_invalid_or_oversized_image_target(width, height):
    with pytest.raises(ValueError):
        image.plan_batch((1, 720, 1280, 3), "Wonder 4", 1, 0, width, height)


def test_custom_price_limit_checked_before_key_or_upload(monkeypatch):
    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace())
    monkeypatch.setattr(image, "api_key", lambda: pytest.fail("must check cap before API access"))
    with pytest.raises(ValueError, match="Estimated 6 Topaz credits"):
        asyncio.run(image.TopazImageUpscale.execute(
            SimpleNamespace(shape=(2, 500, 1000, 3)), {"model": "Bloom 2"}, 1, 5, output_width=3000))


@pytest.mark.parametrize("model", image.MP_PER_CREDIT)
def test_crop_is_opt_in_and_part_of_recovery_identity(model):
    _, fields = image.request_fields({"model": model}, 2001, 1000)
    _, crop = image.request_fields({"model": model}, 2001, 1000, crop_to_fill=True)
    assert "crop_to_fill" not in fields and crop == fields | {"crop_to_fill": "true"}
    assert (fields["output_width"], fields["output_height"]) == ("2001", "1000")


def test_boundaries_and_cap_before_upload(monkeypatch):
    assert image.plan_batch((2, 2000, 3000, 3), "Standard 2", 2, 2) == (6000, 4000, 2)
    assert image.plan_batch((2, 2000, 3000, 4), "Standard 2", 2, 2) == (6000, 4000, 2)
    for shape in [(1, 200, 16001, 3), (1, 9000, 9000, 4), (1, 20, 20, 2), (1, 20, 20, 5), (0, 5, 5, 3)]:
        with pytest.raises(ValueError):
            image.plan_batch(shape, "Standard 2", 2, 0)
    for scale in (0, 7, True):
        with pytest.raises(ValueError):
            image.plan_batch((1, 512, 512, 3), "Standard 2", scale, 0)
    with pytest.raises(ValueError, match="max_credits"):
        image.plan_batch((1, 512, 512, 3), "Standard 2", 2, -1)
    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace())
    monkeypatch.setattr(image, "api_key", lambda: pytest.fail("must check cap before API access"))
    with pytest.raises(ValueError, match="Estimated 4 Topaz credits"):
        asyncio.run(image.TopazImageUpscale.execute(
            SimpleNamespace(shape=(2, 2001, 3000, 3)), {"model": "Standard 2"}, 2, 3))


def test_generative_requests_only_send_supported_settings():
    endpoint, fields = image.request_fields({"model": "Wonder 4", "sharpen": 1}, 3840, 2160)
    assert endpoint == "/enhance-gen/async"
    assert fields == {"model": "Wonder 4", "output_width": "3840", "output_height": "2160", "output_format": "png"}
    for prompt in ("  ", " clouds "):
        endpoint, fields = image.request_fields(
            {"model": "Bloom 2", "prompt": prompt, "creativity": 4, "seed": 17}, 90, 120)
        assert endpoint == "/enhance-gen/async"
        assert fields["autoprompt"] == ("false" if prompt.strip() else "true")
        assert fields.get("prompt") == (prompt.strip() or None)
        assert fields["creativity"] == "4" and fields["seed"] == "17"


def test_extension_includes_all_nodes():
    async def run():
        return await (await comfy_entrypoint()).get_node_list()

    from topaz_api.metadata import TopazExtractMetadata
    from topaz_api.video import TopazRetrieveVideo, TopazVideoUpscale
    assert asyncio.run(run()) == [TopazVideoUpscale, TopazRetrieveVideo, image.TopazImageUpscale,
                                  image.TopazRetrieveImage, TopazExtractMetadata]


def test_schema_supplies_live_estimate_settings():
    io = image.io
    io.Int.Input.reset_mock()
    io.DynamicCombo.Option.reset_mock()
    image.TopazImageUpscale.define_schema()
    assert io.Schema.call_args.kwargs["node_id"] == "TopazAPIImageUpscale"
    scale = next(c.kwargs for c in io.Int.Input.call_args_list if c.args[0] == "scale")
    assert scale["extra_dict"] == {"topaz_rates": image.MP_PER_CREDIT,
                                   "topaz_max_pixels": image.MAX_PIXELS, "topaz_max_side": 32000}
    assert [c.args[0] for c in io.DynamicCombo.Option.call_args_list] == list(image.MP_PER_CREDIT)


class Frame:
    def __init__(self, pixels):
        self.pixels = pixels

    def detach(self):
        return self

    float = cpu = detach

    def numpy(self):
        return self.pixels


class Batch:
    def __init__(self, size=2):
        self.shape = (size, 4, 6, 3)

    def __iter__(self):
        for index in range(self.shape[0]):
            yield Frame(np.full(self.shape[1:], index % 2, dtype=np.float32))


@pytest.mark.parametrize("options,size,cropped", [
    ({}, (12, 8), False),
    (dict(output_height=10, crop_to_fill=True), (15, 10), False),
    (dict(output_width=15, output_height=10, crop_to_fill=True), (15, 10), False),
    (dict(output_width=11, output_height=11, crop_to_fill=True), (11, 11), True),
])
def test_batch_round_trip_with_rate_limit_and_separate_storage(monkeypatch, options, size, cropped):
    # Exercise real multipart encoding, retries, polling, PNG conversion and download
    # with two local servers. Only the storage URL scheme check is stubbed for HTTP.
    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace(from_numpy=lambda a: a))
    monkeypatch.setattr(image.io, "NodeOutput", lambda *args, **kw: (*args, kw["ui"]))
    monkeypatch.setattr(image.comfy.model_management, "processing_interrupted", lambda: False)
    monkeypatch.setattr(image, "_https", lambda url, what: url)
    monkeypatch.setenv("TOPAZ_API_KEY", "test-secret")
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())
    uploads, polls, downloads = [], [], []

    async def storage(request):
        assert "X-API-Key" not in request.headers
        i = int(request.match_info["pid"])
        downloads.append(i)
        if len(downloads) == 1:
            return web.Response(status=502)
        if len(downloads) == 2:
            return web.Response(body=b"corrupt")
        buf = BytesIO()
        Image.new("RGB", size, (255 * i, 128, 0)).save(buf, format="PNG")
        return web.Response(body=buf.getvalue(), content_type="image/png")

    async def submit(request):
        assert request.headers["X-API-Key"] == "test-secret"
        fields = await request.post()
        assert fields["model"] == "Standard V2"
        assert (fields["output_width"], fields["output_height"]) == tuple(map(str, size))
        assert fields.get("crop_to_fill") == ("true" if cropped else None)
        assert fields["sharpen"] == "0.1" and fields["fix_compression"] == "0.5"
        with Image.open(fields["image"].file) as img:
            assert img.size == (6, 4) and img.format == "PNG"
            uploads.append(img.getpixel((0, 0))[0])
        if len(uploads) == 1:
            return web.Response(status=429)
        return web.json_response({"process_id": str(len(uploads) - 2)})

    async def status(request):
        pid = request.match_info["pid"]
        polls.append(pid)
        if len(polls) == 1:
            return web.Response(status=503)
        if len(polls) == 2:
            return web.json_response({"status": "Processing", "progress": 42})
        return web.json_response({"status": "Completed", "credits": 1})

    async def run():
        store = web.Application()
        store.router.add_get("/{pid}", storage)
        async with TestServer(store) as bucket:
            async def download(request):
                assert request.headers["X-API-Key"] == "test-secret"
                url = bucket.make_url("/" + request.match_info["pid"])
                return web.json_response({"download_url": str(url)})

            app = web.Application()
            app.router.add_post("/enhance/async", submit)
            app.router.add_get("/status/{pid}", status)
            app.router.add_get("/download/{pid}", download)
            async with TestServer(app) as topaz:
                monkeypatch.setattr(image, "API", str(topaz.make_url("/")).rstrip("/"))
                return await image.TopazImageUpscale.execute(Batch(), {"model": "Standard 2", "sharpen": 0.1}, 2,
                                                             **options)

    result, report, metadata, ui = asyncio.run(run())
    data = json.loads(metadata)
    assert data["media_type"] == "image" and data["operation"] == "upscale"
    assert data["input"] == dict(width=6, height=4, channels=3, batch_size=2)
    assert data["output"] == dict(width=size[0], height=size[1], channels=3)
    assert data["credits"] == dict(estimated_min=2, estimated_max=2, estimated_per_image=1, reported=2)
    assert data["settings"]["sharpen"] == "0.1"
    assert [item["id"] for item in data["items"]] == ["0", "1"]
    assert not any(item["reused"] for item in data["items"])
    assert "test-secret" not in metadata and "http" not in metadata
    assert uploads == [0, 0, 255] and polls == ["0", "0", "0", "1"]
    assert downloads == [0, 0, 0, 1]
    rows = history.entries(history.owner("test-secret", "default"))
    assert [(r["id"], r["model"], r["status"], r["credits"], r["low"], r["high"]) for r in rows] == [
        ("1", "Standard 2", "complete", 1, 1, 1), ("0", "Standard 2", "complete", 1, 1, 1)]
    assert all((r["delivered_width"], r["delivered_height"]) == size and r["filename"] is None for r in rows)
    assert result.shape == (2, size[1], size[0], 3) and result.dtype == np.float32
    np.testing.assert_allclose(result[:, 0, 0], [[0, 128 / 255, 0], [1, 128 / 255, 0]])
    assert report.splitlines() == [
        "Standard 2", f"6×4 → {size[0]}×{size[1]}, 2 images", "Topaz credits: 2 (estimated 2)", "0", "1",
    ]
    assert ui == {"text": (report,), "topaz_input": ([6, 4, 2],)}
    assert "test-secret" not in report


def test_poll_stops_on_failure_and_interrupt(monkeypatch):
    monkeypatch.setattr(image, "_json", AsyncMock(return_value={"status": "Failed", "message": "invalid"}))
    monkeypatch.setattr(image.comfy.model_management, "processing_interrupted", lambda: False)
    with pytest.raises(RuntimeError, match="failed: invalid"):
        asyncio.run(image._poll(None, "abc", None, 0))
    monkeypatch.setattr(image.comfy.model_management, "processing_interrupted", lambda: True)
    monkeypatch.setattr(image.comfy.model_management, "InterruptProcessingException", InterruptedError)
    with pytest.raises(InterruptedError, match="may still finish"):
        asyncio.run(image._poll(None, "abc", None, 0))
    image._json.assert_awaited_once()


@pytest.fixture
def mock_batch(monkeypatch):
    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace(from_numpy=lambda a: a))
    monkeypatch.setattr(image.io, "NodeOutput", lambda *args, **kw: args)
    monkeypatch.setattr(image.comfy.model_management, "processing_interrupted", lambda: False)
    monkeypatch.setenv("TOPAZ_API_KEY", "test-key")
    submit = AsyncMock(side_effect=["one", "two", "three", "four"])
    monkeypatch.setattr(image, "_submit", submit)
    monkeypatch.setattr(image, "_poll", AsyncMock(return_value={"status": "Completed", "credits": 1}))
    monkeypatch.setattr(image, "_download", AsyncMock(return_value=np.zeros((9, 13, 3), dtype=np.uint8)))
    return submit


def run_batch(limit=0, model="Wonder 4", size=2):
    return asyncio.run(image.TopazImageUpscale.execute(Batch(size), {"model": model}, 2, limit))


def test_list_items_take_turns(mock_batch, monkeypatch):
    # ComfyUI starts the node for every list item without waiting for the previous one.
    submitted = []

    async def submit(api, endpoint, fields, data):
        submitted.append(f"job-{len(submitted)}")
        return submitted[-1]

    async def run():
        release = asyncio.Event()

        async def download(api, storage, pid):
            await release.wait()
            return np.zeros((8, 12, 3), dtype=np.uint8)

        monkeypatch.setattr(image, "_submit", submit)
        monkeypatch.setattr(image, "_download", download)
        jobs = [asyncio.ensure_future(image.TopazImageUpscale.execute(Batch(1), {"model": "Wonder 4"}, 2, render_version=i))
                for i in range(10)]
        while len(submitted) < client.JOB_SLOTS["image"]:
            await asyncio.sleep(0.01)
        await asyncio.sleep(0.5)
        assert len(submitted) == 4
        release.set()
        return await asyncio.gather(*jobs)

    ids = [json.loads(data)["items"][0]["id"] for _, _, data in asyncio.run(run())]
    assert set(ids[:4]) == set(submitted[:4]) and sorted(ids) == sorted(submitted) and len(ids) == 10
    assert not client._slots["image"]


def test_queue_check_needs_a_key_only_for_a_certain_paid_run(monkeypatch):
    check = image.TopazImageUpscale.validate_inputs
    monkeypatch.delenv("TOPAZ_API_KEY", raising=False)
    with pytest.raises(client.KeyConfigError, match="No Topaz API key"):
        check()
    # A connected switch is None until it runs.
    assert check(estimate_only=True) is True and check(estimate_only=None) is True
    monkeypatch.setenv("TOPAZ_API_KEY", "test-key")
    assert check(model={"model": None}, max_credits=None, output_width=None, output_height=None) is True


def test_queue_check_uses_only_what_is_certain_before_the_image_arrives(monkeypatch):
    monkeypatch.setenv("TOPAZ_API_KEY", "test-key")
    bloom = dict(model={"model": "Bloom 2"}, max_credits=2)

    def check(**options):
        return image.TopazImageUpscale.validate_inputs(**bloom | options)

    with pytest.raises(ValueError, match="Estimated 3 Topaz credits"):
        check(output_width=2048, output_height=2048)
    assert check(output_width=2048, output_height=2048, estimate_only=True)
    assert check(output_width=2048, output_height=2048, max_credits=None)
    assert check(output_width=2048, output_height=0) and check(output_width=2048, output_height=None)
    with pytest.raises(ValueError, match="smaller output size"):
        check(output_width=20000, output_height=20000, max_credits=0)
    for bad in (dict(output_width=-1), dict(output_height=32001), dict(max_credits=-1)):
        with pytest.raises(ValueError):
            check(**bad)


@pytest.mark.parametrize("source,edge,expected", [
    ((1280, 720), 2048, (2048, 1152)), ((720, 1280), 2048, (1152, 2048)), ((1000, 1000), 1500, (1500, 1500)),
    ((1201, 800), 600, (600, 400)),
])
def test_long_edge_keeps_proportions_in_either_orientation(source, edge, expected):
    width, height = image.long_edge_target(*source, 0, 0, edge)
    assert image.plan_batch((1, source[1], source[0], 3), "Wonder 4", 1, 0, width, height)[:2] == expected


def test_long_edge_overrides_scale_and_is_saved_as_chosen(mock_batch, monkeypatch):
    def run(**options):
        return json.loads(asyncio.run(image.TopazImageUpscale.execute(Batch(1), {"model": "Wonder 4"}, 6, **options))[2])

    # The 6 × 4 test image is landscape.
    assert run(output_long_edge=15)["requested"] == dict(width=15, height=10)
    fields = mock_batch.await_args.args[2]
    assert (fields["output_width"], fields["output_height"]) == ("15", "10") and "output_long_edge" not in fields
    assert history.entries(history.owner("test-key", "default"))[0]["settings"] == dict(output_long_edge=15)
    # The same size reached another way is the same job.
    assert run(output_width=15)["items"][0]["reused"]
    for options in (dict(output_width=15), dict(output_height=10)):
        with pytest.raises(ValueError, match="not both"):
            run(output_long_edge=15, **options)
        with pytest.raises(ValueError, match="not both"):
            image.TopazImageUpscale.validate_inputs(output_long_edge=15, **options)
    with pytest.raises(ValueError, match="between 0 and 32,000"):
        image.TopazImageUpscale.validate_inputs(output_long_edge=32001)
    assert image.TopazImageUpscale.validate_inputs(output_long_edge=None, output_width=15)
    for bad in (-1, 1.5, True, "50"):
        with pytest.raises(ValueError, match="whole number"):
            run(output_long_edge=bad)


def test_long_edge_stays_last_so_saved_widget_positions_still_match():
    image.io.Schema.reset_mock()
    image.io.Int.Input.reset_mock()
    image.TopazImageUpscale.define_schema()
    assert image.io.Int.Input.call_args_list[-1].args == ("output_long_edge",)
    assert image.io.Schema.call_args.kwargs["inputs"][-1] is image.io.Int.Input.return_value


def test_history_keeps_the_node_settings_but_only_notes_a_prompt(mock_batch, _history_directory):
    def run(model, **options):
        asyncio.run(image.TopazImageUpscale.execute(Batch(1), model, 2, **options))
        return history.entries(history.owner("test-key", "default"))[0]["settings"]

    assert run({"model": "Redefine", "prompt": " secret garden ", "texture": 4}, output_width=24) == dict(
        creativity=3, seed=1, creativity_boost=True, detail_level=1, texture=4, output_width=24, prompted=True)
    assert run({"model": "Standard 2", "sharpen": 0.1 + 0.2}, output_width=9, output_height=9, crop_to_fill=True) == dict(
        sharpen=0.3, denoise=0.5, fix_compression=0.5, output_width=9, output_height=9, crop_to_fill=True)
    assert run({"model": "Wonder 4"}) == dict(scale=2)
    assert b"secret garden" not in (_history_directory / "__topaz_api" / "history.sqlite3").read_bytes()


def test_batch_steps_name_the_image_and_end_with_the_run(monkeypatch, mock_batch):
    seen = []
    monkeypatch.setattr(live, "send", lambda event, data: seen.append((data["text"], data.get("percent"))))
    poll = [{"status": "Pending"}, {"status": "Processing", "progress": 0}, {"status": "Processing", "progress": 55}, {"status": "Completed", "credits": 1}] * 2
    monkeypatch.setattr(image, "_json", AsyncMock(side_effect=poll))
    monkeypatch.setattr(image, "_poll", POLL)
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())
    run_batch()
    assert seen == [(f"Image {i} of 2. {text}", percent) for i in (1, 2) for text, percent in (
        ("Uploading", None), ("Queued at Topaz", None), ("Processing at Topaz", None),
        ("Processing at Topaz", 55))] + [("", None)]


def test_stop_drops_list_items_that_are_still_waiting(mock_batch, monkeypatch):
    stopped = False

    async def poll(*args, **kwargs):
        nonlocal stopped
        stopped = True
        await asyncio.sleep(60)

    monkeypatch.setattr(image, "_poll", poll)
    monkeypatch.setattr(image, "_cancel", AsyncMock())
    monkeypatch.setattr(image.comfy.model_management, "processing_interrupted", lambda: stopped)
    interrupted = image.comfy.model_management.InterruptProcessingException

    async def run():
        jobs = [asyncio.ensure_future(image.TopazImageUpscale.execute(Batch(1), {"model": "Wonder 4"}, 2, render_version=i))
                for i in range(10)]
        await asyncio.wait(jobs)
        return [type(job.exception()) for job in jobs]

    assert asyncio.run(run()) == [interrupted] * 10
    assert 1 <= mock_batch.await_count <= client.JOB_SLOTS["image"]
    assert not client._slots["image"]


def test_new_models_keep_separate_jobs_and_history_names(mock_batch):
    def run(strength, **extra):
        model = {"model": "Recover 3", "enhancement_strength": strength, **extra}
        return asyncio.run(image.TopazImageUpscale.execute(Batch(), model, 2, 2))

    run(5)
    _, report, data = run(5.0, prompt="stale")
    assert "stale" not in data
    assert "Reused 2" in report and mock_batch.await_count == 2
    run(6)
    assert mock_batch.await_count == 4
    assert all(call.args[1] == "/enhance-gen/async" and "prompt" not in call.args[2]
               for call in mock_batch.await_args_list)
    assert {r["model"] for r in history.entries(history.owner("test-key", "default"))} == {"Recover 3"}


def test_repeat_recovers_partial_batch_and_rounded_sizes_without_another_charge(mock_batch, monkeypatch):
    data = np.zeros((9, 13, 3), dtype=np.uint8)
    image._download.side_effect = [data, OSError("interrupted download")]
    with pytest.raises(RuntimeError, match="image 2/2. Process IDs: one, two") as exc:
        run_batch()
    assert "Reported credits: 2" in str(exc.value)
    duplicates._recent.clear()  # Restart between the interrupted download and retry.
    image._download.side_effect = None
    output, report, metadata = run_batch(2)
    data = json.loads(metadata)
    assert data["requested"] == dict(width=12, height=8) and data["output"]["width"] == 13
    assert all(item["reused"] for item in data["items"])
    assert output.shape == (2, 9, 13, 3) and "received 13×9" in report
    assert "Reused 2" in report
    run_batch(3)
    assert mock_batch.await_count == 2
    rows = history.entries(history.owner("test-key", "default"))
    assert len(rows) == 2
    assert all((r["width"], r["height"], r["delivered_width"], r["delivered_height"]) == (12, 8, 13, 9)
               for r in rows)
    monkeypatch.setenv("TOPAZ_API_KEY", "other-key")
    run_batch()
    assert mock_batch.await_count == 4


@pytest.mark.parametrize("size,other_jobs", [(6, 0), (3, 3), (4, 3)])
def test_retry_only_submits_positions_missing_at_batch_start(mock_batch, monkeypatch, size, other_jobs):
    monkeypatch.setattr(history, "LIMIT", 5)
    scope = history.owner("test-key", "default")
    mock_batch.side_effect = (f"pic-{i}" for i in range(2 * size))
    run_batch(size=size)
    for i in range(other_jobs):
        asyncio.run(history.record("test-key", "video", f"video-{i}"))
    missing = size + other_jobs - history.LIMIT
    assert [r["id"] for r in history.entries(scope) if r["kind"] == "image"] == [
        f"pic-{i}" for i in reversed(range(missing, size))]

    duplicates._recent.clear()  # Restart with only the retained IDs.
    _, report, metadata = run_batch(size=size)
    items = json.loads(metadata)["items"]
    assert mock_batch.await_count == size + missing
    assert [(item["id"], item["reused"]) for item in items] == [
        (f"pic-{size + i}", False) if i < missing else (f"pic-{i}", True) for i in range(size)]
    assert f"Reused {size - missing} of {size}" in report
    assert len(history.entries(scope)) == history.LIMIT


def test_memory_only_retry_survives_cache_eviction(mock_batch, monkeypatch, _history_directory):
    monkeypatch.setenv("TOPAZ_API_DISABLE_HISTORY", "1")
    monkeypatch.setattr(duplicates, "_RECENT_LIMIT", 1)
    run_batch()
    _, _, metadata = run_batch()
    assert [(item["id"], item["reused"]) for item in json.loads(metadata)["items"]] == [
        ("three", False), ("two", True)]
    assert mock_batch.await_count == 3 and len(duplicates._recent) == 1
    assert not list(_history_directory.iterdir())


def test_batch_does_not_restore_cleared_history(mock_batch):
    scope = history.owner("test-key", "default")
    run_batch()
    duplicates._recent.clear()

    async def clear_during_download(*args):
        rows = history.entries(scope)
        history.entries(scope, [row["seq"] for row in rows])
        return image._download.return_value

    image._download.side_effect = clear_during_download
    assert "Reused 2" in run_batch()[1]
    assert not history.entries(scope)
    duplicates._recent.clear()
    image._download.side_effect = None
    assert "three\nfour" in run_batch()[1]
    assert mock_batch.await_count == 4


def test_batch_checks_for_newer_matches_and_failures_before_using_snapshot():
    async def run():
        for token in (b"newer", b"failed"):
            await history.record("key", "image", token.decode(), fingerprint=token)
        snapshot = await duplicates.image_snapshot("key")
        await history.record("key", "image", "new", fingerprint=b"newer")
        await history.Job(history.execution_scope("key"), "image", "failed").update("failed")
        for token, expected in ((b"newer", "new"), (b"failed", "")):
            async with duplicates.claim("key", "image", token, lambda: None, snapshot=snapshot) as job:
                assert job.id == expected

    asyncio.run(run())


def test_render_versions_can_be_revisited_without_more_submissions(mock_batch):
    def render(version):
        _, report, data = asyncio.run(image.TopazImageUpscale.execute(
            Batch(), {"model": "Wonder 4"}, 2, render_version=version))
        return report, [item["id"] for item in json.loads(data)["items"]]

    assert render(0)[1] == ["one", "two"]
    assert render(1)[1] == ["three", "four"]
    duplicates._recent.clear()
    for version, expected in [(0, ["one", "two"]), (1, ["three", "four"])]:
        report, ids = render(version)
        assert "Reused 2" in report and ids == expected
    assert mock_batch.await_count == 4
    assert all("render_version" not in call.args[2] for call in mock_batch.await_args_list)


def test_matching_image_is_read_only_even_if_interrupted(mock_batch, monkeypatch):
    run_batch()
    duplicates._recent.clear()
    cancel = AsyncMock()
    monkeypatch.setattr(image, "_cancel", cancel)
    image._poll.side_effect = image.comfy.model_management.InterruptProcessingException()
    with pytest.raises(image.comfy.model_management.InterruptProcessingException):
        run_batch()
    assert image._poll.await_args.kwargs["recovering"]
    cancel.assert_not_awaited()
    image._poll.side_effect = None
    assert "Reused 2" in run_batch()[1]
    assert mock_batch.await_count == 2


def test_matching_uses_prompt_but_omits_it_from_history(mock_batch, _history_directory):
    def render(prompt):
        return asyncio.run(image.TopazImageUpscale.execute(
            Batch(), {"model": "Redefine", "prompt": prompt, "seed": 23}, 2))

    render("PRIVATE first")
    render("PRIVATE second")
    duplicates._recent.clear()
    assert "Reused 2" in render("PRIVATE first")[1]
    rows = history.entries(history.owner("test-key", "default"))
    assert len(rows) == 4 and all("fingerprint" not in row for row in rows)
    db = _history_directory / "__topaz_api" / "history.sqlite3"
    contents = db.read_bytes()
    assert all(value not in contents for value in (b"PRIVATE", b"test-key", b"\x89PNG"))


def test_profile_separates_in_memory_and_persistent_matches(mock_batch, monkeypatch):
    user = "alice"
    monkeypatch.setattr(history, "_executing_profile", lambda: user)
    run_batch()
    user = "bob"
    assert "three\nfour" in run_batch()[1]
    duplicates._recent.clear()
    user = "alice"
    assert "one\ntwo" in run_batch()[1]
    user = None
    with pytest.raises(RuntimeError, match="profile"):
        run_batch()
    assert mock_batch.await_count == 4


def test_storage_failure_stops_before_upload_but_disabled_history_uses_memory(mock_batch, _history_directory, monkeypatch):
    path = _history_directory / "__topaz_api"
    path.write_bytes(b"not a directory")
    with pytest.raises(RuntimeError, match="check Topaz job history"):
        run_batch()
    mock_batch.assert_not_awaited()
    monkeypatch.setenv("TOPAZ_API_DISABLE_HISTORY", "1")
    run_batch()
    assert "Reused 2" in run_batch()[1]
    assert mock_batch.await_count == 2 and path.read_bytes() == b"not a directory"


def test_snapshot_failure_allows_cached_recovery_but_blocks_new_jobs(mock_batch, monkeypatch):
    run_batch()
    monkeypatch.setattr(history, "image_matches", MagicMock(side_effect=OSError()))
    assert "Reused 2" in run_batch()[1]
    with pytest.raises(RuntimeError, match="check Topaz job history"):
        run_batch(model="Standard 2")
    assert mock_batch.await_count == 2


def test_active_image_prompt_stays_out_of_metadata(mock_batch):
    _, _, data = asyncio.run(image.TopazImageUpscale.execute(
        Batch(), {"model": "Redefine", "prompt": "PRIVATE prompt", "seed": 23}, 2))
    assert mock_batch.await_args.args[2]["prompt"] == "PRIVATE prompt"
    assert "PRIVATE" not in data and "test-key" not in data
    assert json.loads(data)["settings"]["seed"] == "23"


def test_terminal_failures_can_be_replaced_without_repeating_completed_images(mock_batch):
    async def fail_second(api, pid, progress, index, remaining, entry):
        if pid == "two":
            await entry.observe({"status": "failed"})
            raise image._JobFailed("failed")
        return {"credits": 1}

    image._poll.side_effect = fail_second
    with pytest.raises(RuntimeError, match="failed"):
        run_batch()
    duplicates._recent.clear()
    image._poll.side_effect = None
    _, report, _ = run_batch()
    assert mock_batch.await_count == 3
    assert "one\nthree" in report


@pytest.mark.parametrize("pid", ["accepted", ""])
def test_concurrent_submissions_share_only_confirmed_ids(monkeypatch, pid):
    monkeypatch.setattr(image, "_interrupted", lambda: False)

    def claim(model="a", data=b"data"):
        token = duplicates.image_fingerprint("key", 0, "/enhance", {"model": model}, 0, data)
        return duplicates.claim("key", "image", token, image._check_interrupt)

    async def second():
        async with claim() as job:
            return job.id

    async def run():
        async with claim() as job:
            other = asyncio.create_task(second())
            await asyncio.sleep(0)
            assert not other.done()
            job.remember(pid)
        if pid:
            assert await other == pid
        else:
            with pytest.raises(RuntimeError, match="without a reusable ID"):
                await other
        for model, data in [("b", b"data"), ("a", b"different")]:
            async with claim(model, data) as job:
                assert not job.id

    asyncio.run(run())


def test_refusals_say_what_to_do_and_only_offer_recovery_for_submitted_images(mock_batch):
    def refuse(code):
        return image.TopazHTTPError("POST", "/image/v1/enhance/async", code, '{"message": "RAW"}')

    mock_batch.side_effect = refuse(401)
    with pytest.raises(RuntimeError) as error:
        run_batch()
    text = str(error.value)
    assert "Check API key & balance" in text and "HTTP 401" in text and "Nothing was submitted" in text
    assert not any(word in text for word in ("RAW", "Process IDs", "Retrieve Image", "dashboard"))
    mock_batch.side_effect = ["one", refuse(402)]
    with pytest.raises(RuntimeError) as error:
        run_batch(size=5, model="Bloom 2")
    text = str(error.value)
    assert "Add credits" in text and "Process IDs: one. Completed: 1" in text
    assert "reuses the finished ones" in text and "About 4 credits needed for 4 images." in text
    assert "dashboard" not in text
    mock_batch.side_effect = refuse(422)
    with pytest.raises(RuntimeError, match="RAW"):
        run_batch(size=1, model="Standard 2")
    mock_batch.side_effect = RuntimeError("Topaz submission could not be confirmed.")
    with pytest.raises(RuntimeError, match="No process ID confirmed"):
        run_batch(size=1, model="Recover 3")


def test_cost_drift_stops_before_next_submission(mock_batch):
    image._poll.return_value = {"credits": 2}
    with pytest.raises(RuntimeError, match="higher costs"):
        run_batch(2)
    assert mock_batch.await_count == 1
    _, report, _ = run_batch(4)
    assert "WARNING Image 1" in report
    run_batch(2)
    assert mock_batch.await_count == 2
    assert image._credits({"credits": True}) is None


@pytest.mark.parametrize("reason", ["interrupt", "deadline", "quote"])
@pytest.mark.parametrize("cancel_status", [204, 409])
def test_best_effort_cancel(monkeypatch, reason, cancel_status):
    session = MagicMock()
    session.delete.return_value.__aenter__.return_value.status = cancel_status
    monkeypatch.setattr(image.comfy.model_management, "processing_interrupted", lambda: reason == "interrupt")
    if reason == "deadline":
        monkeypatch.setattr(image, "TIMEOUT_SECONDS", 0)
    monkeypatch.setattr(image, "_json", AsyncMock(return_value={"status": "Processing", "credits": 3}))
    job = duplicates.Match("pid")
    expected = image.comfy.model_management.InterruptProcessingException if reason == "interrupt" else image._StopJob
    with pytest.raises(expected):
        asyncio.run(image._wait(session, job, None, 0, 1))
    session.delete.assert_called_once()
    assert session.delete.call_args.args[0] == image.API + "/cancel/pid"
    assert not session.delete.call_args.kwargs["allow_redirects"]
    assert job.id == ("" if cancel_status == 204 else "pid")


@pytest.mark.parametrize("error", [asyncio.TimeoutError(), aiohttp.ClientConnectionError(), {"process_id": ".."}, {}])
def test_ambiguous_post_never_retried(monkeypatch, error):
    monkeypatch.setattr(image.comfy.model_management, "processing_interrupted", lambda: False)
    session = MagicMock()
    if isinstance(error, dict):
        response = session.request.return_value.__aenter__.return_value
        response.status = 200
        response.headers = {}
        response.text = AsyncMock(return_value="{}")
        response.json = AsyncMock(return_value=error)
    else:
        session.request.side_effect = error
    with pytest.raises(RuntimeError, match="charge twice"):
        asyncio.run(image._submit(session, "/enhance/async", {}, b"data"))
    session.request.assert_called_once()


def test_download_refuses_insecure_redirect_and_omits_signature(monkeypatch):
    monkeypatch.setattr(image.comfy.model_management, "processing_interrupted", lambda: False)
    monkeypatch.setattr(image, "_json", AsyncMock(return_value={"download_url": "https://files.test/?sig=secret"}))
    storage = MagicMock()
    response = storage.get.return_value.__aenter__.return_value
    response.status = 302
    response.headers = {"Location": "http://other.test/?sig=secret"}
    with pytest.raises(RuntimeError, match="https") as exc:
        asyncio.run(image._download(None, storage, "one"))
    assert "secret" not in str(exc.value)
    storage.get.assert_called_once()
    assert not storage.get.call_args.kwargs["allow_redirects"]


def test_exhausted_transfer_refreshes_links_without_exposing_them(monkeypatch):
    monkeypatch.setattr(image.comfy.model_management, "processing_interrupted", lambda: False)
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())
    monkeypatch.setattr(image, "_json", AsyncMock(return_value={"download_url": "https://test/?sig=secret"}))
    storage = MagicMock()
    storage.get.side_effect = aiohttp.ClientError("https://test/?sig=secret")
    with pytest.raises(RuntimeError, match="decode Topaz one") as exc:
        asyncio.run(image._download(None, storage, "one"))
    assert "secret" not in str(exc.value)
    assert image._json.await_count == storage.get.call_count == 3


def test_prompt_scoped_stop_during_async_wait(monkeypatch):
    run = SimpleNamespace(prompt_id="current", interrupted=False)
    executor = SimpleNamespace(runs=[run], turn_holder=None)
    queue = SimpleNamespace(interrupt_prompt=SimpleNamespace(__self__=executor))
    server = SimpleNamespace(instance=SimpleNamespace(prompt_queue=queue))
    monkeypatch.setitem(sys.modules, "server", SimpleNamespace(PromptServer=server))
    monkeypatch.setitem(sys.modules, "comfy_execution.utils", SimpleNamespace(get_executing_context=lambda: run))
    monkeypatch.setattr(image.comfy.model_management, "processing_interrupted", lambda: True)
    assert not image._interrupted()  # another prompt was stopped
    monkeypatch.setattr(image.comfy.model_management, "processing_interrupted", lambda: False)
    run.interrupted = True
    assert image._interrupted()
    session = MagicMock()
    session.delete.return_value.__aenter__.return_value.status = 204
    with pytest.raises(image.comfy.model_management.InterruptProcessingException):
        asyncio.run(image._wait(session, duplicates.Match("active"), None, 0, None))
    session.delete.assert_called_once()


def test_submit_recovers_header_before_reading_body_and_distinguishes_rejection(monkeypatch):
    monkeypatch.setattr(image, "_interrupted", lambda: False)
    session = MagicMock()
    response = session.request.return_value.__aenter__.return_value
    response.status = 200
    response.headers = {"X-Process-ID": "known"}
    response.text = AsyncMock(side_effect=aiohttp.ClientPayloadError())
    assert asyncio.run(image._submit(session, "/enhance/async", {}, b"data")) == "known"
    response.text.assert_not_called()
    response.status = 413
    response.text = AsyncMock(return_value="too large")
    with pytest.raises(image.TopazHTTPError, match="413"):
        asyncio.run(image._submit(session, "/enhance/async", {}, b"data"))


@pytest.mark.parametrize("code,age_days", [(410, 0), (404, 7)])
def test_expired_id_requires_explicit_new_run(mock_batch, monkeypatch, code, age_days):
    run_batch()
    now = history._now() + age_days * 86400000
    monkeypatch.setattr(history, "_now", lambda: now)
    if age_days:
        duplicates._recent.clear()
    image._poll.side_effect = image.TopazHTTPError("GET", "/status/one", code, "PRIVATE")
    with pytest.raises(RuntimeError, match="A new run may charge again") as error:
        run_batch()
    assert "PRIVATE" not in str(error.value) and mock_batch.await_count == 2
    sibling, original = history.entries(history.execution_scope("test-key"))
    assert original["status"] == "expired" and original["completed"] and original["credits"] == 1
    assert sibling["status"] == "complete"
    duplicates._recent.clear()
    image._poll.side_effect = None
    assert "three\ntwo" in run_batch()[1]
    assert mock_batch.await_count == 3


@pytest.mark.parametrize("code", [404, 410])
def test_old_image_download_error_does_not_expire_match(mock_batch, monkeypatch, code):
    run_batch()
    now = history._now() + 8 * 86400000
    monkeypatch.setattr(history, "_now", lambda: now)
    duplicates._recent.clear()
    image._download.side_effect = image.TopazHTTPError("GET", "/download/one", code, "PRIVATE")
    with pytest.raises(RuntimeError, match="matching image one"):
        run_batch()
    duplicates._recent.clear()
    image._download.side_effect = None
    assert "one\ntwo" in run_batch()[1] and mock_batch.await_count == 2


@pytest.mark.parametrize("size", [1, 2])
def test_image_expired_by_retrieve_overrides_cached_match(mock_batch, size):
    run_batch(size=size)
    image._poll.side_effect = image.TopazHTTPError("GET", "/status/one", 410, "gone")
    with pytest.raises(RuntimeError, match="not found or expired"):
        asyncio.run(image.TopazRetrieveImage.execute("one"))
    image._poll.side_effect = None
    report = run_batch(size=size)[1]
    assert ("three\ntwo" if size == 2 else "two") in report
    assert mock_batch.await_count == size + 1


def test_expired_row_cannot_discard_a_newer_unsaved_image(mock_batch, monkeypatch):
    run_batch(size=1)
    asyncio.run(history.Job(history.execution_scope("test-key"), "image", "one").update("expired"))
    with monkeypatch.context() as patch:
        def fail(*args):
            raise OSError()

        patch.setattr(history.Job, "_insert", fail)
        assert "Could not save" in run_batch(size=1)[1]
    assert "two" in run_batch(size=1)[1]
    assert mock_batch.await_count == 2


def test_new_id_survives_initial_status_not_found(mock_batch):
    image._poll.side_effect = image.TopazHTTPError("GET", "/status/one", 404, "not visible yet")
    with pytest.raises(RuntimeError, match="Process IDs: one"):
        run_batch()
    duplicates._recent.clear()
    with pytest.raises(RuntimeError, match="matching image one"):
        run_batch()
    duplicates._recent.clear()
    image._poll.side_effect = None
    _, report, _ = run_batch()
    assert "one\ntwo" in report
    assert mock_batch.await_count == 2


def test_failed_sibling_branch_prevents_next_submission(mock_batch, monkeypatch):
    context = SimpleNamespace(prompt_id="stopped", interrupted=False)
    executor = SimpleNamespace(runs=[context], turn_holder=None)
    queue = SimpleNamespace(interrupt_prompt=SimpleNamespace(__self__=executor))
    server = SimpleNamespace(instance=SimpleNamespace(prompt_queue=queue))
    monkeypatch.setitem(sys.modules, "server", SimpleNamespace(PromptServer=server))
    monkeypatch.setitem(sys.modules, "comfy_execution.utils", SimpleNamespace(get_executing_context=lambda: context))

    async def finish_first(*args):
        executor.runs.clear()
        return np.zeros((8, 12, 3), dtype=np.uint8)

    image._download.side_effect = finish_first
    with pytest.raises(image.comfy.model_management.InterruptProcessingException):
        run_batch()
    mock_batch.assert_awaited_once()


def test_status_retries_malformed_responses_without_resubmitting(monkeypatch):
    monkeypatch.setattr(image, "_interrupted", lambda: False)
    monkeypatch.setattr(asyncio, "sleep", AsyncMock())
    session = MagicMock()
    response = session.request.return_value.__aenter__.return_value
    response.status = 200
    response.text = AsyncMock(return_value="nonempty")
    response.json = AsyncMock(side_effect=[None, [], 3, {}, {"status": " "}, {"status": "Completed"}])
    assert asyncio.run(image._poll(session, "abc", None, 0)) == {"status": "Completed"}
    assert session.request.call_count == 6
    assert all(call.args[0] == "GET" for call in session.request.call_args_list)
    response.json = AsyncMock(return_value="bad")
    with pytest.raises(RuntimeError, match="status/abc.*nonempty status"):
        asyncio.run(image._poll(session, "abc", None, 0))
    assert response.json.await_count == 6


def test_stop_during_rate_limit_backoff_blocks_next_post(monkeypatch):
    session = MagicMock()
    response = session.request.return_value.__aenter__.return_value
    response.status = 429
    response.headers = {"Retry-After": "60"}
    monkeypatch.setattr(image, "_interrupted", lambda: session.request.called)
    with pytest.raises(image.comfy.model_management.InterruptProcessingException):
        asyncio.run(image._submit(session, "/enhance/async", {}, b"data"))
    session.request.assert_called_once()


def test_partial_credit_report(mock_batch):
    image._poll.side_effect = [{"credits": 1}, {}]
    _, report, _ = run_batch()
    assert "Topaz credits: 1 (1 unknown)" in report
    assert image._reported([None, None]) == "not reported"
