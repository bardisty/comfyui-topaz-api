import asyncio
import json
import os
from urllib.parse import urlsplit

import aiohttp
import comfy.model_management
import folder_paths

KEY_ENV = "TOPAZ_API_KEY"
KEY_FILE = "topaz_api_key.txt"


# Never a widget, so the key can't end up in saved workflows or in the metadata of saved files.
def api_key():
    key = os.environ.get(KEY_ENV, "").strip()
    if not key:
        path = os.path.join(folder_paths.get_user_directory(), KEY_FILE)
        if os.path.isfile(path):
            with open(path, encoding="utf-8") as f:
                key = f.read().strip()
    if not key:
        raise RuntimeError("No Topaz API key: set the %s environment variable (then restart ComfyUI) or put the key in %s"
                           % (KEY_ENV, os.path.join(folder_paths.get_user_directory(), KEY_FILE)))
    return key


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


class TopazHTTPError(RuntimeError):
    def __init__(self, method, path, status, text):
        self.status = status
        super().__init__(f"Topaz {method} {path} failed ({status}): {text[:1500]}")


async def _json(session, method, url, *, data_factory=None, retry_get=False, required_field=None,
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
                if attempt < 5 and (r.status == 429 or transient):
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
