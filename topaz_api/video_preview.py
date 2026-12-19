"""On-demand quotes for Load Video. Never execute a graph or accept a request here."""
import asyncio
from pathlib import Path

import aiohttp
from aiohttp import web

import folder_paths
from comfy_api.latest import InputImpl

from .client import TopazHTTPError, api_key
from .video import build_request, check_limit, estimate_report, video_info


def preview_request(data):
    # Only direct MP4 inputs can be priced without rendering or transcoding.
    name = data["file"]
    if (not isinstance(name, str) or not name.lower().endswith(".mp4")
            or any(c in name for c in ("/", "\\", ":", "\0"))):
        raise ValueError("Expected an MP4 filename.")
    root = Path(folder_paths.get_input_directory()).resolve()
    path = root / name
    if path.is_symlink() or path.resolve().parent != root or not path.is_file():
        raise ValueError("Expected a local input file.")
    with path.open("rb") as source:
        if source.read(8)[4:] not in (b"ftyp", b"moov", b"mdat", b"free", b"wide"):
            raise ValueError("Expected MP4 media.")
    limit = data["max_credits"]
    check_limit(limit)
    meta, filters = video_info(InputImpl.VideoFromFile(str(path)), data["model"], data["interpolation"])
    body, _ = build_request((*meta, path.stat().st_size), filters, data["resolution"],
                            data["encoder"], data["compression"])
    return body, limit


async def preview(request):
    if request.content_type != "application/json":
        raise web.HTTPUnsupportedMediaType()
    try:
        body, limit = await asyncio.to_thread(preview_request, await request.json())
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
            report = await estimate_report(session, body, limit)
    except TopazHTTPError as exc:
        return web.json_response({"error": f"Topaz declined the estimate (HTTP {exc.status}). Check the key and settings."},
                                 status=502)
    except (aiohttp.ClientError, asyncio.TimeoutError, RuntimeError, ValueError):
        return web.json_response({"error": "Could not get a Topaz estimate. Try again."}, status=502)
    return web.json_response({"report": report})
