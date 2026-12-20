"""Stand-ins for the ComfyUI modules the node files import at module level, so the pure helpers can be tested
without a ComfyUI install. Anything a node class touches while being defined resolves to a MagicMock; ComfyNode and
ComfyExtension are real classes so the node classes can subclass them."""
import sys
import types
from unittest.mock import MagicMock

import pytest
from hypothesis import settings


class _StubMock(MagicMock):
    """A MagicMock that keeps the children it creates in its instance __dict__. pytest's monkeypatch restores an
    attribute only if it finds it there, and deletes it otherwise; a plain MagicMock keeps its children elsewhere, so
    patching one (such as ui.PreviewVideo) deleted it for every later test."""

    def __getattr__(self, name):
        value = super().__getattr__(name)
        object.__setattr__(self, name, value)
        return value


class _Stub(types.ModuleType):
    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        value = _StubMock(name="%s.%s" % (self.__name__, name))
        setattr(self, name, value)
        return value


def _stub(name, **attrs):
    mod = _Stub(name)
    mod.__dict__.update(attrs)
    sys.modules.setdefault(name, mod)
    return sys.modules[name]


class _ComfyNode:
    hidden = None


class _ComfyExtension:
    pass


comfy = _stub("comfy")
_stub("comfy.cli_args", args=types.SimpleNamespace(multi_user=False))
for sub in ("model_management", "utils"):
    setattr(comfy, sub, _stub("comfy." + sub))
comfy.model_management.InterruptProcessingException = type("InterruptProcessingException", (BaseException,), {})
_stub("folder_paths")
_stub("comfy_api")
_stub("comfy_api.latest", ComfyExtension=_ComfyExtension, io=_stub("comfy_api.latest.io", ComfyNode=_ComfyNode))

settings.register_profile("ci", max_examples=300, deadline=None)
settings.register_profile("dev", max_examples=100, deadline=None)
settings.load_profile("dev")


@pytest.fixture(autouse=True)
def _history_directory(monkeypatch, tmp_path_factory):
    from topaz_api import duplicates

    duplicates._recent.clear()
    directory = tmp_path_factory.mktemp("profile")
    monkeypatch.setattr(sys.modules["folder_paths"], "get_user_directory", lambda: str(directory))
    monkeypatch.delenv("TOPAZ_API_DISABLE_HISTORY", raising=False)
    yield directory
    assert not duplicates._active
    duplicates._recent.clear()
