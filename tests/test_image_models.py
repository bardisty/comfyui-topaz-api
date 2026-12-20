"""Check the node against the model pages independently of the catalog used by the UI."""
import asyncio
import sys
from types import SimpleNamespace

import pytest

from topaz_api import image


DEFAULTS = {
    "Standard 2": ("Standard V2", "enhance", 24, {"sharpen": "0.5", "denoise": "0.5", "fix_compression": "0.5"}),
    "Wonder 4": ("Wonder 4", "enhance-gen", 8, {}),
    "Bloom 2": ("Bloom 2", "enhance-gen", 2, {"creativity": "3", "autoprompt": "true", "seed": "2"}),
    "High Fidelity 3": ("Upscale High Fidelity V3", "enhance", 24, {"recovery_strength": "0.333", "opacity": "1.0"}),
    "Art & CGI": ("CGI", "enhance", 24, {"sharpen": "0.5", "denoise": "0.5"}),
    "Text & Shapes": ("Text Refine", "enhance", 24, {
        "sharpen": "0.5", "denoise": "0.5", "fix_compression": "0.5", "opacity": "1.0",
    }),
    "Standard Max": ("Standard MAX", "enhance-gen", 4, {}),
    "Wonder 3.5": ("Wonder 3.5", "enhance-gen", 8, {"enhancement_strength": "high"}),
    "Recover 3": ("Recover 3", "enhance-gen", 4, {"enhancement_strength": "5.0"}),
    "Detail Faces": ("Detail", "enhance-gen", 24, {"detail_strength": "5.0"}),
    "Redefine": ("Redefine", "enhance-gen", 4, {
        "creativity": "3", "seed": "1", "autoprompt": "true", "creativityBoost": "true",
        "detailLevel": "1", "texture": "1",
    }),
    "Bloom 1 Realism": ("Bloom Realism", "enhance-gen", 2, {"creativity": "2", "seed": "1"}),
    "Bloom 1 Creative": ("Bloom", "enhance-gen", 2, {
        "creativity": "3", "seed": "1", "creativityBoost": "false", "colorPreservation": "true",
        "facePreservation": "true",
    }),
}


def test_preserves_starter_order_and_lists_each_supported_model():
    assert list(image.MP_PER_CREDIT) == list(DEFAULTS)
    assert len({entry[0] for entry in DEFAULTS.values()}) == len(DEFAULTS)


def test_image_presets_cover_their_model_controls_and_build_valid_requests():
    from topaz_api.image_models import MODELS, PRESETS

    assert set(PRESETS) <= MODELS.keys()
    count = 0
    for choice in image.MODEL_GUIDE:
        name = choice["model"]
        for preset in choice["presets"]:
            count += 1
            settings = preset["settings"]
            assert set(settings) == {s.name for s in MODELS[name].settings}
            assert "prompt" not in settings and preset["goal"]
            _, fields = image.request_fields(dict(model=name, **settings), 1280, 720)
            assert fields["model"] == DEFAULTS[name][0]
    assert count == 5


@pytest.mark.parametrize("name", DEFAULTS)
def test_default_request_and_per_image_credit_boundary(name):
    api_name, action, rate, settings = DEFAULTS[name]
    endpoint, fields = image.request_fields({"model": name}, 3001, 2001, crop_to_fill=True)
    assert endpoint == f"/{action}/async"
    assert fields == dict(model=api_name, output_width="3001", output_height="2001", output_format="png",
                          crop_to_fill="true", **settings)
    width = rate * 1000
    assert image.plan_batch((2, 1000, width, 3), name, 1, 2) == (width, 1000, 2)
    with pytest.raises(ValueError, match="Estimated 4 Topaz credits"):
        image.plan_batch((2, 1000, width, 4), name, 1, 3, width + 1, 1000)


@pytest.mark.parametrize("name,options,expected", [
    ("Art & CGI", dict(sharpen=0, denoise=0.13456, fix_compression=0.2, opacity=1), {"sharpen": "0.0", "denoise": "0.1346"}),
    ("Text & Shapes", dict(opacity=0, fix_compression=1), {"opacity": "0.0", "fix_compression": "1.0"}),
    ("High Fidelity 3", dict(recovery_strength=0.01, denoise=0.25), {"recovery_strength": "0.01"}),
    ("Wonder 3.5", dict(enhancement_strength="low"), {"enhancement_strength": "low"}),
    ("Recover 3", dict(enhancement_strength=10), {"enhancement_strength": "10.0"}),
    ("Detail Faces", dict(detail_strength=0), {"detail_strength": "0.0"}),
    ("Redefine", dict(creativity=6, detail_level=5, texture=4, creativity_boost=False, prompt="  stone  "),
     {"creativity": "6", "detailLevel": "5", "texture": "4", "creativityBoost": "false",
      "prompt": "stone", "autoprompt": "false"}),
    ("Bloom 1 Creative", dict(creativity_boost=True, color_preservation=False, face_preservation=False, prompt=" ice "),
     {"creativityBoost": "true", "colorPreservation": "false", "facePreservation": "false", "prompt": "ice"}),
    ("Bloom 1 Realism", dict(creativity=4, seed=11, prompt="unused"), {"creativity": "4", "seed": "11"}),
    ("Standard Max", dict(sharpen=0, prompt="unused", seed=1, creativity=9), {}),
])
def test_only_supported_model_settings_reach_topaz(name, options, expected):
    _, fields = image.request_fields({"model": name, **options}, 16, 9)
    api_name, _, _, defaults = DEFAULTS[name]
    assert fields == {"model": api_name, "output_width": "16", "output_height": "9", "output_format": "png",
                      **defaults, **expected}


@pytest.mark.parametrize("name,field,value", [
    ("High Fidelity 3", "recovery_strength", 0), ("High Fidelity 3", "opacity", 0),
    ("Text & Shapes", "opacity", 1.01), ("Art & CGI", "denoise", True),
    ("Wonder 3.5", "enhancement_strength", "very high"), ("Wonder 3.5", "enhancement_strength", 4),
    ("Recover 3", "enhancement_strength", "low"), ("Recover 3", "enhancement_strength", float("nan")),
    ("Detail Faces", "detail_strength", 11), ("Redefine", "creativity", 7),
    ("Redefine", "detail_level", 0), ("Redefine", "texture", 1.5), ("Redefine", "prompt", 4),
    ("Bloom 1 Creative", "face_preservation", "false"), ("Bloom 1 Realism", "creativity", 5),
    ("Bloom 2", "seed", True), ("Unknown", "model", "Unknown"),
])
def test_bad_controls_fail_before_credentials_or_upload(monkeypatch, name, field, value):
    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace())
    monkeypatch.setattr(image, "api_key", lambda: pytest.fail("validate before credentials"))
    with pytest.raises(ValueError, match=field):
        asyncio.run(image.TopazImageUpscale.execute(
            SimpleNamespace(shape=(1, 45, 80, 3)), {"model": name, field: value}, 2))


def test_unknown_model_never_falls_back_to_a_generative_endpoint():
    with pytest.raises(ValueError, match="model"):
        image.request_fields({"model": "Unknown"}, 320, 180)
