"""On-demand account checks using only the ComfyUI host's key."""
import asyncio
import os

import aiohttp
from aiohttp import web

from .client import KeyConfigError, TopazHTTPError, _json, configured_key

BALANCE_API = "https://api.topazlabs.com/account/v1/credits/balance"


async def credit_balance(session):
    # Both the explicit check and video estimates should return promptly on a rate limit.
    data = await _json(session, "GET", BALANCE_API, retry_429=False, timeout=aiohttp.ClientTimeout(total=5))
    if not isinstance(data, dict):
        raise ValueError("Missing Topaz balance.")
    credits = {}
    for field in ("available_credits", "reserved_credits", "total_credits"):
        value = data.get(field)
        if type(value) is int and value >= 0:
            credits[field] = value
    if "available_credits" not in credits:
        raise ValueError("Missing available Topaz credits.")
    return credits


async def check_account(request):
    # Accept no browser credentials, URLs or workflow data.
    if request.content_type != "application/json" or request.can_read_body:
        raise web.HTTPBadRequest()

    def result(status, source=None, **credits):
        return web.json_response({"status": status, "source": source, **credits},
                                 headers={"Cache-Control": "private, no-store"})

    try:
        key, source = await asyncio.to_thread(configured_key)
    except KeyConfigError as exc:
        return result(exc.code, exc.source)

    try:
        headers = {"X-API-Key": key, "accept": "application/json"}
        async with aiohttp.ClientSession(headers=headers, trust_env=True) as session:
            balance = await credit_balance(session)
    except TopazHTTPError as exc:
        status = {401: "rejected", 403: "forbidden", 429: "rate_limited"}.get(exc.status, "unavailable")
        return result(status, source)
    except asyncio.TimeoutError:
        return result("timeout", source)
    except (RuntimeError, ValueError, aiohttp.ClientError):
        return result("unavailable", source)

    if os.environ.get("TOPAZ_API_HIDE_BALANCE", "").strip() == "1":
        return result("hidden", source)
    return result("ok", source, **balance)
