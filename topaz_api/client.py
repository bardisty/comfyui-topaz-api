import asyncio
import json
import os
import stat
import threading
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

import aiohttp
import comfy.model_management
import folder_paths

from . import live

KEY_ENV = "TOPAZ_API_KEY"
KEY_FILE = "topaz_api_key.txt"
JOB_SLOTS = {"image": 4, "video": 2}
_slots = {kind: [] for kind in JOB_SLOTS}
_lock = threading.Lock()

# Refusals with a known next step, from Topaz's error guide. Other codes keep
# Topaz's own message, which can name the setting to change.
_ADVICE = {
    401: "Topaz rejected the API key. Click Check API key & balance on the node to see which key it uses.",
    402: "Your Topaz account doesn't have enough credits. Add credits, then queue again.",
    403: "Topaz denied access. Check that the key's account can use this model.",
    412: "Topaz found no active API plan on this account. Check the plan, then queue again.",
    425: "A Topaz credit purchase is still settling. Wait a moment, then queue again.",
    429: "Topaz is limiting requests. Wait a few minutes, then queue again.",
}


class KeyConfigError(RuntimeError):
    def __init__(self, code, source, message):
        self.code = code
        self.source = source
        super().__init__(message)


def _missing_key(folder):
    # Windows hides file extensions by default, so a text editor can add a second one unnoticed.
    for name in (KEY_FILE + ".txt", KEY_FILE.removesuffix(".txt")):
        if os.path.isfile(os.path.join(folder, name)):
            return KeyConfigError("misnamed", None, f"Found {name} in the ComfyUI user folder. Rename it to {KEY_FILE}.")
    if os.path.isfile(os.path.join(folder, "default", KEY_FILE)):
        return KeyConfigError("misplaced", None, f"Found {KEY_FILE} inside the default folder. Move it up one folder. "
                              "ComfyUI can serve files in default to browsers.")
    return KeyConfigError("missing", None, f"No Topaz API key. Set {KEY_ENV} and restart ComfyUI "
                          f"or put the key in {os.path.join(folder, KEY_FILE)}.")


def configured_key():
    """Resolve the same host credential for account checks and for jobs."""
    key = os.environ.get(KEY_ENV, "").strip()
    source = KEY_ENV
    if not key:
        source = KEY_FILE
        folder = folder_paths.get_user_directory()
        path = os.path.join(folder, KEY_FILE)
        try:
            if not stat.S_ISREG(os.stat(path).st_mode):
                raise OSError("Expected a regular key file.")
            with open(path, encoding="utf-8-sig") as f:
                key = f.read().strip()
        except FileNotFoundError:
            raise _missing_key(folder) from None
        except (OSError, UnicodeError):
            raise KeyConfigError("unreadable", source,
                                 f"Cannot read {KEY_FILE}. Check permissions and UTF-8 encoding.") from None
    if not key or not key.isascii() or not key.isprintable() or " " in key:
        raise KeyConfigError("malformed", source, f"Put only the Topaz API key on one line in {source}.")
    return key, source


def api_key():
    return configured_key()[0]


def _interrupted():
    # ComfyUI 0.49 parks async prompts between turns. The global flag then
    # belongs to another prompt. Read our own run without modifying the queue.
    try:
        from comfy_execution.utils import get_executing_context
        context = get_executing_context()
        if context is not None:
            from server import PromptServer
            interrupt = PromptServer.instance.prompt_queue.interrupt_prompt
            executor = interrupt.__self__
            for run in executor.runs:
                if run.prompt_id == context.prompt_id:
                    return run.interrupted or (executor.turn_holder is run and
                                               comfy.model_management.processing_interrupted())
            # Another branch can fail and remove this prompt while its async
            # nodes are still running. No subsequent submission has a consumer.
            return True
    except (ImportError, AttributeError):
        pass  # Older ComfyUI and standalone clients only expose the global flag.
    return comfy.model_management.processing_interrupted()


async def _interruptible(operation, check):
    """Keep Stop responsive during network calls and retry backoff."""
    task = asyncio.create_task(operation)
    try:
        while not task.done():
            check()
            await asyncio.wait({task}, timeout=1)
        return task.result()
    finally:
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)


@asynccontextmanager
async def job_slot(kind, check):
    """Take turns in arrival order. ComfyUI starts every item of a list input at once, and each could be
    a paid job. Prompts can run on different event loops, so an asyncio semaphore can't be shared."""
    ticket, queue = object(), _slots[kind]
    with _lock:
        queue.append(ticket)
    try:
        while True:
            check()
            with _lock:
                if queue.index(ticket) < JOB_SLOTS[kind]:
                    break
            live.step("Waiting for other Topaz jobs to finish", waiting=True)
            await asyncio.sleep(0.2)
        yield
    finally:
        with _lock:
            queue.remove(ticket)


class TopazHTTPError(RuntimeError):
    def __init__(self, method, path, status, text):
        self.status = status
        self.advice = f"{_ADVICE[status]} (HTTP {status})" if status in _ADVICE else None
        super().__init__(self.advice or f"Topaz {method} {path} failed ({status}): {text[:1500]}")


async def _json(session, method, url, *, data_factory=None, retry_get=False, retry_429=True, required_field=None,
                retry_wait=None, **kwargs):
    # A redirect is an error, not followed: on a redirect to another host aiohttp drops only the Authorization and
    # Cookie headers, so the session's X-API-Key would go to whatever host the redirect named.
    safe = retry_get and method == "GET"
    for attempt in range(6):
        delay = 2 ** attempt
        if data_factory:  # aiohttp multipart bodies are single-use, including on a 429.
            kwargs["data"] = data_factory()
        try:
            async with session.request(method, url, allow_redirects=False, **kwargs) as r:
                # The image API duplicates the ID in the headers. A truncated
                # response body must not lose the handle to an accepted job.
                if data_factory and 200 <= r.status < 300:
                    pid = r.headers.get("X-Process-ID")
                    if isinstance(pid, str) and pid:
                        return {"process_id": pid}
                transient = safe and (500 <= r.status < 600 or (r.status == 409 and "/download/" in url))
                if 300 <= r.status < 400:
                    raise RuntimeError("Topaz %s %s answered with a redirect (%d); the node doesn't follow redirects "
                                       "with your API key" % (method, urlsplit(url).path, r.status))
                if attempt < 5 and ((retry_429 and r.status == 429) or transient):
                    wait = r.headers.get("Retry-After", "")
                    if wait.isdecimal() and len(wait) < 6:
                        delay = max(delay, min(int(wait), 60))
                else:
                    text = await r.text()
                    if r.status >= 400:
                        raise TopazHTTPError(method, urlsplit(url).path, r.status, text)
                    result = await r.json(content_type=None) if text else {}
                    if required_field:
                        field = result.get(required_field) if isinstance(result, dict) else None
                        if isinstance(field, str) and field.strip():
                            return result
                        if not safe or attempt == 5:
                            raise RuntimeError(f"Invalid Topaz response for {urlsplit(url).path}: "
                                               f"expected a nonempty {required_field} string.")
                    else:
                        return result
        except (aiohttp.ClientError, asyncio.TimeoutError, json.JSONDecodeError):
            if not safe or attempt == 5:
                raise
        # Release the connection before backing off. Never retry an ambiguous submit.
        await (retry_wait or asyncio.sleep)(delay)


def _https(url, what):
    # A presigned URL is a short-lived credential, so errors leave it out.
    parts = urlsplit(url) if isinstance(url, str) else None
    if parts is None or parts.scheme.lower() != "https" or not parts.hostname:
        raise RuntimeError("Topaz gave a %s URL that isn't https; the node won't use it" % what)
    return url
