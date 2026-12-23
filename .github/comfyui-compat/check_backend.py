"""Check a running ComfyUI server for one node pack, without a browser.

  1. the pack imported cleanly (server log)
  2. every node the pack defines is registered (/object_info)
  3. ComfyUI lists the example workflows and registers their nodes, and the settings saved in them are ones those nodes
     still accept
  4. the pack's web scripts are served, and its routes answer
  5. the smoke prompts in compat.json run and return their text reports
  6. the prompts that would spend credits are refused without an API key, before any node runs

usage: python check_backend.py --url http://127.0.0.1:8188 --pack-dir PATH --config compat.json [--log server.log]
"""
import argparse
import json
import re
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

FRONTEND_ONLY = {"Note", "MarkdownNote", "Reroute", "PrimitiveNode"}
UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


def get(url, timeout=60):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return r.status, r.read()


def post(url, payload):
    req = urllib.request.Request(url, json.dumps(payload).encode(), {"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        return {"http_error": e.code, "body": e.read().decode("utf8", "ignore")}


def all_nodes(workflow):
    nodes = list(workflow.get("nodes", []))
    for sg in (workflow.get("definitions") or {}).get("subgraphs", []):
        nodes += sg.get("nodes", [])
    return nodes


def node_types(workflow):
    return {n.get("type") for n in all_nodes(workflow) if n.get("type") and not UUID_RE.match(n["type"])}


# a list of files holds what's installed, not what the node accepts
FILE_RE = re.compile(r"\.(safetensors|sft|ckpt|pth?|bin|gguf|png|jpe?g|webp|bmp|tiff?|mp4|webm|mov|wav|mp3|flac)$", re.I)


def settings_of(spec, saved):
    """The node's inputs, and the ones that its dynamic menus add for the saved choice, such as model.sharpen."""
    inputs = {**spec["input"].get("required", {}), **spec["input"].get("optional", {})}
    for name, (kind, *options) in list(inputs.items()):
        if kind == "COMFY_DYNAMICCOMBO_V3":
            for choice in options[0]["options"]:
                if choice["key"] == saved.get(name):
                    for group in choice["inputs"].values():
                        inputs.update({f"{name}.{key}": value for key, value in group.items()})
    return inputs


def stale_settings(workflow, info):
    """What a workflow saved that its nodes, as /object_info describes them, no longer take: a choice that isn't on the
    list, a number out of range, a setting that's gone, or a link to an input that's gone."""
    problems = []
    for node in all_nodes(workflow):
        spec = info.get(node.get("type"))
        if not spec:
            continue
        saved = node.get("widgets_values_named") or {}
        inputs = settings_of(spec, saved)
        name = f"{node['type']} (node {node['id']})"
        for key, value in saved.items():
            # the editor adds widgets of its own to ComfyUI's nodes, such as an upload button
            if key not in inputs and spec.get("python_module", "").startswith("custom_nodes."):
                problems.append(f"{name}: the setting {key} is gone")
            kind, options = (list(inputs.get(key) or []) + [None, None])[:2]
            options = options if isinstance(options, dict) else {}
            choices = kind if isinstance(kind, list) else options.get("options") if kind == "COMBO" else None
            if kind == "COMFY_DYNAMICCOMBO_V3":
                choices = [choice["key"] for choice in options["options"]]
            if choices is not None:
                if value not in choices and not FILE_RE.search(str(value)):
                    problems.append(f"{name}: {key} is {value!r}, which is no longer one of {choices}")
            elif kind in ("INT", "FLOAT") and isinstance(value, (int, float)):
                low, high = options.get("min", value), options.get("max", value)
                if not low <= value <= high:
                    problems.append(f"{name}: {key} is {value}, outside {low} to {high}")
        for slot in node.get("inputs") or []:
            if slot.get("link") is not None and slot["name"].split(".")[0] not in inputs:
                problems.append(f"{name}: the linked input {slot['name']} is gone")
    return problems


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:8188")
    ap.add_argument("--pack-dir", required=True)
    ap.add_argument("--config", required=True)
    ap.add_argument("--log")
    ap.add_argument("--pack-name", help="folder name under custom_nodes, if it differs from --pack-dir")
    args = ap.parse_args()
    url = args.url.rstrip("/")
    pack = Path(args.pack_dir).resolve()
    name = args.pack_name or pack.name
    cfg_path = Path(args.config)
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    fails = []

    def fail(msg):
        fails.append(msg)
        print("FAIL:", msg, flush=True)

    if args.log and Path(args.log).exists():
        log = Path(args.log).read_text("utf8", "ignore")
        for line in log.splitlines():
            if "IMPORT FAILED" in line and name in line:
                fail(f"ComfyUI could not import the pack: {line.strip()}")
        m = re.search(r"Traceback \(most recent call last\):(?:.|\n)*?" + re.escape(name) + r"(?:.|\n)*?\n(\S[^\n]*Error[^\n]*)", log)
        if m:
            fail(f"a traceback in the server log mentions the pack: {m.group(1)}")

    _, body = get(url + "/object_info")
    info = json.loads(body)
    declared = set()
    for py in pack.rglob("*.py"):
        if "tests" in py.parts or ".github" in py.parts:
            continue
        declared |= set(re.findall(r"node_id\s*=\s*[\"']([\w.-]+)[\"']", py.read_text("utf8", "ignore")))
    declared |= set(cfg.get("nodes", []))
    missing = sorted(declared - set(info))
    print(f"{len(declared)} nodes declared in the pack, {len(declared) - len(missing)} registered")
    for t in missing:
        fail(f"node {t} is defined in the pack but ComfyUI did not register it")
    prefix = cfg.get("node_prefix")
    if prefix and not any(k.startswith(prefix) for k in info):
        fail(f"no registered node starts with {prefix}")

    workflows = sorted((pack / cfg.get("examples_dir", "example_workflows")).glob("*.json"))
    _, body = get(url + "/api/workflow_templates")
    listed = sorted(json.loads(body).get(name, []))
    expected = sorted(wf.stem for wf in workflows)
    if not expected or listed != expected:
        fail(f"template browser lists {listed} for {name}, expected {expected}")
    else:
        print(f"{len(listed)} workflow templates listed")
    for wf in workflows:
        try:
            workflow = json.loads(wf.read_text(encoding="utf-8"))
            types = node_types(workflow)
        except Exception as e:  # noqa: BLE001
            fail(f"{wf.name} is not readable JSON: {e}")
            continue
        gone = sorted(t for t in types if t not in info and t not in FRONTEND_ONLY)
        for t in gone:
            fail(f"{wf.name} uses node {t}, which this ComfyUI does not have (renamed or removed?)")
        for problem in stale_settings(workflow, info):
            fail(f"{wf.name}: {problem}")

    _, body = get(url + "/extensions")
    served = json.loads(body)
    web = cfg.get("web_dir")
    if web:
        local = sorted(p.relative_to(pack / web).as_posix() for p in (pack / web).rglob("*.js"))
        for rel in local:
            hits = [s for s in served if s.endswith("/" + rel) and f"/{name}/" in s]
            if not hits:
                fail(f"ComfyUI does not list the pack's script {web}/{rel} under /extensions")
                continue
            status, _ = get(url + hits[0])
            if status != 200:
                fail(f"{hits[0]} answered {status}")
        print(f"{len(local)} web script(s) served")

    for item in cfg.get("routes", []):
        req = urllib.request.Request(url + item["path"], b"", {"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                answer = json.loads(r.read())
        except urllib.error.URLError as e:
            fail(f"{item['path']} failed: {e}")
            continue
        if any(answer.get(k) != v for k, v in item["expect"].items()):
            fail(f"{item['path']} answered {answer}, expected {item['expect']}")

    for item in cfg.get("smoke_prompts", []):
        path = cfg_path.parent / item["file"]
        prompt = json.loads(path.read_text(encoding="utf-8"))
        client = str(uuid.uuid4())
        res = post(url + "/prompt", {"prompt": prompt, "client_id": client})
        if "prompt_id" not in res or res.get("node_errors"):
            fail(f"{path.name} was refused: {json.dumps(res)[:600]}")
            continue
        pid, deadline, entry = res["prompt_id"], time.time() + item.get("timeout", 300), None
        while time.time() < deadline:
            _, body = get(f"{url}/history/{pid}")
            entry = json.loads(body).get(pid)
            if entry and entry.get("status"):  # history gets the entry once the run has ended
                break
            time.sleep(1)
        else:
            fail(f"{path.name} did not finish within {item.get('timeout', 300)} s")
            continue
        status = entry["status"]
        if status.get("status_str") != "success":
            err = next((m[1] for m in status.get("messages", []) if m[0] == "execution_error"), {})
            fail(f"{path.name} failed in {err.get('node_type')}: {err.get('exception_message', '').strip()}")
            continue
        outputs = entry.get("outputs", {})
        for nid, words in item.get("expect_text", {}).items():
            text = "\n".join(map(str, outputs.get(nid, {}).get("text") or []))
            if words not in text:
                fail(f"{path.name}: node {nid} ({prompt[nid]['class_type']}) reported {text!r}, not {words!r}")
        print(f"{path.name} ran")

    for item in cfg.get("refused_prompts", []):
        path = cfg_path.parent / item["file"]
        res = post(url + "/prompt", {"prompt": json.loads(path.read_text(encoding="utf-8")), "client_id": str(uuid.uuid4())})
        if "prompt_id" in res:
            fail(f"{path.name} was queued, but it has to be refused without an API key")
        elif item["expect"] not in res.get("body", ""):
            fail(f"{path.name} was refused without saying {item['expect']!r}: {json.dumps(res)[:600]}")
        else:
            print(f"{path.name} was refused, as it should be")

    if fails:
        print(f"{len(fails)} problem(s)")
        sys.exit(1)
    print("Backend checks passed.")


if __name__ == "__main__":
    main()
