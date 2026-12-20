"""Keep alpha on the ComfyUI host while Topaz processes an RGB image."""
import numpy as np
from PIL import Image, ImageOps

from .dimensions import custom_size


def source_alpha(mask, batch, image=None):
    """Validate the entire batch before the first paid submission. Comfy masks are inverse alpha."""
    embedded = image is not None and image.shape[-1] == 4
    if embedded and mask is not None:
        raise ValueError("This image already has alpha. Disconnect mask or use Split Image with Alpha first.")
    if not embedded and mask is None:
        return None
    source = image[..., 3] if embedded else mask
    values = source.detach().float().cpu().numpy()
    if values.ndim == 2:
        values = values[None]
    if values.ndim != 3 or min(values.shape) < 1 or len(values) not in (1, batch):
        raise ValueError(f"Connect one mask or a batch of {batch} masks in image order (B, H, W).")
    if image is None or values.shape[1:] != image.shape[1:3]:
        # Load Image supplies a blank 64x64 mask for files without alpha.
        # Retrieval has no source dimensions to distinguish it from a real mask.
        if values.shape[1:] == (64, 64) and not values.any():
            return None
        if image is not None:
            raise ValueError("The mask must match the source image dimensions. Connect MASK from the same Load Image.")
    if not np.isfinite(values).all():
        raise ValueError("The image alpha or mask contains invalid values.")
    # Round once to PNG precision, including after inverting Load Image's mask.
    alpha = values.clip(0, 1)
    if not embedded:
        np.subtract(1, alpha, out=alpha)
    alpha *= 255
    planes = np.rint(alpha, out=alpha).astype(np.uint8)
    return np.broadcast_to(planes, (batch, *planes.shape[1:]))


def _downsample(pixels, visible):
    # Average just the visible pixels in each 2x2 block. Accumulate in 16 bits
    # so a thin edge doesn't darken through repeated alpha premultiplication.
    count = np.zeros(tuple((n + 1) // 2 for n in visible.shape), dtype=np.uint8)
    total = np.zeros((*count.shape, 3), dtype=np.uint16)
    for y, x in ((0, 0), (0, 1), (1, 0), (1, 1)):
        include = visible[y::2, x::2]
        h, w = include.shape
        count[:h, :w] += include
        total[:h, :w] += pixels[y::2, x::2] * include[..., None]
    divisor = np.maximum(count, 1)[..., None]
    smaller = ((total + divisor // 2) // divisor).astype(np.uint8)
    return smaller, count


def fill_hidden(pixels, alpha):
    """Extend visible colors under transparent edges without uploading hidden RGB."""
    visible = alpha > 0
    if visible.all():
        return Image.fromarray(pixels)
    if not visible.any():
        return Image.new("RGB", (pixels.shape[1], pixels.shape[0]))

    # Fill gaps at coarser scales, then restore every visible pixel exactly.
    filled = fill_hidden(*_downsample(pixels, visible))
    result = filled.resize((pixels.shape[1], pixels.shape[0]), Image.Resampling.BILINEAR)
    result.paste(Image.fromarray(pixels), mask=Image.fromarray(visible))
    return result


def apply_alpha(channel, alpha, crop):
    """Match the delivered frame, centering the crop or leaving transparent bars."""
    h, w = channel.shape
    plane = Image.fromarray(alpha)
    if crop:
        resized = ImageOps.fit(plane, (w, h))
    else:
        # Use the node's rounding in both orientations. An inferred side must
        # not leave a transparent strip when it rounds up or down by half a pixel.
        by_width = custom_size(*plane.size, w, 0)
        by_height = custom_size(*plane.size, 0, h)
        size = by_width if by_width[1] == h or by_height[0] > w else by_height
        resized = plane.resize(size, Image.Resampling.BICUBIC)
    x, y = (w - resized.width) // 2, (h - resized.height) // 2
    if resized.size != (w, h):
        channel.fill(0)
    region = channel[y:y + resized.height, x:x + resized.width]
    np.divide(np.asarray(resized), 255, out=region, dtype=np.float32)
