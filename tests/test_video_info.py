"""Local metadata and output projections, without ComfyUI, a decoder or a Topaz key."""
import asyncio
import sys
from contextlib import nullcontext
from fractions import Fraction
from types import SimpleNamespace

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from topaz_api import TopazAPIExtension, video, video_audio, video_preview

SETTINGS = dict(model="Proteus", resolution="2x source", encoder="H265 10-bit", interpolation="off")


def stream(width=1280, height=720, **kwargs):
    codec = SimpleNamespace(name="h264", width=width, height=height, coded_side_data={})
    return SimpleNamespace(**(dict(average_rate=Fraction(24), frames=120, time_base=Fraction(1, 24),
                                  duration=120, codec_context=codec) | kwargs))


def test_metadata_prefers_count_and_preserves_fractional_rates():
    metadata = video_preview._metadata(stream(average_rate=Fraction(24000, 1001)), 6)
    assert not metadata["estimated"] and metadata["frames"] == 120
    assert metadata["fps"] == pytest.approx(23.976, abs=.001)
    assert metadata["duration"] == pytest.approx(5.005)


def test_missing_timing_can_be_estimated_or_unknown_without_decoding():
    assert video_preview._metadata(stream(frames=0), 8)["frames"] == 120
    inferred = video_preview._metadata(stream(frames=0, duration=None), 3.5)
    assert inferred["estimated"] and inferred["frames"] == 84
    assert video_preview._metadata(stream(average_rate=None), None)["fps"] == 24
    missing = video_preview._metadata(stream(frames=0, average_rate=None, duration=None), None)
    expected = video_preview._expected(missing, SETTINGS)
    for key in ("fps", "frames", "duration"):
        assert missing[key] is expected[key] is None
    assert expected["width"] == 2560


def test_audio_labels_use_codec_names_and_distinguish_unknown_from_silence():
    audio = video_audio.tracks([SimpleNamespace(codec_context=None)])
    assert video_audio.label(audio) == "Unknown" and audio != ()
    pcm = video_audio.tracks([SimpleNamespace(codec_context=SimpleNamespace(name="pcm_s24le"))])
    assert video_audio.label(pcm) == "PCM"
    context = SimpleNamespace(name="mp3float", codec=SimpleNamespace(canonical_name="mp3"))
    assert video_audio.tracks([SimpleNamespace(codec_context=context)]) == ("MP3",)


def test_silent_input_and_normal_speed_skip_sync_warning():
    assert not video_audio.sync_warning("None", 2)
    assert not video_audio.sync_warning("Copy", 1)
    source = dict(video_preview._metadata(stream(), None), audio=False)
    for choice in video_audio.OPTIONS:
        settings = dict(SETTINGS, audio=choice, interpolation="Apollo", fps=48, slowmo=2)
        assert video_preview._expected(source, settings)["audio_label"] == "None"
        body = {"output": video_audio.fields(choice), "filters": [{"slowmo": 2}]}
        report = " ".join(video_audio.request_details(body, ()))
        assert "WARNING" not in report
        assert "None" in report or choice == "Remove"


@pytest.mark.parametrize("name,resolution,motion", [
    ("Proteus", "4K (2160p)", {"interpolation": "off"}),
    ("Starlight 2.7", "2x source", dict(interpolation="Apollo", slowmo=2, fps=48, remove_duplicates=False)),
    (video.NO_UPSCALE, "1080p", dict(interpolation="Chronos", slowmo=1, fps=60, remove_duplicates=False)),
])
def test_panel_matches_actual_request_for_portrait_video(name, resolution, motion):
    source = video_preview._metadata(stream(width=721, height=1279), None)
    settings = dict(SETTINGS, model=name, resolution=resolution, **motion)
    info = video_preview._expected(source, settings)
    filters = video.build_filters(dict(model=name, parameters="Auto", sharpness=4), motion)
    _, (w, h, fps, _) = video.build_request((721, 1279, 24, 120, 1000), filters, resolution, "H265 10-bit", "Low")
    seconds = 5 * motion.get("slowmo", 1)
    assert info == dict(width=w, height=h, fps=fps, frames=round(seconds * fps), duration=seconds, audio_label="Copy")


@pytest.mark.parametrize("target,expected", [
    ((0, 0), (1440, 2560)), ((1080, 0), (1080, 1920)), ((0, 1920), (1080, 1920)),
    ((0, 1000), (564, 1000)), ((1000, 1000), (1000, 1000)), ((0, 4), (4, 4)),
])
def test_custom_video_dimensions_match_in_panel_and_request(target, expected):
    source = video_preview._metadata(stream(width=720, height=1280), None)
    settings = dict(SETTINGS, output_width=target[0], output_height=target[1], interpolation="Apollo", fps=48, slowmo=2)
    info = video_preview._expected(source, settings)
    filters = [dict(model="prob-4"), dict(model="apo-8", fps=48, slowmo=2)]
    body, (w, h, fps, _) = video.build_request((720, 1280, 24, 120, 1000), filters, "2x source",
                                              "H265 10-bit", "Low", *target)
    assert (info["width"], info["height"]) == (w, h) == expected
    assert body["output"]["resolution"] == dict(width=w, height=h)
    assert body["source"]["resolution"] == dict(width=720, height=1280)
    assert fps == info["fps"] == 48 and info["frames"] == 480
    assert bool(video.aspect_warning(720, 1280, w, h)) == (target == (1000, 1000))


@pytest.mark.parametrize("encoder,w,h", [
    ("AV1", 16384, 8704), ("AV1", 8704, 16384), ("ProRes", 16384, 16384),
    ("H265", 8192, 8192), ("H264", 4096, 4096),
])
def test_custom_encoder_limits(encoder, w, h):
    assert video.output_size(1920, 1080, "prob-4", "1080p", encoder, w, h) == (w, h)
    for target in ((w + 4, h), (w, h + 4)):
        with pytest.raises(ValueError, match=encoder):
            video.output_size(1920, 1080, "prob-4", "1080p", encoder, *target)


@pytest.mark.parametrize("changes,message", [
    (dict(model=video.NO_UPSCALE), "turn on interpolation"),
    (dict(model="Starlight 2.7", interpolation="Aion", fps=48, slowmo=1), "Apollo or Chronos"),
    (dict(model="Starlight 2.7"), "4096"),
    (dict(encoder="H264"), "4096"),
    (dict(model="Astra 2 (creative)", prompted=True), "450 frames"),
    (dict(interpolation="Apollo", fps=float("nan"), slowmo=1), "frame rate"),
    (dict(interpolation="Apollo", fps=30, slowmo=0), "slow motion"),
    (dict(output_width=1366), "multiple of 4"),
    (dict(output_height=-1), "output_height"),
    (dict(output_width=512.5), "output_width"),
    (dict(output_width=True), "output_width"),
    (dict(audio="invalid"), "audio menu"),
    (dict(output_height=4000, model="Starlight 2.7"), "4096"),
    (dict(output_width=800, model=video.NO_UPSCALE, interpolation="Apollo", fps=48, slowmo=1), "source size"),
])
def test_local_warnings(changes, message):
    source = video_preview._metadata(stream(width=3840, height=2160, frames=451), None)
    with pytest.raises(ValueError, match=message):
        video_preview._expected(source, SETTINGS | changes)


def test_clip_projection_uses_sample_for_astra_limits_and_slow_motion():
    source = video_preview._metadata(stream(frames=2400), None)
    selection = dict(render_range="Test clip", start_seconds=97, duration_seconds=3)
    settings = dict(SETTINGS, model="Astra 2 (creative)", prompted=True, interpolation="Apollo",
                    fps=48, slowmo=2, render_range=selection)
    output = video_preview._expected(source, settings)
    assert source["duration"] == 100 and source["frames"] == 2400
    assert output["duration"] == 6 and output["frames"] == 288
    selection["start_seconds"] = 98
    with pytest.raises(ValueError, match="within the 100 s input"):
        video_preview._expected(source, settings)
    selection.update(start_seconds=0, duration_seconds=20)
    with pytest.raises(ValueError, match="450 frames"):
        video_preview._expected(source, settings)
    with pytest.raises(ValueError, match="timing"):
        video_preview._expected(dict(source, fps=None), settings)


def test_short_clip_preview_counts_whole_frames_and_rejects_empty_windows():
    source = video_preview._metadata(stream(), None)
    selection = dict(render_range="Test clip", start_seconds=0, duration_seconds=.1)
    result = video_preview._expected(source, dict(SETTINGS, render_range=selection))
    assert result["frames"] == 2 and result["fps"] == 24
    assert result["duration"] == pytest.approx(2 / 24)
    selection["start_seconds"] = .05
    with pytest.raises(ValueError, match="whole frame"):
        video_preview._expected(dict(source, fps=10), dict(SETTINGS, render_range=selection))


def test_oversized_video_does_not_recommend_an_encoder_that_cannot_handle_it():
    source = video_preview._metadata(stream(width=4500, height=3000), None)
    with pytest.raises(ValueError, match="Reduce the output size"):
        video_preview._expected(source, SETTINGS)


def test_info_route_only_opens_local_media_and_returns_selected_metadata(monkeypatch, tmp_path):
    routes = web.RouteTableDef()
    monkeypatch.setitem(sys.modules, "server", SimpleNamespace(PromptServer=SimpleNamespace(
        instance=SimpleNamespace(routes=routes))))
    monkeypatch.setattr(video.folder_paths, "get_input_directory", lambda: str(tmp_path))
    monkeypatch.setattr(video_preview, "api_key", lambda: pytest.fail("no credentials for local metadata"))
    monkeypatch.setattr(video_preview, "estimate_report", lambda *a: pytest.fail("no remote quote"))
    opened = []

    def probe(file, format, options):
        opened.append(format)
        assert options["protocol_whitelist"] == "none"
        if file.read(1) == b"!":
            raise ValueError("sensitive decoder error including " + file.name)
        audio = SimpleNamespace(codec_context=SimpleNamespace(name="aac"))
        return nullcontext(SimpleNamespace(duration=5_000_000, streams=SimpleNamespace(video=[stream()], audio=[audio])))

    monkeypatch.setitem(sys.modules, "av", SimpleNamespace(open=probe, time_base=1_000_000))
    for ext in ("MP4", "mov", "m4v", "webm", "mkv", "avi", "m3u8"):
        (tmp_path / ("clip." + ext)).write_bytes(b"private media bytes")
    (tmp_path / "bad.mp4").write_bytes(b"!")

    async def test():
        await TopazAPIExtension().on_load()
        app = web.Application()
        app.add_routes(routes)
        url = "/topaz-api/video/info"
        async with TestClient(TestServer(app)) as client:
            assert (await client.post(url, data="text")).status == 415
            for name in ["../clip.MP4", "sub/clip.MP4", r"..\clip.mp4", "D:clip.mp4", "missing.mp4",
                         "https://example.org/test.mp4", "clip.m3u8", None]:
                response = await client.post(url, json={"file": name})
                assert response.status == 400
            assert not opened
            for ext in ("MP4", "mov", "m4v", "webm", "mkv", "avi"):
                response = await client.post(url, json={"file": "clip." + ext, "settings": SETTINGS})
                assert response.status == 200
                info = await response.json()
                assert info["source"] == dict(width=1280, height=720, frames=120, fps=24, estimated=False,
                                              duration=5, audio=True, audio_label="AAC", codec="h264", size=len(b"private media bytes"))
                assert info["output"] == dict(width=2560, height=1440, frames=120, fps=24, duration=5, audio_label="Copy")
                assert "clip." not in await response.text() and "private" not in await response.text()
            assert opened == ["mov", "mov", "mov", "matroska", "matroska", "avi"]
            square = dict(SETTINGS, output_width=1920, output_height=1920)
            response = await client.post(url, json={"file": "clip.MP4", "settings": square})
            result = await response.json()
            assert result["output"]["width"] == result["output"]["height"] == 1920
            assert "aspect ratio" in result["warning"]
            motion = dict(square, interpolation="Apollo", fps=48, slowmo=2, audio="Convert to PCM")
            result = await (await client.post(url, json={"file": "clip.MP4", "settings": motion})).json()
            assert result["output"]["audio_label"] == "PCM"
            assert "aspect ratio" in result["warning"] and "Check audio sync" in result["warning"]
            motion["audio"] = "Remove"
            result = await (await client.post(url, json={"file": "clip.MP4", "settings": motion})).json()
            assert result["output"]["audio_label"] == "None" and "audio sync" not in result["warning"]
            response = await client.post(url, json={"file": "clip.MP4"})
            assert set(await response.json()) == {"source"}
            response = await client.post(url, json={"file": "clip.MP4", "settings": dict(SETTINGS, model=video.NO_UPSCALE)})
            result = await response.json()
            assert "source" in result and "output" not in result and "interpolation" in result["warning"]
            response = await client.post(url, json={"file": "bad.mp4"})
            assert response.status == 400 and "sensitive" not in await response.text()

    asyncio.run(test())
