import asyncio
import logging
import re
import time
from contextlib import asynccontextmanager
from io import BytesIO
from urllib.parse import urljoin

import aiohttp
import numpy as np
from PIL import Image

import comfy.model_management
import comfy.utils
from comfy_api.latest import io

from . import duplicates, history, live, metadata
from .client import TopazHTTPError, _https, _interruptible, _interrupted, _json, api_key, job_slot
from .dimensions import check_range, custom_size, long_edge_input, long_edge_target, size_inputs
from .image_models import MODEL_GUIDE, MP_PER_CREDIT, history_settings, model_options, request_fields
from .transparency import apply_alpha, fill_hidden, source_alpha

API = "https://api.topazlabs.com/image/v1"
# Allow for queueing in addition to Topaz's processing limits (up to ~90 minutes).
TIMEOUT_SECONDS = 3 * 3600
MAX_SIDE = 32_000
# Pillow refuses to open images above twice its decompression bomb warning threshold.
MAX_PIXELS = min(256_000_000, 2 * (Image.MAX_IMAGE_PIXELS or 256_000_000))


def plan_batch(shape, model, scale, max_credits, output_width=0, output_height=0, *, estimate_only=False):
    if type(estimate_only) is not bool:
        raise ValueError("estimate_only must be a boolean.")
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
    if not estimate_only and max_credits and cost > max_credits:
        raise ValueError(f"Estimated {cost} Topaz credits for {batch} image(s) exceeds max_credits "
                         f"({max_credits}). No images uploaded.")
    return width, height, cost


def _estimate_report(name, source, requested, each, max_credits):
    batch = source["batch_size"]
    total = batch * each
    lines = [
        f"Local estimate for {name}",
        f"{source['width']}×{source['height']} → {requested['width']}×{requested['height']}",
        f"{batch} {'image' if batch == 1 else 'images'} × {each} {'credit' if each == 1 else 'credits'} each",
        f"Estimated total: {total} Topaz {'credit' if total == 1 else 'credits'} before job reuse.",
    ]
    if max_credits and total > max_credits:
        lines.append(f"WARNING Over max_credits ({max_credits}). A paid run would stop before upload.")
    lines.append("No images uploaded or credits spent by this node.")
    return "\n".join(lines)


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
        waiting = normalized in ("pending", "queued")
        # Some models report 0 until they finish, which would look stuck.
        live.step("Queued at Topaz" if waiting else "Processing at Topaz", None if waiting else percent or None)
        if isinstance(percent, (int, float)):
            progress.update_absolute(index * 100 + int(max(0, min(percent, 99))))
        await asyncio.sleep(2)


async def _cancel(session, job):
    pid = job.id
    try:
        async with session.delete(f"{API}/cancel/{pid}", allow_redirects=False,
                                  timeout=aiohttp.ClientTimeout(total=10)) as response:
            if response.status == 204:
                job.id = ""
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
        return await _interruptible(_poll(session, job.id, progress, index, remaining, entry), check)
    except _JobFailed:
        job.id = ""
        raise
    except (comfy.model_management.InterruptProcessingException, asyncio.CancelledError, _StopJob) as exc:
        await _cancel(session, job)
        if entry and not job.id:
            await entry.update("canceled")
        if isinstance(exc, _StopJob):
            outcome = ("Cancellation unconfirmed. The job may still be billed." if job.id else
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
    live.step("Downloading the result")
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


def _failure_detail(exc, index, batch, ids, costs, each):
    """Say what was submitted and what to do next. Offer recovery only when there is an ID to recover."""
    # A 4xx refusal or a local check stops this image before Topaz starts a job.
    unsent = len(ids) == index and isinstance(exc, (TopazHTTPError, ValueError))
    parts = [f"Topaz image {index + 1}/{batch}."]
    if ids:
        parts.append(f"Process IDs: {', '.join(ids)}. Completed: {len(costs)}. Reported credits: {_reported(costs)}.")
        parts.append("Queuing the same images again in the same order reuses the finished ones without a new charge."
                     if unsent else "Use Retrieve Image with these IDs. Check the dashboard before resubmitting.")
        parts.append("Completed results are available from Topaz for 7 days.")
    else:
        parts.append("Nothing was submitted." if unsent else "No process ID confirmed.")
    if unsent and isinstance(exc, TopazHTTPError) and exc.status == 402:
        left = batch - index
        cost = each * left
        parts.append(f"About {cost} {'credit' if cost == 1 else 'credits'} needed for "
                     f"{left} {'image' if left == 1 else 'images'}.")
    return " ".join(parts)


class TopazImageUpscale(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="TopazAPIImageUpscale",
            display_name="Topaz API: Image Upscale (own key)",
            category="Topaz API/Image",
            search_aliases=["topaz", "gigapixel", "upscale", "standard", "wonder", "bloom", "super resolution",
                            "restore photo", "transparent PNG", "alpha", "high fidelity", "art & cgi", "text & shapes",
                            "recover", "detail faces", "redefine"],
            description="Upscale an image or batch with your own Topaz key. Turn on estimate_only to check "
                        "the full batch locally without a key or upload. Matching jobs are reused. "
                        "Choose a new render_version for another paid render. "
                        "For transparency, connect both IMAGE and MASK from Load Image. Save Image keeps the alpha.",
            inputs=[
                io.Image.Input("image"),
                io.DynamicCombo.Input("model", options=model_options(),
                                      tooltip="Try Standard 2 for photos, Wonder 4 for restoration or Bloom 2 for "
                                              "creative detail. Use Help me choose a model to compare costs or save your own presets.",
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
                duplicates.version_input(),
                io.Boolean.Input("estimate_only", default=False, optional=True,
                                 label_on="yes (estimate)", label_off="no (paid)",
                                 tooltip="On: calculate the full batch cost locally before job reuse. No key, upload "
                                         "or Topaz request. Returns report and metadata and skips the image output. "
                                         "Other nodes can still run and spend credits."),
                long_edge_input(MAX_SIDE),
            ],
            outputs=[io.Image.Output(display_name="image"), io.String.Output(display_name="report"), metadata.socket()],
        )

    @classmethod
    def validate_inputs(cls, model=None, max_credits=None, output_width=0, output_height=0, estimate_only=False,
                        output_long_edge=0):
        """Fail when the workflow is queued, before any upstream node runs. Connected values are None.
        Raise instead of returning text, which ComfyUI would repeat for every input named here."""
        check_range(MAX_SIDE, output_width, output_height, output_long_edge)
        long_edge_target(1, 1, output_width, output_height, output_long_edge or 0)
        if max_credits is not None and max_credits < 0:
            raise ValueError("max_credits must be a nonnegative integer.")
        name = model and model.get("model")
        if name and output_width and output_height:
            # With both sides set, one image already has a known size and price.
            plan_batch((1, 1, 1, 3), name, 1, max_credits or 0, output_width, output_height,
                       estimate_only=estimate_only is not False)
        if estimate_only is False:
            api_key()
        return True

    @classmethod
    @live.tracked
    async def execute(cls, image, model, scale, max_credits=0, output_width=0, output_height=0,
                      crop_to_fill=False, mask=None, render_version=0, estimate_only=False,
                      output_long_edge=0) -> io.NodeOutput:
        started = time.monotonic()
        duplicates.check_version(render_version)
        name = model["model"]
        chosen_size = output_width, output_height
        output_width, output_height = long_edge_target(image.shape[2], image.shape[1], output_width, output_height,
                                                       output_long_edge)
        width, height, estimate = plan_batch(image.shape, name, scale, max_credits, output_width, output_height,
                                             estimate_only=estimate_only)
        if type(crop_to_fill) is not bool:
            raise ValueError("crop_to_fill must be a boolean.")
        batch, h, w, channels = image.shape
        each = estimate // batch
        # Leave the recovery fingerprint unchanged when no crop is needed.
        crop = crop_to_fill and output_width > 0 and output_height > 0 and width * h != height * w
        endpoint, fields = request_fields(model, width, height, crop_to_fill=crop)
        settings = {k: v for k, v in fields.items() if k not in ("model", "prompt", "output_width", "output_height")}
        source = dict(width=w, height=h, channels=channels, batch_size=batch)
        requested = dict(width=width, height=height)
        if estimate_only:
            from comfy_execution.graph import ExecutionBlocker

            report = _estimate_report(name, source, requested, each, max_credits)
            data = metadata.document("image", "estimate", started, items=[], output=None, model=name,
                                     source=source, requested=requested, settings=settings,
                                     estimate=(estimate, estimate), per_image=each)
            return io.NodeOutput(ExecutionBlocker(None), report, data, ui={"text": (report,), "topaz_input": ([w, h, batch],)})

        import torch

        alpha = source_alpha(mask, batch, image)
        chosen = history_settings(model, scale, *chosen_size, long_edge=output_long_edge, crop_to_fill=crop)
        key = api_key()
        snapshot = await duplicates.image_snapshot(key) if batch > 1 else None
        progress = comfy.utils.ProgressBar(batch * 100)
        ids, costs, warnings, items = [], [], [], []
        used = reused = 0
        output = None
        async with job_slot("image", _check_interrupt), _sessions(key) as (api, storage):
            for index, frame in enumerate(image):
                try:
                    _check_interrupt()
                    live.label(f"Image {index + 1} of {batch}. " if batch > 1 else "")
                    data = _png(frame, None if alpha is None else alpha[index])
                    token = duplicates.image_fingerprint(key, render_version, endpoint, fields, index, data)
                    async with duplicates.claim(key, "image", token, _check_interrupt, snapshot=snapshot) as job:
                        new = not job.id
                        if new:
                            if max_credits and used + each > max_credits:
                                raise ValueError("Topaz reported higher costs. Stopping before exceeding max_credits.")
                            live.step("Uploading")
                            job.remember(await _submit(api, endpoint, fields, data))
                        elif not valid_process_id(job.id):
                            raise RuntimeError("Invalid matching process ID in Topaz job history. Check the original job.")
                        ids.append(job.id)
                        logging.info("Topaz %s image %d/%d: %s%s", name, index + 1, batch, job.id, "" if new else " (reused)")
                        entry = await history.record(key, "image", job.id, name, (width, height), (each, each),
                                                     new=new, fingerprint=token, settings=chosen)
                        if new:
                            if history.enabled() and not entry.scope:
                                warnings.append(f"WARNING Could not save image {index + 1} to history. "
                                                "Keep its ID for recovery after a restart.")
                            remaining = max_credits - used if max_credits else None
                            cost = _credits(await _wait(api, job, progress, index, remaining, entry))
                        else:
                            reused += 1
                            try:
                                pixels, cost = await _retrieve(api, storage, job.id, progress, index, entry,
                                                               matched=True, created=round(job.created * 1000))
                            except _JobFailed:
                                job.id = ""
                                raise
                        costs.append(cost)
                        items.append(dict(id=job.id, model=name, estimated_credits=each,
                                          reported_credits=cost, reused=not new))
                        used += each if cost is None else cost
                        if cost is not None and cost != each:
                            warnings.append(f"WARNING Image {index + 1}: Topaz reported {cost} credits, expected {each}.")
                        if new:
                            pixels = await _interruptible(_download(api, storage, job.id), _check_interrupt)
                    oh, ow, _ = pixels.shape
                    await entry.update("complete", credits=cost, size=(ow, oh))
                    if index == 0 and (ow, oh) != (width, height):
                        warnings.append(f"WARNING Requested {width}×{height}, received {ow}×{oh}.")
                    # Existing RGB workflows keep three channels. Input alpha stays local.
                    output = _add_image(output, pixels[..., :3], index, batch, alpha, crop)
                    progress.update_absolute((index + 1) * 100)
                except BaseException as exc:
                    detail = _failure_detail(exc, index, batch, ids, costs, each)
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
        data = metadata.images(started, items, output, model=name, settings=settings,
                               source=source, requested=requested)
        return io.NodeOutput(torch.from_numpy(output), report, data, ui={"text": (report,), "topaz_input": ([w, h, batch],)})


def _process_ids(value):
    # Validate the entire list before any API call. Keep the order from the report or log.
    ids = [part.strip() for part in re.split(r"[,\n]", value.strip())] if isinstance(value, str) else []
    if not ids or not all(valid_process_id(pid) for pid in ids):
        raise ValueError("Paste a Topaz image process ID from Job history, the report or the ComfyUI log. "
                         "For a batch, use one ID per line or separate them with commas.")
    return ids


async def _retrieve(api, storage, pid, progress, index, entry, *, matched=False, created=None):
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
            if stage == "check status" and history.image_status_expired(exc.status, created):
                await entry.update("expired")
                if matched:
                    raise _JobFailed(f"Topaz image {pid} has expired. A new run may charge again. "
                                     "Keep the same render_version to reuse other available images.") from None
            if matched:
                raise RuntimeError(f"Could not retrieve matching image {pid}. Check the job in Topaz "
                                   "and retry with the same render_version.") from None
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
                                      "Use one mask or one per process ID, in the same order. "
                                      "The 64×64 placeholder is ignored when all masks are blank."),
                io.Boolean.Input("crop_to_fill", default=False, optional=True, advanced=True,
                                 label_on="crop", label_off="letterbox",
                                 tooltip="For the mask only. Match the crop setting used in Image Upscale."),
            ],
            outputs=[io.Image.Output(display_name="image"), io.String.Output(display_name="report"), metadata.socket()],
        )

    @classmethod
    @live.tracked
    async def execute(cls, process_id, mask=None, crop_to_fill=False) -> io.NodeOutput:
        import torch

        started = time.monotonic()
        ids = _process_ids(process_id)
        if type(crop_to_fill) is not bool:
            raise ValueError("crop_to_fill must be a boolean.")
        alpha = source_alpha(mask, len(ids))
        key = api_key()
        progress = comfy.utils.ProgressBar(len(ids) * 100)
        originals = await history.originals(key, "image", set(ids))
        output = None
        positions = {}
        costs = []
        items = []
        async with _sessions(key) as (api, storage):
            for index, pid in enumerate(ids):
                _check_interrupt()
                live.label(f"Image {index + 1} of {len(ids)}. " if len(ids) > 1 else "")
                # Repeated frames keep their position. Download and count each original job once.
                if pid in positions:
                    items.append(items[positions[pid]])
                    output[index] = output[positions[pid]]
                    if alpha is not None:
                        apply_alpha(output[index, ..., 3], alpha[index], crop_to_fill)
                    progress.update_absolute((index + 1) * 100)
                    continue
                row = originals.get(pid, {})
                entry = await history.record(key, "image", pid, new=False)
                try:
                    pixels, cost = await _retrieve(api, storage, pid, progress, index, entry, created=row.get("created"))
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
                items.append(dict(id=pid, model=row.get("model"), estimated_credits=row.get("low"),
                                  reported_credits=cost, reused=True))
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
        targets = {(originals[pid]["width"], originals[pid]["height"]) for pid in positions if pid in originals}
        requested = None
        if len(originals) == len(positions) and len(targets) == 1:
            w, h = targets.pop()
            if w and h:
                requested = dict(width=w, height=h)
        data = metadata.images(started, items, output, requested=requested)
        return io.NodeOutput(torch.from_numpy(output), report, data, ui={"text": (report,)})


NODES = [TopazImageUpscale, TopazRetrieveImage]
