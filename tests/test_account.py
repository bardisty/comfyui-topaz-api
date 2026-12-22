import asyncio
import sys
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from topaz_api import TopazAPIExtension, account, client

ROUTE = "/topaz-api/account/check"
HEADERS = {"Content-Type": "application/json"}
CREDITS = {"available_credits": 12, "reserved_credits": 3, "total_credits": 15}


@pytest.fixture(autouse=True)
def host(tmp_path, monkeypatch):
    monkeypatch.delenv(client.KEY_ENV, raising=False)
    monkeypatch.delenv("TOPAZ_API_HIDE_BALANCE", raising=False)
    monkeypatch.setattr(client.folder_paths, "get_user_directory", lambda: str(tmp_path))
    return tmp_path / client.KEY_FILE


@asynccontextmanager
async def comfy(monkeypatch):
    routes = web.RouteTableDef()
    monkeypatch.setitem(sys.modules, "server", SimpleNamespace(PromptServer=SimpleNamespace(
        instance=SimpleNamespace(routes=routes))))
    await TopazAPIExtension().on_load()
    app = web.Application()
    app.add_routes(routes)
    async with TestClient(TestServer(app)) as browser:
        yield browser


async def check(browser):
    response = await browser.post(ROUTE, headers=HEADERS)
    assert response.status == 200
    assert "no-store" in response.headers["Cache-Control"]
    return await response.json()


@pytest.mark.parametrize("name,status", [
    ("topaz_api_key.txt.txt", "misnamed"), ("topaz_api_key", "misnamed"), ("default/topaz_api_key.txt", "misplaced"),
])
def test_misplaced_key_file_is_named_but_never_used(host, monkeypatch, name, status):
    path = host.parent / name
    path.parent.mkdir(exist_ok=True)
    path.write_text("file-secret", encoding="utf-8")

    async def run():
        async with comfy(monkeypatch) as browser:
            return await check(browser)

    assert asyncio.run(run()) == {"status": status, "source": None}
    with pytest.raises(client.KeyConfigError, match="Found topaz_api_key") as error:
        client.api_key()
    assert "secret" not in str(error.value) and str(host.parent) not in str(error.value)
    host.write_text("right-key", encoding="utf-8")
    assert client.api_key() == "right-key"


def test_checks_only_on_demand_using_the_same_key_as_jobs(host, monkeypatch, caplog):
    calls = []

    async def balance(request):
        calls.append((request.method, request.path_qs, request.headers.get("X-API-Key"), await request.read()))
        return web.json_response({**CREDITS, "key": "private", "email": "private", "extra": {"account": 123}})

    async def run():
        topaz = web.Application()
        topaz.router.add_route("*", "/{tail:.*}", balance)
        async with TestServer(topaz) as server, comfy(monkeypatch) as browser:
            monkeypatch.setattr(account, "BALANCE_API", str(server.make_url("/credits/balance")))
            assert not calls
            assert await check(browser) == {"status": "missing", "source": None}
            assert not calls
            host.write_text("\ufeff  file-secret\n", encoding="utf-8")
            monkeypatch.setenv(client.KEY_ENV, "  env-secret  ")
            assert client.api_key() == "env-secret"
            assert await check(browser) == {"status": "ok", "source": client.KEY_ENV, **CREDITS}
            monkeypatch.setenv(client.KEY_ENV, " ")
            assert client.api_key() == "file-secret"
            assert await check(browser) == {"status": "ok", "source": client.KEY_FILE, **CREDITS}
            host.write_text("updated-secret", encoding="utf-8")
            monkeypatch.setenv("TOPAZ_API_HIDE_BALANCE", "1")
            assert await check(browser) == {"status": "hidden", "source": client.KEY_FILE}
        assert calls == [("GET", "/credits/balance", key, b"")
                         for key in ("env-secret", "file-secret", "updated-secret")]

    asyncio.run(run())
    assert "secret" not in caplog.text and "private" not in caplog.text


def test_empty_chunked_account_check_does_not_depend_on_eof_timing(monkeypatch):
    async def chunks(delay, payload):
        await asyncio.sleep(delay)
        if payload:
            yield payload

    async def run():
        async with comfy(monkeypatch) as browser:
            for delay in (0, .05):
                result = await browser.post(ROUTE, headers=HEADERS, data=chunks(delay, b""))
                assert result.status == 200 and (await result.json())["status"] == "missing"
                result = await browser.post(ROUTE, headers=HEADERS, data=chunks(delay, b"x"))
                assert result.status == 400

    asyncio.run(run())


def test_refuses_browser_supplied_credentials_and_form_posts(monkeypatch):
    async def run():
        async with comfy(monkeypatch) as browser:
            assert (await browser.get(ROUTE)).status == 405
            assert (await browser.post(ROUTE)).status == 400
            response = await browser.post(ROUTE, json={"key": "browser-secret", "url": "https://other/"})
            assert response.status == 400 and "browser-secret" not in await response.text()
            response = await browser.post(ROUTE, headers={**HEADERS, "X-API-Key": "browser-secret"})
            assert await response.json() == {"status": "missing", "source": None}

    monkeypatch.setattr(account, "_json", AsyncMock())
    asyncio.run(run())
    account._json.assert_not_awaited()


@pytest.mark.parametrize("raw,status", [
    (b"", "malformed"), (b"one\ntwo", "malformed"), (b"has spaces", "malformed"),
    (b"bad\x00header", "malformed"), (b"\xff\xfe", "unreadable"),
])
def test_broken_key_files_never_send_a_request(monkeypatch, host, raw, status):
    host.write_bytes(raw)
    monkeypatch.setattr(account, "_json", AsyncMock())

    async def run():
        async with comfy(monkeypatch) as browser:
            assert await check(browser) == {"status": status, "source": client.KEY_FILE}

    asyncio.run(run())
    account._json.assert_not_awaited()


def test_key_file_must_be_a_regular_file(host):
    host.mkdir()
    with pytest.raises(client.KeyConfigError) as exc:
        client.api_key()
    assert exc.value.code == "unreadable"


@pytest.mark.parametrize("http,status", [
    (401, "rejected"), (403, "forbidden"), (429, "rate_limited"), (500, "unavailable"),
    (302, "unavailable"), (200, "unavailable"),
])
def test_http_errors_invalid_json_and_redirects_are_safe(monkeypatch, http, status):
    monkeypatch.setenv(client.KEY_ENV, "secret")
    requests = []

    async def error(request):
        requests.append(request.path)
        return web.Response(status=http, headers={"Location": "/elsewhere", "Retry-After": "12"},
                            text="private upstream error mentioning secret")

    async def run():
        topaz = web.Application()
        topaz.router.add_route("*", "/{tail:.*}", error)
        async with TestServer(topaz) as server, comfy(monkeypatch) as browser:
            monkeypatch.setattr(account, "BALANCE_API", str(server.make_url("/credits/balance")))
            assert await check(browser) == {"status": status, "source": client.KEY_ENV}

    asyncio.run(run())
    assert requests == ["/credits/balance"]


@pytest.mark.parametrize("value", [None, {}, [], {"available_credits": True}, {"available_credits": -1},
                                   {"available_credits": "6"}, {"available_credits": 0.5}])
def test_bad_balance_never_looks_like_a_verified_key_or_empty_balance(monkeypatch, value):
    monkeypatch.setenv(client.KEY_ENV, "secret")
    monkeypatch.setattr(account, "_json", AsyncMock(return_value=value))

    async def run():
        async with comfy(monkeypatch) as browser:
            assert await check(browser) == {"status": "unavailable", "source": client.KEY_ENV}

    asyncio.run(run())


def test_zero_is_valid_and_connectivity_errors_are_distinct_from_rejected_keys(monkeypatch):
    monkeypatch.setenv(client.KEY_ENV, "secret")
    monkeypatch.setattr(account, "_json", AsyncMock(side_effect=[
        {"available_credits": 0, "reserved_credits": False, "total_credits": "private"},
        asyncio.TimeoutError("private"), aiohttp.ClientConnectionError("private"),
    ]))

    async def run():
        async with comfy(monkeypatch) as browser:
            assert await check(browser) == {"status": "ok", "source": client.KEY_ENV, "available_credits": 0}
            assert await check(browser) == {"status": "timeout", "source": client.KEY_ENV}
            assert await check(browser) == {"status": "unavailable", "source": client.KEY_ENV}

    asyncio.run(run())
