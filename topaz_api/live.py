"""Show the current step on a running node, only in the browser that queued it."""
import functools
import logging
from contextvars import ContextVar

# Child tasks and worker threads copy the context, so they all share one run's dict.
_run = ContextVar("topaz_run", default=None)


def send(event, data):
    # Parked prompts can share a server. Never broadcast, or use another prompt's client_id.
    try:
        from comfy_execution.utils import get_executing_context
        from server import PromptServer
        context = get_executing_context()
        if context is None:
            return
        server = PromptServer.instance
        running, _ = server.prompt_queue.get_current_queue_volatile()
        for _, prompt_id, _, extra, *_ in running:
            if prompt_id == context.prompt_id and extra.get("client_id"):
                data = {"prompt_id": prompt_id, "node_id": context.node_id, **data}
                if event == "topaz-step":
                    data["item"] = context.list_index or 0
                workflow = (extra.get("extra_pnginfo") or {}).get("workflow") or {}
                if isinstance(workflow, dict) and isinstance(workflow.get("id"), str):
                    data["workflow_id"] = workflow["id"]
                server.send_sync(event, data, extra["client_id"])
                return
    except Exception:
        # Headless clients and disconnected browsers can still follow the log.
        logging.debug("Could not send %s to the browser.", event)


def label(text):
    """Name the batch position for the steps that follow."""
    run = _run.get()
    if run is not None:
        run["label"] = text


def step(text, percent=None, *, waiting=False):
    """Report a step. Keep IDs, filenames and URLs out of the text."""
    run = _run.get()
    if run is None:
        return
    if isinstance(percent, (int, float)):
        percent = int(max(0, min(99, percent)))
    else:
        percent = None
    data = {"text": run["label"] + text, "percent": percent, "waiting": waiting}
    if data != run["last"]:
        run["last"] = data
        send("topaz-step", data)


def tracked(execute):
    """Follow one node run, or one item of a list input."""
    @functools.wraps(execute)
    async def run(*args, **kwargs):
        token = _run.set({"label": "", "last": None})
        try:
            return await execute(*args, **kwargs)
        finally:
            if _run.get()["last"]:
                send("topaz-step", {"text": ""})
            _run.reset(token)
    return run
