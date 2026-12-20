"""Versioned, local output for downstream workflows. Never serialize a raw API response."""
import json
import math
import time

from comfy_api.latest import io


def socket():
    return io.String.Output(display_name="metadata", tooltip="Topaz JSON with job IDs, dimensions, timing and credits. "
                            "Connect to Topaz API: Extract Metadata. Check IDs before sharing.")


def document(media_type, operation, started, *, items, output, model=None, settings=None, source=None, requested=None,
             estimate=None, reported=None, initial=None, per_image=None):
    low, high = estimate or (None, None)
    credits = dict(estimated_min=low, estimated_max=high, reported=reported)
    if per_image is not None:
        credits["estimated_per_image"] = per_image
    if initial:
        credits.update(initial_min=initial[0], initial_max=initial[1])
    return json.dumps(dict(
        schema_version=1, media_type=media_type, operation=operation, model=model, settings=settings,
        input=source, requested=requested, output=output, credits=credits, items=items,
        elapsed_seconds=round(time.monotonic() - started, 3),
    ), ensure_ascii=False, allow_nan=False)


def images(started, items, output, *, model=None, settings=None, source=None, requested=None):
    # Preserve batch order, including repeated retrieval IDs, but count each job once.
    unique = {item["id"]: item for item in items}

    def total(field):
        values = [item[field] for item in unique.values()]
        return None if None in values else sum(values)

    estimate = total("estimated_credits")
    if model is None:
        models = {item["model"] for item in items}
        model = models.pop() if len(models) == 1 else None
    return document("image", "retrieve" if source is None else "upscale", started,
                    items=items, model=model, settings=settings, source=source, requested=requested,
                    output=dict(width=output.shape[2], height=output.shape[1], channels=output.shape[3]),
                    estimate=(estimate, estimate), reported=total("reported_credits"),
                    per_image=items[0]["estimated_credits"] if source is not None else None)


def video_plan(body, model, audio, duration, frames):
    # These are the node's constructed request fields, never a status, header or signed URL.
    source, output = body["source"], body["output"]
    settings = {k: v for k, v in output.items() if k not in ("resolution", "frameRate")}
    settings["filters"] = [{k: v for k, v in f.items() if k != "prompt"} for f in body["filters"]]
    return dict(model=model, settings=settings,
                source=dict(**source["resolution"], fps=source["frameRate"], frames=source["frameCount"],
                            duration_seconds=source["frameCount"] / source["frameRate"], bytes=source["size"],
                            audio_codecs=audio),
                requested=dict(**output["resolution"], fps=output["frameRate"], frames=frames,
                               duration_seconds=duration))


FIELDS = {
    "Job ID": "item.id",
    "All job IDs": "ids",
    "Model": "model",
    "Media type": "media_type",
    "Operation": "operation",
    "Input width": "input.width",
    "Input height": "input.height",
    "Input batch size": "input.batch_size",
    "Requested width": "requested.width",
    "Requested height": "requested.height",
    "Output width": "output.width",
    "Output height": "output.height",
    "Output filename": "output.filename",
    "Estimated credits (min)": "credits.estimated_min",
    "Estimated credits (max)": "credits.estimated_max",
    "Estimated credits per image": "credits.estimated_per_image",
    "Reported credits": "credits.reported",
    "Elapsed seconds": "elapsed_seconds",
    "Output fps": "output.fps",
    "Output frames": "output.frames",
    "Output duration (seconds)": "output.duration_seconds",
    "Test clip start (seconds)": "settings.test_clip.start_seconds",
    "Test clip duration (seconds)": "settings.test_clip.duration_seconds",
    "Output audio codecs": "output.audio_codecs",
    "Output channels": "output.channels",
    "Item model": "item.model",
    "Item reported credits": "item.reported_credits",
    "Item estimated credits": "item.estimated_credits",
    "Item reused": "item.reused",
    "Item count": "count",
    "Settings (JSON)": "settings",
    "Input (JSON)": "input",
    "Requested (JSON)": "requested",
    "Output (JSON)": "output",
    "Item (JSON)": "item",
}


def extract(metadata, field, index):
    if type(index) is not int or index < 0:
        raise ValueError("Use a nonnegative item index, starting at 0.")
    if field not in FIELDS:
        raise ValueError("Choose a field from the metadata menu.")
    try:
        data = json.loads(metadata)
        if (not isinstance(data, dict) or type(data.get("schema_version")) is not int or data["schema_version"] != 1
                or data.get("media_type") not in ("image", "video") or not isinstance(data.get("items"), list)):
            raise ValueError
        items = data["items"]
        if not all(isinstance(item, dict) and isinstance(item.get("id"), str) for item in items):
            raise ValueError
        path = FIELDS[field]
        if path == "ids":
            return "\n".join(item["id"] for item in items) or None
        if path == "count":
            return len(items)
        if path.startswith("item"):
            data["item"] = items[index] if index < len(items) else None
        value = data
        for key in path.split("."):
            if value is None:
                return None
            if not isinstance(value, dict):
                raise ValueError
            value = value.get(key)
        if isinstance(value, (list, dict)):
            return json.dumps(value, ensure_ascii=False, allow_nan=False)
        if type(value) in (int, float) and not math.isfinite(value):
            raise ValueError
        return value
    except (KeyError, TypeError, ValueError, RecursionError, OverflowError):
        raise ValueError("Connect the metadata output of a Topaz node or supply valid Topaz metadata JSON (v1).") from None


class TopazExtractMetadata(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="TopazAPIExtractMetadata", display_name="Topaz API: Extract Metadata",
            category="Topaz API", search_aliases=["topaz", "json", "job ID", "credits", "dimensions"],
            description="Read one field locally. Use text for any available value, integer for whole numbers or "
                        "number for numeric values. Missing or incompatible outputs skip their downstream branches.",
            inputs=[
                io.String.Input("metadata", force_input=True, tooltip="Connect the metadata output, not report."),
                io.Combo.Input("field", options=list(FIELDS), default="Job ID"),
                io.Int.Input("index", default=0, min=0, max=1_000_000,
                             tooltip="For Job ID and Item fields. 0 selects the first item, 1 the second."),
            ],
            outputs=[io.String.Output(display_name="text"), io.Int.Output(display_name="integer"),
                     io.Float.Output(display_name="number"), io.Boolean.Output(display_name="available")],
        )

    @classmethod
    def execute(cls, metadata, field="Job ID", index=0) -> io.NodeOutput:
        from comfy_execution.graph import ExecutionBlocker

        value = extract(metadata, field, index)
        skip = ExecutionBlocker(None)
        text = value if isinstance(value, str) else json.dumps(value)
        return io.NodeOutput(text if value is not None else skip,
                             value if type(value) is int else skip,
                             float(value) if type(value) in (int, float) else skip, value is not None)
