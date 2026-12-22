"""Read existing video jobs. No submission, upload or cancellation calls belong here."""
import asyncio
import logging
import math
import re
import threading
import time
from urllib.parse import urljoin
from weakref import WeakValueDictionary

import aiohttp
import comfy.model_management
import comfy.utils

from . import live, video_audio, video_clips
from .client import TopazHTTPError, _https, _interrupted, _interruptible, _json

POLL_SECONDS = 10
TIMEOUT_SECONDS = 3 * 3600
_STEPS = {"accepted": "Waiting for Topaz to receive the video", "queued": "Queued at Topaz",
          "initializing": "Starting at Topaz", "preprocessing": "Preparing the video at Topaz",
          "processing": "Processing at Topaz", "postprocessing": "Finishing at Topaz"}
_cancellations = WeakValueDictionary()
_lock = threading.Lock()


def cancellation_event(rid):
    # The HTTP route and executor may use different threads. Active uploads and
    # waiters keep this event alive. Later retrievals check Topaz afresh.
    with _lock:
        return _cancellations.setdefault(rid, threading.Event())


def request_id(value):
    value = value.strip() if isinstance(value, str) else ""
    if not re.fullmatch(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", value):
        raise ValueError("Enter the Topaz video request ID (UUID) from Video Upscale or the ComfyUI log.")
    return value.lower()


def announce(rid, width, height, *, reused=False):
    event = {"request_id": rid, "width": width, "height": height}
    if reused:
        event["reused"] = True
    live.send("topaz-video-request", event)


class _Unavailable(RuntimeError):
    """A known state where repeating the same GET will not recover a video."""


class JobFailed(RuntimeError):
    """Topaz doesn't charge for a failed job, so the same video can be submitted again."""


class _Failed(_Unavailable):
    pass


async def _poll(session, api, rid, recovering, entry=None):
    progress = comfy.utils.ProgressBar(100)
    last = None
    while True:
        status = await _json(session, "GET", f"{api}/{rid}/status", retry_get=True, required_field="status",
                             timeout=aiohttp.ClientTimeout(total=60, sock_connect=30))
        if status.get("requestId", rid) != rid:
            raise RuntimeError("Topaz returned a different request ID.")
        state = status["status"].strip().lower()
        if entry and state != last:
            await entry.observe(status)
        if state == "requested":
            raise _Unavailable("This is an unaccepted quote. There is no render to retrieve.")
        if recovering and state == "accepted":
            raise _Unavailable("Topaz is waiting for the source upload. Retrieve Video cannot resume an upload. "
                               "Check the original job in Topaz before submitting again.")
        if state in ("failed", "canceling", "cancelling", "canceled", "cancelled", "error", "expired", "deleted"):
            code = status.get("errorCode")
            reason = f" ({code})" if isinstance(code, str) and re.fullmatch(r"[A-Z0-9_]{1,64}", code) else ""
            if state in ("failed", "error"):
                raise _Failed(f"Job failed{reason}. Topaz doesn't charge for failed jobs.")
            raise _Unavailable(f"Job {state}{reason}. Check the request in Topaz.")
        if state == "complete":
            progress.update_absolute(100)
            return status
        if state not in _STEPS:
            raise RuntimeError("Unrecognized video status.")
        if state != last:
            logging.info("Topaz request %s: %s", rid, state)
            last = state
        percent = status.get("progress")
        # Some models report 0 until they finish, which would look stuck.
        live.step(_STEPS[state], percent or None if state == "processing" else None)
        if isinstance(percent, (int, float)):
            progress.update_absolute(int(max(0, min(99, percent))))
        await asyncio.sleep(POLL_SECONDS)


async def _fetch(storage, url, path):
    for _ in range(5):
        _https(url, "download")
        async with storage.get(url, allow_redirects=False) as response:
            if response.status in (301, 302, 303, 307, 308):
                url = urljoin(url, response.headers.get("Location", ""))
                continue
            if response.status in (401, 403, 404, 410):
                raise _Unavailable(f"Download unavailable (HTTP {response.status}). The link may have expired. "
                                   "Check the result in Topaz.")
            if response.status in (408, 429) or 500 <= response.status < 600:
                raise aiohttp.ClientError()
            if response.status != 200:
                raise RuntimeError("Unexpected storage response.")
            # Each retry starts at byte zero. Only a complete transfer can reach the output folder.
            total = response.content_length
            progress = comfy.utils.ProgressBar(100)
            with open(path, "wb") as f:
                live.step("Downloading the result", 0 if total else None)
                async for chunk in response.content.iter_chunked(1 << 20):
                    f.write(chunk)
                    if total:
                        percent = min(99, f.tell() * 100 // total)
                        progress.update_absolute(percent)
                        live.step("Downloading the result", percent)
                if not f.tell() or (total is not None and f.tell() != total):
                    raise aiohttp.ClientPayloadError()
            return
    raise RuntimeError("Too many storage redirects.")


async def _download(download, path):
    if not isinstance(download, dict) or not download.get("url"):
        raise _Unavailable("The job finished without a download link. Check file retention in Topaz.")
    expires = download.get("expiresAt")
    if isinstance(expires, (int, float)) and expires <= time.time() * 1000:
        raise _Unavailable("The download link has expired. Topaz cannot renew it by polling.")
    # The signed URL stays the same for the lifetime of a request. Keep the API key out of storage.
    timeout = aiohttp.ClientTimeout(total=None, sock_connect=60, sock_read=180)
    async with aiohttp.ClientSession(timeout=timeout, trust_env=True, auto_decompress=False) as storage:
        for attempt in range(3):
            try:
                return await _fetch(storage, download["url"], path)
            except (aiohttp.ClientError, asyncio.TimeoutError):
                if attempt == 2:
                    raise
                await asyncio.sleep(2 ** attempt)


async def receive(session, api, rid, path, *, recovering, entry=None):
    hint = f"Use Retrieve Video with request {rid}. Running Video Upscale again can charge twice."
    canceled = cancellation_event(rid)

    def check():
        if canceled.is_set():
            raise comfy.model_management.InterruptProcessingException(
                f"Topaz accepted cancellation of request {rid}. Check Topaz for final charges.")
        if _interrupted():
            raise comfy.model_management.InterruptProcessingException(
                f"Stopped waiting locally. The Topaz job may still finish and be billed. {hint}")

    stage = "check status"
    try:
        check()
        status = await asyncio.wait_for(_interruptible(_poll(session, api, rid, recovering, entry), check), TIMEOUT_SECONDS)
        check()
        stage = "download the result"
        await _interruptible(_download(status.get("download"), path), check)
        return status
    except _Unavailable as exc:
        error = JobFailed if isinstance(exc, _Failed) else RuntimeError
        raise error(f"Topaz request {rid}. {exc}") from None
    except TopazHTTPError as exc:
        if exc.status in (404, 410):
            raise RuntimeError(f"Topaz request {rid} was not found or expired. Check the ID and account.") from None
        advice = " Check the key and account." if exc.status in (401, 403) else ""
        raise RuntimeError(f"Topaz status check failed (HTTP {exc.status}).{advice} {hint}") from None
    except (comfy.model_management.InterruptProcessingException, asyncio.CancelledError):
        if canceled.is_set():
            logging.info("Stopped waiting for canceled Topaz request %s.", rid)
        else:
            logging.warning("Stopped waiting locally. %s", hint)
        raise
    except asyncio.TimeoutError:
        raise RuntimeError(f"Timed out trying to {stage}. The job may still finish and be billed. {hint}") from None
    except (aiohttp.ClientError, RuntimeError, ValueError, OSError):
        # Storage errors can contain a complete signed URL. Never print the exception.
        raise RuntimeError(f"Could not {stage}. The Topaz job may still finish and be billed. {hint}") from None


def media_info(path):
    """Read the delivered file, without needing the original workflow or a second API endpoint."""
    import av

    with av.open(path, format="mov") as media:
        stream = media.streams.video[0]
        brand = media.metadata.get("major_brand", "").strip()
        container = "mov" if brand == "qt" or stream.codec_context.name == "prores" else "mp4"
        width, height = stream.codec_context.width, stream.codec_context.height
        # Optional timing and rotation must never make a usable download fail.
        timing = dict(fps=None, frames=None, duration_seconds=None)
        try:
            fps = float(stream.average_rate or 0)
            duration = float(stream.duration * stream.time_base) if stream.duration and stream.time_base else 0
            if fps > 0 and math.isfinite(fps):
                timing["fps"] = fps
            if stream.frames and stream.frames > 0:
                timing["frames"] = stream.frames
            if duration > 0 and math.isfinite(duration):
                timing["duration_seconds"] = duration
            if video_clips.swaps_axes(media):
                width, height = height, width
        except (ArithmeticError, ValueError, TypeError, av.FFmpegError):
            pass
        return dict(width=width, height=height, container=container, **timing,
                    audio_codecs=video_audio.tracks(media.streams.audio))
