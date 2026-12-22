"""Match prepared uploads to existing jobs without storing the media or request."""
import asyncio
import hmac
import json
import sqlite3
import threading
import time
from collections import OrderedDict
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace

import comfy.utils
from comfy_api.latest import io

from . import history, video_upload


def version_input():
    return io.Int.Input("render_version", default=0, min=0, max=1_000_000, optional=True, advanced=True,
                        tooltip="Keep this number to reuse a matching Topaz job, including after a restart "
                                "with job history enabled. Choose an unused number for a new paid render. "
                                "Applies to the whole batch. Model seeds stay unchanged.")


def check_version(version):
    if type(version) is not int or not 0 <= version <= 1_000_000:
        raise ValueError("render_version must be an integer from 0 to 1000000.")


def _digest(key, kind, version, settings):
    # Include every setting actually sent, even prompts omitted from reports.
    header = json.dumps([kind, version, settings], sort_keys=True, separators=(",", ":")).encode()
    return hmac.new(key.encode(), header + b"\0", "sha256")


def image_fingerprint(key, version, endpoint, fields, index, data):
    # Identical frames in different batch positions remain independent jobs.
    digest = _digest(key, "image", version, [endpoint, fields, index])
    digest.update(data)
    return digest.digest()


async def video_fingerprint(key, version, body, path, original, check):
    digest = _digest(key, "video", version, body)
    check()
    progress = comfy.utils.ProgressBar(100) if original.st_size > 64 << 20 else None
    percent = 0
    with open(path, "rb") as source:
        video_upload.check_source(source, original)
        while chunk := await asyncio.to_thread(source.read, 4 << 20):
            check()
            digest.update(chunk)
            if progress and (done := source.tell() * 100 // original.st_size) > percent:
                progress.update_absolute(done)
                percent = done
        video_upload.check_source(source, original)
    return digest.digest()


@dataclass
class Match:
    id: str = ""
    created: float = 0
    estimate: tuple | None = None

    def remember(self, job_id, estimate=None):
        self.id = job_id
        self.created = time.time()
        self.estimate = estimate


# Keep short-term protection even when history is disabled or a save fails.
_RECENT_LIMIT = 4096
_RECENT_TTL = 6 * 86400
_HISTORY_ERROR = ("Could not check Topaz job history for duplicates. Check the ComfyUI user "
                  "directory and retry. No new job was submitted.")
_recent = OrderedDict()
_active = set()
_lock = threading.Lock()


@dataclass
class ImageSnapshot:
    scope: bytes
    saved: dict[bytes, sqlite3.Row] | None
    recent: dict[bytes, Match]


async def image_snapshot(key):
    """An early submission can evict the next image's match from either bounded store."""
    scope = history.execution_scope(key)
    saved = {}
    if history.enabled():
        try:
            saved = await asyncio.to_thread(history.image_matches, scope)
        except (sqlite3.Error, OSError):
            # Cached IDs can still be retrieved. Block any attempt to submit on a cache miss.
            saved = None
    cutoff = time.time() - _RECENT_TTL
    with _lock:
        recent = {fp: replace(job) for (owner, kind, fp), job in _recent.items()
                  if owner == scope and kind == "image" and job.created > cutoff}
    return ImageSnapshot(scope, saved, recent)


async def _lookup(scope, kind, fingerprint, snapshot, recent):
    if snapshot is not None and snapshot.saved is None:
        if recent:
            return recent
        raise RuntimeError(_HISTORY_ERROR)
    row = None
    if history.enabled():
        try:
            row = await asyncio.to_thread(history.match, scope, kind, fingerprint)
        except (sqlite3.Error, OSError):
            if recent:
                return recent
            raise RuntimeError(_HISTORY_ERROR) from None
    # Prefer a live result, including a newer failure or a concurrent submission.
    if row is None and snapshot is not None and snapshot.scope == scope and kind == "image":
        recent = recent or snapshot.recent.get(fingerprint)
        row = snapshot.saved.get(fingerprint)
    # Refresh and Retrieve Image can expire a cached ID. Only trust a terminal
    # state for that same ID: a newer in-memory submission may have failed to save.
    if recent and (row is None or row["id"] != recent.id):
        return recent
    if row is None:
        return Match()
    if not row["id"]:
        raise RuntimeError("The matching job in Topaz history has no ID. Check the original job.")
    # Preserve partial image retries. Failed positions can be replaced
    # on the next run without paying again for successful siblings.
    # Topaz only promises not to charge for failed videos. Keep the others for the user to check.
    if row["status"] in (("failed", "canceled", "deleted", "expired") if kind == "image" else ("failed",)):
        return Match()
    estimate = (row["low"], row["high"]) if row["low"] is not None else None
    return Match(row["id"], row["created"] / 1000, estimate)


@asynccontextmanager
async def claim(key, kind, fingerprint, check, *, snapshot=None):
    """Serialize identical runs even when ComfyUI parks prompts on different event loops."""
    token = (history.execution_scope(key), kind, fingerprint)
    waited = False
    while True:
        check()
        with _lock:
            if token not in _active:
                _active.add(token)
                job = _recent.pop(token, None)
                break
        waited = True
        await asyncio.sleep(0.5)
    try:
        if job and time.time() - job.created >= _RECENT_TTL:
            job = None
        if job is None or kind == "image":
            job = await _lookup(*token, snapshot, job)
        if waited and not job.id:
            raise RuntimeError("An identical submission ended without a reusable ID. Check Topaz before retrying.")
        check()
        yield job
    finally:
        with _lock:
            _active.remove(token)
            if job and job.id:
                _recent[token] = job
                if len(_recent) > _RECENT_LIMIT:
                    _recent.popitem(last=False)
