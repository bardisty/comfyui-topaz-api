"""Local metadata and output projections, without ComfyUI, a decoder or a Topaz key."""
import asyncio
import sys
from contextlib import nullcontext
from fractions import Fraction
from types import SimpleNamespace

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from topaz_api import TopazAPIExtension, video, video_preview

SETTINGS = dict(model="Proteus", resolution="2x source", encoder="H265 10-bit", interpolation="off")


def stream(**kwargs):
    return SimpleNamespace(**(dict(width=1280, height=720, average_rate=Fraction(24), frames=120,
                                  time_base=Fraction(1, 24), duration=120, codec_context=SimpleNamespace(name="h264"))
                              | kwargs))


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
    assert info == dict(width=w, height=h, fps=fps, frames=round(seconds * fps), duration=seconds)


@pytest.mark.parametrize("changes,message", [
    (dict(model=video.NO_UPSCALE), "turn on interpolation"),
    (dict(model="Starlight 2.7", interpolation="Aion", fps=48, slowmo=1), "Apollo or Chronos"),
    (dict(model="Starlight 2.7"), "4096"),
    (dict(encoder="H264"), "4096"),
    (dict(model="Astra 2 (creative)", prompted=True), "450 frames"),
    (dict(interpolation="Apollo", fps=float("nan"), slowmo=1), "frame rate"),
    (dict(interpolation="Apollo", fps=30, slowmo=0), "slow motion"),
])
def test_local_warnings(changes, message):
    source = video_preview._metadata(stream(width=3840, height=2160, frames=451), None)
    with pytest.raises(ValueError, match=message):
        video_preview._expected(source, SETTINGS | changes)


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
        return nullcontext(SimpleNamespace(duration=5_000_000, streams=SimpleNamespace(video=[stream()], audio=[1])))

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
                                              duration=5, audio=True, codec="h264", size=len(b"private media bytes"))
                assert info["output"] == dict(width=2560, height=1440, frames=120, fps=24, duration=5)
                assert "clip." not in await response.text() and "private" not in await response.text()
            assert opened == ["mov", "mov", "mov", "matroska", "matroska", "avi"]
            response = await client.post(url, json={"file": "clip.MP4"})
            assert set(await response.json()) == {"source"}
            response = await client.post(url, json={"file": "clip.MP4", "settings": dict(SETTINGS, model=video.NO_UPSCALE)})
            result = await response.json()
            assert "source" in result and "output" not in result and "interpolation" in result["warning"]
            response = await client.post(url, json={"file": "bad.mp4"})
            assert response.status == 400 and "sensitive" not in await response.text()

    asyncio.run(test())
