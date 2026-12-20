import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from topaz_api import TopazAPIExtension, account, history, video, video_jobs, video_preview

RID = "3f7e5388-a840-428d-93c1-fba47a7dedaa"


class Clip:
    def __init__(self, path=None):
        self.path = path

    def get_stream_source(self):
        return self.path

    def get_dimensions(self):
        return 1280, 720

    def get_frame_rate(self):
        return 24

    def get_frame_count(self):
        return 120

    def save_to(self, path, **kwargs):
        Path(path).write_bytes(b"local conversion")


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setenv("TOPAZ_API_KEY", "local-test-key")
    monkeypatch.setattr(video.folder_paths, "get_temp_directory", lambda: str(tmp_path))
    monkeypatch.setattr(video.folder_paths, "get_input_directory", lambda: str(tmp_path))
    monkeypatch.setattr(video.folder_paths, "get_save_image_path", lambda *a: (str(tmp_path), "clip", 1, "", ""))
    monkeypatch.setattr(video.InputImpl, "VideoFromFile", Clip, raising=False)
    monkeypatch.setattr(video.io, "NodeOutput", lambda *args, **kwargs: (*args, kwargs["ui"]))
    monkeypatch.setattr(video, "_interrupted", lambda: False)
    monkeypatch.setitem(sys.modules, "comfy_execution.graph", SimpleNamespace(ExecutionBlocker=lambda msg: "blocked"))
    monkeypatch.setattr(video, "_json", AsyncMock())
    monkeypatch.setattr(account, "_json", video._json)
    monkeypatch.setattr(video.video_upload, "_put", AsyncMock(return_value=(200, "etag")))
    monkeypatch.setattr(video_jobs, "_interrupted", lambda: False)
    monkeypatch.setattr(video_jobs, "_json", video._json)
    monkeypatch.setattr(video_jobs, "_download", AsyncMock())
    monkeypatch.setattr(video_jobs, "media_info", lambda _: (2560, 1440, "mp4"))
    return dict(video=Clip(), model={"model": "Proteus", "parameters": "Auto"}, resolution="2x source",
                interpolation={"interpolation": "off"}, encoder="H265 10-bit", compression="Low",
                filename_prefix="video/topaz")


def run(settings, **options):
    return asyncio.run(video.TopazVideoUpscale.execute(**settings, **options))


@pytest.mark.parametrize("cost", [None, [], [0], [1, 1, 1], [-1, 1], [2, 1], ["1", 2], [1, True],
                                  [0.0, 1], [1, float("nan")], 0, {"min": 0, "max": 1}])
def test_capped_run_requires_valid_range(setup, cost, tmp_path):
    video._json.return_value = {"requestId": "new", "estimates": {"cost": cost}}
    with pytest.raises(ValueError, match="valid credit estimate"):
        run(setup, max_credits=10)
    assert video._json.await_count == 1
    video.video_upload._put.assert_not_awaited()
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("options", [{"max_credits": -1}, {"max_credits": False}, {"max_credits": 1.5},
                                     {"estimate_only": 0}, {"estimate_only": "false"}])
def test_invalid_controls_fail_before_request(setup, options):
    with pytest.raises(ValueError):
        run(setup, **options)
    video._json.assert_not_awaited()


@pytest.mark.parametrize("estimate_only", [True, False])
def test_converted_mp4_size_checked_before_quote(setup, monkeypatch, tmp_path, estimate_only):
    monkeypatch.setattr(video.video_upload, "SIZE_LIMIT", len(b"local conversion"))
    with pytest.raises(ValueError, match="under 100 GB"):
        run(setup, estimate_only=estimate_only)
    video._json.assert_not_awaited()
    video.video_upload._put.assert_not_awaited()
    assert not list(tmp_path.iterdir())


def test_invalid_custom_size_stops_before_conversion_or_quote(setup, monkeypatch):
    monkeypatch.setattr(Clip, "save_to", lambda *a, **k: pytest.fail("unexpected conversion"))
    with pytest.raises(ValueError, match="multiple of 4"):
        run(setup, output_width=1921)
    video._json.assert_not_awaited()


def test_custom_target_matches_canvas_estimate_only_and_paid_request(setup, tmp_path):
    (tmp_path / "clip.mp4").write_bytes(b"0000ftypvideo bytes")
    settings = dict(setup, output_width=1920, max_credits=5)
    body, limit = video_preview.preview_request(dict(settings, file="clip.mp4"))
    assert limit == 5 and body["output"]["resolution"] == dict(width=1920, height=1080)
    created = {"requestId": RID, "estimates": {"cost": [3, 5]}}
    video._json.side_effect = [
        created, {"available_credits": 10}, created, {"urls": ["https://storage/upload"]}, {},
        {"status": "complete", "download": {"url": "https://storage/download"}},
    ]
    _, estimate, _ = run(settings, estimate_only=True)
    assert "1920×1080" in estimate
    video_jobs._download.side_effect = lambda download, path: Path(path).write_bytes(b"result")
    _, report, _ = run(settings)
    assert "WARNING Requested 1920×1080, received 2560×1440" in report
    assert [call.kwargs["json"]["output"] for call in video._json.await_args_list if call.args[1] == "POST"] == [
        body["output"], body["output"]]


def test_changed_aspect_ratio_warns_and_uses_new_quote_for_limit(setup):
    quote = {"requestId": RID, "estimates": {"cost": [2, 4]}}
    video._json.side_effect = [quote, {"available_credits": 10}, quote]
    settings = dict(setup, output_width=1920, output_height=1920, max_credits=3)
    _, report, _ = run(settings, estimate_only=True)
    assert "1920×1920" in report and "aspect ratio" in report
    with pytest.raises(ValueError, match="max_credits"):
        run(settings)
    assert [call.args[1] for call in video._json.await_args_list] == ["POST", "GET", "POST"]
    video.video_upload._put.assert_not_awaited()


def test_estimate_only_checks_upper_bound_and_balance_without_accepting(setup, tmp_path):
    setup["interpolation"] = dict(interpolation="Apollo", fps=48, slowmo=2, remove_duplicates=False)
    video._json.side_effect = [{"requestId": "quote", "estimates": {"cost": [5, 8]}}, {"available_credits": 7}]
    blocked, report, ui = run(setup, estimate_only=True, max_credits=6)
    assert blocked == "blocked" and ui == {"text": (report,)}
    assert "5–8 credits" in report and "Over max_credits (6)" in report and "available credits" in report
    assert "Input: 1280×720 @ 24 fps, 120 frames, 5.00 s" in report
    assert f"{len(b'local conversion')} bytes prepared for upload" in report
    assert "2560×1440 @ 48 fps, ~480 frames, 10.00 s" in report
    assert [c.args[1:] for c in video._json.await_args_list] == [("POST", video.API + "/"), ("GET", account.BALANCE_API)]
    assert video._json.await_args_list[0].kwargs["json"]["source"]["size"] == len(b"local conversion")
    video.video_upload._put.assert_not_awaited()
    video_jobs._download.assert_not_awaited()
    assert not list(tmp_path.iterdir())
    assert not history.entries(history.owner("local-test-key", "default"))


def test_new_quote_rechecked_for_paid_run_even_after_successful_preview(setup):
    video._json.side_effect = [
        {"requestId": "first", "estimates": {"cost": [1, 1]}}, asyncio.TimeoutError(),
        {"requestId": "second", "estimates": {"cost": [1, 5]}},
    ]
    _, report, _ = run(setup, estimate_only=True, max_credits=4)
    assert "1 credit" in report and "Could not check" in report
    with pytest.raises(ValueError, match="1–5 credits.*max_credits.*4.*No credits reserved"):
        run(setup, max_credits=4)
    assert [c.args[1] for c in video._json.await_args_list] == ["POST", "GET", "POST"]
    video.video_upload._put.assert_not_awaited()


@pytest.mark.parametrize("options,quote", [({}, None), ({"max_credits": 0}, [5, 500]),
                                            ({"max_credits": 5}, [3, 5]), ({"max_credits": 1}, [0, 0])])
def test_paid_request_accepts_same_id_at_limit_and_preserves_uncapped_workflows(setup, options, quote, tmp_path):
    video._json.side_effect = [
        {"requestId": RID, "estimates": {"cost": quote}}, {"urls": ["https://storage/upload"]}, {},
        {"status": "complete", "download": {"url": "https://storage/download"}, "estimates": {"cost": [6, 6]}},
    ]
    video_jobs._download.side_effect = lambda download, path: Path(path).write_bytes(b"result")
    clip, report, _ = run(setup, **options)
    assert Path(clip.path).read_bytes() == b"result"
    assert "Topaz credit estimate: 6 credits" in report
    assert ("WARNING" in report) == bool(options.get("max_credits"))
    assert [c.args[1:] for c in video._json.await_args_list] == [
        ("POST", video.API + "/"), ("PATCH", f"{video.API}/{RID}/accept"),
        ("PATCH", f"{video.API}/{RID}/complete-upload/"), ("GET", f"{video.API}/{RID}/status"),
    ]
    assert list(tmp_path.iterdir()) == [Path(clip.path)]
    row, = history.entries(history.owner("local-test-key", "default"))
    assert (row["id"], row["status"], row["filename"]) == (RID, "complete", "clip_00001_.mp4")
    assert (row["low"], row["high"], row["credits"]) == (6, 6, None)


def test_interrupt_while_quoting_does_not_reserve_credits(setup, monkeypatch):
    video._json.return_value = {"requestId": "stopped", "estimates": {"cost": [1, 2]}}
    monkeypatch.setattr(video, "_interrupted", lambda: True)
    with pytest.raises(video.comfy.model_management.InterruptProcessingException):
        run(setup, max_credits=2)
    assert video._json.await_count == 1


def test_ambiguous_upload_confirmation_recovers_by_id_without_another_submission(setup, monkeypatch, tmp_path):
    announcements = []
    monkeypatch.setattr(video_jobs, "announce", lambda rid, w, h: announcements.append((rid, w, h, video._json.await_count)))
    video._json.side_effect = [
        {"requestId": RID, "estimates": {"cost": [1, 2]}}, {"urls": ["https://storage/upload"]},
        asyncio.TimeoutError("https://storage/?secret"),
        {"status": "complete", "download": {"url": "https://storage/download"}},
    ]
    with pytest.raises(RuntimeError, match="upload confirmation") as exc:
        run(setup, max_credits=2)
    assert announcements == [(RID, 2560, 1440, 1)]
    assert RID in str(exc.value) and "Retrieve Video" in str(exc.value) and "secret" not in str(exc.value)
    assert not list(tmp_path.iterdir())

    scope = history.owner("local-test-key", "default")
    row, = history.entries(scope)
    assert row["id"] == RID and row["status"] == "accepted" and row["filename"] is None
    assert row["model"] == "Proteus" and row["width"] == 2560 and row["height"] == 1440
    video_jobs._download.side_effect = lambda download, path: Path(path).write_bytes(b"result")
    clip, report, _ = asyncio.run(video.TopazRetrieveVideo.execute(RID))
    saved, = history.entries(scope)
    assert saved["seq"] == row["seq"] and saved["status"] == "complete" and saved["filename"] == Path(clip.path).name
    assert Path(clip.path).read_bytes() == b"result" and RID in report
    assert [c.args[1] for c in video._json.await_args_list] == ["POST", "PATCH", "PATCH", "GET"]
    assert video._json.await_args.args[2] == f"{video.API}/{RID}/status"
    video.video_upload._put.assert_awaited_once()


def test_invalid_request_id_stops_before_acceptance(setup):
    video._json.return_value = {"requestId": "../untrusted"}
    with pytest.raises(RuntimeError, match="invalid request ID"):
        run(setup)
    assert video._json.await_count == 1
    video.video_upload._put.assert_not_awaited()


def test_canvas_quote_cannot_accept_or_send_source_file(setup, monkeypatch, tmp_path):
    async def test():
        routes = web.RouteTableDef()
        monkeypatch.setitem(sys.modules, "server", SimpleNamespace(PromptServer=SimpleNamespace(
            instance=SimpleNamespace(routes=routes))))
        await TopazAPIExtension().on_load()
        app = web.Application()
        app.add_routes(routes)
        url = "/topaz-api/video/estimate"
        (tmp_path / "clip.mp4").write_bytes(b"0000ftypvideo bytes")
        settings = dict(setup, max_credits=1, estimate_only=False, external="ignored")
        del settings["video"]
        async with TestClient(TestServer(app)) as client:
            for name in ["../clip.mp4", "nested/clip.mp4", "D:clip.mp4", "clip.mov", "missing.mp4", None]:
                response = await client.post(url, json=dict(settings, file=name))
                assert response.status == 400
            with monkeypatch.context() as patch:
                patch.setattr(video.video_upload, "SIZE_LIMIT", len(b"0000ftypvideo bytes"))
                response = await client.post(url, json=dict(settings, file="clip.mp4"))
                assert response.status == 400 and "under 100 GB" in (await response.json())["error"]
            video._json.assert_not_awaited()
            response = await client.post(url, json=dict(settings, file="clip.mp4", output_height=1079))
            assert response.status == 400 and "multiple of 4" in (await response.json())["error"]
            video._json.assert_not_awaited()
            video._json.side_effect = [{"requestId": "unpaid", "estimates": {"cost": [0, 0]}},
                                       {"available_credits": 0}]
            response = await client.post(url, json=dict(settings, file="clip.mp4"))
            assert response.status == 200
            report = (await response.json())["report"]
            assert "0 credits" in report and "WARNING" not in report
            assert [c.args[1] for c in video._json.await_args_list] == ["POST", "GET"]
            body = json.dumps(video._json.await_args_list[0].kwargs["json"])
            assert all(s not in body for s in ["clip.mp4", "local-test-key", "video bytes", "external"])
            video._json.side_effect = video_preview.TopazHTTPError("POST", "/video/", 401, "sensitive error")
            response = await client.post(url, json=dict(settings, file="clip.mp4"))
            assert response.status == 502 and "sensitive" not in await response.text()
    asyncio.run(test())
