import asyncio
import json
import sys
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock

import numpy as np
import pytest
from hypothesis import given, strategies as st
from PIL import Image

from topaz_api import duplicates, image, transparency


class Tensor(np.ndarray):
    """Small CPU tensor stand-in. Slices and individual frames keep the tensor API."""

    def detach(self):
        return self

    cpu = float = detach

    def numpy(self):
        return np.asarray(self)


def tensor(data):
    return np.asarray(data, dtype=np.float32).view(Tensor)


@pytest.fixture(autouse=True)
def jobs(monkeypatch):
    monkeypatch.setenv("TOPAZ_API_KEY", "offline")
    monkeypatch.setattr(image, "_interrupted", lambda: False)
    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace(from_numpy=lambda a: a))
    monkeypatch.setattr(image.io, "NodeOutput", lambda *a, **kw: a)
    monkeypatch.setattr(image, "_submit", AsyncMock(side_effect=["one", "two", "three"]))
    monkeypatch.setattr(image, "_poll", AsyncMock(return_value={"status": "complete", "credits": 1}))
    monkeypatch.setattr(image, "_download", AsyncMock(return_value=np.full((2, 4, 3), 123, np.uint8)))


def upscale(source, mask=None, **kwargs):
    return asyncio.run(image.TopazImageUpscale.execute(source, {"model": "Standard 2"}, 1, mask=mask, **kwargs))


def retrieve(ids, mask, **kwargs):
    return asyncio.run(image.TopazRetrieveImage.execute(ids, mask=mask, **kwargs))


@pytest.mark.parametrize("node", [image.TopazImageUpscale, image.TopazRetrieveImage])
def test_mask_optional_on_both_nodes(node):
    io = image.io
    io.Mask.Input.reset_mock()
    node.define_schema()
    io.Mask.Input.assert_called_once()
    assert io.Mask.Input.call_args.args == ("mask",) and io.Mask.Input.call_args.kwargs["optional"]


def test_load_image_mask_and_embedded_alpha_share_only_rgb_and_restore_soft_edges():
    rgb = tensor(np.zeros((1, 2, 4, 3)))
    rgb[..., 0] = 1
    rgb[0, :, 0] = [0, 1, 0]  # Hidden green must not enter the request or bleed into red.
    alpha = tensor([[[0, 1, 128, 255], [0, 254, 127, 255]]]) / 255
    mask = 1 - alpha
    output, report, _ = upscale(rgb, mask)
    assert "RGBA" in report and "Retrieve Image" in report
    assert output.shape == (1, 2, 4, 4) and output.dtype == np.float32
    np.testing.assert_allclose(output[..., :3], 123 / 255)
    np.testing.assert_array_equal(output[..., 3], alpha)
    _, _, fields, data = image._submit.await_args.args
    assert fields == image.request_fields({"model": "Standard 2"}, 4, 2)[1]
    with Image.open(BytesIO(data)) as uploaded:
        assert uploaded.mode == "RGB" and uploaded.format == "PNG"
        assert uploaded.getcolors() == [(8, (255, 0, 0))]
    np.testing.assert_array_equal(rgb[0, 0, 0], [0, 1, 0])
    np.testing.assert_array_equal(mask, 1 - alpha)

    rgba = tensor(np.concatenate((rgb, alpha[..., None]), axis=-1))
    rgba[0, :, 0, :3] = [0, 0, 1]
    rgba[0, 0, 2, 3] = 0.25
    second, report, _ = upscale(rgba)
    assert "Reused 1" in report and second[0, 0, 2, 3] == pytest.approx(64 / 255)
    image._submit.assert_awaited_once()
    # Revealing a hidden pixel changes the actual uploaded RGB, requiring its own job.
    rgba[0, 0, 0, 3] = 1
    upscale(rgba)
    assert image._submit.await_count == 2


def test_opaque_load_image_placeholder_preserves_rgb_and_existing_submission():
    source = tensor(np.ones((1, 2, 4, 3)))
    output, _, _ = upscale(source)
    again, report, _ = upscale(source, tensor(np.zeros((1, 64, 64))))
    assert output.shape[-1] == 3 and "Reused 1" in report
    np.testing.assert_array_equal(output, again)
    image._submit.assert_awaited_once()


@pytest.mark.parametrize("width,height,mask_shape", [
    (16, 9, (64, 64)), (9, 16, (1, 64, 64)), (16, 9, (3, 64, 64)),
])
def test_recovery_ignores_load_image_placeholder_for_opaque_batches(width, height, mask_shape):
    pixels = np.arange(height * width * 3, dtype=np.uint8).reshape(height, width, 3)
    image._download.return_value = pixels
    output, report, raw = retrieve("one,two,one", tensor(np.zeros(mask_shape)))
    assert output.shape == (3, height, width, 3)
    for frame in output:
        np.testing.assert_allclose(frame, pixels / 255)
    assert "RGBA" not in report and json.loads(raw)["output"]["channels"] == 3
    assert image._download.await_count == 2
    image._submit.assert_not_awaited()


@pytest.mark.parametrize("crop", [False, True])
def test_recovery_placeholder_keeps_downloaded_transparency(crop):
    pixels = np.full((2, 4, 4), 123, np.uint8)
    pixels[..., 3] = [0, 64, 128, 255]
    image._download.return_value = pixels
    output, report, raw = retrieve("one", tensor(np.zeros((1, 64, 64))), crop_to_fill=crop)
    np.testing.assert_allclose(output[0], pixels / 255)
    assert "Kept transparency" in report and json.loads(raw)["output"]["channels"] == 4
    image._submit.assert_not_awaited()


def test_recovery_keeps_every_mask_when_a_64px_batch_has_transparency():
    masks = tensor(np.zeros((2, 64, 64)))
    masks[1, :, 32:] = 1
    output, report, _ = retrieve("one,one", masks)
    assert "Applied the connected mask" in report
    np.testing.assert_array_equal(output[0, ..., 3], [[0, 1, 1, 0]] * 2)
    assert output[1, 0, 1, 3] > output[1, 0, 2, 3]
    image._download.assert_awaited_once()


def test_recovery_applies_solid_black_masks_at_other_sizes():
    output, _, _ = retrieve("one", tensor(np.zeros((128, 128))))
    np.testing.assert_array_equal(output[0, ..., 3], [[0, 1, 1, 0]] * 2)


def test_matching_64px_source_keeps_opaque_mask_and_fully_transparent_rgba():
    rgb = tensor(np.ones((1, 64, 64, 3)))
    mask = tensor(np.zeros((1, 64, 64)))
    np.testing.assert_array_equal(transparency.source_alpha(mask, 1, rgb), 255)
    rgba = tensor(np.zeros((1, 64, 64, 4)))
    np.testing.assert_array_equal(transparency.source_alpha(None, 1, rgba), 0)


def test_connected_mask_takes_precedence_over_downloaded_alpha():
    image._download.return_value = np.zeros((2, 4, 4), np.uint8)
    mask = tensor(np.full((2, 4), 0.25))
    output, _, _ = retrieve("one", mask)
    np.testing.assert_allclose(output[..., 3], 191 / 255)
    rgb, _, _ = upscale(tensor(np.zeros((1, 2, 4, 3))))
    assert rgb.shape == (1, 2, 4, 3)


@pytest.mark.parametrize("shape", [(1, 2, 4, 1), (3, 2, 4), (0, 2, 4), (2, 4, 2), (1, 64, 64)])
def test_rejects_bad_mask_before_api_access(shape, monkeypatch):
    monkeypatch.setattr(image, "api_key", lambda: pytest.fail("validate before requesting credentials"))
    with pytest.raises(ValueError, match="mask"):
        upscale(tensor(np.zeros((2, 2, 4, 3))), tensor(np.ones(shape)))


def test_ambiguous_alpha_or_invalid_later_mask_fails_before_upload():
    source = tensor(np.ones((2, 2, 4, 4)))
    masks = tensor(np.zeros((2, 2, 4)))
    with pytest.raises(ValueError, match="already has alpha"):
        upscale(source, masks)
    masks[1, 0, 0] = np.nan
    with pytest.raises(ValueError, match="invalid"):
        upscale(source[..., :3], masks)
    with pytest.raises(ValueError, match="Estimated 2"):
        upscale(source, max_credits=1)
    image._submit.assert_not_awaited()


@pytest.mark.parametrize("crop", [False, True])
def test_custom_aspect_and_recovery_match_with_one_mask_for_batch(crop):
    image._download.return_value = np.full((4, 4, 3), 255, np.uint8)
    source = tensor(np.zeros((2, 4, 8, 3)))
    mask = tensor(np.ones((4, 8)))
    mask[:, 2:6] = 0
    result, _, _ = upscale(source, mask, output_width=4, output_height=4, crop_to_fill=crop)
    if crop:
        np.testing.assert_array_equal(result[..., 3], 1)
    else:
        np.testing.assert_array_equal(result[:, [0, 3], :, 3], 0)
        assert (result[:, 1:3, 1:3, 3] > .9).all()
    np.testing.assert_array_equal(result[0], result[1])
    assert image._submit.await_count == 2
    duplicates._recent.clear()
    recovered, report, _ = retrieve("one,two", mask, crop_to_fill=crop)
    np.testing.assert_array_equal(recovered, result)
    assert "RGBA" in report and image._submit.await_count == 2


def test_per_frame_masks_and_repeated_ids_follow_delivered_size_and_order():
    image._download.return_value = np.full((3, 6, 3), 128, np.uint8)
    source = tensor(np.ones((2, 2, 4, 3)))
    masks = tensor([np.ones((2, 4)), np.zeros((2, 4))])
    output, report, _ = upscale(source, masks)
    assert output.shape == (2, 3, 6, 4) and "received 6×3" in report
    np.testing.assert_array_equal(output[0, ..., 3], 0)
    np.testing.assert_array_equal(output[1, ..., 3], 1)
    with Image.open(BytesIO(image._submit.await_args_list[0].args[-1])) as hidden:
        assert hidden.getbbox() is None
    recovered, report, _ = retrieve("one,one", masks)
    np.testing.assert_array_equal(recovered, output)
    assert image._download.await_count == 3 and "Original Topaz credits: 1" in report
    with pytest.raises(ValueError, match="one mask"):
        retrieve("one", masks)
    assert image._poll.await_count == 3


@given(w=st.integers(1, 32), h=st.integers(1, 32), target=st.integers(1, 64), horizontal=st.booleans())
def test_inferred_dimensions_do_not_add_a_transparent_strip(w, h, target, horizontal):
    sides = (target, 0) if horizontal else (0, target)
    ow, oh, _ = image.plan_batch((1, h, w, 4), "Standard 2", 2, 0, *sides)
    channel = np.zeros((oh, ow), np.float32)
    transparency.apply_alpha(channel, np.full((h, w), 255, np.uint8), False)
    np.testing.assert_array_equal(channel, 1)


@pytest.mark.parametrize("size", [(1, 17), (67, 35), (1, 1), (63, 1)])
def test_hidden_colors_cannot_contribute_even_around_an_isolated_pixel(size):
    w, h = size
    rgb = Image.new("RGB", size, "black")
    rgb.putpixel((w - 1, h - 1), (90, 170, 250))
    alpha = np.zeros((h, w), np.uint8)
    alpha[-1, -1] = 1
    filled = transparency.fill_hidden(np.asarray(rgb), alpha)
    assert filled.mode == "RGB" and filled.getcolors() == [(w * h, (90, 170, 250))]
