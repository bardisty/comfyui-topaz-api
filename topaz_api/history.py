"""Local job metadata. History is never consulted to authorize a paid submission."""
import asyncio
import hashlib
import json
import logging
import os
import sqlite3
import time
from contextlib import closing, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path

import folder_paths
from aiohttp import web

LIMIT = 500
DAYS = 30
_profile = ContextVar("topaz_profile", default=None)
_multi_user = False
_STATES = ("requested", "accepted", "submitted", "pending", "queued", "initializing", "preprocessing",
           "processing", "postprocessing", "canceling", "canceled", "failed", "complete", "expired", "deleted")
_ALIASES = {"completed": "complete", "cancelled": "canceled", "cancelling": "canceling", "error": "failed"}


def enabled():
    return os.environ.get("TOPAZ_API_DISABLE_HISTORY", "").strip() != "1"


def owner(key, profile):
    # Keep key changes and different local profiles in separate histories.
    return hashlib.sha256(f"{profile}\0{key}".encode()).digest()


def request_profile(request):
    if not _multi_user:
        return "default"
    from server import PromptServer
    return PromptServer.instance.user_manager.get_request_user_id(request)


def install_profiles(server):
    """ComfyUI doesn't pass the HTTP profile to the executor. Carry it with the queued prompt."""
    global _multi_user
    from comfy.cli_args import args
    _multi_user = args.multi_user
    if not _multi_user:
        return

    @web.middleware
    async def profile(request, handler):
        if request.method != "POST" or request.path not in ("/prompt", "/api/prompt"):
            return await handler(request)
        try:
            user = request_profile(request)
        except KeyError:
            user = None
        token = _profile.set(user)
        try:
            return await handler(request)
        finally:
            _profile.reset(token)

    def stamp(data):
        # Do not accept an owner supplied by the client. Never modify the workflow or node inputs.
        if not isinstance(data, dict):
            return data
        extra = data.get("extra_data")
        if isinstance(extra, dict):
            extra.pop("topaz_profile", None)
        prompt = data.get("prompt")
        if isinstance(prompt, dict) and any(
                isinstance(node, dict) and str(node.get("class_type", "")).startswith("TopazAPI")
                for node in prompt.values()):
            if extra is None:
                extra = data["extra_data"] = {}
            if isinstance(extra, dict):
                extra["topaz_profile"] = _profile.get()
        return data

    server.app.middlewares.append(profile)
    server.add_on_prompt_handler(stamp)


def _executing_profile():
    if not _multi_user:
        return "default"
    from comfy_execution.utils import get_executing_context
    from server import PromptServer
    context = get_executing_context()
    if context:
        running, _ = PromptServer.instance.prompt_queue.get_current_queue_volatile()
        for _, prompt_id, _, extra, *_ in running:
            if prompt_id == context.prompt_id:
                return extra.get("topaz_profile")
    return None


def execution_scope(key):
    profile = _executing_profile()
    if not profile:
        raise RuntimeError("Could not identify the ComfyUI profile for duplicate protection. "
                           "Queue the workflow from a signed-in profile.")
    return owner(key, profile)


@contextmanager
def _database():
    directory = Path(folder_paths.get_user_directory()) / "__topaz_api"
    directory.mkdir(mode=0o700, exist_ok=True)
    with closing(sqlite3.connect(directory / "history.sqlite3", timeout=2)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("""CREATE TABLE IF NOT EXISTS jobs (
            seq INTEGER PRIMARY KEY AUTOINCREMENT, owner BLOB NOT NULL, kind TEXT NOT NULL, id TEXT NOT NULL,
            created INTEGER NOT NULL, updated INTEGER NOT NULL, model TEXT, width INTEGER, height INTEGER,
            status TEXT NOT NULL, low INTEGER, high INTEGER, credits INTEGER, filename TEXT,
            delivered_width INTEGER, delivered_height INTEGER, expires INTEGER, fingerprint BLOB,
            completed INTEGER NOT NULL DEFAULT 0, settings TEXT,
            UNIQUE(owner, kind, id))""")
        db.execute("CREATE INDEX IF NOT EXISTS recent ON jobs(owner, seq)")
        db.execute("DELETE FROM jobs WHERE created < ?", (_now() - DAYS * 86400000,))
        # The DELETE holds the write lock while upgrading an existing database.
        # Old jobs have no fingerprint and remain available for manual recovery.
        columns = {row[1] for row in db.execute("PRAGMA table_info(jobs)")}
        if "fingerprint" not in columns:
            db.execute("ALTER TABLE jobs ADD COLUMN fingerprint BLOB")
        if "settings" not in columns:
            db.execute("ALTER TABLE jobs ADD COLUMN settings TEXT")
        if "completed" not in columns:
            # Expiry can replace a successful status. A quote alone is not evidence of completion.
            db.execute("ALTER TABLE jobs ADD COLUMN completed INTEGER NOT NULL DEFAULT 0")
            db.execute("""UPDATE jobs SET completed=1 WHERE status='complete' OR
                          (status IN ('expired','deleted') AND
                           (credits IS NOT NULL OR delivered_width IS NOT NULL OR filename IS NOT NULL))""")
        yield db


def _now():
    return time.time_ns() // 1000000


def image_status_expired(code, created):
    # The status endpoint only lists the last seven days. A recent 404 can
    # mean the new process ID isn't visible yet. Download errors don't count.
    return code == 410 or (code == 404 and created is not None and 0 < created <= _now() - 7 * 86400000)


def entries(scope, remove=()):
    with _database() as db:
        if remove:
            db.executemany("DELETE FROM jobs WHERE owner=? AND seq=?", [(scope, seq) for seq in remove])
        rows = db.execute("""SELECT seq, kind, id, created, updated, model, width, height, status, low, high,
                             credits, filename, delivered_width, delivered_height, expires, completed, settings
                             FROM jobs WHERE owner=? ORDER BY seq DESC LIMIT ?""", (scope, LIMIT))
        return [dict(row, settings=json.loads(row["settings"]) if row["settings"] else None) for row in rows]


def match(scope, kind, fingerprint):
    with _database() as db:
        return db.execute("""SELECT id, created, status, low, high FROM jobs
                             WHERE owner=? AND kind=? AND fingerprint=? ORDER BY seq DESC LIMIT 1""",
                          (scope, kind, fingerprint)).fetchone()


def image_matches(scope):
    """Keep the newest record per fingerprint, including terminal failures, just like match()."""
    with _database() as db:
        rows = db.execute("""SELECT fingerprint, id, created, status, low, high FROM jobs
                             WHERE owner=? AND kind='image' AND fingerprint IS NOT NULL
                             ORDER BY seq DESC LIMIT ?""", (scope, LIMIT)).fetchall()
        return {row["fingerprint"]: row for row in reversed(rows)}


async def originals(key, kind, ids):
    """Recover the original choices when available, using the same profile as record()."""
    if enabled():
        try:
            profile = _executing_profile()
            if profile:
                rows = await asyncio.to_thread(entries, owner(key, profile))
                return {row["id"]: row for row in rows if row["kind"] == kind and row["id"] in ids}
        except Exception:
            logging.warning("Could not look up original Topaz settings. Continuing retrieval.")
    return {}


def _number(value):
    return value if type(value) is int and 0 <= value < 2 ** 53 else None


def _bounds(estimate):
    if estimate and all(_number(n) is not None for n in estimate):
        return estimate
    return None, None


def _settings_json(settings):
    """Keep only short controls from the node. A prompt can be private and must never reach the file."""
    values = {k: v for k, v in (settings or {}).items() if k != "prompt" and type(v) in (str, int, float, bool)}
    try:
        text = json.dumps(values, ensure_ascii=False, allow_nan=False)
    except ValueError:
        return None
    return text if values and len(text) <= 2000 else None


def state(value):
    value = value.strip().lower() if isinstance(value, str) else ""
    value = _ALIASES.get(value, value)
    return value if value in _STATES else None


@dataclass
class Job:
    scope: bytes
    kind: str
    id: str
    last: str = ""

    def _insert(self, model, size, estimate, fingerprint, settings):
        now = _now()
        with _database() as db:
            db.execute("""INSERT OR IGNORE INTO jobs
                (owner, kind, id, created, updated, model, width, height, status, low, high, fingerprint, settings)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                       (self.scope, self.kind, self.id, now, now, model, *size, self.last, *_bounds(estimate), fingerprint,
                        _settings_json(settings)))
            db.execute("""DELETE FROM jobs WHERE owner=? AND seq IN
                       (SELECT seq FROM jobs WHERE owner=? ORDER BY seq DESC LIMIT -1 OFFSET ?)""",
                       (self.scope, self.scope, LIMIT))

    async def discard_quote(self):
        """Remove only a video request known to have stopped before acceptance."""
        if not self.scope or self.kind != "video":
            return

        def discard():
            with _database() as db:
                db.execute("""DELETE FROM jobs WHERE owner=? AND kind='video' AND id=?
                              AND status='requested' AND completed=0""", (self.scope, self.id))

        try:
            await asyncio.to_thread(discard)
        except (OSError, sqlite3.Error):
            logging.warning("Could not remove unaccepted Topaz quote %s from job history.", self.id)

    def _update(self, status, estimate, credits, expires, size, filename):
        # Only update an existing entry. A late response must not undo Clear history
        # or replace a terminal state with an earlier observation.
        with _database() as db:
            db.execute("""UPDATE jobs SET updated=?, status=?, completed=(completed OR ?='complete'),
                low=coalesce(?,low), high=coalesce(?,high),
                credits=coalesce(?,credits), expires=coalesce(?,expires),
                delivered_width=coalesce(?,delivered_width), delivered_height=coalesce(?,delivered_height),
                filename=coalesce(?,filename)
                WHERE owner=? AND kind=? AND id=? AND
                (status=? OR status NOT IN ('complete','failed','canceled','expired','deleted','canceling')
                 OR ? IN ('expired','deleted') OR (status='canceling' AND ? IN ('canceled','complete','failed')))""",
                       (_now(), status, status, *_bounds(estimate), _number(credits), _number(expires),
                        *(size or (None, None)), filename, self.scope, self.kind, self.id, status, status, status))

    async def update(self, status, *, estimate=None, credits=None, expires=None, size=None, filename=None):
        status = state(status)
        if not status or not self.scope or not enabled():
            return False
        if self.last == status and not size and credits is None and not estimate and not expires:
            return True
        try:
            if filename:
                filename = filename.replace("\\", "/").rsplit("/", 1)[-1]
            await asyncio.to_thread(self._update, status, estimate, credits, expires, size, filename)
            self.last = status
            return True
        except Exception:
            logging.warning("Could not update Topaz job history. Check the ComfyUI user directory.")
            return False

    async def observe(self, data):
        status = state(data.get("status"))
        if self.kind == "image":
            return await self.update(status, credits=data.get("credits") if status == "complete" else None)
        from .video import credit_range
        download = data.get("download")
        expiry = download.get("expiresAt") if isinstance(download, dict) else None
        estimate = None if status in ("expired", "deleted") else credit_range(data)
        return await self.update(status, estimate=estimate, expires=expiry)


async def record(key, kind, job_id, model=None, size=(None, None), estimate=None, *, new=True, fingerprint=None, settings=None):
    """Bookkeeping failures must never turn an accepted job into a failed workflow."""
    job = Job(b"", kind, job_id)
    if enabled():
        try:
            profile = _executing_profile()
            if profile:
                job.scope = owner(key, profile)
                if new:
                    job.last = "pending" if kind == "image" else "requested"
                    await asyncio.to_thread(job._insert, model, size, estimate, fingerprint, settings)
        except Exception:
            logging.warning("Could not save Topaz job history. Keep the job ID for recovery.")
            job.scope = b""
    return job
