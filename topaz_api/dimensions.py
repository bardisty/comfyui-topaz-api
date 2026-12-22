"""Optional pixel targets shared by image and video upscaling."""
from comfy_api.latest import io


class OutputSizeError(ValueError):
    """A size warning safe to show in the local preview and quote panel."""


def size_inputs(max_side, *, video=False):
    preset = "resolution" if video else "scale"
    note = " Use multiples of 4 with an upscale model." if video else ""
    return [
        io.Int.Input(f"output_{side}", display_name=f"output_{side} (0 = auto)", optional=True,
                     default=0, min=0, max=max_side, step=4 if video else 1,
                     tooltip=f"Target {side} in pixels. Set one side to keep proportions, both to request an exact "
                             f"size, or leave both at 0 to use {preset}.{note}")
        for side in ("width", "height")
    ]


def long_edge_input(max_side):
    # Keep this after the other inputs, because saved workflows store widget values by position.
    return io.Int.Input("output_long_edge", display_name="output_long_edge (0 = off)", optional=True,
                        default=0, min=0, max=max_side, step=1,
                        tooltip="Target the longer side in pixels and keep proportions. One value suits portrait and "
                                "landscape images. Overrides scale. Leave output_width and output_height at 0.")


def long_edge_target(src_w, src_h, output_width, output_height, long_edge):
    """Turn the longer side into the matching width or height target."""
    if type(long_edge) is not int or long_edge < 0:
        raise OutputSizeError("output_long_edge must be a whole number of pixels or 0 to turn it off.")
    if not long_edge:
        return output_width, output_height
    if output_width or output_height:
        raise OutputSizeError("Set output_long_edge, or output_width and output_height, but not both.")
    return (long_edge, 0) if src_w >= src_h else (0, long_edge)


def check_range(max_side, *sides):
    """ComfyUI skips its own range check for inputs a node validates itself. Connected values are None."""
    for value in sides:
        if value is not None and not 0 <= value <= max_side:
            raise OutputSizeError(f"Output dimensions must be between 0 and {max_side:,} pixels.")


def custom_size(src_w, src_h, output_width, output_height, *, step=1):
    for name, n in (("output_width", output_width), ("output_height", output_height)):
        if type(n) is not int or n < 0:
            raise OutputSizeError(f"{name} must be a whole number of pixels or 0 for automatic sizing.")
        if n % step:
            raise OutputSizeError(f"Video {name} must be a multiple of {step}. Try {n + step - n % step} or 0 for auto.")
    if not output_width and not output_height:
        return None

    # Round only the inferred side, with ties up. Keep explicit targets exact.
    def inferred(numerator, denominator):
        unit = denominator * step
        return max(1, (numerator + unit // 2) // unit) * step

    return (output_width or inferred(output_height * src_w, src_h),
            output_height or inferred(output_width * src_h, src_w))
