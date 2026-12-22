import asyncio
import logging
import math
import os
import re
import shutil
import tempfile
import time

import aiohttp

import comfy.model_management
import folder_paths
from comfy_api.latest import Input, InputImpl, Types, io, ui

from . import duplicates, history, live, metadata, video_audio, video_clips, video_jobs, video_upload
from .account import credit_balance
from .client import TopazHTTPError, _interruptible, _interrupted, _json, api_key, job_slot
from .dimensions import OutputSizeError, check_range, custom_size, size_inputs

API = "https://api.topazlabs.com/video"
AST2_MAX_FRAMES, AST2_MAX_FRAMES_WITH_PROMPT = 9000, 450

# Only explicit refusals of /accept release a saved ID. A timeout, conflict
# or failure after acceptance can still leave a billable job at Topaz.
_ACCEPT_REFUSALS = {
    400: "Check the video settings",
    401: "Check your API key",
    402: "Add credits",
    403: "Check your account permissions",
    404: "Check your Topaz account",
    429: "Wait for the rate limit to clear",
}

GENERATIVE = [
    ("Starlight 2.7", "sl-2.7", "sharpness_int"),
    ("Starlight Precise 2.6", "slp-2.6", "sharpness"),
    ("Starlight Precise 2.5", "slp-2.5", "plain"),
    ("Starlight Fast 3", "slf-3", "plain"),
    ("Starlight Fast 2", "slf-2", "plain"),
    ("Astra 2 (creative)", "ast-2", "astra2"),
    ("Astra 1 / Starlight Creative (deprecated)", "slc-1", "astra1"),
]
PRECISION = [
    ("Proteus", "prob-4"),
    ("Proteus Natural (2x only)", "pnat-1"),
    ("Rhea (up to 4x)", "rhea-1"),
    ("Iris Medium Quality (faces)", "iris-2"),
    ("Iris Low Quality (faces)", "iris-3"),
    ("Artemis High Quality", "ahq-12"),
    ("Artemis Medium Quality", "amq-13"),
    ("Artemis Low Quality", "alq-13"),
    ("Gaia High Quality", "ghq-5"),
    ("Gaia CG", "gcg-5"),
    ("Theia Fine Tune Detail", "thd-3"),
    ("Theia Fine Tune Fidelity", "thf-4"),
]
MODEL_IDS = {name: mid for name, mid, _ in GENERATIVE} | {name: mid for name, mid in PRECISION}
MODEL_NAMES = {mid: name for name, mid in MODEL_IDS.items()}
MODEL_KIND = {name: kind for name, _, kind in GENERATIVE} | {name: "precision" for name, _ in PRECISION}
NO_UPSCALE = "None (interpolation only)"
# Topaz rejects outputs above a model's documented cap only after the upload, so check before it.
MODEL_MAX_SIDE = {"sl-2.7": 4096}

PRECISION_FIELDS = [
    ("details", "details", -1.0, 1.0, 0.01, "Detail reconstruction."),
    ("compression", "compression", -1.0, 1.0, 0.01, "Compression artifact recovery."),
    ("noise", "noise", -1.0, 1.0, 0.01, "Noise reduction."),
    ("halo", "halo", -1.0, 1.0, 0.01, "Halo reduction."),
    ("preblur", "preblur", -1.0, 1.0, 0.01, "Anti-aliasing and deblur strength."),
    ("blur", "sharpen", -1.0, 1.0, 0.01, "Sharpening (Topaz's 'blur' field)."),
    ("recoverOriginalDetailValue", "recover_original_detail", 0.0, 1.0, 0.01, "Reintroduces source detail."),
    ("grain", "grain", 0.0, 0.1, 0.001, "Grain added after processing."),
    ("grainSize", "grain_size", 0.0, 5.0, 0.1, "Grain size."),
]

INTERPOLATION = {"Apollo": "apo-8", "Apollo Fast": "apf-2", "Chronos": "chr-2", "Chronos Fast": "chf-3", "Aion": "aion-1"}
# measured against the live API: Starlight / Astra requests accept only these interpolation models
GENERATIVE_INTERPOLATION = {"apo-8", "chr-2"}
GENERATIVE_IDS = {mid for _, mid, _ in GENERATIVE}
# Personal presets can use models outside the short list in the guide.
PRESET_INTERPOLATION = {
    name: ["off", *(key for key, mid in INTERPOLATION.items() if mid in GENERATIVE_INTERPOLATION)]
    for name, _, _ in GENERATIVE
}
PRESET_INTERPOLATION[NO_UPSCALE] = list(INTERPOLATION)

RESOLUTIONS = {"4K (2160p)": (2160, 3840), "1440p": (1440, 2560), "1080p": (1080, 1920), "2x source": 2.0,
               "source size": 1.0}

ENCODERS = {
    "H265 10-bit": ("H265", "Main10", "mp4"),
    "H265 8-bit": ("H265", "Main", "mp4"),
    "H264": ("H264", "High", "mp4"),
    "ProRes 422 HQ (mov)": ("ProRes", "422 HQ", "mov"),
    "AV1 10-bit": ("AV1", "10-bit", "mp4"),
}
ENCODER_MAX_SIDE = {"H264": 4096}
MAX_SIDE = 16384
# Only explicit pixel targets opt in to larger encodes. Keep the 8192 px
# safeguard on existing workflows. Limits are long edge, short edge.
LARGE_TARGETS = {"AV1": (16384, 8704), "ProRes": (16384, 16384)}


def _model_guide():
    # Keep the short list in task order, independent of the model menu and its default.
    choices = [
        ("prob-4", "Clean up everyday footage",
         "A lower-cost first try for noise and compression. Start with Auto."),
        ("iris-2", "Restore faces in soft footage",
         "For heavily compressed footage, try Iris Low Quality in the model menu."),
        ("gcg-5", "Upscale animation or computer graphics",
         "Keep outlines and edges clean in cartoons and rendered scenes."),
        ("sl-2.7", "Rebuild detail in damaged or AI video",
         f"Usually costs more than Proteus. Maximum output of {MODEL_MAX_SIDE['sl-2.7']} px per side."),
        ("slf-3", "Restore AI video faster",
         "Skip manual sharpening and prioritize speed. Topaz bills per output frame."),
        ("ast-2", "Reimagine details with a prompt",
         f"Raise creativity for bigger changes. Up to {AST2_MAX_FRAMES_WITH_PROMPT:,} frames with a prompt "
         f"or {AST2_MAX_FRAMES:,} without one."),
    ]

    def relative(goal, **values):
        # Reset the other sliders too, including values hidden under advanced inputs.
        sliders = {name: 0 for _, name, *_ in PRECISION_FIELDS}
        return dict(goal=goal, settings=dict(parameters="Relative", **(sliders | values)))

    presets = {
        "prob-4": [
            relative("Reduce noise in low light", noise=0.25, sharpen=-0.1),
            relative("Repair blocky online video", compression=0.35, noise=0.1, details=0.1),
        ],
        "iris-2": [relative("Bring out detail in soft faces", details=0.15, noise=0.1, sharpen=0.05)],
        "gcg-5": [relative("Clean up animated outlines", compression=0.15, halo=0.1)],
        "sl-2.7": [dict(goal="Soften Starlight sharpening", settings=dict(sharpness=2))],
    }
    guide = []
    for mid, goal, tip in choices:
        item = dict(model=MODEL_NAMES[mid], goal=goal, tip=tip, presets=presets.get(mid, []))
        if mid in GENERATIVE_IDS:
            item["allowed_interpolation"] = PRESET_INTERPOLATION[item["model"]]
        guide.append(item)
    guide.append(dict(model=NO_UPSCALE, goal="Change only the frame rate",
                      tip="Keep the source size. Set fps to the frame rate you want.", start_interpolation="Apollo"))
    return guide


def _model_options():
    sharp = lambda default, tip: io.Float.Input("sharpness", default=default, min=1.0, max=5.0, step=0.1, tooltip=tip)
    options = []
    for name, _, kind in GENERATIVE:
        if kind == "sharpness_int":
            inputs = [io.Int.Input("sharpness", default=4, min=1, max=5,
                                   tooltip="1 is softer and more natural, 5 is sharpest (the API default). 3 looks about "
                                           "like 1 on Precise 2.6, and 4 like its 3.")]
        elif kind == "sharpness":
            inputs = [sharp(3.0, "1.0 is softer and more natural, 5.0 is sharpest (the API default). Legacy model: "
                                 "Topaz replaced it with Starlight 2.7.")]
        elif kind == "astra2":
            inputs = [
                io.Float.Input("creativity", default=0.0, min=0.0, max=1.0, step=0.05, display_mode=io.NumberDisplay.slider,
                               tooltip="How far Astra 2 may reinvent detail. 0 stays closest to the source."),
                io.String.Input("prompt", multiline=True, default="",
                                tooltip="Optional descriptive scene prompt. With a prompt Astra 2 takes at most %d frames."
                                        % AST2_MAX_FRAMES_WITH_PROMPT),
                io.Float.Input("sharp", default=0.5, min=0.0, max=1.0, step=0.01, display_mode=io.NumberDisplay.slider,
                               tooltip="Pre-enhance sharpness: 0 Gaussian blur, 0.5 passthrough, 1 unsharp-mask sharpening."),
            ]
        elif kind == "astra1":
            inputs = [io.Combo.Input("creativity", options=["low", "middle", "high"], default="low",
                                     tooltip="Creative strength. Deprecated model, retired on or after 2027-01-01.")]
        else:
            inputs = []
        options.append(io.DynamicCombo.Option(name, inputs))
    for name, _ in PRECISION:
        inputs = [io.Combo.Input("parameters", options=["Auto", "Relative", "Manual"], default="Auto",
                                 tooltip="Auto: Topaz estimates every setting (the sliders are ignored). Relative: your "
                                         "values nudge its estimates. Manual: your values are used as they are.")]
        inputs += [io.Float.Input(ui_name, default=0.0, min=lo, max=hi, step=step, tooltip=tip, advanced=True)
                   for _, ui_name, lo, hi, step, tip in PRECISION_FIELDS]
        options.append(io.DynamicCombo.Option(name, inputs))
    options.append(io.DynamicCombo.Option(NO_UPSCALE, []))
    return options


def _interpolation_options():
    options = [io.DynamicCombo.Option("off", [])]
    for name in INTERPOLATION:
        options.append(io.DynamicCombo.Option(name, [
            io.Float.Input("fps", default=48.0, min=15.0, max=240.0, step=1.0, tooltip="Output frame rate."),
            io.Int.Input("slowmo", default=1, min=1, max=16, advanced=True,
                         tooltip="Slow-motion factor: 2 makes the clip twice as long. Above 1 costs more."),
            io.Boolean.Input("remove_duplicates", default=False, advanced=True,
                             tooltip="Detect and replace duplicate frames in the source."),
            io.Float.Input("duplicate_threshold", default=0.01, min=0.001, max=0.1, step=0.001, advanced=True,
                           tooltip="How alike two frames must be to count as a duplicate that interpolation replaces. "
                                   "Lower catches only near-identical frames."),
        ]))
    return options


def check_interpolation(name, choice):
    if (choice != "off" and MODEL_IDS.get(name) in GENERATIVE_IDS
            and INTERPOLATION[choice] not in GENERATIVE_INTERPOLATION):
        raise ValueError("Topaz pairs %s only with Apollo or Chronos interpolation, not %s." % (name, choice))


def build_filters(model, interpolation):
    # Send only the fields each model's page in Topaz's docs lists.
    filters = []
    name = model["model"]
    if name != NO_UPSCALE:
        flt = {"model": MODEL_IDS[name]}
        kind = MODEL_KIND[name]
        if kind == "sharpness_int":
            flt["sharpness"] = int(model["sharpness"])
        elif kind == "sharpness":
            flt["sharpness"] = round(float(model["sharpness"]), 2)
        elif kind == "astra2":
            flt.update(creativity=round(float(model["creativity"]), 3), sharp=round(float(model["sharp"]), 3))
            if (model.get("prompt") or "").strip():
                flt["prompt"] = model["prompt"].strip()
        elif kind == "astra1":
            flt.update(creativity=model["creativity"], isOptimizedMode=True)
        elif kind == "precision":
            flt["auto"] = model["parameters"]
            if model["parameters"] != "Auto":
                for field, ui_name, *_ in PRECISION_FIELDS:
                    flt[field] = round(float(model[ui_name]), 4)
        filters.append(flt)
    choice = interpolation["interpolation"]
    check_interpolation(name, choice)
    if choice != "off":
        flt = {"model": INTERPOLATION[choice], "fps": float(interpolation["fps"]), "slowmo": int(interpolation["slowmo"]),
               "duplicate": bool(interpolation["remove_duplicates"])}
        if flt["duplicate"]:
            flt["duplicateThreshold"] = float(interpolation["duplicate_threshold"])
        filters.append(flt)
    return filters


def target_size(width, height, resolution):
    spec = RESOLUTIONS[resolution]
    if isinstance(spec, float):
        w, h = width * spec, height * spec
    else:
        short, long_cap = spec
        ratio = width / height
        if width >= height:
            h, w = short, short * ratio
            if w > long_cap:
                w, h = long_cap, long_cap / ratio
        else:
            w, h = short, short / ratio
            if h > long_cap:
                h, w = long_cap, long_cap * ratio
    return int(round(w / 4)) * 4, int(round(h / 4)) * 4  # Topaz rounds output sizes to multiples of 4


def output_size(src_w, src_h, first_filter, resolution, venc, output_width=0, output_height=0):
    upscaling = first_filter not in INTERPOLATION.values()
    custom = custom_size(src_w, src_h, output_width, output_height, step=4)
    if custom and not upscaling:
        raise OutputSizeError("Interpolation alone keeps the source size. Set both output dimensions to 0 "
                              "or choose an upscale model.")
    out_w, out_h = custom or (target_size(src_w, src_h, resolution) if upscaling else (src_w, src_h))
    model_cap = MODEL_MAX_SIDE.get(first_filter)
    if model_cap and max(out_w, out_h) > model_cap:
        raise OutputSizeError(f"{MODEL_NAMES[first_filter]} outputs at most {model_cap} px per side. "
                              f"{out_w}×{out_h} is too large. Reduce the output size.")
    if custom and venc in LARGE_TARGETS:
        long, short = LARGE_TARGETS[venc]
        if max(out_w, out_h) > long or min(out_w, out_h) > short:
            raise OutputSizeError(f"{venc} supports up to {long}×{short} in either orientation. "
                                  f"{out_w}×{out_h} is too large.")
        return out_w, out_h
    encoder_cap = ENCODER_MAX_SIDE.get(venc, 8192)
    if max(out_w, out_h) > encoder_cap:
        advice = "Use H265, ProRes or AV1." if max(out_w, out_h) <= 8192 else "Reduce the output size."
        raise OutputSizeError(f"{venc} output is limited to {encoder_cap} px per side. "
                              f"{out_w}×{out_h} is too large. {advice}")
    return out_w, out_h


def aspect_warning(src_w, src_h, out_w, out_h):
    # Ignore up to two pixels of rounding on the inferred side.
    if abs(src_w * out_h - src_h * out_w) > 2 * max(src_w, src_h):
        return "The target aspect ratio differs. Topaz may fit the video inside it and deliver a smaller size."


def build_request(video_meta, filters, resolution, encoder, compression, output_width=0, output_height=0, audio="Copy"):
    src_w, src_h, fps, frames, size = video_meta
    video_upload.check_size(size)
    num = lambda x: int(x) if float(x).is_integer() else float(x)
    fps = num(fps)
    for f in filters:
        if "fps" in f:
            f["fps"] = num(f["fps"])
    interp = next((f for f in filters if f["model"] in INTERPOLATION.values()), None)
    out_fps = interp["fps"] if interp else fps
    venc, vprof, container = ENCODERS[encoder]
    out_w, out_h = output_size(src_w, src_h, filters[0]["model"], resolution, venc, output_width, output_height)
    output = {"resolution": {"width": out_w, "height": out_h}, "frameRate": out_fps, **video_audio.fields(audio),
              "videoEncoder": venc, "videoProfile": vprof, "container": container}
    if venc != "ProRes":
        output["dynamicCompressionLevel"] = compression
    body = {"source": {"container": "mp4", "size": size, "duration": max(1, math.ceil(frames / fps)),
                       "frameCount": frames, "frameRate": fps, "resolution": {"width": src_w, "height": src_h}},
            "filters": filters, "output": output}
    return body, (out_w, out_h, out_fps, container)


def check_frames(model_id, frames, prompted):
    if model_id == "ast-2":
        limit = AST2_MAX_FRAMES_WITH_PROMPT if prompted else AST2_MAX_FRAMES
        if frames > limit:
            raise ValueError("Astra 2%s takes at most %d frames; this video has %d."
                             % (" with a prompt" if prompted else "", limit, frames))


def video_info(video, model, interpolation, clip=None):
    filters = build_filters(model, interpolation)
    if not filters:
        raise ValueError("Nothing to do: choose a model or turn on interpolation.")
    w, h = video.get_dimensions()
    fps = float(video.get_frame_rate())
    if clip:
        offset = video.get_active_trim_window()[0] if isinstance(video, InputImpl.VideoFromFile) else 0
        clip, frames = clip.aligned(video.get_duration(), fps, offset)
    else:
        frames = video.get_frame_count()
    if not math.isfinite(fps) or min(w, h, fps, frames) <= 0:
        raise ValueError("Cannot read the video's dimensions, frame rate or frame count.")
    check_frames(filters[0]["model"], frames, "prompt" in filters[0])
    return (w, h, fps, frames), filters, clip


def credit_range(response):
    """Topaz returns [lower, upper]. Never treat a malformed quote as a free job."""
    estimates = response.get("estimates") if isinstance(response, dict) else None
    cost = estimates.get("cost") if isinstance(estimates, dict) else None
    if (isinstance(cost, list) and len(cost) == 2 and all(type(n) is int for n in cost)
            and 0 <= cost[0] <= cost[1]):
        return tuple(cost)
    return None


def credit_text(cost):
    if cost is None:
        return "unavailable"
    low, high = cost
    if low == high:
        return f"{low} credit" if low == 1 else f"{low} credits"
    return f"{low}–{high} credits"


def check_limit(max_credits):
    if type(max_credits) is not int or max_credits < 0:
        raise ValueError("max_credits must be a nonnegative integer.")


def check_prefix(prefix):
    """ComfyUI only reports an unusable prefix when saving, after a paid render."""
    output = folder_paths.get_output_directory()
    # Windows reads "a:b" as a hidden stream of the file "a", so saving there appears to work.
    if os.name == "nt" and re.search(r'[<>:"|?*]', os.path.splitdrive(prefix)[1]):
        raise ValueError('filename_prefix can\'t contain < > : " | ? or * on Windows. '
                         "For a date, use %year%-%month%-%day%.")
    folder = os.path.join(output, os.path.dirname(os.path.normpath(prefix)))
    if not folder_paths.is_within_directory(output, folder):
        raise ValueError("filename_prefix must stay inside ComfyUI's output folder, such as video/topaz.")


def fill_prefix(prefix, model):
    """Add the model to a file name. ComfyUI fills in the date and size itself."""
    name = re.sub(r"[^A-Za-z0-9.]+", "-", model or "").strip("-.") or "topaz"
    return prefix.replace("%model%", name)


def limit_warning(cost, max_credits):
    if cost is None:
        return "Topaz did not return a valid credit estimate."
    if max_credits and cost[1] > max_credits:
        return f"Topaz estimate of {credit_text(cost)} exceeds max_credits ({max_credits})."
    return None


def output_timing(duration, fps, slowmo):
    seconds = duration * slowmo
    return seconds, round(seconds * fps)


def requested_timing(body):
    src = body["source"]
    slowmo = next((f["slowmo"] for f in body["filters"] if "slowmo" in f), 1)
    return output_timing(src["frameCount"] / src["frameRate"], body["output"]["frameRate"], slowmo)


async def estimate_report(session, body, max_credits, *, include_input=False, source_audio=None):
    # This path can create an estimate, never accept a request or transfer media.
    created = await _json(session, "POST", API + "/", json=body)
    cost = credit_range(created)
    src, out = body["source"], body["output"]
    duration, frames = requested_timing(body)
    size = out["resolution"]
    lines = [f"Topaz estimate: {credit_text(cost)}"]
    if limit_warning(cost, max_credits):
        lines.append(f"WARNING Over max_credits ({max_credits})." if cost else "WARNING No valid quote returned.")
    if cost:
        try:
            available = (await credit_balance(session))["available_credits"]
        except (RuntimeError, ValueError, aiohttp.ClientError, asyncio.TimeoutError):
            lines.append("Could not check the available credit balance.")
        else:
            if available < cost[1]:
                lines.append("WARNING Upper estimate exceeds available credits.")
    if include_input:
        dims = src["resolution"]
        upload = f"{src['size'] / 1e6:.2f} MB" if src["size"] >= 1e6 else f"{src['size']:,} bytes"
        lines.append(f"Input: {dims['width']}×{dims['height']} @ {src['frameRate']:g} fps, {src['frameCount']} frames, "
                     f"{src['frameCount'] / src['frameRate']:.2f} s, {upload} prepared for upload")
    lines.extend([
        f"Expected: {size['width']}×{size['height']} @ {out['frameRate']:g} fps, ~{frames} frames, {duration:.2f} s",
        *video_audio.request_details(body, source_audio),
        "No video uploaded or credits reserved.",
    ])
    source = src["resolution"]
    notice = aspect_warning(source["width"], source["height"], size["width"], size["height"])
    if notice:
        lines.append("WARNING " + notice)
    return "\n".join(lines), cost


def _api_session(key):
    headers = {"X-API-Key": key, "accept": "application/json"}
    timeout = aiohttp.ClientTimeout(total=None, sock_connect=60, sock_read=600)
    return aiohttp.ClientSession(headers=headers, timeout=timeout, trust_env=True)


async def _finish(session, rid, workdir, filename_prefix, *, entry, started, plan, details=None, quote=None, max_credits=0,
                  expected_size=None, output=None, source_audio=None, reused=False):
    path = os.path.join(workdir, "result")
    retrieving = details is None
    recovering = retrieving or reused
    try:
        status = await video_jobs.receive(session, API, rid, path, recovering=recovering, entry=entry)
    except video_jobs.JobFailed as exc:
        if retrieving:
            raise
        raise video_jobs.JobFailed(f"{exc} Queue again with the same render_version for a new quote and render.") from None
    except RuntimeError as exc:
        if reused:
            raise RuntimeError(f"Found a matching video job. No new render submitted. {exc} "
                               "Choose an unused render_version under advanced inputs only if you want a new paid job.") from None
        raise
    try:
        delivered = video_jobs.media_info(path)
        width, height, container = delivered["width"], delivered["height"], delivered["container"]
        full_dir, name, counter, subfolder, _ = folder_paths.get_save_image_path(
            fill_prefix(filename_prefix, plan["model"]), folder_paths.get_output_directory(), width, height)
        filename = f"{name}_{counter:05d}_.{container}"
        final = os.path.join(full_dir, filename)
        shutil.move(path, final)
    except Exception:
        raise RuntimeError("Could not read or save the video. Check the output folder and free space. "
                           f"Use Retrieve Video with request {rid} to download it again.") from None

    await entry.update("complete", size=(width, height), filename=filename)
    if details is None:
        details = [f"Retrieved {width}×{height} {container.upper()} from an existing job. No new render submitted."]
    elif reused:
        details.insert(0, "Reused a matching video job. No new render submitted. The estimate is for the original job.")
    if expected_size and expected_size != (width, height):
        details.append(f"WARNING Requested {expected_size[0]}×{expected_size[1]}, received {width}×{height}.")
    details.extend(video_audio.saved_details(delivered["audio_codecs"], output, source_audio))
    cost = credit_range(status) or quote
    report = "\n".join([
        *details,
        "Topaz credit estimate: " + credit_text(cost),
        *([f"Initial estimate: {credit_text(quote)}"] if not recovering and quote and cost != quote else []),
        *([f"WARNING Updated estimate exceeds max_credits ({max_credits}). Check Topaz for actual charges."]
          if max_credits and cost and cost[1] > max_credits else []),
        f"request {rid}",
        os.path.join(subfolder, filename),
    ])
    logging.info("Topaz request %s saved as %s", rid, filename)
    result = ui.SavedResult(filename, subfolder, io.FolderType.output)
    data = metadata.document("video", "retrieve" if retrieving else "upscale", started, **plan,
                             items=[dict(id=rid, model=plan["model"], reused=recovering)],
                             output=dict(delivered, filename=os.path.basename(filename)),
                             estimate=cost, initial=None if recovering else quote)
    return io.NodeOutput(InputImpl.VideoFromFile(final), report, data,
                         ui={**ui.PreviewVideo([result]).as_dict(), "text": (report,)})


_HISTORY_FIELDS = {"sharpness_int": ("sharpness",), "sharpness": ("sharpness",), "astra2": ("creativity", "sharp"),
                   "astra1": ("creativity",), "precision": ("parameters",)}


def history_settings(model, resolution, interpolation, encoder, compression, audio, output_width=0, output_height=0,
                     clip=None, crf=None):
    """The choices as named on the node. Note that a prompt was used, without its text."""
    name = model["model"]
    kind = MODEL_KIND.get(name)
    values = {field: model[field] for field in _HISTORY_FIELDS.get(kind, ())}
    if kind == "precision" and model["parameters"] != "Auto":
        # Auto ignores the sliders. Otherwise a slider at 0 does nothing.
        values.update({ui: model[ui] for _, ui, *_ in PRECISION_FIELDS if model[ui]})
    size = {k: v for k, v in (("output_width", output_width), ("output_height", output_height)) if v}
    if name != NO_UPSCALE:
        values.update(size or {"resolution": resolution})
    if interpolation["interpolation"] != "off":
        values.update(interpolation=interpolation["interpolation"], fps=interpolation["fps"])
        if interpolation["slowmo"] != 1:
            values["slowmo"] = interpolation["slowmo"]
        if interpolation["remove_duplicates"]:
            values["duplicate_threshold"] = interpolation["duplicate_threshold"]
    values["encoder"] = encoder
    if ENCODERS[encoder][0] != "ProRes":
        # Precision models also have a compression slider.
        values["file_compression"] = compression
    values["audio"] = audio
    if clip:
        values.update(clip_start_seconds=clip.start, clip_duration_seconds=clip.duration)
    if crf is not None:
        values["upload_crf"] = crf
    if kind == "astra2" and (model.get("prompt") or "").strip():
        values["prompted"] = True
    return {k: round(v, 4) if type(v) is float else v for k, v in values.items()}


async def _save_quote(key, rid, model, size, quote, token, settings):
    """Persist the recovery ID before sending the billable request."""
    save = asyncio.create_task(history.record(key, "video", rid, model, size, quote, fingerprint=token,
                                              settings=settings))
    try:
        entry = await asyncio.shield(save)
    except asyncio.CancelledError:
        # Canceling the prompt cannot stop SQLite's worker thread. Wait for
        # the insert before removing the quote, or it could reappear later.
        entry = await save
        await entry.discard_quote()
        raise
    if history.enabled() and not entry.scope:
        raise RuntimeError("Could not save the Topaz request ID for duplicate protection. "
                           "Check the ComfyUI user directory. No job was accepted.")
    return entry


class TopazVideoUpscale(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="TopazAPIVideoUpscale",
            display_name="Topaz API: Video Upscale (own key)",
            search_aliases=["topaz", "upscale", "test render", "test clip", "super resolution", "starlight", "astra",
                            "proteus", "iris", "gaia", "restore faces", "frame interpolation", "slow motion", "remove audio", "mute"],
            category="Topaz API/Video",
            description="Enhance or interpolate video in Topaz's cloud. Connect Load Video for a local preview "
                        "of input and output dimensions and timing. Choose Test clip to render a short section. "
                        "Use Estimate credits for a full MP4, "
                        "or enable estimate_only to get a quote for any VIDEO input. Matching jobs are reused. "
                        "Choose a new render_version for another paid render. Paid runs check max_credits "
                        "before upload and save Topaz's file without re-encoding it. The key comes from "
                        "TOPAZ_API_KEY or <user dir>/topaz_api_key.txt.",
            inputs=[
                io.Video.Input("video", tooltip="The shot to upscale, e.g. from Create Video."),
                io.DynamicCombo.Input("model", options=_model_options(),
                                      tooltip="Try Proteus for cleanup, Iris for faces or Gaia CG for animation. "
                                              "Starlight and Astra can rebuild detail and are billed per output frame. "
                                              "Use Help me choose a model for recommendations or to save your own presets.",
                                      extra_dict={"topaz_guide": _model_guide(),
                                                  "topaz_preset_interpolation": PRESET_INTERPOLATION}),
                io.Combo.Input("resolution", options=list(RESOLUTIONS), default="4K (2160p)",
                               tooltip="Used when both output dimensions are 0. 4K/1440p/1080p set the short edge "
                                       "(long edge capped at the 16:9 width). Ignored for interpolation only."),
                io.DynamicCombo.Input("interpolation", options=_interpolation_options(),
                                      tooltip="Optional frame interpolation after the upscale, e.g. 24 -> 48 or 60 fps. With a Starlight or Astra "
                                              "model only Apollo and Chronos are accepted."),
                io.Combo.Input("encoder", options=list(ENCODERS), default="H265 10-bit",
                               tooltip="Topaz's output encoding. H264 is limited to 4096 px per side."),
                io.Combo.Input("compression", options=["Low", "Mid", "High"], default="Low",
                               tooltip="dynamicCompressionLevel for H265/H264/AV1. Low = largest file, best quality."),
                io.String.Input("filename_prefix", default="video/topaz",
                                tooltip="Path under ComfyUI's output folder; a counter and the extension are added. "
                                        "Accepts %model%, %year%, %month%, %day%, %width% and %height%."),
                io.Int.Input("upload_crf", default=10, min=0, max=30, advanced=True,
                             tooltip="H.264 quality when encoding test clips, rotated or edited videos, or non-MP4 inputs "
                                     "(lower is better; 10 is visually lossless)."),
                io.Int.Input("max_credits", default=0, min=0, max=1_000_000, optional=True,
                             tooltip="Stop before reserving credits or uploading if the upper estimate exceeds this "
                                     "per-video limit or is unavailable. 0 disables the check. Final billing may vary."),
                io.Boolean.Input("estimate_only", default=False, optional=True, label_on="yes (estimate)", label_off="no (paid)",
                                 tooltip="On: run this node for a quote only. Sends video metadata, settings and any "
                                         "prompt to Topaz. Returns a report and blocks the video output. Other nodes can still run."),
                *size_inputs(MAX_SIDE, video=True),
                io.Combo.Input("audio", options=list(video_audio.OPTIONS), default="Copy", optional=True,
                               tooltip="Copy keeps the upload's audio. Convert asks Topaz to change the codec. "
                                       "Remove strips audio locally before upload. For slow motion, check sync "
                                       "or add retimed audio afterwards."),
                duplicates.version_input(),
                video_clips.range_input(),
            ],
            outputs=[io.Video.Output(display_name="video"),
                     io.String.Output(display_name="report", tooltip="The node's report as text (it also shows on the node after a run)."),
                     metadata.socket()],
            # Otherwise ComfyUI drops unknown DynamicCombo values before we can reject an invalid test range.
            accept_all_inputs=True, is_output_node=True,
        )

    @classmethod
    def fingerprint_inputs(cls, estimate_only=False, **kwargs):
        # Refresh explicit quotes without forcing a second paid run on cache hits.
        return float("nan") if estimate_only else None

    @classmethod
    def validate_inputs(cls, model=None, interpolation=None, encoder=None, filename_prefix=None, max_credits=0,
                        output_width=0, output_height=0, estimate_only=False):
        """Fail when the workflow is queued, before any upstream node runs. Connected values are None.
        Raise instead of returning text, which ComfyUI would repeat for every input named here."""
        check_range(MAX_SIDE, output_width, output_height)
        if max_credits is not None:
            check_limit(max_credits)
        name = model and model.get("model")
        choice = interpolation and interpolation.get("interpolation")
        if encoder is not None and encoder not in ENCODERS:
            raise ValueError("Choose an encoder from the menu.")
        if name and choice:
            check_interpolation(name, choice)
            first = MODEL_IDS.get(name) or INTERPOLATION.get(choice)
            if not first:
                raise ValueError("Nothing to do: choose a model or turn on interpolation.")
            if None not in (encoder, output_width, output_height) and (output_width or output_height):
                custom_size(1, 1, output_width, output_height, step=4)
                if first in INTERPOLATION.values() or (output_width and output_height):
                    output_size(output_width, output_height, first, None, ENCODERS[encoder][0], output_width, output_height)
        if filename_prefix is not None and estimate_only is False:
            check_prefix(filename_prefix)
        api_key()
        return True

    @classmethod
    @live.tracked
    async def execute(cls, video: Input.Video, model, resolution, interpolation, encoder, compression, filename_prefix,
                      upload_crf=10, max_credits=0, estimate_only=False, output_width=0, output_height=0,
                      audio="Copy", render_version=0, **range_inputs) -> io.NodeOutput:
        started = time.monotonic()
        duplicates.check_version(render_version)
        check_limit(max_credits)
        video_audio.fields(audio)
        if type(estimate_only) is not bool:
            raise ValueError("estimate_only must be a boolean.")
        if not estimate_only:
            check_prefix(filename_prefix)
        clip = video_clips.selection(range_inputs)
        (src_w, src_h, fps, frames), filters, aligned = video_info(video, model, interpolation, clip)
        # Reject invalid targets before encoding. A quarter turn can change an
        # inferred side, so build_request checks the actual orientation again.
        target = (filters[0]["model"], resolution, ENCODERS[encoder][0], output_width, output_height)
        try:
            output_size(src_w, src_h, *target)
        except OutputSizeError as exc:
            if bool(output_width) == bool(output_height):
                raise
            try:
                output_size(src_h, src_w, *target)
            except OutputSizeError:
                raise exc from None
        key = api_key()

        with tempfile.TemporaryDirectory(prefix="topaz_", dir=folder_paths.get_temp_directory(),
                                         ignore_cleanup_errors=True) as workdir:
            if clip:
                live.step("Preparing the test clip in ComfyUI")
                src_path = await asyncio.to_thread(video_clips.encode, video, aligned, workdir, upload_crf)
                converted = True
            else:
                src_path, converted = await asyncio.to_thread(cls._upload_file, video, workdir, upload_crf)
            if audio == "Remove":
                live.step("Removing the audio in ComfyUI")
                src_path = await video_audio.remove(src_path, workdir)
            if converted:
                src_w, src_h, fps, frames = await asyncio.to_thread(video_clips.inspect, src_path, aligned, fps)
                check_frames(filters[0]["model"], frames, "prompt" in filters[0])
                if _interrupted():
                    raise comfy.model_management.InterruptProcessingException("Stopped after preparing the video.")
            original = os.stat(src_path)
            body, (out_w, out_h, out_fps, _) = build_request(
                (src_w, src_h, fps, frames, original.st_size), filters, resolution, encoder, compression,
                output_width, output_height, audio)
            source_audio = () if audio == "Remove" else video_audio.probe(src_path)
            names = [model["model"]] if model["model"] != NO_UPSCALE else []
            if interpolation["interpolation"] != "off":
                names.append(interpolation["interpolation"])
            plan = metadata.video_plan(body, " + ".join(names), source_audio, *requested_timing(body))
            if clip:
                plan["settings"]["test_clip"] = dict(start_seconds=clip.start, duration_seconds=clip.duration)
                clip_label = (f"Test clip: {clip.start:.9g} s to {clip.start + clip.duration:.9g} s of the input\n"
                              f"Prepared clip: {frames / fps:.6g} s at {fps:g} fps")
                filename_prefix += "_test"
            async with _api_session(key) as s:
                if estimate_only:
                    live.step("Getting a quote")
                    from comfy_execution.graph import ExecutionBlocker
                    report, cost = await estimate_report(s, body, max_credits, include_input=True, source_audio=source_audio)
                    if clip:
                        report = f"{clip_label}\n{report}"
                    data = metadata.document("video", "estimate", started, **plan, items=[], output=None, estimate=cost)
                    return io.NodeOutput(ExecutionBlocker(None), report, data, ui={"text": (report,)})

                details = [
                    *([clip_label] if clip else []),
                    " + ".join("%s %s" % (f["model"], {k: v for k, v in f.items() if k != "model"} or "") for f in filters),
                    "%dx%d @ %g fps -> %dx%d @ %g fps, %d source frames, %s" % (
                        src_w, src_h, fps, out_w, out_h, out_fps, frames, encoder),
                    *video_audio.request_details(body, source_audio),
                ]

                def check():
                    if _interrupted():
                        raise comfy.model_management.InterruptProcessingException("Stopped before submitting the video.")

                live.step("Checking for a matching job")
                token = await duplicates.video_fingerprint(key, render_version, body, src_path, original, check)
                async with job_slot("video", check), duplicates.claim(key, "video", token, check) as job:
                    reused = bool(job.id)
                    if reused:
                        rid = video_jobs.request_id(job.id)
                        logging.info("Reusing matching Topaz request %s.", rid)
                        video_jobs.announce(rid, out_w, out_h, reused=True)
                        entry = await history.record(key, "video", rid, new=False)
                    else:
                        # Only this request's own quote can authorize its paid acceptance.
                        live.step("Getting a quote")
                        created = await _json(s, "POST", API + "/", json=body)
                        quote = credit_range(created)
                        warning = limit_warning(quote, max_credits)
                        if max_credits and warning:
                            raise ValueError(f"{warning} No credits reserved or video uploaded.")
                        check()
                        try:
                            rid = video_jobs.request_id(created.get("requestId") if isinstance(created, dict) else None)
                        except ValueError:
                            raise RuntimeError("Topaz returned an invalid request ID. No job was accepted.") from None
                        logging.info("Topaz request %s: %dx%d@%g -> %dx%d@%g, %d frames, estimate %s",
                                     rid, src_w, src_h, fps, out_w, out_h, out_fps, frames, credit_text(quote))
                        chosen = history_settings(model, resolution, interpolation, encoder, compression, audio,
                                                  output_width, output_height, clip, upload_crf if converted else None)
                        entry = await _save_quote(key, rid, plan["model"], (out_w, out_h), quote, token, chosen)
                        job.remember(rid, quote)
                        await cls._submit(s, rid, src_path, original, entry, job=job, size=(out_w, out_h))
                    try:
                        return await _finish(s, rid, workdir, filename_prefix, entry=entry, started=started, plan=plan,
                                             details=details, quote=job.estimate, reused=reused,
                                             max_credits=0 if reused else max_credits, expected_size=(out_w, out_h),
                                             output=body["output"], source_audio=source_audio)
                    except video_jobs.JobFailed:
                        job.id = ""
                        raise

    @staticmethod
    async def _submit(session, rid, src_path, original, entry=None, *, job=None, size=None):
        canceled = video_jobs.cancellation_event(rid)

        def check():
            if canceled.is_set():
                raise comfy.model_management.InterruptProcessingException(
                    f"Topaz accepted cancellation of request {rid}. Stopped uploading.")
            if _interrupted():
                if stage == "preparation":
                    raise comfy.model_management.InterruptProcessingException("Stopped before accepting the video.")
                raise comfy.model_management.InterruptProcessingException(
                    f"Stopped uploading Topaz request {rid}. Check the request in Topaz before submitting again.")

        stage = "preparation"
        try:
            with open(src_path, "rb") as source:
                video_upload.check_source(source, original)
                check()
                stage = "acceptance"
                accepted = await _json(session, "PATCH", f"{API}/{rid}/accept", retry_429=False)
                stage = "upload"
                if size:
                    video_jobs.announce(rid, *size)
                if entry:
                    await entry.update("accepted")
                results = await _interruptible(
                    video_upload.upload(source, original, accepted.get("urls"), rid, check), check)
            check()
            stage = "upload confirmation"
            await _json(session, "PATCH", f"{API}/{rid}/complete-upload/",
                        json={"uploadResults": results})
            if entry:
                await entry.update("submitted")
        except (comfy.model_management.InterruptProcessingException, asyncio.CancelledError):
            if stage != "preparation":
                logging.warning("Stopped during %s. Check Topaz request %s before submitting again.", stage, rid)
            raise
        except video_upload.UploadError as exc:
            if stage == "preparation":
                raise RuntimeError(f"{exc} No job was accepted.") from None
            raise RuntimeError(f"{exc} Check request {rid} in Topaz before submitting again.") from None
        except (RuntimeError, aiohttp.ClientError, asyncio.TimeoutError, ValueError, OSError, AttributeError, TypeError) as exc:
            if stage == "preparation":
                raise RuntimeError("Could not open the prepared video. No job was accepted.") from None
            if stage == "acceptance" and isinstance(exc, TopazHTTPError) and exc.status in _ACCEPT_REFUSALS:
                stage = "rejected"
                raise RuntimeError(f"Topaz refused video request {rid} (HTTP {exc.status}). "
                                   f"{_ACCEPT_REFUSALS[exc.status]} and queue again with the same render_version "
                                   "for a fresh quote.") from None
            code = f" (HTTP {exc.status})" if isinstance(exc, TopazHTTPError) else ""
            raise RuntimeError(f"Topaz {stage} could not be confirmed{code}. Check request {rid} in Topaz. "
                               "If processing started, use Retrieve Video. Resubmitting may charge twice.") from None
        finally:
            if stage in ("preparation", "rejected"):
                if job:
                    job.id = ""
                if entry:
                    await entry.discard_quote()

    @staticmethod
    def _upload_file(video, workdir, crf):
        if (isinstance(video, InputImpl.VideoFromFile) and not any(video.get_active_trim_window())
                and video.get_active_crop_rect() is None):
            src = video.get_stream_source()
            if isinstance(src, str) and src.lower().endswith(".mp4") and os.path.isfile(src):
                # Apply quarter turns locally so full renders and test clips use
                # the same physical orientation regardless of the remote decoder.
                if not video_clips.rotated_size(src):
                    return src, False
        live.step("Converting the video in ComfyUI")
        path = os.path.join(workdir, "source.mp4")
        video.save_to(path, format=Types.VideoContainer.MP4, codec=Types.VideoCodec.H264, crf=crf)
        return path, True


class TopazRetrieveVideo(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="TopazAPIRetrieveVideo",
            display_name="Topaz API: Retrieve Video (own key)",
            search_aliases=["topaz", "recover", "resume", "download", "request ID"],
            category="Topaz API/Video",
            description="Wait for an existing Topaz request or download a finished video. Uses the configured API "
                        "key. Never starts a render or uploads a clip. Run in a separate workflow to avoid rerunning paid nodes.",
            inputs=[
                io.String.Input("request_id", default="", tooltip="Paste the Topaz video request ID from the node "
                                "or ComfyUI log, or select a recent request from this browser."),
                io.String.Input("filename_prefix", default="video/topaz",
                                tooltip="Path under ComfyUI's output folder. A counter and extension are added. "
                                        "Accepts %model%, %year%, %month%, %day%, %width% and %height%."),
            ],
            outputs=[io.Video.Output(display_name="video"), io.String.Output(display_name="report"), metadata.socket()],
            is_output_node=True,
        )

    @classmethod
    @live.tracked
    async def execute(cls, request_id, filename_prefix="video/topaz") -> io.NodeOutput:
        started = time.monotonic()
        rid = video_jobs.request_id(request_id)
        check_prefix(filename_prefix)
        logging.info("Retrieving Topaz request %s", rid)
        key = api_key()
        entry = await history.record(key, "video", rid, new=False)
        original = (await history.originals(key, "video", {rid})).get(rid, {})
        plan = dict(model=original.get("model"))
        if original.get("width") and original.get("height"):
            plan["requested"] = dict(width=original["width"], height=original["height"])
        estimate = (original["low"], original["high"]) if original.get("low") is not None else None
        async with _api_session(key) as session:
            with tempfile.TemporaryDirectory(prefix="topaz_", dir=folder_paths.get_temp_directory(),
                                             ignore_cleanup_errors=True) as workdir:
                return await _finish(session, rid, workdir, filename_prefix, entry=entry, started=started,
                                     plan=plan, quote=estimate)


NODES = [TopazVideoUpscale, TopazRetrieveVideo]
