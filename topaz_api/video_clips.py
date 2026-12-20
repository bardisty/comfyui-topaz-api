"""Prepare local test clips and verify the geometry and timing of converted uploads."""
import math
import os
import struct
from dataclasses import dataclass, replace

from comfy_api.latest import InputImpl, Types, io


def range_input():
    return io.DynamicCombo.Input("render_range", optional=True, options=[
        io.DynamicCombo.Option("Full video", []),
        io.DynamicCombo.Option("Test clip", [
            io.Float.Input("start_seconds", default=0.0, min=0.0, max=1_000_000.0, step=0.1,
                           tooltip="Seconds from the start of the connected video, after any upstream trim."),
            io.Float.Input("duration_seconds", default=3.0, min=0.1, max=60.0, step=0.1,
                           tooltip="Choose up to 60 seconds within the input. Slow motion can lengthen the output."),
        ]),
    ], tooltip="Test clip encodes a short section locally. Turn on estimate_only for a quote. "
               "Rendering the clip costs credits. Switch back to Full video for the whole input.")


@dataclass(frozen=True)
class Clip:
    start: float
    duration: float

    def aligned(self, seconds, fps, offset=0):
        """Keep whole frame intervals within the range, relative to an upstream trim."""
        if not seconds or not fps or min(seconds, fps) <= 0 or not math.isfinite(seconds) or not math.isfinite(fps):
            raise ValueError("Cannot determine the test clip timing. Check the input video.")
        if self.start + self.duration > seconds + 1e-6:
            raise ValueError(f"Test clip ends at {self.start + self.duration:g} s. "
                             f"Choose a range within the {seconds:g} s input.")
        # A partial final frame changes the encoded average rate on short cuts.
        # Round inward so neither video nor audio extends past the chosen range.
        start = offset + self.start
        first = math.ceil(start * fps - 1e-8)
        end = math.floor((start + self.duration) * fps + 1e-8)
        if end <= first:
            raise ValueError("Choose a test clip containing at least one whole frame.")
        # ComfyUI truncates seconds to whole time-base ticks. Bias a rounded
        # end one float upward so e.g. frame 23 at 30000/1001 lands on tick
        # 23023 instead of 23022. Stay within the selected end.
        stop = min(start + self.duration, math.nextafter(end / fps, math.inf))
        return Clip(first / fps - offset, stop - first / fps), end - first


def selection(inputs):
    # ComfyUI groups recognized dynamic controls. Never mistake ungrouped
    # clip fields or an invalid selector for a legacy full-video workflow.
    if any(k.startswith("render_range.") or k in ("start_seconds", "duration_seconds") for k in inputs):
        raise ValueError("Choose Test clip and set both times under render_range.")
    if "render_range" not in inputs:
        return None
    value = inputs["render_range"]
    if value == {"render_range": "Full video"}:
        return None
    if not isinstance(value, dict) or value.get("render_range") != "Test clip":
        raise ValueError("Choose Full video or Test clip for render_range.")
    start, duration = value.get("start_seconds"), value.get("duration_seconds")
    if type(start) not in (float, int) or not 0 <= start <= 1_000_000:
        raise ValueError("Test clip start_seconds must be between 0 and 1000000.")
    if type(duration) not in (float, int) or not 0.1 <= duration <= 60:
        raise ValueError("Test clip duration_seconds must be between 0.1 and 60.")
    return Clip(start, duration)


def _trim(video, clip):
    if isinstance(video, InputImpl.VideoFromFile):
        # The public window resolves negative offsets relative to the original file.
        start, _ = video.get_active_trim_window()
        return InputImpl.VideoFromFile(video.get_stream_source(), start_time=start + clip.start,
                                       duration=clip.duration, crop=video.get_active_crop_rect())
    if isinstance(video, InputImpl.VideoFromComponents):
        # as_trimmed on Create Video would encode the entire batch to memory first.
        parts = video.get_components()
        end = clip.start + clip.duration

        def window(rate):
            # A boundary such as (0.1 + 0.2) * 30 must end before frame 9.
            return slice(math.ceil(clip.start * rate - 1e-8), math.ceil(end * rate - 1e-8))

        frames = window(parts.frame_rate)
        audio = parts.audio
        if audio is not None:
            wave = audio["waveform"][..., window(audio["sample_rate"])]
            audio = dict(audio, waveform=wave) if wave.shape[-1] else None
        parts = replace(parts, images=parts.images[frames], audio=audio,
                        alpha=parts.alpha[frames] if parts.alpha is not None else None)
        return InputImpl.VideoFromComponents(parts, bit_depth=video.get_bit_depth(),
                                             color_space=video.get_color_space(),
                                             chroma_subsampling=video.get_chroma_subsampling())
    return video.as_trimmed(start_time=clip.start, duration=clip.duration, strict_duration=True)


def encode(video, clip, workdir, crf):
    import av

    path = os.path.join(workdir, "test.mp4")
    try:
        trimmed = _trim(video, clip)
        if trimmed is None or trimmed is video:
            raise ValueError("No separate clip returned.")
        trimmed.save_to(path, format=Types.VideoContainer.MP4, codec=Types.VideoCodec.H264, crf=crf)
    except (av.FFmpegError, OSError, EOFError, ValueError, RuntimeError, TypeError, AttributeError,
            IndexError, ArithmeticError):
        raise RuntimeError("Could not encode the test clip locally. Check the range, video and free space. "
                           "No video uploaded.") from None
    return path


def swaps_axes(media):
    """A quarter turn exchanges the stored width and height at playback."""
    stream = media.streams.video[0]
    side_data = getattr(stream.codec_context, "coded_side_data", None)
    if side_data is None:
        # Older PyAV exposes the display rotation only on a decoded frame.
        frame = next(media.decode(stream), None)
        return frame is not None and frame.rotation % 180 == 90
    matrix = side_data.get("display_matrix")
    if not matrix:
        return False
    # FFmpeg's display matrix is nine native-endian int32s. For 90° or 270°
    # the two axis vectors (a, b) and (c, d) both point along the other axis.
    if len(matrix) != 36:
        raise ValueError("Invalid video display matrix.")
    a, b, _, c, d = struct.unpack_from("=5i", matrix)
    return a == d == 0 and b != 0 and c != 0


def rotated_size(path):
    """Return the display dimensions if this MP4 needs a local rotation."""
    import av

    try:
        with open(path, "rb") as file, av.open(file, format="mov", options={"protocol_whitelist": "none"}) as media:
            if not swaps_axes(media):
                return None
            codec = media.streams.video[0].codec_context
            return codec.height, codec.width
    except (av.FFmpegError, OSError, EOFError, ValueError, IndexError, AttributeError):
        raise RuntimeError("Could not check the MP4 orientation. Check the input file. No video uploaded.") from None


def inspect(path, clip, source_fps):
    """Price the exact encoded file. Allow one frame for timestamp rounding at a cut."""
    import av

    try:
        with av.open(path, format="mov") as media:
            stream, = media.streams.video
            width, height = stream.codec_context.width, stream.codec_context.height
            fps = float(stream.average_rate or 0)
            if not math.isfinite(fps) or min(width, height, fps, stream.frames) <= 0 or swaps_axes(media):
                raise ValueError("Invalid converted video.")
            if not clip:
                return width, height, fps, stream.frames
            seconds = float(stream.duration * stream.time_base)
            tolerance = 1 / source_fps + 1e-6
            if (seconds <= 0 or abs(seconds - clip.duration) > tolerance
                    or abs(stream.frames / fps - clip.duration) > tolerance
                    or media.duration / av.time_base > clip.duration + tolerance):
                raise ValueError("Unexpected test clip duration.")
            return width, height, fps, stream.frames
    except (av.FFmpegError, OSError, EOFError, ValueError, TypeError, ArithmeticError):
        if not clip:
            raise RuntimeError("Could not verify the converted MP4 dimensions or timing. No video uploaded. "
                               "Try exporting the source in its intended orientation first.") from None
        raise RuntimeError("Could not verify the test clip duration. No video uploaded. "
                           "Try a different range or a constant frame rate source.") from None
