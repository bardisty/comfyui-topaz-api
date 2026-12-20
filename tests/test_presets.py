import asyncio
import json
import sys
from contextlib import asynccontextmanager
from types import SimpleNamespace

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from topaz_api import TopazAPIExtension, presets

FIRST = {"name": "Film", "model": "Proteus", "settings": {"grain": 1}}
SECOND = dict(FIRST, name="Film 2")


@asynccontextmanager
async def host(monkeypatch, root):
    def directory(request, file, create_dir):
        assert file is None and not create_dir
        return {"alice": root / "alice", "bob": root / "bob"}[request.headers["comfy-user"]]

    server = SimpleNamespace(routes=web.RouteTableDef(), user_manager=SimpleNamespace(
        get_request_user_filepath=directory))
    monkeypatch.setitem(sys.modules, "server", SimpleNamespace(PromptServer=SimpleNamespace(instance=server)))
    await TopazAPIExtension().on_load()
    app = web.Application()
    app.add_routes(server.routes)
    async with TestClient(TestServer(app)) as browser:
        async def save(before, after, user="alice", kind="video"):
            response = await browser.post("/topaz-api/presets/" + kind, headers={"comfy-user": user},
                                          json={"expected": before, "presets": after})
            return response.status

        yield save


def test_simultaneous_edits_conflict_only_with_the_same_profile_and_library(monkeypatch, tmp_path):
    async def run():
        async with host(monkeypatch, tmp_path) as save:
            added = await asyncio.gather(save([], [FIRST]), save([], [SECOND]),
                                         save([], [FIRST], user="bob"), save([], [SECOND], kind="image"))
            assert sorted(added[:2]) == [204, 409] and added[2:] == [204, 204]
            path = tmp_path / "alice/topaz-api/video-presets.json"
            original = [FIRST if added[0] == 204 else SECOND]
            assert json.loads(path.read_text()) == {"version": 1, "kind": "video", "presets": original}
            renamed = [dict(FIRST, name="Fine detail")]
            changed = await asyncio.gather(save(original, renamed), save(original, []))
            assert sorted(changed) == [204, 409]
            assert json.loads(path.read_text())["presets"] == (renamed if changed[0] == 204 else [])
            assert json.loads((tmp_path / "bob/topaz-api/video-presets.json").read_text())["presets"] == [FIRST]
            assert json.loads((tmp_path / "alice/topaz-api/image-presets.json").read_text())["presets"] == [SECOND]

    asyncio.run(run())


def test_invalid_or_failed_write_preserves_existing_files(monkeypatch, tmp_path):
    def fail(*args):
        raise OSError()

    async def run():
        async with host(monkeypatch, tmp_path) as save:
            assert await save([], [FIRST], user="unknown") == 403
            assert await save([], [FIRST], kind="unknown") == 400
            assert await save([], [{"path": "other"}]) == 400
            assert await save([], [FIRST]) == 204
            path = tmp_path / "alice/topaz-api/video-presets.json"
            original = path.read_bytes()
            monkeypatch.setattr(presets.os, "replace", fail)
            assert await save([FIRST], []) == 503
            assert path.read_bytes() == original and list(path.parent.iterdir()) == [path]
            for broken in (b"{", b'{"version":2,"kind":"video","presets":[]}'):
                path.write_bytes(broken)
                assert await save([], [SECOND]) in (400, 409)
                assert path.read_bytes() == broken

    asyncio.run(run())
