"""Explicit cancellation of a single video request, independent of workflow execution."""
import asyncio
import hashlib
import os
import secrets
import time
from dataclasses import dataclass

import aiohttp
from aiohttp import web

from . import history, video, video_jobs
from .client import TopazHTTPError, _json, api_key


@dataclass(frozen=True)
class _Review:
    token: str
    key_id: bytes
    expires: float
    amounts: tuple


# These handlers run on the server loop. A new review supersedes the previous
# one for the same job. Nothing from the review is saved in a workflow.
_reviews = {}
_busy = set()
REVIEW_SECONDS = 300
_ACTIVE = {"accepted", "queued", "initializing", "preprocessing", "processing", "postprocessing"}
_CREDITS = ("creditsReserved", "creditsToCommit", "creditsToRefund")


def _reply(http_status=200, **data):
    return web.json_response(data, status=http_status, headers={"Cache-Control": "private, no-store"})


def _estimate(data, rid):
    # Never forward raw messages, request metadata or URLs to the browser.
    if not isinstance(data, dict) or video_jobs.request_id(data.get("requestId")) != rid:
        raise ValueError()
    state = data.get("status")
    if not isinstance(state, str):
        raise ValueError()
    if state in ("canceling", "canceled", "complete", "failed", "requested"):
        return {"status": state}
    if state not in _ACTIVE or type(data.get("cancelable")) is not bool:
        raise ValueError()
    if not data["cancelable"]:
        return {"status": "unavailable"}
    progress = data.get("progress")
    amounts = [data.get(k) for k in _CREDITS]
    if (type(progress) is not int or not 0 <= progress <= 100
            or any(type(n) is not int or not 0 <= n < 2 ** 53 for n in amounts)
            or amounts[0] != amounts[1] + amounts[2]):
        raise ValueError()
    return {"status": state, "progress": progress, **dict(zip(_CREDITS, amounts))}


def _single_delete():
    # aiohttp can automatically replay DELETE after a dropped connection.
    # A lost reply must surface as uncertain, even if Topaz already acted.
    trace = aiohttp.TraceConfig()
    sent = False

    async def before_headers(session, context, params):
        nonlocal sent
        if params.method == "DELETE":
            if sent:
                raise RuntimeError("Cancellation response lost.")
            sent = True

    trace.on_request_headers_sent.append(before_headers)
    return trace


async def _review(session, rid, key_id, token, entry):
    url = f"{video.API}/{rid}"
    prior = _reviews.get(rid)
    if token is not None:
        if not prior or token != prior.token or key_id != prior.key_id or time.monotonic() >= prior.expires:
            return _reply(409, error="expired")
        del _reviews[rid]  # Consume once, even on a timeout or a failed recheck.

    data = await _json(session, "GET", f"{url}/cancel-estimate", retry_429=False)
    estimate = _estimate(data, rid)
    _reviews.pop(rid, None)
    if "progress" not in estimate:
        await entry.update(estimate["status"])
        return _reply(**estimate)

    # Progress can advance between clicks. Require fresh consent whenever
    # the amount charged or refunded changes, even by one credit.
    amounts = tuple(estimate[k] for k in _CREDITS)
    if token is None or amounts != prior.amounts or time.monotonic() >= prior.expires:
        if len(_reviews) >= 128:
            del _reviews[next(iter(_reviews))]
        confirmation = secrets.token_urlsafe(24)
        _reviews[rid] = _Review(confirmation, key_id, time.monotonic() + REVIEW_SECONDS, amounts)
        return _reply(**estimate, confirmation=confirmation, changed=token is not None)

    try:
        async with session.delete(url, allow_redirects=False) as response:
            if response.status in (200, 204):
                video_jobs.cancellation_event(rid).set()
                await entry.update("canceling")
                return _reply(status="submitted" if response.status == 200 else "canceling")
            if 400 <= response.status < 500:
                return _reply(409, error="declined")
    except (aiohttp.ClientError, asyncio.TimeoutError, RuntimeError, OSError):
        pass
    return _reply(502, error="unconfirmed")


async def _handle(request, *, confirm):
    if os.environ.get("TOPAZ_API_DISABLE_VIDEO_CANCEL", "").strip() == "1":
        return _reply(403, error="disabled")
    if request.content_type != "application/json":
        raise web.HTTPUnsupportedMediaType()
    try:
        body = await request.json()
        fields = {"request_id", "confirmation"} if confirm else {"request_id"}
        if not isinstance(body, dict) or body.keys() != fields:
            raise ValueError()
        rid = video_jobs.request_id(body["request_id"])
        token = body.get("confirmation")
        if confirm and (not isinstance(token, str) or not token):
            raise ValueError()
    except (ValueError, LookupError):
        return _reply(400, error="invalid")

    if rid in _busy:
        return _reply(409, error="busy")
    _busy.add(rid)
    try:
        try:
            key = await asyncio.to_thread(api_key)
        except (OSError, RuntimeError, ValueError):
            return _reply(400, error="key")
        headers = {"X-API-Key": key, "accept": "application/json"}
        async with aiohttp.ClientSession(headers=headers, timeout=aiohttp.ClientTimeout(total=15),
                                         trust_env=True, trace_configs=[_single_delete()]) as session:
            try:
                scope = history.owner(key, history.request_profile(request))
            except KeyError:
                scope = b""
            entry = history.Job(scope, "video", rid)
            return await _review(session, rid, hashlib.sha256(key.encode()).digest(), token, entry)
    except TopazHTTPError as exc:
        error = {400: "unavailable", 401: "key", 403: "denied", 404: "missing", 410: "missing",
                 429: "rate_limited"}.get(exc.status, "estimate")
        return _reply(502, error=error)
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError, OSError, RuntimeError):
        return _reply(502, error="estimate")
    finally:
        _busy.discard(rid)


async def preview(request):
    return await _handle(request, confirm=False)


async def cancel(request):
    return await _handle(request, confirm=True)
