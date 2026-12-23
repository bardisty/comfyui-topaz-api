"""CI compares the settings saved in the examples with the nodes they load (.github/comfyui-compat/check_backend.py)."""
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("check_backend", ROOT / ".github/comfyui-compat/check_backend.py")
check_backend = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check_backend)

SHARPEN = {"sharpen": ["INT", {"min": 0, "max": 100}]}
INFO = {
    "Upscale": {"python_module": "custom_nodes.pack", "input": {
        "required": {"image": ["IMAGE", {}], "model": ["COMFY_DYNAMICCOMBO_V3", {"options": [
            {"key": "Wonder", "inputs": {"required": {}}}, {"key": "Proteus", "inputs": {"required": SHARPEN}}]}]},
        "optional": {"scale": ["INT", {"min": 1, "max": 6}], "encoder": ["COMBO", {"options": ["H264", "H265"]}]}}},
    "LoadVideo": {"python_module": "nodes", "input": {"required": {"file": [["a.mp4"], {}]}}},
}


def stale(node_type="Upscale", links=(), **settings):
    node = {"id": 2, "type": node_type, "widgets_values_named": settings, "inputs": [{"name": n, "link": 1} for n in links]}
    return check_backend.stale_settings({"nodes": [node]}, INFO)


def test_settings_the_node_still_takes():
    assert not stale(model="Proteus", scale=6, encoder="H265", links=("image",), **{"model.sharpen": 40})
    assert not stale("LoadVideo", file="select-your-video.mp4", upload="image")
    assert not stale("FromAnotherPack", model="gone")


def test_a_model_that_is_gone():
    (problem,) = stale(model="Wonder 9")
    assert "Upscale (node 2): model is 'Wonder 9'" in problem


def test_a_setting_the_chosen_model_does_not_have():
    assert stale(model="Wonder", **{"model.sharpen": 40}) == ["Upscale (node 2): the setting model.sharpen is gone"]
    assert "outside 0 to 100" in stale(model="Proteus", **{"model.sharpen": 101})[0]


def test_other_settings_the_node_dropped():
    assert len(stale(model="Wonder", scale=7, encoder="AV1", old=1, links=("image", "old_input"))) == 4
