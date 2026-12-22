import asyncio
import io
import json
import ntpath
import os
import sys
from dataclasses import dataclass
from fractions import Fraction
from functools import lru_cache
from itertools import count
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import av
import numpy as np
import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from topaz_api import (TopazAPIExtension, account, client, duplicates, history, metadata, video, video_audio,
                       video_clips, video_jobs, video_preview)

RID = "3f7e5388-a840-428d-93c1-fba47a7dedaa"
EXAMPLES = Path(__file__).resolve().parents[1] / "example_workflows"


@lru_cache
def video_bytes(width=1280, height=720, frames=120, rotation=0, fps=24, container="mp4"):
    buffer = io.BytesIO()
    with av.open(buffer, "w", format=container) as media:
        stream = media.add_stream("mpeg4", rate=fps)
        stream.codec_context.width, stream.codec_context.height = width, height
        if rotation:
            stream.set_display_rotation(rotation)
        pixels = np.zeros((height, width, 3), dtype=np.uint8)
        for _ in range(frames):
            media.mux(stream.encode(av.VideoFrame.from_ndarray(pixels, format="rgb24")))
        media.mux(stream.encode())
    return buffer.getvalue()


class Clip:
    def __init__(self, path=None):
        self.path = path

    def get_stream_source(self):
        return self.path

    def get_active_trim_window(self):
        return 0, 0

    def get_active_crop_rect(self):
        return None

    def get_duration(self):
        return self.get_frame_count() / self.get_frame_rate()

    def get_dimensions(self):
        return 1280, 720

    def get_frame_rate(self):
        return 24

    def get_frame_count(self):
        return 120

    def save_to(self, path, **kwargs):
        Path(path).write_bytes(video_bytes())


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
    monkeypatch.setattr(video_jobs, "media_info", lambda _: dict(width=2560, height=1440, container="mp4", audio_codecs=("AAC",)))
    monkeypatch.setattr(video_audio, "_interrupted", lambda: False)
    return dict(video=Clip(), model={"model": "Proteus", "parameters": "Auto"}, resolution="2x source",
                interpolation={"interpolation": "off"}, encoder="H265 10-bit", compression="Low",
                filename_prefix="video/topaz")


def run(settings, **options):
    return asyncio.run(video.TopazVideoUpscale.execute(**settings, **options))


@pytest.fixture
def render(setup):
    # Real request, upload and recovery paths with a new ID for every POST.
    ids = (RID if i == 0 else f"{i:08x}{RID[8:]}" for i in count())

    async def respond(session, method, url, **kwargs):
        if method == "POST":
            assert "render_version" not in kwargs["json"]
            return {"requestId": next(ids), "estimates": {"cost": [2, 4]}}
        if method == "PATCH":
            return {"urls": ["https://storage/upload"]} if url.endswith("/accept") else {}
        if url == account.BALANCE_API:
            return {"available_credits": 10}
        assert method == "GET" and url.endswith("/status")
        return {"status": "complete", "download": {"url": "https://storage/download"}}

    video._json.side_effect = respond
    video_jobs._download.side_effect = lambda download, path: Path(path).write_bytes(b"result")
    return setup


def test_video_restart_reuses_exact_upload_with_new_name_and_limit(render, tmp_path):
    source = tmp_path / "source.mp4"
    source.write_bytes(video_bytes() + b"first clip")
    run(dict(render, video=Clip(str(source))))
    duplicates._recent.clear()
    video._json.reset_mock()
    renamed = source.rename(tmp_path / "renamed.mp4")
    settings = dict(render, filename_prefix="video/another", video=Clip(str(renamed)))
    _, report, data, _ = run(settings, max_credits=1)
    assert "Reused" in report and "2–4 credits" in report and "WARNING" not in report
    assert [call.args[1:] for call in video._json.await_args_list] == [("GET", f"{video.API}/{RID}/status")]
    assert len(history.entries(history.owner("local-test-key", "default"))) == 1
    doc = json.loads(data)
    assert doc["operation"] == "upscale" and doc["items"] == [dict(id=RID, model="Proteus", reused=True)]
    assert doc["requested"]["width"] == 2560 and doc["credits"]["estimated_max"] == 4
    video.video_upload._put.assert_awaited_once()
    # Same path, size, dimensions and frame count, different bytes.
    renamed.write_bytes(video_bytes() + b"other clip")
    assert not json.loads(run(settings)[2])["items"][0]["reused"]
    assert video.video_upload._put.await_count == 2


@pytest.mark.parametrize("model,name", [
    ("Proteus + Apollo", "Proteus-Apollo"), ("Starlight 2.7", "Starlight-2.7"), ("Astra 2 (creative)", "Astra-2-creative"),
    ("../private\\C:name", "private-C-name"), ("...", "topaz"), (None, "topaz"),
])
def test_model_name_in_a_prefix_is_safe_for_files(model, name):
    assert video.fill_prefix("video/%model%/%model%_%year%", model) == f"video/{name}/{name}_%year%"
    assert video.fill_prefix("video/topaz", model) == "video/topaz"


def test_prefix_names_test_clips_and_retrieved_videos_by_model(render, monkeypatch, tmp_path):
    prefixes = []

    def save(prefix, *args):
        prefixes.append(prefix)
        return str(tmp_path), f"clip{len(prefixes)}", 1, "", ""

    monkeypatch.setattr(video.folder_paths, "get_save_image_path", save)
    run(dict(render, filename_prefix="video/%model%"))
    # The name is not part of the match, so this saves another copy of the same job.
    assert json.loads(run(dict(render, filename_prefix="video/%model%_again"))[2])["items"][0]["reused"]
    asyncio.run(video.TopazRetrieveVideo.execute(RID, "video/%model%"))
    asyncio.run(video.TopazRetrieveVideo.execute(RID[:-1] + "b", "video/%model%"))
    assert prefixes == ["video/Proteus", "video/Proteus_again", "video/Proteus", "video/topaz"]


@pytest.mark.parametrize("change", [
    {"render_version": 1}, {"audio": "Convert to AAC"}, {"compression": "High"},
    {"output_width": 1920}, {"model": {"model": "Gaia CG", "parameters": "Auto"}},
])
def test_new_render_settings_require_a_fresh_quote_and_match_independently(render, change):
    run(render)
    settings = dict(render, **change)
    with pytest.raises(ValueError, match="max_credits"):
        run(settings, max_credits=3)
    video.video_upload._put.assert_awaited_once()
    new = json.loads(run(settings, max_credits=4)[2])["items"][0]
    assert new["id"] != RID and not new["reused"]
    duplicates._recent.clear()
    for options, expected in [(settings, new["id"]), (render, RID)]:
        item = json.loads(run(options)[2])["items"][0]
        assert item["reused"] and item["id"] == expected
    assert video.video_upload._put.await_count == 2


def test_listed_videos_accept_two_jobs_at_a_time(render):
    save = video_jobs._download.side_effect

    def accepted():
        return sum(call.args[2].endswith("/accept") for call in video._json.await_args_list)

    async def run_list():
        release = asyncio.Event()

        async def finish(download, path):
            await release.wait()
            save(download, path)

        video_jobs._download.side_effect = finish
        jobs = [asyncio.ensure_future(video.TopazVideoUpscale.execute(**render, render_version=i)) for i in range(5)]
        while accepted() < client.JOB_SLOTS["video"]:
            await asyncio.sleep(0.01)
        await asyncio.sleep(0.5)
        assert accepted() == 2
        release.set()
        return await asyncio.gather(*jobs)

    assert len(asyncio.run(run_list())) == accepted() == 5
    assert not client._slots["video"]


def test_history_keeps_video_settings_as_named_on_the_node(render, _history_directory):
    sliders = {ui: 0.0 for _, ui, *_ in video.PRECISION_FIELDS}
    apollo = dict(interpolation="Apollo", fps=48.0, slowmo=2, remove_duplicates=False, duplicate_threshold=0.01)

    def saved(**changes):
        run(dict(render, **changes))
        return history.entries(history.execution_scope("local-test-key"))[0]["settings"]

    # The slider and the encoder's compression menu share a name on the node.
    assert saved(model=dict(sliders, model="Proteus", parameters="Relative", noise=0.25, compression=-0.1),
                 interpolation=apollo) == dict(
        parameters="Relative", compression=-0.1, noise=0.25, resolution="2x source", interpolation="Apollo", fps=48.0,
        slowmo=2, encoder="H265 10-bit", file_compression="Low", audio="Copy", upload_crf=10)
    assert "noise" not in saved(model=dict(sliders, model="Proteus", parameters="Auto", noise=0.25))
    assert saved(model=dict(model="Astra 2 (creative)", creativity=0.2, sharp=0.5, prompt="secret garden"),
                 output_width=1920, encoder="ProRes 422 HQ (mov)", audio="Convert to AAC") == dict(
        creativity=0.2, sharp=0.5, output_width=1920, encoder="ProRes 422 HQ (mov)", audio="Convert to AAC",
        upload_crf=10, prompted=True)
    assert "resolution" not in saved(model={"model": video.NO_UPSCALE}, interpolation=apollo)
    assert b"secret garden" not in (_history_directory / "__topaz_api" / "history.sqlite3").read_bytes()


def test_simultaneous_identical_video_runs_accept_only_one_job(render):
    async def run_both():
        return await asyncio.gather(*(video.TopazVideoUpscale.execute(**render) for _ in range(2)))

    results = asyncio.run(run_both())
    assert sorted(json.loads(result[2])["items"][0]["reused"] for result in results) == [False, True]
    video.video_upload._put.assert_awaited_once()
    assert [call.args[1] for call in video._json.await_args_list] == ["POST", "PATCH", "PATCH", "GET", "GET"]


@pytest.mark.parametrize("persist", [True, False])
def test_failed_video_gets_a_fresh_quote_on_the_next_run(render, monkeypatch, persist):
    if not persist:
        monkeypatch.setenv("TOPAZ_API_DISABLE_HISTORY", "1")
    respond = video._json.side_effect

    async def fail(session, method, url, **kwargs):
        if url.endswith("/status"):
            return {"status": "failed", "errorCode": "TIMEOUT_QUEUE"}
        return await respond(session, method, url, **kwargs)

    video._json.side_effect = fail
    with pytest.raises(video_jobs.JobFailed, match=rf"{RID}.*TIMEOUT_QUEUE.*doesn't charge.*Queue again"):
        run(render)
    assert not duplicates._recent
    video._json.side_effect = respond
    with pytest.raises(ValueError, match="max_credits"):
        run(render, max_credits=3)
    video.video_upload._put.assert_awaited_once()
    item = json.loads(run(render, max_credits=4)[2])["items"][0]
    assert not item["reused"] and item["id"] != RID
    assert json.loads(run(render)[2])["items"][0] == dict(item, reused=True)
    assert video.video_upload._put.await_count == 2


def test_video_that_failed_while_comfyui_was_closed_is_released_after_one_check(render):
    run(render)
    scope = history.execution_scope("local-test-key")
    with history._database() as db:
        db.execute("UPDATE jobs SET status='processing', completed=0 WHERE owner=?", (scope,))
    duplicates._recent.clear()
    respond = video._json.side_effect
    video._json.reset_mock()
    video._json.side_effect = None
    video._json.return_value = {"status": "failed"}
    with pytest.raises(video_jobs.JobFailed, match="Queue again"):
        run(render)
    assert [call.args[1] for call in video._json.await_args_list] == ["GET"]
    video._json.side_effect = respond
    assert not json.loads(run(render)[2])["items"][0]["reused"]


@pytest.mark.parametrize("status", ["requested", "accepted", "expired", "canceled", "unknown"])
def test_matching_video_never_resubmits_on_unavailable_result(render, status):
    run(render)
    video._json.reset_mock()
    video._json.side_effect = None
    video._json.return_value = {"status": status}
    for _ in range(2):
        duplicates._recent.clear()
        with pytest.raises(RuntimeError, match="render_version") as error:
            run(render)
        assert RID in str(error.value)
    assert [call.args[1] for call in video._json.await_args_list] == ["GET", "GET"]
    video.video_upload._put.assert_awaited_once()


def test_ambiguous_video_upload_requeues_as_retrieval(render):
    video.video_upload._put.side_effect = [(403, None)]
    with pytest.raises(RuntimeError, match=RID):
        run(render)
    duplicates._recent.clear()
    video._json.reset_mock()
    _, report, _, _ = run(render)
    assert "Reused" in report
    assert [call.args[1] for call in video._json.await_args_list] == ["GET"]
    video.video_upload._put.assert_awaited_once()


@pytest.mark.parametrize("code,persist", [(402, True), (402, False), (429, True), (403, True)])
def test_refused_video_acceptance_allows_a_fresh_quote_with_same_version(render, monkeypatch, code, persist):
    scope = history.execution_scope("local-test-key")
    if not persist:
        monkeypatch.setenv("TOPAZ_API_DISABLE_HISTORY", "1")
    announced = []
    monkeypatch.setattr(video_jobs, "announce", lambda rid, *a, **kw: announced.append(rid))
    respond = video._json.side_effect

    async def refuse(session, method, url, **kwargs):
        if url.endswith("/accept"):
            assert kwargs["retry_429"] is False
            if persist:
                assert [row["id"] for row in history.entries(scope)] == [RID]
            raise video.TopazHTTPError(method, url, code, "PRIVATE")
        return await respond(session, method, url, **kwargs)

    video._json.side_effect = refuse
    with pytest.raises(RuntimeError, match=rf"{code}.*same render_version") as error:
        run(render)
    assert "PRIVATE" not in str(error.value)
    if code == 402:
        assert "Add credits" in str(error.value)
    assert [call.args[1] for call in video._json.await_args_list] == ["POST", "PATCH"]
    assert not announced and not duplicates._recent
    if persist:
        assert not history.entries(scope)
    video._json.side_effect = respond
    with pytest.raises(ValueError, match="max_credits"):
        run(render, max_credits=3)
    video.video_upload._put.assert_not_awaited()
    item = json.loads(run(render, max_credits=4)[2])["items"][0]
    assert not item["reused"] and item["id"] != RID and announced == [item["id"]]
    video.video_upload._put.assert_awaited_once()


@pytest.mark.parametrize("failure,error", [
    ("stop", video.comfy.model_management.InterruptProcessingException),
    ("source", RuntimeError), ("cancel", asyncio.CancelledError),
])
def test_video_stopped_before_acceptance_does_not_block_retry(render, monkeypatch, failure, error):
    record = history.record

    async def submit(patch):
        prompt = asyncio.current_task()

        async def stop(*args, **kwargs):
            if failure == "cancel":
                # The async prompt is canceled while the SQLite write is outstanding.
                prompt.cancel()
            entry = await record(*args, **kwargs)
            if failure == "stop":
                patch.setattr(video, "_interrupted", lambda: True)
            elif failure == "source":
                def changed(*args):
                    raise video.video_upload.UploadError("Video changed.")
                patch.setattr(video.video_upload, "check_source", changed)
            return entry

        patch.setattr(history, "record", stop)
        await video.TopazVideoUpscale.execute(**render)

    with monkeypatch.context() as patch, pytest.raises(error):
        asyncio.run(submit(patch))
    assert [call.args[1] for call in video._json.await_args_list] == ["POST"]
    assert not history.entries(history.execution_scope("local-test-key")) and not duplicates._recent
    assert not json.loads(run(render)[2])["items"][0]["reused"]


@pytest.mark.parametrize("endpoint,code", [
    ("/accept", 408), ("/accept", 409), ("/accept", 503), ("/accept", None), ("/complete-upload/", 402),
])
def test_uncertain_or_accepted_video_retries_only_read_status(render, endpoint, code):
    respond = video._json.side_effect

    async def fail(session, method, url, **kwargs):
        if url.endswith(endpoint):
            if code is None:
                raise asyncio.TimeoutError()
            raise video.TopazHTTPError(method, url, code, "PRIVATE")
        return await respond(session, method, url, **kwargs)

    video._json.side_effect = fail
    with pytest.raises(RuntimeError, match=RID) as error:
        run(render)
    assert "PRIVATE" not in str(error.value)
    duplicates._recent.clear()
    video._json.reset_mock()
    assert json.loads(run(render)[2])["items"][0]["reused"]
    assert [call.args[1:] for call in video._json.await_args_list] == [("GET", f"{video.API}/{RID}/status")]


def test_video_write_failure_stops_before_acceptance_and_allows_retry(render, monkeypatch):
    with monkeypatch.context() as patch:
        def fail(*args):
            raise OSError()

        patch.setattr(history.Job, "_insert", fail)
        with pytest.raises(RuntimeError, match="No job was accepted"):
            run(render)
    assert [c.args[1] for c in video._json.await_args_list] == ["POST"]
    video.video_upload._put.assert_not_awaited()
    assert not duplicates._recent
    run(render)
    video.video_upload._put.assert_awaited_once()


def test_video_duplicate_after_audio_removal_across_restart(render, sound_clip):
    settings = dict(render, video=Clip(str(sound_clip)), audio="Remove")
    run(settings)
    duplicates._recent.clear()
    assert "Reused" in run(settings)[1]
    video.video_upload._put.assert_awaited_once()


def test_video_id_mismatch_never_downloads_or_replaces_existing_job(render):
    run(render)
    video._json.reset_mock()
    video_jobs._download.reset_mock()
    video._json.side_effect = None
    video._json.return_value = {"status": "complete", "requestId": "other", "download": {"url": "private"}}
    with pytest.raises(RuntimeError, match="matching video job"):
        run(render)
    video_jobs._download.assert_not_awaited()
    assert [c.args[1] for c in video._json.await_args_list] == ["GET"]


def test_estimate_neither_checks_nor_records_matching_video(render, monkeypatch):
    run(render)
    video._json.reset_mock()
    monkeypatch.setattr(duplicates, "video_fingerprint", AsyncMock(side_effect=AssertionError("unexpected read")))
    assert run(render, estimate_only=True)[0] == "blocked"
    assert [call.args[1] for call in video._json.await_args_list] == ["POST", "GET"]
    assert len(history.entries(history.owner("local-test-key", "default"))) == 1


def test_video_stop_while_checking_file_prevents_quote_and_upload(render, monkeypatch):
    monkeypatch.setattr(video, "_interrupted", lambda: True)
    with pytest.raises(video.comfy.model_management.InterruptProcessingException):
        run(render)
    video._json.assert_not_awaited()
    video.video_upload._put.assert_not_awaited()


def write_sound_clip(path, fps, frames):
    # A real MP4 with two AAC tracks. No system FFmpeg executable needed.
    samples_per_frame = 48000 // fps
    with av.open(str(path), "w") as container:
        picture = container.add_stream("mpeg4", rate=fps)
        picture.codec_context.width, picture.codec_context.height = 64, 48
        sounds = [container.add_stream("aac", rate=48000) for _ in range(2)]
        for sound in sounds:
            sound.codec_context.layout = "mono"
        for i in range(frames):
            frame = av.VideoFrame.from_ndarray(np.full((48, 64, 3), i * 32 % 256, dtype=np.uint8), format="rgb24")
            frame.pts, frame.time_base = i, Fraction(1, fps)
            container.mux(picture.encode(frame))
            for sound in sounds:
                wave = np.full((1, samples_per_frame), 0.1, dtype=np.float32)
                samples = av.AudioFrame.from_ndarray(wave, format="fltp", layout="mono")
                samples.sample_rate = 48000
                samples.pts, samples.time_base = i * samples_per_frame, Fraction(1, 48000)
                container.mux(sound.encode(samples))
        for stream in [picture, *sounds]:
            container.mux(stream.encode())
    return path


@pytest.fixture
def sound_clip(tmp_path):
    return write_sound_clip(tmp_path / "source.mp4", 24, 6)


@pytest.mark.parametrize("fps", [60, 120])
def test_short_high_frame_rate_clip_keeps_timestamped_audio_within_duration(tmp_path, fps):
    clip, frames = video_clips.Clip(.33, .2).aligned(2, fps)
    path = write_sound_clip(tmp_path / "clip.mp4", fps, frames)
    assert video_clips.inspect(path, clip, fps) == (64, 48, fps, frames)
    assert video_audio.probe(path) == ("AAC", "AAC")


def test_delivered_timing_and_audio_are_read_from_the_saved_video(sound_clip):
    info = video_jobs.media_info(str(sound_clip))
    assert info["fps"] == 24 and info["frames"] == 6 and info["duration_seconds"] == pytest.approx(.25)
    assert info["audio_codecs"] == ("AAC", "AAC")


def test_delivered_dimensions_follow_playback_rotation(tmp_path):
    result = tmp_path / "result"
    result.write_bytes(video_bytes(320, 180, 72, 90))
    info = video_jobs.media_info(str(result))
    assert (info["width"], info["height"]) == (180, 320)


def video_example(file):
    workflow = json.loads(file.read_text(encoding="utf-8"))
    node, = [n for n in workflow["nodes"] if n["type"] == "TopazAPIVideoUpscale"]
    return node


@pytest.mark.parametrize("file", sorted(EXAMPLES.glob("video-*.json")), ids=lambda file: file.stem)
def test_video_examples_start_with_a_capped_quote(file):
    node = video_example(file)
    settings = node["widgets_values_named"]
    assert settings["estimate_only"] is True and settings["max_credits"] > 0
    assert node["widgets_values"] == list(settings.values())


def test_video_sample_example_quotes_seconds_two_to_five():
    node = video_example(EXAMPLES / "video-test-render.json")
    assert node["widgets_values"][-3:] == ["Test clip", 2, 3]


def test_generated_clip_slices_frames_and_sound_before_encoding(setup, monkeypatch):
    @dataclass
    class Parts:
        images: np.ndarray
        alpha: np.ndarray
        audio: dict
        frame_rate: int

    class Components:
        def __init__(self, parts, **options):
            self.parts, self.options = parts, options

        def get_components(self):
            return self.parts

        def get_bit_depth(self):
            return 10

        def get_color_space(self):
            return "sRGB"

        def get_chroma_subsampling(self):
            return "4:2:0"

    monkeypatch.setattr(video.InputImpl, "VideoFromComponents", Components, raising=False)
    audio = dict(sample_rate=48000, waveform=np.arange(48000).reshape(1, 1, -1))
    source = Components(Parts(np.arange(30), np.arange(30), audio, 30))
    trimmed = video_clips._trim(source, video_clips.Clip(.1, .2))
    assert trimmed.parts.images.tolist() == trimmed.parts.alpha.tolist() == list(range(3, 9))
    np.testing.assert_array_equal(trimmed.parts.audio["waveform"], audio["waveform"][..., 4800:14400])
    assert trimmed.options == dict(bit_depth=10, color_space="sRGB", chroma_subsampling="4:2:0")
    assert source.parts.images.size == 30 and audio["waveform"].size == 48000


@pytest.mark.parametrize("rate,offset,start,duration,first,end", [
    (24, 0, 0, .1, 0, 2), (24, .1, .1, .2, 5, 9), (60, 0, .33, .2, 20, 31),
    (30000 / 1001, 0, .33, .2, 10, 15), (120, 0, .1, .2, 12, 36),
])
def test_clip_uses_whole_frames_within_the_selected_range(rate, offset, start, duration, first, end):
    clip, count = video_clips.Clip(start, duration).aligned(2, rate, offset)
    assert count == end - first
    assert clip.start >= start - 1e-8 and clip.start + clip.duration <= start + duration + 1e-8
    assert offset + clip.start == pytest.approx(first / rate)
    assert offset + clip.start + clip.duration == pytest.approx(end / rate)


def test_fractional_clip_does_not_lose_a_timestamp_tick_after_upstream_trim():
    clip, count = video_clips.Clip(.2, .5).aligned(2, 30000 / 1001, offset=.1)
    stop = .1 + clip.start + clip.duration
    assert count == 14 and int(stop / Fraction(1, 30000)) == 23023


def test_short_test_clip_prices_and_reports_the_encoded_timing(render, monkeypatch):
    class File(Clip):
        def __init__(self, path, start_time=0, duration=0, crop=None):
            super().__init__(path)
            self.start, self.duration = start_time, duration

        def save_to(self, path, **kwargs):
            assert self.start == 0 and self.duration == pytest.approx(2 / 24)
            Path(path).write_bytes(video_bytes(64, 48, 2))

    monkeypatch.setattr(video.InputImpl, "VideoFromFile", File)
    settings = dict(render, video=File("source.mp4"),
                    render_range=dict(render_range="Test clip", start_seconds=0, duration_seconds=.1))
    for estimate in (True, False):
        _, report, raw, _ = run(settings, estimate_only=estimate)
        assert "Test clip: 0 s to 0.1 s" in report and "Prepared clip: 0.0833333 s at 24 fps" in report
        doc = json.loads(raw)
        assert doc["settings"]["test_clip"]["duration_seconds"] == .1
        assert doc["input"]["duration_seconds"] == pytest.approx(2 / 24)
        assert doc["input"]["fps"] == 24
    quotes = [call.kwargs["json"]["source"] for call in video._json.await_args_list if call.args[1] == "POST"]
    assert len(quotes) == 2 and quotes[0] == quotes[1]
    assert quotes[0]["frameCount"] == 2 and quotes[0]["frameRate"] == 24


@pytest.mark.parametrize("audio", ["Copy", "Remove"])
def test_clip_prices_and_uploads_only_the_prepared_segment(render, sound_clip, tmp_path, monkeypatch, audio):
    # ComfyUI's save_to writes the fixture (six frames, 24 fps) for this selection.
    source = tmp_path / "long.mp4"
    source.write_bytes(b"private original")
    saves, uploads, prefixes = [], [], []

    class File(Clip):
        def __init__(self, path, **trim):
            super().__init__(path)
            self.trim = trim

        def get_active_trim_window(self):
            return 10, 30

        def get_active_crop_rect(self):
            return 8, 12, 64, 48

        def get_frame_count(self):
            return 720

        def save_to(self, path, **kwargs):
            saves.append((self.trim, kwargs["crf"]))
            Path(path).write_bytes(sound_clip.read_bytes())

    async def storage(session, url, source, offset, length, progress):
        uploads.append(source.read(length))
        return 200, "etag"

    def save(prefix, *args):
        prefixes.append(prefix)
        return str(tmp_path), "test", 1, "", ""

    monkeypatch.setattr(video.InputImpl, "VideoFromFile", File)
    monkeypatch.setattr(video.folder_paths, "get_save_image_path", save)
    video.video_upload._put.side_effect = storage
    settings = dict(render, video=File(str(source)), audio=audio, upload_crf=8,
                    model=dict(model="Astra 2 (creative)", prompt="private text", creativity=0.1, sharp=0.2),
                    render_range=dict(render_range="Test clip", start_seconds=2, duration_seconds=.25))
    with pytest.raises(ValueError, match="450 frames"):
        run(dict(settings, render_range={"render_range": "Full video"}))
    with pytest.raises(ValueError, match="estimate_only"):
        video_preview.preview_request(dict(settings, file=source.name))
    blocked, report, raw, _ = run(settings, estimate_only=True)
    assert blocked == "blocked" and "Test clip: 2 s to 2.25 s" in report and "6 frames" in report
    assert metadata.extract(raw, "Test clip start (seconds)", 0) == 2
    assert metadata.extract(raw, "Test clip duration (seconds)", 0) == .25
    assert json.loads(raw)["input"]["frames"] == 6 and "private" not in raw
    assert not history.entries(history.owner("local-test-key", "default"))
    with pytest.raises(ValueError, match="max_credits"):
        run(settings, max_credits=3)
    assert not uploads and all(c.args[1] != "PATCH" for c in video._json.await_args_list)
    _, report, paid, _ = run(settings, max_credits=4)
    assert "Test clip: 2 s to 2.25 s" in report and prefixes == ["video/topaz_test"]
    assert json.loads(paid)["settings"]["test_clip"] == {"start_seconds": 2, "duration_seconds": .25}
    assert "Reused" in run(settings)[1]
    assert len(uploads) == 1 and source.read_bytes() == b"private original"
    assert saves == [(dict(start_time=12, duration=.25, crop=(8, 12, 64, 48)), 8)] * 4
    with av.open(io.BytesIO(uploads[0])) as media:
        assert len(media.streams.audio) == (2 if audio == "Copy" else 0)
    quotes = [call.kwargs["json"] for call in video._json.await_args_list if call.args[1] == "POST"]
    assert len(quotes) == 3 and quotes[0] == quotes[1] == quotes[2]
    assert quotes[0]["source"] == dict(frameCount=6, frameRate=24, container="mp4", duration=1,
                                       size=len(uploads[0]), resolution=dict(width=64, height=48))
    assert "test_clip" not in quotes[0] and "render_range" not in quotes[0]
    assert not list(tmp_path.glob("topaz_*"))


@pytest.mark.parametrize("value", [
    None, {}, "Full video", {"render_range": "other"}, {"render_range": "Test clip"},
    dict(render_range="Full video", duration_seconds=2),
    *(dict(render_range="Test clip", start_seconds=start, duration_seconds=duration)
      for start, duration in [(-1, 2), (True, 2), (0, False), (1, 0), (0, 61), (0, .01), (5, 1), (4, 2),
                              (float("inf"), 3), (0, float("nan")), ("2", 2)]),
])
def test_invalid_clip_never_defaults_to_full_or_contacts_topaz(setup, value):
    with pytest.raises(ValueError):
        run(setup, render_range=value)
    video._json.assert_not_awaited()


@pytest.mark.parametrize("field", ["render_range.start_seconds", "render_range.duration_seconds", "duration_seconds"])
def test_orphan_clip_fields_never_trigger_a_full_render(setup, field):
    video.TopazVideoUpscale.define_schema()
    assert video.io.Schema.call_args.kwargs["accept_all_inputs"] is True
    with pytest.raises(ValueError, match="under render_range"):
        run(setup, **{field: 3})
    video._json.assert_not_awaited()


@pytest.mark.parametrize("failure", ["encode", "unreadable", "unchanged", "too long", "too short"])
def test_failed_clip_never_falls_back_to_original_mp4(setup, sound_clip, monkeypatch, failure):
    def trim(video, clip):
        if failure == "encode":
            raise RuntimeError("private path")
        if failure == "unreadable":
            return SimpleNamespace(save_to=lambda path, **kw: Path(path).write_bytes(b"broken"))
        if failure == "unchanged":
            return video
        return SimpleNamespace(save_to=lambda path, **kw: Path(path).write_bytes(sound_clip.read_bytes()))

    monkeypatch.setattr(video_clips, "_trim", trim)
    choice = dict(render_range="Test clip", start_seconds=0, duration_seconds=.1 if failure == "too long" else 1)
    with pytest.raises(RuntimeError, match="No video uploaded") as error:
        run(dict(setup, video=Clip(str(sound_clip))), render_range=choice)
    assert "private" not in str(error.value)
    video._json.assert_not_awaited()
    video.video_upload._put.assert_not_awaited()


def test_stopping_during_clip_preparation_skips_quote(setup, sound_clip, monkeypatch):
    monkeypatch.setattr(video_clips, "_trim", lambda *a: SimpleNamespace(
        save_to=lambda path, **kw: Path(path).write_bytes(sound_clip.read_bytes())))
    monkeypatch.setattr(video, "_interrupted", lambda: True)
    with pytest.raises(video.comfy.model_management.InterruptProcessingException):
        run(setup, render_range=dict(render_range="Test clip", start_seconds=1, duration_seconds=.25),
            estimate_only=True)
    video._json.assert_not_awaited()
    assert not list(sound_clip.parent.glob("topaz_*"))


@pytest.mark.parametrize("window,crop", [((1, 0), None), ((0, 3), None), ((0, 0), (0, 0, 640, 360))])
def test_upstream_edits_disable_direct_mp4_upload(render, sound_clip, window, crop):
    video_input = Clip(str(sound_clip))
    video_input.get_active_trim_window = lambda: window
    video_input.get_active_crop_rect = lambda: crop
    run(dict(render, video=video_input), estimate_only=True)
    assert video._json.await_args_list[0].kwargs["json"]["source"]["size"] == len(video_bytes())


@pytest.mark.parametrize("angle", [0, 180])
def test_mp4_without_axis_swap_keeps_direct_upload(render, tmp_path, monkeypatch, angle):
    source = tmp_path / "landscape.mp4"
    source.write_bytes(video_bytes(rotation=angle))
    monkeypatch.setattr(Clip, "save_to", lambda *a, **k: pytest.fail("unexpected conversion"))
    run(dict(render, video=Clip(str(source))))
    assert video.video_upload._put.await_args.args[2].name == str(source)
    assert video._json.await_args_list[0].kwargs["json"]["output"]["resolution"] == dict(width=2560, height=1440)


@pytest.mark.parametrize("name,angle,trim,audio", [
    ("phone.mov", 90, 0, "Copy"), ("phone.mp4", -90, 1, "Copy"), ("phone.mp4", 90, 0, "Remove"),
])
def test_rotated_input_matches_panel_clip_quote_and_upload(render, tmp_path, monkeypatch, name, angle, trim, audio):
    source = tmp_path / name
    original = video_bytes(320, 180, 72, angle, container=source.suffix[1:])
    source.write_bytes(original)

    class Phone(Clip):
        def __init__(self, path, start_time=trim, duration=0, crop=None):
            super().__init__(path)
            self.start, self.duration = start_time, duration

        def get_active_trim_window(self):
            return self.start, self.duration

        def get_dimensions(self):
            return 320, 180

        def get_frame_count(self):
            return 24 * (self.duration or (3 - self.start))

        def save_to(self, path, **kwargs):
            # ComfyUI applies the rotation while transcoding.
            Path(path).write_bytes(video_bytes(180, 320, int(self.get_frame_count())))

    monkeypatch.setattr(video.InputImpl, "VideoFromFile", Phone)
    settings = dict(render, video=Phone(str(source)), audio=audio)
    panel = video_preview._source(name)
    assert (panel["width"], panel["height"]) == (180, 320)
    if name.endswith(".mp4") and not trim:
        canvas, _, rotated = video_preview.preview_request(dict(settings, file=name))
        assert rotated
        assert canvas["output"]["resolution"] == dict(width=360, height=640)
        assert canvas["source"]["size"] == len(original)
    sample = dict(render_range="Test clip", start_seconds=0, duration_seconds=.5)
    for opts in ({}, {"render_range": sample}):
        _, report, raw, _ = run(settings, estimate_only=True, **opts)
        assert "180×320" in report and "360×640" in report
        assert json.loads(raw)["input"]["frames"] == (12 if opts else 24 * (3 - trim))
        _, _, custom, _ = run(settings, estimate_only=True, output_width=640, **opts)
        assert json.loads(custom)["requested"]["height"] == 1136
    video.video_upload._put.assert_not_awaited()

    async def upload(session, url, file, offset, length, progress):
        with av.open(io.BytesIO(file.read(length))) as media:
            frame = next(media.decode(video=0))
            assert (frame.width, frame.height, frame.rotation) == (180, 320, 0)
        return 200, "etag"

    video.video_upload._put.side_effect = upload
    _, _, raw, _ = run(settings)
    assert json.loads(raw)["requested"]["width"] == 360
    quotes = [call.kwargs["json"] for call in video._json.await_args_list if call.args[1] == "POST"]
    assert quotes[0] == quotes[-1]
    assert all(q["source"]["resolution"] == dict(width=180, height=320) for q in quotes)
    row, = history.entries(history.owner("local-test-key", "default"))
    assert (row["width"], row["height"]) == (360, 640)
    assert "Reused" in run(settings)[1]
    video.video_upload._put.assert_awaited_once()
    assert source.read_bytes() == original


def test_converted_dimensions_and_timing_determine_limits_before_quote(render, monkeypatch):
    monkeypatch.setattr(Clip, "save_to", lambda self, path, **kw: Path(path).write_bytes(video_bytes(180, 320, 30, fps=30)))
    settings = dict(render, encoder="H264")
    with pytest.raises(ValueError, match="4096"):
        run(settings, output_width=3000)
    video._json.assert_not_awaited()
    _, _, raw, _ = run(settings, output_height=3000, estimate_only=True)
    data = json.loads(raw)
    assert data["input"]["frames"] == data["input"]["fps"] == 30
    assert (data["requested"]["width"], data["requested"]["height"]) == (1688, 3000)


def test_converted_frame_count_rechecks_astra_limit_before_quote(setup, monkeypatch):
    monkeypatch.setattr(Clip, "save_to", lambda self, path, **kw: Path(path).write_bytes(video_bytes(32, 64, 451)))
    setup["model"] = dict(model="Astra 2 (creative)", prompt="sample", creativity=0.1, sharp=0.2)
    with pytest.raises(ValueError, match="450 frames"):
        run(setup, estimate_only=True)
    video._json.assert_not_awaited()


@pytest.mark.parametrize("invalid", ["unreadable", "still rotated"])
def test_unverified_conversion_never_uses_stale_dimensions(setup, monkeypatch, invalid):
    data = b"broken" if invalid == "unreadable" else video_bytes(320, 180, 72, 90)
    monkeypatch.setattr(Clip, "save_to", lambda self, path, **kw: Path(path).write_bytes(data))
    with pytest.raises(RuntimeError, match="No video uploaded"):
        run(setup)
    video._json.assert_not_awaited()
    video.video_upload._put.assert_not_awaited()


def test_remove_uploads_only_video_packets_and_quotes_the_actual_upload(setup, tmp_path, sound_clip, monkeypatch):
    def packets(content):
        with av.open(io.BytesIO(content)) as media:
            return [(bytes(p), p.pts * p.time_base) for p in media.demux(video=0) if p.pts is not None]

    original = sound_clip.read_bytes()
    assert video_audio.probe(sound_clip) == ("AAC", "AAC")
    settings = dict(setup, video=Clip(str(sound_clip)), audio="Remove", max_credits=5)
    canvas, _, _ = video_preview.preview_request(dict(settings, file=sound_clip.name))
    assert canvas["source"]["size"] == len(original)
    assert canvas["output"]["audioTransfer"] == "None" and "audioCodec" not in canvas["output"]
    assert list(tmp_path.iterdir()) == [sound_clip]
    created = {"requestId": RID, "estimates": {"cost": [3, 5]}}
    video._json.side_effect = [
        created, {"available_credits": 10}, created, {"urls": ["https://storage/upload"]}, {},
        {"status": "complete", "download": {"url": "https://storage/download"}},
    ]
    _, estimate, _, _ = run(settings, estimate_only=True)
    assert "Remove before upload" in estimate
    assert list(tmp_path.iterdir()) == [sound_clip]
    video.video_upload._put.assert_not_awaited()
    uploaded = []

    async def storage(session, url, source, offset, length, progress):
        uploaded.append(source.read(length))
        return 200, "etag"

    video.video_upload._put.side_effect = storage
    video_jobs._download.side_effect = lambda download, path: Path(path).write_bytes(uploaded[0])
    monkeypatch.setattr(video_jobs, "media_info", lambda path: dict(width=2560, height=1440, container="mp4", audio_codecs=video_audio.probe(path)))
    result, report, _, _ = run(settings)
    assert "Saved audio: None" in report and "WARNING" not in report
    assert sound_clip.read_bytes() == original
    assert len(uploaded) == 1 and video_audio.probe(result.path) == ()
    assert packets(uploaded[0]) == packets(original) and len(packets(original)) == 6
    quotes = [call.kwargs["json"] for call in video._json.await_args_list if call.args[1] == "POST"]
    assert len(quotes) == 2 and all(q["source"]["size"] == len(uploaded[0]) for q in quotes)
    assert all(q["output"] == canvas["output"] for q in quotes)
    assert set(tmp_path.iterdir()) == {sound_clip, Path(result.path)}


def test_failed_audio_removal_never_sends_original(setup, tmp_path, monkeypatch):
    monkeypatch.setattr(Clip, "save_to", lambda self, path, **kw: Path(path).write_bytes(b"broken"))
    with pytest.raises(RuntimeError, match="Could not remove audio locally"):
        run(setup, audio="Remove")
    video._json.assert_not_awaited()
    video.video_upload._put.assert_not_awaited()
    assert not list(tmp_path.iterdir())


def test_interrupt_audio_removal_before_quote(setup, tmp_path, sound_clip, monkeypatch):
    monkeypatch.setattr(video_audio, "_interrupted", lambda: True)
    with pytest.raises(video.comfy.model_management.InterruptProcessingException):
        run(dict(setup, video=Clip(str(sound_clip))), audio="Remove")
    video._json.assert_not_awaited()
    assert list(tmp_path.iterdir()) == [sound_clip]


@pytest.mark.parametrize("options,transfer,codec", [
    ({}, "Copy", "AAC"), ({"audio": "Copy"}, "Copy", "AAC"),
    ({"audio": "Convert to AAC"}, "Convert", "AAC"), ({"audio": "Convert to AC3"}, "Convert", "AC3"),
    ({"audio": "Convert to PCM"}, "Convert", "PCM"),
])
def test_audio_options_match_on_canvas_queued_and_paid_requests(setup, sound_clip, options, transfer, codec):
    settings = dict(setup, video=Clip(str(sound_clip)), max_credits=1, **options)
    canvas, audio, _ = video_preview.preview_request(dict(settings, file=sound_clip.name))
    assert audio == ("AAC", "AAC")
    assert canvas["output"]["audioTransfer"] == transfer and canvas["output"]["audioCodec"] == codec
    created = {"requestId": RID, "estimates": {"cost": [1, 2]}}
    video._json.side_effect = [created, {"available_credits": 5}, created]
    _, report, _, _ = run(settings, estimate_only=True)
    assert "2 tracks" in report and options.get("audio", "Copy") in report
    with pytest.raises(ValueError, match="max_credits"):
        run(settings)
    assert [call.kwargs["json"] for call in video._json.await_args_list if call.args[1] == "POST"] == [canvas, canvas]
    video.video_upload._put.assert_not_awaited()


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
                                     {"render_version": -1}, {"render_version": True}, {"render_version": 1.5},
                                     {"estimate_only": 0}, {"estimate_only": "false"}, {"audio": None},
                                     {"audio": ["Remove"]}, {"audio": "raw"}])
def test_invalid_controls_fail_before_request(setup, options):
    with pytest.raises(ValueError):
        run(setup, **options)
    video._json.assert_not_awaited()


@pytest.mark.parametrize("estimate_only", [True, False])
def test_converted_mp4_size_checked_before_quote(setup, monkeypatch, tmp_path, estimate_only):
    monkeypatch.setattr(video.video_upload, "SIZE_LIMIT", len(video_bytes()))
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


@pytest.mark.parametrize("prefix,ok", [
    ("video/%date:yyyy-MM-dd%/clip", False), ("%date:yyyy-MM-dd%_clip", False), ("video/what?", False),
    ("video/%year%-%month%-%day%/clip", True), (r"video\clip", True), (r"D:\out\video\clip", True),
])
def test_windows_prefixes_are_checked_before_saving(monkeypatch, prefix, ok):
    monkeypatch.setattr(video, "os", SimpleNamespace(name="nt", path=ntpath))
    monkeypatch.setattr(video.folder_paths, "get_output_directory", lambda: r"D:\out")
    monkeypatch.setattr(video.folder_paths, "is_within_directory", lambda *_: True)
    if ok:
        video.check_prefix(prefix)
    else:
        with pytest.raises(ValueError, match="%year%-%month%-%day%"):
            video.check_prefix(prefix)


def test_unusable_prefix_stops_a_paid_run_before_conversion_or_quote(setup, monkeypatch, tmp_path):
    folders = []

    def within(output, folder):
        folders.append(os.path.relpath(folder, output))
        return ".." not in folders[-1]

    monkeypatch.setattr(video.folder_paths, "get_output_directory", lambda: str(tmp_path))
    monkeypatch.setattr(video.folder_paths, "is_within_directory", within)
    setup["filename_prefix"] = "../clip"
    monkeypatch.setattr(Clip, "save_to", lambda *a, **kw: pytest.fail("must check the prefix before converting"))
    with pytest.raises(ValueError, match="output folder"):
        run(setup)
    with pytest.raises(ValueError, match="output folder"):
        asyncio.run(video.TopazRetrieveVideo.execute(RID, "../clip"))
    video._json.assert_not_awaited()
    video.check_prefix("video/topaz")
    assert folders == ["..", "..", "video"]


def test_custom_target_matches_canvas_estimate_only_and_paid_request(setup, tmp_path):
    (tmp_path / "clip.mp4").write_bytes(video_bytes())
    settings = dict(setup, output_width=1920, max_credits=5)
    body, _, _ = video_preview.preview_request(dict(settings, file="clip.mp4"))
    assert body["output"]["resolution"] == dict(width=1920, height=1080)
    created = {"requestId": RID, "estimates": {"cost": [3, 5]}}
    video._json.side_effect = [
        created, {"available_credits": 10}, created, {"urls": ["https://storage/upload"]}, {},
        {"status": "complete", "download": {"url": "https://storage/download"}},
    ]
    _, estimate, _, _ = run(settings, estimate_only=True)
    assert "1920×1080" in estimate
    video_jobs._download.side_effect = lambda download, path: Path(path).write_bytes(b"result")
    _, report, metadata, _ = run(settings)
    data = json.loads(metadata)
    assert data["requested"]["width"] == 1920 and data["output"]["width"] == 2560
    assert data["items"] == [dict(id=RID, model="Proteus", reused=False)]
    assert data["credits"]["reported"] is None and data["credits"]["estimated_max"] == 5
    assert data["output"]["filename"] == "clip_00001_.mp4"
    assert "storage" not in metadata and str(tmp_path) not in metadata
    assert "WARNING Requested 1920×1080, received 2560×1440" in report
    assert [call.kwargs["json"]["output"] for call in video._json.await_args_list if call.args[1] == "POST"] == [
        body["output"], body["output"]]


def test_queue_check_rejects_settings_that_can_never_run(monkeypatch):
    monkeypatch.setenv("TOPAZ_API_KEY", "local-test-key")
    monkeypatch.setattr(video.folder_paths, "get_output_directory", lambda: "/output")
    monkeypatch.setattr(video.folder_paths, "is_within_directory", lambda output, folder: ".." not in folder)
    good = dict(model={"model": "Proteus"}, interpolation={"interpolation": "Apollo"}, encoder="H264",
                filename_prefix="video/topaz", max_credits=5, output_width=1920, output_height=1080)

    def check(**options):
        return video.TopazVideoUpscale.validate_inputs(**good | options)

    assert check() is True
    only = dict(model={"model": video.NO_UPSCALE})
    assert check(**only, output_width=0, output_height=0) is True
    for match, options in {
        "Apollo or Chronos": dict(model={"model": "Starlight 2.7"}, interpolation={"interpolation": "Aion"}),
        "Nothing to do": dict(only, interpolation={"interpolation": "off"}),
        "keeps the source size": dict(only, output_height=0),
        "multiple of 4": dict(output_width=1921, output_height=0),
        "4096 px per side.*4500×2532": dict(output_width=4500, output_height=2532),
        "encoder": dict(encoder="GIF"),
        "between 0 and 16,384": dict(output_height=20000),
        "nonnegative": dict(max_credits=-1),
        "output folder": dict(filename_prefix="../clip"),
    }.items():
        with pytest.raises(ValueError, match=match):
            check(**options)
    # An estimate saves no file. Connected values are None and are checked when they arrive.
    assert check(filename_prefix="../clip", estimate_only=True) is True
    for name in good:
        assert check(**{name: None}) is True
    assert check(model={"model": None, "sharpness": 4}, interpolation={"interpolation": None}) is True
    monkeypatch.delenv("TOPAZ_API_KEY")
    for estimate in (True, False, None):
        with pytest.raises(client.KeyConfigError):
            check(estimate_only=estimate)


def test_size_limit_names_the_dimensions_of_an_upright_source(setup):
    setup.update(model={"model": "Starlight 2.7", "sharpness": 4}, output_width=4500)
    with pytest.raises(ValueError, match="4500×2532"):
        run(setup)
    setup.update(model={"model": "Proteus", "parameters": "Auto"}, encoder="H264", output_width=5000)
    with pytest.raises(ValueError, match="5000×2812.*Use H265"):
        run(setup)
    video._json.assert_not_awaited()


def test_changed_aspect_ratio_warns_and_uses_new_quote_for_limit(setup):
    quote = {"requestId": RID, "estimates": {"cost": [2, 4]}}
    video._json.side_effect = [quote, {"available_credits": 10}, quote]
    settings = dict(setup, output_width=1920, output_height=1920, max_credits=3)
    _, report, _, _ = run(settings, estimate_only=True)
    assert "1920×1920" in report and "aspect ratio" in report
    with pytest.raises(ValueError, match="max_credits"):
        run(settings)
    assert [call.args[1] for call in video._json.await_args_list] == ["POST", "GET", "POST"]
    video.video_upload._put.assert_not_awaited()


def test_estimate_only_checks_upper_bound_and_balance_without_accepting(setup, tmp_path, monkeypatch):
    monkeypatch.setattr(video_audio, "probe", lambda path: ("AAC",))
    setup["interpolation"] = dict(interpolation="Apollo", fps=48, slowmo=2, remove_duplicates=False)
    video._json.side_effect = [{"requestId": "quote", "estimates": {"cost": [5, 8]}}, {"available_credits": 7}]
    blocked, report, metadata, ui = run(setup, estimate_only=True, max_credits=6)
    data = json.loads(metadata)
    assert data["items"] == [] and data["output"] is None and data["operation"] == "estimate"
    assert data["credits"] == dict(estimated_min=5, estimated_max=8, reported=None)
    assert data["model"] == "Proteus + Apollo"
    assert data["input"]["frames"] == 120 and data["input"]["fps"] == 24
    assert data["requested"] == dict(width=2560, height=1440, fps=48, frames=480, duration_seconds=10)
    assert "quote" not in metadata and "available_credits" not in metadata
    assert blocked == "blocked" and ui == {"text": (report,)}
    assert "5–8 credits" in report and "Over max_credits (6)" in report and "available credits" in report
    assert "Input: 1280×720 @ 24 fps, 120 frames, 5.00 s" in report
    assert f"{len(video_bytes()):,} bytes prepared for upload" in report
    assert "2560×1440 @ 48 fps, ~480 frames, 10.00 s" in report
    assert "Audio: Copy" in report and "Check audio sync" in report
    assert [c.args[1:] for c in video._json.await_args_list] == [("POST", video.API + "/"), ("GET", account.BALANCE_API)]
    assert video._json.await_args_list[0].kwargs["json"]["source"]["size"] == len(video_bytes())
    video.video_upload._put.assert_not_awaited()
    video_jobs._download.assert_not_awaited()
    assert not list(tmp_path.iterdir())
    assert not history.entries(history.owner("local-test-key", "default"))


def test_video_metadata_never_copies_prompt_or_arbitrary_response_fields(setup):
    setup["model"] = dict(model="Astra 2 (creative)", creativity=0.25, sharp=0.5, prompt="PRIVATE")
    video._json.side_effect = [{"secret": "PRIVATE"}, {"available_credits": 7}]
    _, _, metadata, _ = run(setup, estimate_only=True)
    assert "PRIVATE" not in metadata and "local-test-key" not in metadata
    assert video._json.await_args_list[0].kwargs["json"]["filters"][0]["prompt"] == "PRIVATE"
    assert json.loads(metadata)["credits"]["estimated_max"] is None


def test_new_quote_rechecked_for_paid_run_even_after_successful_preview(setup):
    video._json.side_effect = [
        {"requestId": "first", "estimates": {"cost": [1, 1]}}, asyncio.TimeoutError(),
        {"requestId": "second", "estimates": {"cost": [1, 5]}},
    ]
    _, report, _, _ = run(setup, estimate_only=True, max_credits=4)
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
    clip, report, _, _ = run(setup, **options)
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
    async def interrupt(*args, **kwargs):
        monkeypatch.setattr(video, "_interrupted", lambda: True)
        return {"requestId": "stopped", "estimates": {"cost": [1, 2]}}

    video._json.side_effect = interrupt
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
    assert announcements == [(RID, 2560, 1440, 2)]
    assert RID in str(exc.value) and "Retrieve Video" in str(exc.value) and "secret" not in str(exc.value)
    assert not list(tmp_path.iterdir())

    scope = history.owner("local-test-key", "default")
    row, = history.entries(scope)
    assert row["id"] == RID and row["status"] == "accepted" and row["filename"] is None
    assert row["model"] == "Proteus" and row["width"] == 2560 and row["height"] == 1440
    video_jobs._download.side_effect = lambda download, path: Path(path).write_bytes(b"result")
    clip, report, metadata, _ = asyncio.run(video.TopazRetrieveVideo.execute(RID))
    recovered = json.loads(metadata)
    assert recovered["model"] == "Proteus" and recovered["requested"] == dict(width=2560, height=1440)
    assert recovered["credits"]["estimated_max"] == 2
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
        (tmp_path / "clip.mp4").write_bytes(video_bytes() + b"video bytes")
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
            response = await client.post(url, json=dict(settings, file="clip.mp4", audio="private unknown value"))
            assert response.status == 400 and "audio menu" in (await response.json())["error"]
            assert "private" not in await response.text()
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
            video._json.side_effect = [{"estimates": {"cost": [1, 3]}}, {"available_credits": 10}]
            response = await client.post(url, json=dict(settings, file="clip.mp4", audio="Remove"))
            quote = await response.json()
            assert response.status == 200 and "original MP4 size" in quote["report"]
            # The panel checks its own max_credits against the range.
            assert quote["cost"] == [1, 3] and "max_credits" not in quote["report"]
            assert video._json.await_args_list[-2].kwargs["json"]["output"]["audioTransfer"] == "None"
            video.video_upload._put.assert_not_awaited()
            (tmp_path / "portrait.mp4").write_bytes(video_bytes(320, 180, 72, 90))
            video._json.side_effect = [{"estimates": {"cost": [1, 1]}}, {"available_credits": 10}]
            response = await client.post(url, json=dict(settings, file="portrait.mp4"))
            report = (await response.json())["report"]
            assert "360×640" in report and "original MP4 size" in report and "estimate_only" in report
            video.video_upload._put.assert_not_awaited()
            video._json.side_effect = video_preview.TopazHTTPError("POST", "/video/", 401, "sensitive error")
            response = await client.post(url, json=dict(settings, file="clip.mp4"))
            assert response.status == 502 and "sensitive" not in await response.text()
            assert "rejected the API key" in (await response.json())["error"]
            video._json.side_effect = video_preview.TopazHTTPError("POST", "/video/", 422, "sensitive error")
            response = await client.post(url, json=dict(settings, file="clip.mp4"))
            assert response.status == 502 and "sensitive" not in await response.text()
    asyncio.run(test())
