"""Conditional writes to the same profile files read by ComfyUI's user data API."""
import asyncio
import json
import os
import tempfile
import threading
from pathlib import Path

from aiohttp import web


# Hold the lock in the worker so disconnecting a client cannot release it
# while its write is still in progress. Reads see either complete file.
_write_lock = threading.Lock()


def _valid(items):
    # Model-specific validation belongs to the guide. Keep presets for
    # retired models editable even when their schema is no longer installed.
    return isinstance(items, list) and all(
        isinstance(item, dict) and item.keys() == {"name", "model", "settings"}
        and isinstance(item["name"], str) and 0 < len(item["name"]) <= 80
        and isinstance(item["model"], str) and isinstance(item["settings"], dict)
        for item in items)


def _save(root, kind, expected, presets):
    directory = root / "topaz-api"
    path = directory / f"{kind}-presets.json"
    data = {"version": 1, "kind": kind, "presets": presets}
    encoded = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    with _write_lock:
        directory.mkdir(parents=True, exist_ok=True)
        if directory.resolve() != root.resolve() / "topaz-api" or path.is_symlink():
            raise OSError("Invalid preset path")
        try:
            current = json.loads(path.read_bytes())
        except FileNotFoundError:
            current = {"version": 1, "kind": kind, "presets": []}
        if current != {"version": 1, "kind": kind, "presets": expected}:
            return False
        tmp = tempfile.NamedTemporaryFile(dir=directory, delete=False)
        try:
            with tmp:
                tmp.write(encoded)
            os.replace(tmp.name, path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)
        return True


async def save(request):
    from server import PromptServer

    kind = request.match_info["kind"]
    if kind not in ("image", "video") or request.content_type != "application/json":
        raise web.HTTPBadRequest()
    try:
        body = await request.json()
        if (not isinstance(body, dict) or body.keys() != {"expected", "presets"}
                or not _valid(body["expected"]) or not _valid(body["presets"])):
            raise web.HTTPBadRequest()
        root = PromptServer.instance.user_manager.get_request_user_filepath(request, None, create_dir=False)
        if not root:
            raise web.HTTPForbidden()
        saved = await asyncio.to_thread(_save, Path(root), kind, body["expected"], body["presets"])
    except KeyError:
        raise web.HTTPForbidden() from None
    except (ValueError, LookupError, RecursionError):
        raise web.HTTPBadRequest() from None
    except OSError:
        raise web.HTTPServiceUnavailable() from None
    return web.Response(status=204 if saved else 409)
