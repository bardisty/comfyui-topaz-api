"""Local file details and explicit Topaz quotes for Load Video. Never run the graph here."""
import asyncio
import math
import os
from pathlib import Path

import aiohttp
from aiohttp import web

import folder_paths
from comfy_api.latest import InputImpl

from . import video_audio, video_clips
from .client import TopazHTTPError, api_key
from .dimensions import OutputSizeError
from .video import (ENCODERS, INTERPOLATION, MODEL_IDS, NO_UPSCALE, aspect_warning, build_request, check_frames,
                    check_interpolation, estimate_report, output_size, output_timing, video_info)
from .video_upload import UploadSizeError

FORMATS = {".mp4": "mov", ".mov": "mov", ".m4v": "mov", ".mkv": "matroska", ".webm": "matroska", ".avi": "avi"}


def _input_path(name, *, mp4_only=False):
    if (not isinstance(name, str) or (mp4_only and not name.lower().endswith(".mp4"))
            or any(c in name for c in ("/", "\\", ":", "\0"))):
        raise ValueError("Expected a video filename.")
    root = Path(folder_paths.get_input_directory()).resolve()
    path = root / name
    if path.suffix.lower() not in FORMATS or path.is_symlink() or path.resolve().parent != root or not path.is_file():
        raise ValueError("Expected a local input file.")
    return path


def _metadata(stream, container_seconds):
    # ComfyUI's get_frame_count can decode the entire clip as a fallback. The
    # automatic panel uses stream timing only and marks inferred counts.
    width, height = stream.codec_context.width, stream.codec_context.height
    if min(width, height) <= 0:
        raise ValueError("No video dimensions.")
    frames = stream.frames if stream.frames and stream.frames > 0 else None
    fps = float(stream.average_rate or 0)
    duration = float(stream.duration * stream.time_base) if stream.duration and stream.time_base else container_seconds
    if not duration or not math.isfinite(duration) or duration <= 0:
        duration = None
    if not math.isfinite(fps) or fps <= 0:
        fps = frames / duration if frames and duration else None
    estimated = frames is None
    if frames and fps:
        duration = frames / fps
    elif duration and fps:
        frames = round(duration * fps) or None
    return dict(width=width, height=height, fps=fps, frames=frames, estimated=estimated, duration=duration)


def _source(name):
    import av

    path = _input_path(name)
    # Force a supported demuxer on a local file handle. Don't let media redirect
    # this automatic read to a playlist, another file or a network resource.
    fmt = FORMATS[path.suffix.lower()]
    with path.open("rb") as file, av.open(file, format=fmt, options={"protocol_whitelist": "none"}) as media:
        stream = media.streams.video[0]
        source = _metadata(stream, media.duration / av.time_base if media.duration else None)
        if video_clips.swaps_axes(media):
            source["width"], source["height"] = source["height"], source["width"]
        audio = video_audio.tracks(media.streams.audio)
        source.update(size=os.fstat(file.fileno()).st_size, codec=getattr(stream.codec_context, "name", None),
                      audio=bool(audio), audio_label=video_audio.label(audio))
        return source


def _expected(source, settings):
    name, choice = settings["model"], settings["interpolation"]
    fps, slowmo = source["fps"], 1
    if choice != "off":
        if choice not in INTERPOLATION:
            raise KeyError("interpolation")
        fps, slowmo = settings["fps"], settings["slowmo"]
        if type(fps) not in (int, float) or not 15 <= fps <= 240 or type(slowmo) is not int or not 1 <= slowmo <= 16:
            raise ValueError("Check the interpolation frame rate and slow motion factor.")
    elif name == NO_UPSCALE:
        raise ValueError("Choose a model or turn on interpolation.")
    first = INTERPOLATION[choice] if name == NO_UPSCALE else MODEL_IDS[name]
    check_interpolation(name, choice)
    duration, frames = source["duration"], source["frames"]
    clip = video_clips.selection(settings)
    if clip:
        clip, frames = clip.aligned(duration, source["fps"])
        duration = clip.duration
    if frames:
        check_frames(first, frames, settings.get("prompted") is True)
    width, height = output_size(source["width"], source["height"], first, settings["resolution"],
                                ENCODERS[settings["encoder"]][0], settings.get("output_width", 0),
                                settings.get("output_height", 0))
    frames = None
    if duration and fps:
        duration, frames = output_timing(duration, fps, slowmo)
    audio = video_audio.fields(settings.get("audio", "Copy"))
    return dict(width=width, height=height, fps=fps, frames=frames, duration=duration,
                audio_label=video_audio.expected(audio, source.get("audio")))


async def info(request):
    """No API key, estimate, transcode or upload. Never return a file path or raw decoder error."""
    if request.content_type != "application/json":
        raise web.HTTPUnsupportedMediaType()
    try:
        data = await request.json()
        source = await asyncio.to_thread(_source, data["file"])
    except (OSError, EOFError, ValueError, KeyError, TypeError, AttributeError, IndexError, OverflowError, RuntimeError):
        return web.json_response({"error": "Could not read video info. Check the file in Load Video."}, status=400)
    result = {"source": source}
    if data.get("settings") is not None:
        try:
            settings = data["settings"]
            output = result["output"] = _expected(source, settings)
            notices = [aspect_warning(source["width"], source["height"], output["width"], output["height"])]
            if settings["interpolation"] != "off":
                notices.append(video_audio.sync_warning(output["audio_label"], settings["slowmo"]))
            if any(notices):
                result["warning"] = " ".join(filter(None, notices))
        except ValueError as exc:
            result["warning"] = str(exc)
        except (KeyError, TypeError, OverflowError):
            result["warning"] = "Check the model and output settings."
    return web.json_response(result)


def preview_request(data):
    # The button uses the original MP4 size, without rendering or transcoding.
    if video_clips.selection(data):
        raise ValueError("Run with estimate_only to price a test clip.")
    path = _input_path(data["file"], mp4_only=True)
    with path.open("rb") as source:
        if source.read(8)[4:] not in (b"ftyp", b"moov", b"mdat", b"free", b"wide"):
            raise ValueError("Expected MP4 media.")
    meta, filters, _ = video_info(InputImpl.VideoFromFile(str(path)), data["model"], data["interpolation"])
    rotated = video_clips.rotated_size(path)
    if rotated:
        meta = (*rotated, *meta[2:])
    body, _ = build_request((*meta, path.stat().st_size), filters, data["resolution"],
                            data["encoder"], data["compression"], data.get("output_width", 0),
                            data.get("output_height", 0), data.get("audio", "Copy"))
    return body, video_audio.probe(path), bool(rotated)


async def preview(request):
    if request.content_type != "application/json":
        raise web.HTTPUnsupportedMediaType()
    try:
        body, source_audio, rotated = await asyncio.to_thread(preview_request, await request.json())
    except (UploadSizeError, OutputSizeError, video_audio.AudioError) as exc:
        return web.json_response({"error": str(exc)}, status=400)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError, OverflowError, RuntimeError):
        return web.json_response({"error": "Check the MP4 and settings, or run with estimate_only on for details."},
                                 status=400)
    try:
        key = api_key()
    except (OSError, ValueError, RuntimeError):
        return web.json_response({"error": "Check the Topaz API key on the ComfyUI host."}, status=400)
    try:
        async with aiohttp.ClientSession(headers={"X-API-Key": key, "accept": "application/json"},
                                         timeout=aiohttp.ClientTimeout(total=30), trust_env=True) as session:
            # The browser compares the quote with max_credits, so changing the limit needs no new quote.
            report, cost = await estimate_report(session, body, 0, source_audio=source_audio)
            if rotated or body["output"]["audioTransfer"] == "None":
                report += "\nQuote uses the original MP4 size. Run with estimate_only for the prepared upload size."
    except TopazHTTPError as exc:
        # Unknown codes carry the raw response, which stays on the host.
        error = exc.advice or f"Topaz declined the estimate (HTTP {exc.status}). Check the settings."
        return web.json_response({"error": error}, status=502)
    except (aiohttp.ClientError, asyncio.TimeoutError, RuntimeError, ValueError):
        return web.json_response({"error": "Could not get a Topaz estimate. Try again."}, status=502)
    return web.json_response({"report": report, "cost": cost})
