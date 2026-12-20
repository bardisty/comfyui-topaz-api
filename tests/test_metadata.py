import json
import sys
import time
from types import SimpleNamespace

import pytest

from topaz_api import metadata


@pytest.fixture
def parse(monkeypatch):
    monkeypatch.setattr(metadata.io, "NodeOutput", lambda *args: args)
    monkeypatch.setitem(sys.modules, "comfy_execution.graph", SimpleNamespace(ExecutionBlocker=lambda _: None))
    return metadata.TopazExtractMetadata.execute


def example():
    return metadata.document("image", "upscale", time.monotonic(), model="Standard 2",
                             items=[dict(id="abc", reused=False), dict(id="def", reused=True)],
                             output=dict(width=800, height=600), estimate=(0, 0))


def test_typed_fields_and_blocked_branches(parse):
    raw = example()
    assert parse(raw) == ("abc", None, None, True)
    assert parse(raw, "Job ID", 1) == ("def", None, None, True)
    assert parse(raw, "All job IDs")[0] == "abc\ndef"
    assert parse(raw, "Item count") == ("2", 2, 2.0, True)
    assert parse(raw, "Output width") == ("800", 800, 800.0, True)
    assert parse(raw, "Estimated credits (min)") == ("0", 0, 0.0, True)
    assert parse(raw, "Item reused") == ("false", None, None, True)
    assert json.loads(parse(raw, "Item (JSON)", 1)[0]) == dict(id="def", reused=True)
    assert parse(raw, "Job ID", 2) == (None, None, None, False)
    assert parse(raw, "Reported credits") == (None, None, None, False)
    assert parse(raw, "Output fps") == (None, None, None, False)
    assert json.loads(raw)["elapsed_seconds"] >= 0


def test_video_and_quote_fields(parse):
    raw = metadata.document("video", "retrieve", time.monotonic(), items=[dict(id="one")],
                            output=dict(fps=23.976, audio_codecs=["AAC", "AC3"]))
    assert parse(raw, "Output fps") == ("23.976", None, 23.976, True)
    assert json.loads(parse(raw, "Output audio codecs")[0]) == ["AAC", "AC3"]
    quote = metadata.document("video", "estimate", time.monotonic(), items=[], output=None, estimate=(3, 4))
    for field in metadata.FIELDS:
        parse(quote, field)
    assert parse(quote, "All job IDs")[-1] is False
    assert parse(quote, "Estimated credits (max)")[1] == 4


@pytest.mark.parametrize("value", ["PRIVATE", None, "[]", "{}", '{"schema_version":2}',
                                  '{"schema_version":1,"media_type":"video","items":[null]}'])
def test_invalid_documents_never_echo_input(parse, value):
    with pytest.raises(ValueError, match="metadata output") as exc:
        parse(value)
    assert "PRIVATE" not in str(exc.value)


def test_no_arbitrary_paths_or_negative_indices(parse):
    with pytest.raises(ValueError, match="field"):
        parse(example(), "__class__")
    with pytest.raises(ValueError, match="index"):
        parse(example(), "Job ID", -1)
