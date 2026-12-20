"""Audio options for Topaz video requests and local MP4 preparation."""
import asyncio
import os

import comfy.model_management

from . import video_upload
from .client import _interrupted

# Topaz requires a codec even for Copy. Preserve the original Copy/AAC pair.
OPTIONS = {
    "Copy": ("Copy", "AAC"),
    "Convert to AAC": ("Convert", "AAC"),
    "Convert to AC3": ("Convert", "AC3"),
    "Convert to PCM": ("Convert", "PCM"),
    "Remove": ("None", None),
}


class AudioError(ValueError):
    """Safe to display in the local preview."""


def fields(choice):
    if not isinstance(choice, str) or choice not in OPTIONS:
        raise AudioError("Choose Copy, an audio conversion or Remove in the audio menu.")
    transfer, codec = OPTIONS[choice]
    output = {"audioTransfer": transfer}
    if codec:
        output["audioCodec"] = codec
    return output


def tracks(streams):
    """An empty tuple means silence. Missing metadata must not imply silence."""
    result = []
    for stream in streams:
        # A decoder name such as mp3float isn't the format of the track.
        try:
            context = stream.codec_context
            name = getattr(getattr(context, "codec", None), "canonical_name", None) or context.name
        except (AttributeError, OSError, RuntimeError, ValueError):
            name = None
        if not name:
            result.append("Unknown")
        else:
            result.append("PCM" if name.startswith("pcm_") else name.upper())
    return tuple(result)


def label(audio):
    if audio is None:
        return "Unknown"
    if len(audio) > 1:
        return f"{len(audio)} tracks"
    return audio[0] if audio else "None"


def probe(path):
    import av

    try:
        with open(path, "rb") as file, av.open(file, format="mov", options={"protocol_whitelist": "none"}) as media:
            return tracks(media.streams.audio)
    except (av.FFmpegError, OSError, EOFError, ValueError, RuntimeError):
        return None


def expected(output, has_audio):
    if has_audio is False or output["audioTransfer"] == "None":
        return "None"
    return output["audioCodec"] if output["audioTransfer"] == "Convert" else "Copy"


def sync_warning(expected_audio, slowmo):
    if slowmo > 1 and expected_audio != "None":
        return "Slow motion changes the duration. Check audio sync or choose Remove."


def request_details(body, audio):
    output = body["output"]
    if output["audioTransfer"] == "None":
        return ["Audio: Remove before upload"]
    choice = "Copy" if output["audioTransfer"] == "Copy" else "Convert to " + output["audioCodec"]
    if audio == ():
        return [f"Audio: None (no input track for {choice})"]
    lines = [f"Audio: {choice} (input: {label(audio)})"]
    slowmo = next((f["slowmo"] for f in body["filters"] if "slowmo" in f), 1)
    warning = sync_warning(choice, slowmo)
    if warning:
        lines.append("WARNING " + warning)
    return lines


def saved_details(delivered, output=None, source=None):
    lines = [f"Saved audio: {label(delivered)}"]
    if output is None or delivered is None:
        return lines
    transfer = output["audioTransfer"]
    if transfer == "None" and delivered:
        lines.append("WARNING The saved video contains audio despite the Remove request.")
    elif transfer != "None" and source and not delivered:
        lines.append("WARNING The upload had audio but the saved video has no audio track.")
    elif transfer == "Convert" and any(codec not in (output["audioCodec"], "Unknown") for codec in delivered):
        lines.append(f"WARNING Topaz did not deliver the requested {output['audioCodec']} audio.")
    elif source and delivered and len(delivered) < len(source):
        lines.append("WARNING The saved video has fewer audio tracks than the upload.")
    elif (transfer == "Copy" and source and delivered and "Unknown" not in source and "Unknown" not in delivered
          and sorted(source) != sorted(delivered)):
        lines.append("WARNING The saved audio codecs differ from the upload.")
    return lines


async def remove(path, workdir):
    """Copy only video packets into a new MP4, never falling back to the input."""
    import av

    dest = os.path.join(workdir, "silent.mp4")
    try:
        with open(path, "rb") as file, av.open(file, format="mov", options={"protocol_whitelist": "none"}) as media:
            original = os.fstat(file.fileno())
            video = media.streams.video[0]
            with av.open(dest, "w", format="mp4") as silent:
                target = silent.add_stream_from_template(video, opaque=True)
                for i, packet in enumerate(media.demux(video)):
                    if i % 64 == 0:
                        await asyncio.sleep(0)
                        if _interrupted():
                            raise comfy.model_management.InterruptProcessingException("Stopped removing audio.")
                    if packet.dts is None:
                        continue
                    packet.stream = target
                    silent.mux(packet)
            video_upload.check_source(file, original)
            frame_count = video.frames
        with av.open(dest, format="mov") as check:
            if check.streams.audio or len(check.streams.video) != 1:
                raise ValueError("Invalid video-only MP4.")
            if frame_count and check.streams.video[0].frames != frame_count:
                raise ValueError("Video frame count changed.")
    except comfy.model_management.InterruptProcessingException:
        raise
    except (av.FFmpegError, OSError, EOFError, ValueError, RuntimeError, IndexError, TypeError, AttributeError):
        raise RuntimeError("Could not remove audio locally. No video uploaded. "
                           "Check the file and free space or supply a silent MP4.") from None
    return dest
