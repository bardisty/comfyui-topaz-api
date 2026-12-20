"""History actions use local row numbers. Only the server chooses a Topaz ID or URL."""
import asyncio
import sqlite3
from io import BytesIO

import aiohttp
from aiohttp import web
from PIL import Image

from . import history, image, video, video_jobs
from .client import TopazHTTPError, _json, api_key

_HEADERS = {"Cache-Control": "private, no-store"}


def _error(code, status=400):
    return web.json_response({"error": code}, status=status, headers=_HEADERS)


def _verify_png(data):
    with Image.open(BytesIO(data), formats=["PNG"]) as img:
        if max(img.size) > image.MAX_SIDE or img.width * img.height > image.MAX_PIXELS:
            raise ValueError()
        img.verify()
        return img.size


async def _download(api, entry):
    # Only the API session carries credentials. Storage URLs stay on the host.
    result = await _json(api, "GET", f"{image.API}/download/{entry.id}", retry_429=False, required_field="download_url")
    timeout = aiohttp.ClientTimeout(total=None, sock_connect=30, sock_read=180)
    async with aiohttp.ClientSession(timeout=timeout, trust_env=True) as storage:
        data = await image._fetch_png(storage, result["download_url"])
    size = await asyncio.to_thread(_verify_png, data)
    await entry.update("complete", size=size)
    return web.Response(body=data, content_type="image/png", headers={
        **_HEADERS, "Content-Disposition": 'attachment; filename="topaz.png"', "X-Content-Type-Options": "nosniff"})


async def _action(scope, key, row, download):
    entry = history.Job(scope, row["kind"], row["id"])
    if entry.kind == "video":
        url = f"{video.API}/{video_jobs.request_id(entry.id)}/status"
    elif entry.kind == "image" and image.valid_process_id(entry.id):
        url = f"{image.API}/status/{entry.id}"
    else:
        return _error("invalid")
    async with aiohttp.ClientSession(headers={"X-API-Key": key, "accept": "application/json"},
                                     timeout=aiohttp.ClientTimeout(total=20), trust_env=True) as api:
        if download:
            if entry.kind != "image" or row["status"] != "complete":
                return _error("invalid")
            return await _download(api, entry)
        try:
            data = await _json(api, "GET", url, retry_429=False, required_field="status")
        except TopazHTTPError as exc:
            if entry.kind != "image" or not history.image_status_expired(exc.status, row["created"]):
                raise
            data = {"status": "expired"}
        id_field = "process_id" if entry.kind == "image" else "requestId"
        if not history.state(data["status"]) or data.get(id_field, entry.id) != entry.id:
            return _error("unavailable", 502)
        if not await entry.observe(data):
            return _error("storage", 503)


async def handle(request):
    if not history.enabled():
        return _error("disabled", 403)
    if request.content_type != "application/json":
        raise web.HTTPUnsupportedMediaType()
    try:
        body = await request.json()
        action = body["action"]
        fields = {"list": {"action"}, "remove": {"action", "rows"}, "refresh": {"action", "seq"},
                  "download": {"action", "seq"}}
        if body.keys() != fields[action]:
            return _error("invalid")
        remove = body.get("rows", [])
        if (not isinstance(remove, list) or len(remove) > history.LIMIT
                or any(type(n) is not int or not 0 < n < 2 ** 53 for n in [*remove, body.get("seq", 1)])):
            return _error("invalid")
        profile = history.request_profile(request)
    except (TypeError, ValueError, LookupError):
        return _error("invalid")
    try:
        key = await asyncio.to_thread(api_key)
    except (OSError, RuntimeError, ValueError):
        return _error("key")
    scope = history.owner(key, profile)
    try:
        rows = await asyncio.to_thread(history.entries, scope, remove)
        if action in ("refresh", "download"):
            row = next((r for r in rows if r["seq"] == body["seq"]), None)
            if row is None:
                return _error("missing", 404)
            try:
                result = await _action(scope, key, row, action == "download")
            except TopazHTTPError as exc:
                code = {401: "key", 403: "denied", 404: "gone", 410: "gone", 429: "rate_limited"}.get(exc.status)
                return _error(code or "unavailable", 502)
            except (aiohttp.ClientError, asyncio.TimeoutError, ValueError, RuntimeError, OSError,
                    SyntaxError, Image.DecompressionBombError):
                return _error("unavailable", 502)
            if result is not None:
                return result
            rows = await asyncio.to_thread(history.entries, scope)
    except (OSError, sqlite3.Error):
        return _error("storage", 503)
    return web.json_response({"jobs": rows, "days": history.DAYS, "limit": history.LIMIT}, headers=_HEADERS)
