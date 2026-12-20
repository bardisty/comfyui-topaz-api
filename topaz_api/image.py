import asyncio
import hashlib
import json
import logging
import re
import threading
import time
from collections import OrderedDict
from contextlib import asynccontextmanager
from dataclasses import dataclass
from io import BytesIO
from urllib.parse import urljoin

import aiohttp
import numpy as np
from PIL import Image

import comfy.model_management
import comfy.utils
from comfy_api.latest import io

from . import history
from .client import TopazHTTPError, _https, _interruptible, _interrupted, _json, api_key
from .dimensions import custom_size, size_inputs
from .transparency import apply_alpha, fill_hidden, source_alpha

API = "https://api.topazlabs.com/image/v1"
# Allow for queueing in addition to Topaz's processing limits (up to ~90 minutes).
TIMEOUT_SECONDS = 3 * 3600
# Per-model rates from developer.topazlabs.com/image-models/upscaling-and-enhancement.
MP_PER_CREDIT = {"Standard 2": 24, "Wonder 4": 8, "Bloom 2": 2}
MODEL_GUIDE = [
    dict(model="Standard 2", goal="Enlarge a photo or graphic",
         tip="Keep the original detail. Adjust sharpening, noise and compression separately."),
    dict(model="Wonder 4", goal="Restore an old or blurry photo",
         tip="Let the model handle the repairs. Check faces and fine details for changes."),
    dict(model="Bloom 2", goal="Add texture to artwork",
         tip="Bloom can invent detail. Try low creativity first and add a prompt if needed."),
]
MAX_SIDE = 32_000
# Pillow refuses to open images above twice its decompression bomb warning threshold.
MAX_PIXELS = min(256_000_000, 2 * (Image.MAX_IMAGE_PIXELS or 256_000_000))


@dataclass
class _Job:
    pid: str = ""
    created: float = 0


# Re-fetch paid results after a partial failure or a Comfy cache miss. Keep no
# pixels, credentials, prompts or signed links. Topaz retains results for 7 days.
_recent = OrderedDict()
_active = set()
_lock = threading.Lock()


@asynccontextmanager
async def _claim(key, fields, index, data):
    # Include position so repeated frames in one batch remain independent jobs.
    digest = hashlib.sha256(key.encode()).digest()
    fingerprint = hashlib.sha256(digest + json.dumps([fields, index], sort_keys=True).encode())
    fingerprint.update(data)
    token = fingerprint.digest()
    waited = False
    while True:
        _check_interrupt()
        with _lock:
            if token not in _active:
                job = _recent.pop(token, None)
                if job is None or time.time() - job.created >= 6 * 86400:
                    if waited:
                        raise RuntimeError("An identical submission ended without a reusable ID. Check Topaz before retrying.")
                    job = _Job()
                _active.add(token)
                break
        # Never submit automatically after another prompt's ambiguous failure.
        waited = True
        await asyncio.sleep(0.5)
    reused = bool(job.pid)
    try:
        yield job
    except TopazHTTPError as exc:
        # A newly accepted job may not yet be visible to the status endpoint.
        # Preserve its ID for recovery instead of encouraging a second POST.
        if reused and job.pid and exc.status in (404, 410):
            pid, job.pid = job.pid, ""
            raise RuntimeError(f"Topaz no longer has job {pid}. A new run may charge again.") from None
        raise
    finally:
        with _lock:
            _active.remove(token)
            if job.pid:
                _recent[token] = job
                if len(_recent) > 4096:
                    _recent.popitem(last=False)


def plan_batch(shape, model, scale, max_credits, output_width=0, output_height=0):
    if len(shape) != 4 or shape[3] not in (3, 4) or min(shape) < 1:
        raise ValueError("Topaz requires a nonempty RGB or RGBA image batch (B, H, W, 3 or 4).")
    if model not in MP_PER_CREDIT or type(scale) is not int or not 1 <= scale <= 6:
        raise ValueError("Choose a supported Topaz image model and an integer scale from 1 to 6.")
    if type(max_credits) is not int or max_credits < 0:
        raise ValueError("max_credits must be a nonnegative integer.")
    batch, h, w, _ = shape
    width, height = custom_size(w, h, output_width, output_height) or (w * scale, h * scale)
    pixels = width * height
    # Another extension may lower Pillow's limit after our schema was registered.
    limit = min(MAX_PIXELS, 2 * (Image.MAX_IMAGE_PIXELS or MAX_PIXELS))
    if max(width, height) > MAX_SIDE or pixels > limit:
        raise ValueError(f"Topaz output {width}×{height} exceeds {MAX_SIDE:,} px per side or "
                         f"{limit:,} total pixels. Choose a smaller output size.")
    unit = MP_PER_CREDIT[model] * 1_000_000
    cost = batch * ((pixels + unit - 1) // unit)
    if max_credits and cost > max_credits:
        raise ValueError(f"Estimated {cost} Topaz credits for {batch} image(s) exceeds max_credits "
                         f"({max_credits}). No images uploaded.")
    return width, height, cost


def request_fields(model, width, height, *, crop_to_fill=False):
    name = model["model"]
    fields = {"model": name, "output_width": str(width), "output_height": str(height), "output_format": "png"}
    if crop_to_fill:
        fields["crop_to_fill"] = "true"
    if name == "Standard 2":
        fields["model"] = "Standard V2"
        for key in ("sharpen", "denoise", "fix_compression"):
            value = model.get(key, 0.5)
            if type(value) not in (int, float) or not 0 <= value <= 1:
                raise ValueError(f"{key} must be between 0 and 1.")
            fields[key] = str(round(float(value), 4))
        return "/enhance/async", fields
    if name == "Bloom 2":
        for key, default, maximum in (("creativity", 3, 9), ("seed", 2, 2000)):
            value = model.get(key, default)
            if type(value) is not int or not 1 <= value <= maximum:
                raise ValueError(f"{key} must be an integer between 1 and {maximum}.")
            fields[key] = str(value)
        prompt = (model.get("prompt") or "").strip()
        fields["autoprompt"] = "false" if prompt else "true"
        if prompt:
            fields["prompt"] = prompt
    return "/enhance-gen/async", fields


def _png(frame, alpha=None):
    pixels = frame.detach().float().cpu().numpy()[..., :3]
    colors = np.rint(pixels.clip(0, 1) * 255).astype(np.uint8)
    rgb = Image.fromarray(colors) if alpha is None else fill_hidden(colors, alpha)
    buffer = BytesIO()
    rgb.save(buffer, format="PNG")
    return buffer.getvalue()


def _form(fields, data):
    form = aiohttp.FormData(fields)
    form.add_field("image", data, filename="image.png", content_type="image/png")
    return form


def _check_interrupt():
    if _interrupted():
        raise comfy.model_management.InterruptProcessingException(
            "Stopped waiting for Topaz. Submitted images may still finish and be billed.")


def valid_process_id(value):
    return isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_-]+", value) is not None


@asynccontextmanager
async def _sessions(key):
    # Only the API session carries credentials. Storage URLs use a separate session.
    headers = {"X-API-Key": key, "accept": "application/json"}
    timeout = aiohttp.ClientTimeout(total=60, sock_connect=30)
    transfer = aiohttp.ClientTimeout(total=None, sock_connect=60, sock_read=600)
    async with (aiohttp.ClientSession(headers=headers, timeout=timeout, trust_env=True) as api,
                aiohttp.ClientSession(timeout=transfer, trust_env=True) as storage):
        yield api, storage


async def _submit(session, endpoint, fields, data):
    def form():
        _check_interrupt()
        return _form(fields, data)

    try:
        created = await _json(session, "POST", API + endpoint, data_factory=form,
                              retry_wait=lambda delay: _interruptible(asyncio.sleep(delay), _check_interrupt),
                              timeout=aiohttp.ClientTimeout(total=None, sock_connect=60, sock_read=600))
        pid = created.get("process_id") if isinstance(created, dict) else None
        if not valid_process_id(pid):
            raise ValueError("Missing or invalid process ID")
        return pid
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError, RuntimeError) as exc:
        if isinstance(exc, TopazHTTPError) and 400 <= exc.status < 500 and exc.status != 408:
            raise
        raise RuntimeError(f"Topaz submission could not be confirmed ({exc or 'timeout'}). "
                           "Check the Topaz dashboard before retrying. Resubmitting may charge twice.") from None


def _credits(status):
    value = status.get("credits")
    return value if type(value) is int and value >= 0 else None


def _reported(costs):
    unknown = costs.count(None)
    if unknown == len(costs):
        return "not reported"
    total = sum(c for c in costs if c is not None)
    return f"{total} ({unknown} unknown)" if unknown else str(total)


class _JobFailed(RuntimeError):
    """A terminal status from Topaz. No output can be recovered for this ID."""


class _StopJob(RuntimeError):
    pass


async def _poll(session, process_id, progress, index, remaining=None, entry=None, *, recovering=False):
    while True:
        _check_interrupt()
        status = await _json(session, "GET", f"{API}/status/{process_id}", retry_get=True, required_field="status")
        state = status["status"].strip().lower()
        if status.get("process_id", process_id) != process_id:
            raise RuntimeError("Topaz returned a different image process ID.")
        normalized = history.state(state)
        terminal = ("failed", "canceled", "expired", "deleted")
        if recovering and normalized not in ("pending", "queued", "processing", "complete", *terminal):
            raise RuntimeError("Unrecognized image status.")
        if entry and entry.last != normalized:
            await entry.observe(status)
        if normalized == "complete":
            return status
        if normalized in terminal:
            if recovering:
                raise _JobFailed(f"Topaz marked this job as {normalized}. There is no image to retrieve.")
            raise _JobFailed(f"Topaz image {process_id} {state}: {status.get('message') or 'see Topaz dashboard'}")
        cost = _credits(status)
        if remaining is not None and cost is not None and cost > remaining:
            raise _StopJob(f"Topaz quotes {cost} credits with only {remaining} left under max_credits.")
        percent = status.get("progress")
        if isinstance(percent, (int, float)):
            progress.update_absolute(index * 100 + int(max(0, min(percent, 99))))
        await asyncio.sleep(2)


async def _cancel(session, job):
    pid = job.pid
    try:
        async with session.delete(f"{API}/cancel/{pid}", allow_redirects=False,
                                  timeout=aiohttp.ClientTimeout(total=10)) as response:
            if response.status == 204:
                job.pid = ""
                logging.warning("Topaz confirmed cancellation of %s. Partial charges may apply.", pid)
                return
    except (aiohttp.ClientError, asyncio.TimeoutError):
        pass
    logging.warning("Could not confirm cancellation of Topaz %s. It may still finish and be billed.", pid)


async def _wait(session, job, progress, index, remaining, entry=None):
    deadline = time.monotonic() + TIMEOUT_SECONDS

    def check():
        _check_interrupt()
        if time.monotonic() >= deadline:
            raise _StopJob("Topaz exceeded the three-hour wait. Check the dashboard for billing status.")

    try:
        return await _interruptible(_poll(session, job.pid, progress, index, remaining, entry), check)
    except _JobFailed:
        job.pid = ""
        raise
    except (comfy.model_management.InterruptProcessingException, asyncio.CancelledError, _StopJob) as exc:
        await _cancel(session, job)
        if entry and not job.pid:
            await entry.update("canceled")
        if isinstance(exc, _StopJob):
            outcome = ("Cancellation unconfirmed. The job may still be billed." if job.pid else
                       "Topaz confirmed cancellation. Partial charges may apply.")
            raise _StopJob(f"{exc} {outcome}") from None
        raise


async def _fetch_png(session, url):
    # Follow storage redirects only after checking each destination. Never expose signed URLs in errors.
    for _ in range(5):
        _https(url, "download")
        async with session.get(url, allow_redirects=False) as response:
            if response.status in (301, 302, 303, 307, 308):
                url = urljoin(url, response.headers.get("Location", ""))
                continue
            if response.status != 200:
                raise OSError(f"Storage returned HTTP {response.status}")
            return await response.read()
    raise RuntimeError("Too many Topaz storage redirects.")


async def _download(api, storage, pid):
    for attempt in range(3):
        _check_interrupt()
        result = await _json(api, "GET", f"{API}/download/{pid}", retry_get=True, required_field="download_url")
        try:
            data = await _fetch_png(storage, result["download_url"])
            with Image.open(BytesIO(data)) as img:
                if max(img.size) > MAX_SIDE or img.width * img.height > MAX_PIXELS:
                    raise RuntimeError(f"Topaz {pid} returned an unsafe image size: {img.size}.")
                # Retrieve Image also accepts IDs from outside this pack. Keep
                # native transparency, including palette PNGs with a tRNS chunk.
                if "A" in img.getbands() or "transparency" in img.info:
                    rgba = np.asarray(img.convert("RGBA"))
                    return rgba if rgba[..., 3].min() < 255 else rgba[..., :3]
                return np.asarray(img.convert("RGB"))
        except Image.DecompressionBombError:
            raise RuntimeError(f"Topaz {pid} exceeds Pillow's image safety limit.") from None
        except (aiohttp.ClientError, OSError, ValueError, asyncio.TimeoutError):
            if attempt == 2:
                raise RuntimeError(f"Cannot download or decode Topaz {pid}. Check the output in Topaz. "
                                   "Requeueing will retry this download while the job is cached.") from None
            await asyncio.sleep(2 ** attempt)


def _add_image(output, pixels, index, batch, alpha, crop):
    # Keep the delivered pixels even if Topaz rounded the requested dimensions.
    if output is not None and pixels.shape[:2] != output.shape[1:3]:
        raise RuntimeError(f"Cannot batch {pixels.shape[1]}×{pixels.shape[0]} with {output.shape[2]}×{output.shape[1]}. "
                           "Retrieve images of different sizes separately.")
    channels = 4 if alpha is not None else pixels.shape[2]
    if output is None:
        output = np.empty((batch, *pixels.shape[:2], channels), dtype=np.float32)
    elif channels > output.shape[3]:
        # A later process ID may be the first transparent image in the batch.
        rgba = np.empty((*output.shape[:3], 4), dtype=np.float32)
        rgba[:index, ..., :3] = output[:index]
        rgba[:index, ..., 3] = 1
        output = rgba
    np.divide(pixels, 255, out=output[index, ..., :pixels.shape[2]], dtype=np.float32)
    if alpha is not None:
        apply_alpha(output[index, ..., 3], alpha[index], crop)
    elif channels < output.shape[3]:
        output[index, ..., 3] = 1
    return output


class TopazImageUpscale(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        sliders = [io.Float.Input(name, default=0.5, min=0.0, max=1.0, step=0.01,
                                  display_mode=io.NumberDisplay.slider)
                   for name in ("sharpen", "denoise", "fix_compression")]
        return io.Schema(
            node_id="TopazAPIImageUpscale",
            display_name="Topaz API: Image Upscale (own key)",
            category="Topaz API/Image",
            search_aliases=["topaz", "gigapixel", "upscale", "standard", "wonder", "bloom", "super resolution",
                            "restore photo", "transparent PNG", "alpha"],
            description="Upscale an image or batch with your own Topaz key. Each new job uses Topaz credits. "
                        "For transparency, connect both IMAGE and MASK from Load Image. Save Image keeps the alpha.",
            inputs=[
                io.Image.Input("image"),
                io.DynamicCombo.Input("model", options=[
                    io.DynamicCombo.Option("Standard 2", sliders),
                    io.DynamicCombo.Option("Wonder 4", []),
                    io.DynamicCombo.Option("Bloom 2", [
                        io.Int.Input("creativity", default=3, min=1, max=9,
                                     tooltip="Higher values give Bloom more freedom to change the image."),
                        io.String.Input("prompt", multiline=True, default="",
                                        tooltip="Leave blank for an automatic prompt."),
                        io.Int.Input("seed", default=2, min=1, max=2000),
                    ]),
                ], tooltip="Try Standard 2 for photos, Wonder 4 for restoration or Bloom 2 for creative detail. "
                           "Use Help me choose a model to compare costs.",
                   extra_dict={"topaz_guide": MODEL_GUIDE}),
                io.Int.Input("scale", default=2, min=1, max=6, step=1,
                             tooltip="Multiply both dimensions when both output sizes are 0. Use 1 for original size.",
                             extra_dict={"topaz_rates": MP_PER_CREDIT, "topaz_max_side": MAX_SIDE,
                                         "topaz_max_pixels": MAX_PIXELS}),
                io.Int.Input("max_credits", default=0, min=0, max=1_000_000,
                             tooltip="Stop before upload if this batch's estimated credits exceed the limit. "
                                     "0 disables the check. Actual billing is determined by Topaz."),
                *size_inputs(MAX_SIDE),
                io.Boolean.Input("crop_to_fill", default=False, optional=True, advanced=True,
                                 label_on="crop", label_off="letterbox",
                                 tooltip="When both output dimensions are set and the aspect ratio changes, "
                                         "crop the edges to fill the frame. Off keeps the whole image with padding."),
                io.Mask.Input("mask", optional=True,
                              tooltip="Connect MASK from Load Image to keep transparency. White is transparent. "
                                      "Use one mask or one per image. Leave disconnected for RGBA input."),
            ],
            outputs=[io.Image.Output(display_name="image"), io.String.Output(display_name="report")],
        )

    @classmethod
    async def execute(cls, image, model, scale, max_credits=0, output_width=0, output_height=0,
                      crop_to_fill=False, mask=None) -> io.NodeOutput:
        import torch

        name = model["model"]
        width, height, estimate = plan_batch(image.shape, name, scale, max_credits, output_width, output_height)
        if type(crop_to_fill) is not bool:
            raise ValueError("crop_to_fill must be a boolean.")
        batch, h, w, _ = image.shape
        alpha = source_alpha(mask, batch, image)
        # Leave the recovery fingerprint unchanged when no crop is needed.
        crop = crop_to_fill and output_width > 0 and output_height > 0 and width * h != height * w
        endpoint, fields = request_fields(model, width, height, crop_to_fill=crop)
        key = api_key()
        progress = comfy.utils.ProgressBar(batch * 100)
        ids, costs, warnings = [], [], []
        each = estimate // batch
        used = reused = 0
        output = None
        async with _sessions(key) as (api, storage):
            for index, frame in enumerate(image):
                try:
                    _check_interrupt()
                    data = _png(frame, None if alpha is None else alpha[index])
                    async with _claim(key, fields, index, data) as job:
                        remaining = None
                        new = not job.pid
                        if job.pid:
                            reused += 1
                        else:
                            if max_credits and used + each > max_credits:
                                raise ValueError("Topaz reported higher costs. Stopping before exceeding max_credits.")
                            remaining = max_credits - used if max_credits else None
                            job.pid = await _submit(api, endpoint, fields, data)
                            job.created = time.time()
                        ids.append(job.pid)
                        logging.info("Topaz %s image %d/%d: %s", name, index + 1, batch, job.pid)
                        entry = await history.record(key, "image", job.pid, name, (width, height), (each, each), new=new)
                        status = await _wait(api, job, progress, index, remaining, entry)
                        cost = _credits(status)
                        costs.append(cost)
                        used += each if cost is None else cost
                        if cost is not None and cost != each:
                            warnings.append(f"WARNING Image {index + 1}: Topaz reported {cost} credits, expected {each}.")
                        pixels = await _interruptible(_download(api, storage, job.pid), _check_interrupt)
                    oh, ow, _ = pixels.shape
                    await entry.update("complete", credits=cost, size=(ow, oh))
                    if index == 0 and (ow, oh) != (width, height):
                        warnings.append(f"WARNING Requested {width}×{height}, received {ow}×{oh}.")
                    # Existing RGB workflows keep three channels. Input alpha stays local.
                    output = _add_image(output, pixels[..., :3], index, batch, alpha, crop)
                    progress.update_absolute((index + 1) * 100)
                except BaseException as exc:
                    detail = (f"Topaz image {index + 1}/{batch}. Process IDs: {', '.join(ids) or 'none confirmed'}. "
                              f"Completed: {len(costs)}. Reported credits: {_reported(costs)}. "
                              "Use Retrieve Image with confirmed IDs. Check the dashboard before resubmitting. "
                              "Completed results are available from Topaz for 7 days.")
                    logging.warning("%s", detail)
                    if not isinstance(exc, Exception) or isinstance(exc, comfy.model_management.InterruptProcessingException):
                        raise
                    raise RuntimeError(f"{exc or type(exc).__name__}\n{detail}") from None

        reported = _reported(costs)
        lines = [
            name,
            f"{w}×{h} → {ow}×{oh}, {batch} {'image' if batch == 1 else 'images'}",
            f"Topaz credits: {reported} (estimated {estimate})",
        ]
        if reused:
            lines.append(f"Reused {reused} of {batch}. Credits above include previous runs.")
        if alpha is not None:
            lines.append("RGBA. Reconnect the original mask in Retrieve Image to restore transparency.")
        report = "\n".join([*lines, *warnings, *ids])
        return io.NodeOutput(torch.from_numpy(output), report, ui={"text": (report,)})


def _process_ids(value):
    # Validate the entire list before any API call. Keep the order from the report or log.
    ids = [part.strip() for part in re.split(r"[,\n]", value.strip())] if isinstance(value, str) else []
    if not ids or not all(valid_process_id(pid) for pid in ids):
        raise ValueError("Paste a Topaz image process ID from Job history, the report or the ComfyUI log. "
                         "For a batch, use one ID per line or separate them with commas.")
    return ids


async def _retrieve(api, storage, pid, progress, index, entry):
    stage = "check status"
    try:
        # _wait can cancel a submitted job on Stop or timeout. Recovery is read-only.
        poll = _poll(api, pid, progress, index, entry=entry, recovering=True)
        status = await asyncio.wait_for(_interruptible(poll, _check_interrupt), TIMEOUT_SECONDS)
        stage = "download or decode the result"
        pixels = await _interruptible(_download(api, storage, pid), _check_interrupt)
        return pixels, _credits(status)
    except (comfy.model_management.InterruptProcessingException, asyncio.CancelledError, _JobFailed):
        raise
    except TopazHTTPError as exc:
        if exc.status in (404, 410):
            raise RuntimeError("Image not found or expired. Check the process ID and Topaz account.") from None
        hint = " Check the key and account." if exc.status in (401, 403) else ""
        raise RuntimeError(f"Could not {stage} (HTTP {exc.status}).{hint}") from None
    except asyncio.TimeoutError:
        raise RuntimeError(f"Timed out trying to {stage}. Retry Retrieve Image with the same ID.") from None
    except (aiohttp.ClientError, OSError, RuntimeError, ValueError, SyntaxError):
        # Storage exceptions and API responses may contain a signed URL or other private fields.
        raise RuntimeError(f"Could not {stage}. Check the job in Topaz or retry Retrieve Image.") from None


class TopazRetrieveImage(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="TopazAPIRetrieveImage",
            display_name="Topaz API: Retrieve Image (own key)",
            category="Topaz API/Image",
            search_aliases=["topaz", "recover", "resume", "download", "process ID", "transparent PNG", "alpha"],
            description="Wait for an existing Topaz image job and return its result. No new upload or paid job. "
                        "Reconnect the original mask for transparency. Stop only ends the local wait.",
            inputs=[
                io.String.Input("process_id", default="", multiline=True,
                                tooltip="Topaz image process ID from Job history, Image Upscale or the ComfyUI log. "
                                        "For a same-size batch, paste one ID per line in the desired order."),
                io.Mask.Input("mask", optional=True,
                              tooltip="Restore transparency locally with the original MASK from Load Image. "
                                      "Use one mask or one per process ID, in the same order."),
                io.Boolean.Input("crop_to_fill", default=False, optional=True, advanced=True,
                                 label_on="crop", label_off="letterbox",
                                 tooltip="For the mask only. Match the crop setting used in Image Upscale."),
            ],
            outputs=[io.Image.Output(display_name="image"), io.String.Output(display_name="report")],
        )

    @classmethod
    async def execute(cls, process_id, mask=None, crop_to_fill=False) -> io.NodeOutput:
        import torch

        ids = _process_ids(process_id)
        if type(crop_to_fill) is not bool:
            raise ValueError("crop_to_fill must be a boolean.")
        alpha = source_alpha(mask, len(ids))
        key = api_key()
        progress = comfy.utils.ProgressBar(len(ids) * 100)
        output = None
        positions = {}
        costs = []
        async with _sessions(key) as (api, storage):
            for index, pid in enumerate(ids):
                _check_interrupt()
                # Repeated frames keep their position. Download and count each original job once.
                if pid in positions:
                    output[index] = output[positions[pid]]
                    if alpha is not None:
                        apply_alpha(output[index, ..., 3], alpha[index], crop_to_fill)
                    progress.update_absolute((index + 1) * 100)
                    continue
                entry = await history.record(key, "image", pid, new=False)
                try:
                    pixels, cost = await _retrieve(api, storage, pid, progress, index, entry)
                    height, width, _ = pixels.shape
                    await entry.update("complete", credits=cost, size=(width, height))
                    output = _add_image(output, pixels, index, len(ids), alpha, crop_to_fill)
                except MemoryError:
                    raise RuntimeError("Not enough memory for this image batch. Retrieve fewer IDs at a time.") from None
                except RuntimeError as exc:
                    raise RuntimeError(f"Topaz image {index + 1}/{len(ids)}, process {pid}. {exc} "
                                       "No new job submitted.") from None
                positions[pid] = index
                costs.append(cost)
                progress.update_absolute((index + 1) * 100)

        lines = [
            f"Retrieved {len(ids)} {'image' if len(ids) == 1 else 'images'} at {width}×{height}. No new job submitted.",
            f"Original Topaz credits: {_reported(costs)}",
        ]
        if alpha is not None:
            lines.append("RGBA. Applied the connected mask locally.")
        elif output.shape[3] == 4:
            lines.append("RGBA. Kept transparency from the downloaded image.")
        report = "\n".join([*lines, *ids])
        return io.NodeOutput(torch.from_numpy(output), report, ui={"text": (report,)})


NODES = [TopazImageUpscale, TopazRetrieveImage]
