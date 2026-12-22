import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from topaz_api import duplicates, history, image, metadata


class Blocked:
    def __init__(self, message):
        assert message is None


@pytest.fixture
def estimate(monkeypatch, _history_directory):
    def forbidden(*args, **kwargs):
        pytest.fail("An image estimate must only need the input shape and settings.")

    monkeypatch.delenv("TOPAZ_API_KEY", raising=False)
    monkeypatch.setitem(sys.modules, "comfy_execution.graph", SimpleNamespace(ExecutionBlocker=Blocked))
    monkeypatch.setattr(image.io, "NodeOutput", lambda *args, **kwargs: (*args, kwargs["ui"]))
    for name in ("api_key", "_sessions", "_png", "_submit", "_download", "source_alpha"):
        monkeypatch.setattr(image, name, forbidden)
    monkeypatch.setattr(duplicates, "claim", forbidden)
    monkeypatch.setattr(history, "record", forbidden)

    def run(shape=(3, 1024, 1024, 3), **options):
        args = dict(model={"model": "Wonder 4"}, scale=4, estimate_only=True)
        args.update(options)
        result, report, raw, ui = asyncio.run(image.TopazImageUpscale.execute(SimpleNamespace(shape=shape), **args))
        assert isinstance(result, Blocked)
        assert ui == {"text": (report,), "topaz_input": ([shape[2], shape[1], shape[0]],)}
        assert not list(_history_directory.iterdir())
        return report, json.loads(raw)

    return run


def test_estimate_only_is_optional_and_does_not_queue_disconnected_upscales():
    image.io.Boolean.Input.reset_mock()
    image.TopazImageUpscale.define_schema()
    toggle = next(c.kwargs for c in image.io.Boolean.Input.call_args_list if c.args == ("estimate_only",))
    assert toggle["optional"] and toggle["default"] is False
    assert not image.io.Schema.call_args.kwargs.get("is_output_node")


@pytest.mark.parametrize("limit", [0, 5, 9, 10])
def test_estimate_uses_full_batch_and_warns_instead_of_failing_over_limit(estimate, limit):
    report, data = estimate(max_credits=limit)
    assert "3 images × 3 credits each" in report and "9 Topaz credits" in report
    assert "No images uploaded" in report and ("WARNING" in report) == (limit == 5)
    assert data["media_type"] == "image" and data["operation"] == "estimate"
    assert data["model"] == "Wonder 4" and data["items"] == [] and data["output"] is None
    assert data["input"] == dict(width=1024, height=1024, channels=3, batch_size=3)
    assert data["requested"] == dict(width=4096, height=4096)
    assert data["credits"] == dict(estimated_min=9, estimated_max=9, estimated_per_image=3, reported=None)
    for field, expected in [("Estimated credits (max)", 9), ("Estimated credits per image", 3),
                            ("Input batch size", 3), ("Requested height", 4096), ("Item count", 0),
                            ("Reported credits", None), ("Job ID", None), ("Output height", None)]:
        assert metadata.extract(json.dumps(data), field, 0) == expected


@pytest.mark.parametrize("name", image.MP_PER_CREDIT)
def test_estimates_match_paid_pricing_for_custom_sizes_and_rgba(estimate, name):
    shape = (7, 720, 1280, 4)
    width, height, total = image.plan_batch(shape, name, 2, 0, output_width=3840)
    report, data = estimate(shape, model={"model": name}, scale=2, output_width=3840)
    assert f"{width}×{height}" in report
    assert data["credits"]["estimated_max"] == total
    assert data["credits"]["estimated_per_image"] * 7 == total
    assert data["input"]["channels"] == 4


def test_estimate_honors_crop_and_omits_prompts(estimate):
    report, data = estimate((1, 512, 768, 3), model={"model": "Bloom 2", "prompt": "PRIVATE"},
                            output_width=900, output_height=900, crop_to_fill=True)
    assert "PRIVATE" not in report + json.dumps(data)
    assert "1 Topaz credit " in report and "1 image " in report
    assert data["settings"]["crop_to_fill"] == "true" and data["settings"]["autoprompt"] == "false"


@pytest.mark.parametrize("options", [
    {"estimate_only": 0}, {"estimate_only": "true"}, {"estimate_only": None},
    {"scale": 0}, {"shape": (0, 10, 10, 3)}, {"max_credits": -1}, {"max_credits": True},
    {"output_width": 32001}, {"output_height": -1}, {"crop_to_fill": 1}, {"render_version": -1},
    {"model": {"model": "Bloom 2", "seed": False}},
])
def test_estimate_requires_valid_inputs(estimate, options):
    with pytest.raises(ValueError):
        estimate(**options)


def test_starter_workflows_open_in_estimate_mode_with_named_and_positional_widgets():
    examples = Path(__file__).resolve().parents[1] / "example_workflows"
    for file in examples.glob("image-*.json"):
        workflow = json.loads(file.read_text(encoding="utf-8"))
        node, = [n for n in workflow["nodes"] if n["type"] == "TopazAPIImageUpscale"]
        settings = node["widgets_values_named"]
        assert settings["estimate_only"] is True and settings["max_credits"] > 0
        assert node["widgets_values"] == list(settings.values())
        assert node["widgets_values"][-1] is True


def test_falcon_comparison_uses_local_files_and_matches_the_wonder_estimate(estimate):
    root = Path(__file__).resolve().parents[1]
    examples = root / "example_workflows"
    comparison = json.loads((examples / "compare-images.json").read_text(encoding="utf-8"))
    nodes = {n["id"]: n for n in comparison["nodes"] if n["type"] != "Note"}
    assert sorted(n["type"] for n in nodes.values()) == ["ImageCompare", "LoadImage", "LoadImage"]

    files = {}
    for link, source, output, target, slot, kind in comparison["links"]:
        loader, viewer = nodes[source], nodes[target]
        assert loader["type"] == "LoadImage" and viewer["type"] == "ImageCompare"
        assert kind == loader["outputs"][output]["type"] == "IMAGE"
        assert link in loader["outputs"][output]["links"] and viewer["inputs"][slot]["link"] == link
        name = loader["widgets_values_named"]["image"]
        assert name == loader["widgets_values"][0]
        files[viewer["inputs"][slot]["name"]] = name
    assert files == {"image_a": "falcon.png", "image_b": "falcon-wonder-4.png"}

    workflow = json.loads((examples / "image-wonder.json").read_text(encoding="utf-8"))
    upscale, = [n for n in workflow["nodes"] if n["type"] == "TopazAPIImageUpscale"]
    settings = upscale["widgets_values_named"]
    assert settings["model"] == "Wonder 4" and settings["scale"] == 2
    settings["model"] = {"model": settings["model"]}  # ComfyUI expands the dynamic combo before execution.
    with Image.open(root / "docs/images" / files["image_a"]) as original:
        _, data = estimate((1, original.height, original.width, 3), **settings)
    with Image.open(root / "docs/images" / files["image_b"]) as result:
        assert result.size == (data["requested"]["width"], data["requested"]["height"])
    assert data["credits"]["estimated_max"] == settings["max_credits"] == 1
