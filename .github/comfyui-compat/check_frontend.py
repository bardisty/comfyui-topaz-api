"""Check a node pack's frontend scripts in a real browser against a running ComfyUI.

For each node layout (the classic canvas, and Nodes 2.0 where the frontend has it) this:
  1. opens ComfyUI in headless Chromium and waits for the pack's nodes to register
  2. checks the pack's extensions registered
  3. adds every pack node to a graph, checks the custom widgets compat.json lists, and hands each node a fake run
     report through onExecuted, the way ComfyUI does after a run, then checks the report shows on the node
  4. opens every example workflow and checks none of the pack's nodes come up missing
  5. runs the free example through the frontend twice, once with the result arriving before the server's answer to the
     queue request, and checks the real report shows
Any uncaught error from one of the pack's scripts fails the run.

usage: python check_frontend.py --url http://127.0.0.1:8188 --pack-dir PATH --config compat.json [--shots DIR]
"""
import argparse
import json
import re
import sys
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

MARK = "compat check: report line"


def history(url, pid):
    with urllib.request.urlopen(f"{url}/history/{pid}", timeout=30) as r:
        return json.loads(r.read()).get(pid)


class Run:
    def __init__(self, args, cfg):
        self.url = args.url.rstrip("/")
        self.pack = Path(args.pack_dir).resolve()
        self.name = args.pack_name or self.pack.name
        self.cfg = cfg
        self.examples_dir = self.pack / cfg.get("examples_dir", "example_workflows")
        self.fe = cfg.get("frontend", {})
        self.cfg_dir = Path(args.config).parent
        self.shots = Path(args.shots) if args.shots else None
        self.fails = []
        self.errors = []
        self.warnings = []  # shown when a report goes missing
        self.held = None  # the server's messages, while a job is being queued

    def fail(self, mode, msg):
        self.fails.append(f"[{mode}] {msg}")
        print(f"FAIL [{mode}]: {msg}", flush=True)

    def shot(self, page, name):
        if self.shots:
            self.shots.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(self.shots / f"{name}.png"))

    def page_errors_from_pack(self, since):
        mine = []
        for mode, text in self.errors[since:]:
            if self.name in text or self.cfg.get("node_prefix", "\0") in text:
                mine.append(text)
        return mine

    def relay(self, socket):
        """Pass the server's messages on to the page, except while self.held collects them."""
        def on_message(message):
            if self.held is None:
                socket.send(message)
            else:
                self.held.append((socket, message))
        socket.connect_to_server().on_message(on_message)

    def open(self, browser, mode):
        page = browser.new_page(viewport={"width": 1600, "height": 1000})
        page.route_web_socket(re.compile(r"/ws(\?|$)"), self.relay)

        # Keep the test layout and notification preferences in this page without changing the server.
        def browser_settings(route):
            if route.request.method != "GET":
                return route.continue_()
            response = route.fetch()
            settings = response.json()
            settings["Comfy.TutorialCompleted"] = True
            settings["Comfy.VueNodes.Enabled"] = mode == "nodes2"
            settings["Comfy.Notification.ShowVersionUpdates"] = False
            route.fulfill(response=response, json=settings)

        page.route("**/api/settings", browser_settings)
        page.on("pageerror", lambda e: self.errors.append((mode, f"page error: {e}\n{getattr(e, 'stack', '')}")))
        page.on("console", lambda m: m.type == "error" and self.errors.append(
            (mode, f"console error: {m.text} @ {m.location.get('url', '')}")))
        page.on("console", lambda m: m.type == "warning" and self.warnings.append(
            (mode, f"console warning: {m.text} @ {m.location.get('url', '')}")))
        page.goto(self.url + "/")
        first = self.nodes[0]
        page.wait_for_function(
            "(t) => window.app && window.LiteGraph && window.LiteGraph.registered_node_types && "
            "window.LiteGraph.registered_node_types[t] && window.app.rootGraph",
            arg=first, timeout=180_000)
        page.wait_for_timeout(1500)
        page.keyboard.press("Escape")
        # note which nodes the server's "executed" messages reach, to explain a missing report
        page.evaluate("""() => {
          window.__compat = { executed: {} };
          window.comfyAPI.api.api.addEventListener("executed", (e) => {
            const d = e.detail || {};
            window.__compat.executed[String(d.display_node ?? d.node)] = Object.keys(d.output || {});
          });
        }""")
        return page

    def check_extensions(self, page, mode):
        names = page.evaluate("() => (window.app.extensions || []).map(e => e.name)")
        for want in self.fe.get("extensions", []):
            if want not in names:
                self.fail(mode, f"extension {want} did not register")

    def check_nodes(self, page, mode):
        report = self.fe.get("report_widget") or {}
        result = page.evaluate(
            """async ({nodes, report, mark, created, onExec}) => {
              const raf = () => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
              const graph = window.app.rootGraph;
              graph.clear();
              const out = [];
              const textOf = (w) => {
                const v = w.value != null ? String(w.value) : "";
                const el = w.element;
                const t = el ? (el.querySelector?.("textarea")?.value ?? el.textContent ?? "") : "";
                return v + "\\n" + t;
              };
              let x = 0;
              for (const type of nodes) {
                const r = { type, problems: [] };
                out.push(r);
                let node;
                try {
                  node = window.LiteGraph.createNode(type);
                  if (!node) { r.problems.push("createNode returned nothing"); continue; }
                  node.pos = [x, 0]; x += 450;
                  graph.add(node);
                } catch (e) { r.problems.push("adding the node threw: " + (e?.stack || e)); continue; }
                await raf();
                for (const [input, wtype] of Object.entries(created[type] || {})) {
                  const w = node.widgets?.find(w => w.name === input);
                  if (!w) r.problems.push(`widget ${input} is missing`);
                  else if (wtype && w.type !== wtype) r.problems.push(`widget ${input} is ${w.type}, expected ${wtype}`);
                }
                if (report.prefix && type.startsWith(report.prefix)) {
                  try {
                    node.onExecuted?.({ text: [mark, "WARNING: " + mark + " 2"] });
                  } catch (e) { r.problems.push("onExecuted threw with a text report: " + (e?.message || e)); }
                  await raf(); await raf();
                  const w = node.widgets?.find(w => w.name === report.widget);
                  if (!w) r.problems.push(`no ${report.widget} widget after a run report`);
                  else if (!textOf(w).includes(mark)) r.problems.push(`the ${report.widget} widget does not show the report text`);
                }
                for (const ex of onExec.filter(e => e.node === type)) {
                  try { node.onExecuted?.(ex.message); }
                  catch (e) { r.problems.push("onExecuted threw: " + (e?.message || e)); continue; }
                  await raf();
                  for (const [name, val] of Object.entries(ex.expect_widget_values || {})) {
                    const w = node.widgets?.find(w => w.name === name);
                    if (!w || w.value !== val) r.problems.push(`widget ${name} is ${w?.value}, expected ${val} after onExecuted`);
                  }
                }
              }
              return out;
            }""",
            {"nodes": self.nodes, "report": report, "mark": MARK,
             "created": self.fe.get("widgets_on_create", {}), "onExec": self.fe.get("on_executed", [])})
        for r in result:
            for p in r["problems"]:
                self.fail(mode, f"{r['type']}: {p}")
        print(f"[{mode}] {len(result)} nodes added and given a report")

    def check_examples_load(self, page, mode):
        prefix = self.cfg.get("node_prefix", "\0")
        for wf in sorted(self.examples_dir.glob("*.json")):
            data = json.loads(wf.read_text(encoding="utf-8"))
            try:
                missing = page.evaluate(
                    """async ({data, name, prefix}) => {
                      await window.app.loadGraphData(data, true, true, name);
                      await new Promise(r => setTimeout(r, 300));
                      const reg = window.LiteGraph.registered_node_types;
                      return window.app.rootGraph.nodes.filter(n => n.type?.startsWith(prefix) && !reg[n.type]).map(n => n.type);
                    }""", {"data": data, "name": wf.stem, "prefix": prefix})
            except Exception as e:  # noqa: BLE001
                self.fail(mode, f"{wf.name} did not open: {e}")
                continue
            page.keyboard.press("Escape")
            for t in sorted(set(missing)):
                self.fail(mode, f"{wf.name} opens with {t} missing")
        print(f"[{mode}] example workflows opened")

    def wait_for_entry(self, pid, timeout):
        deadline = time.time() + timeout
        while time.time() < deadline:
            entry = history(self.url, pid)
            if entry and entry.get("status"):
                return entry
            time.sleep(1)
        return None

    def queue_current(self, page, mode, label, timeout, late_answer=False):
        # An estimate takes milliseconds. On a slow machine its result can reach the page before the server's answer to
        # the queue request, and frontend 1.61 and newer drop the results of a job they don't know yet. So that every
        # run has the same order, hold either the results or the answer back.
        self.held = None if late_answer else []
        res = page.evaluate(
            """async (lateAnswer) => {
              // Queue the way the Run button does, so the frontend ties the job to the open workflow
              // (it ignores results for jobs it can't tie to the open workflow). The api call is
              // wrapped only to read the job id from the server's answer.
              const api = window.comfyAPI.api.api;
              const original = api.queuePrompt;
              let answer = null, thrown = null;
              const fetchNow = window.fetch;
              if (lateAnswer) window.fetch = async (...args) => {
                const response = await fetchNow(...args);
                if (args[1]?.method === "POST" && String(args[0]?.url ?? args[0]).endsWith("/prompt")) {
                  await new Promise(r => setTimeout(r, 1000));
                }
                return response;
              };
              api.queuePrompt = async function (...args) {
                try { answer = await original.apply(this, args); return answer; }
                catch (e) { thrown = e; throw e; }
              };
              try { await window.app.queuePrompt(0, 1); }
              catch (e) { thrown = thrown || e; }
              finally { api.queuePrompt = original; window.fetch = fetchNow; }
              if (thrown) return { id: null, errors: String(thrown?.message || thrown) + " " + JSON.stringify(thrown?.response ?? "") };
              return { id: answer?.prompt_id ?? null, errors: answer?.node_errors ?? (answer ? null : "the frontend did not queue the graph") };
            }""", late_answer)
        held, self.held = self.held or [], None
        for socket, message in held:
            socket.send(message)
        if not res.get("id") or (res.get("errors") and res["errors"] != {}):
            self.fail(mode, f"{label} was refused: {json.dumps(res['errors'])[:600]}")
            return None
        entry = self.wait_for_entry(res["id"], timeout)
        if not entry:
            self.fail(mode, f"{label} did not finish within {timeout} s")
            return None
        if entry["status"].get("status_str") != "success":
            err = next((m[1] for m in entry["status"].get("messages", []) if m[0] == "execution_error"), {})
            self.fail(mode, f"{label} failed in {err.get('node_type')}: {str(err.get('exception_message', '')).strip()}")
            return None
        page.wait_for_timeout(1000)  # let the executed messages reach the nodes
        return entry

    def check_reports_after_run(self, page, mode, label, entry):
        report = self.fe.get("report_widget") or {}
        if not report.get("prefix"):
            return
        types = page.evaluate("() => Object.fromEntries(window.app.rootGraph.nodes.map(n => [n.id, n.type]))")
        texty = [nid for nid, o in entry.get("outputs", {}).items()
                 if o.get("text") and types.get(nid, "").startswith(report["prefix"])]
        if not texty:
            self.fail(mode, f"{label}: no {report['prefix']} node returned a report, so there was nothing to check")
        problems = page.evaluate(
            """({ids, report}) => {
              const out = [];
              for (const id of ids) {
                const node = window.app.rootGraph.getNodeById(isNaN(+id) ? id : +id);
                if (!node || !node.type?.startsWith(report.prefix)) continue;
                const w = node.widgets?.find(w => w.name === report.widget);
                if (!w) { out.push(`${node.type} (#${id}) shows no ${report.widget} after the run`); continue; }
                const v = (w.value != null ? String(w.value) : "") + (w.element?.textContent ?? "") + (w.element?.querySelector?.("textarea")?.value ?? "");
                if (!v.trim()) out.push(`${node.type} (#${id}) has an empty ${report.widget} after the run`);
              }
              return out;
            }""", {"ids": texty, "report": report})
        for p in problems:
            self.fail(mode, f"{label}: {p}")
        if problems:
            self.explain_missing_reports(page, mode, entry, report)

    def explain_missing_reports(self, page, mode, entry, report):
        """Print what the page got for each node, and what happens when its onExecuted is called by hand
        with the run's own output, so a missing report points at the message, the frontend or the script."""
        info = page.evaluate(
            """({outputs, report}) => {
              const out = [];
              for (const [id, output] of Object.entries(outputs)) {
                const node = window.app.rootGraph.getNodeById(isNaN(+id) ? id : +id);
                if (!node || !node.type?.startsWith(report.prefix)) continue;
                const seen = window.__compat?.executed?.[id];
                let manual;
                try {
                  node.onExecuted?.(output);
                  manual = node.widgets?.some(w => w.name === report.widget) ? "report appears" : "still no report";
                } catch (e) { manual = "throws " + String(e?.stack || e).slice(0, 500); }
                out.push(`#${id} ${node.type}: executed message ${seen ? "arrived with " + seen.join(",") : "never arrived"}; onExecuted by hand: ${manual}`);
              }
              return out;
            }""", {"outputs": entry.get("outputs", {}), "report": report})
        for line in info:
            print(f"  [{mode}] {line}")
        for m, text in self.warnings:
            if m == mode and (self.name in text or "Unhandled" in text or "executed" in text):
                print(f"  [{mode}] {text[:500]}")

    def run_examples(self, page, mode):
        for item in self.fe.get("run_examples", []):
            name = item["file"]
            wf = self.examples_dir / name
            for late_answer in (False, True):
                label = name + (", result first" if late_answer else "")
                # opened again for each run, so the second one can't pass on the first one's report
                page.evaluate("async ({d, n}) => { await window.app.loadGraphData(d, true, true, n); }",
                              {"d": json.loads(wf.read_text(encoding="utf-8")), "n": wf.stem})
                page.keyboard.press("Escape")
                # ComfyUI doesn't send a cached node's report again, so change an input that doesn't matter
                page.evaluate("({node, widget}) => { window.app.rootGraph.getNodeById(node).widgets.find(w => w.name === widget)"
                              ".value = 1 + Math.floor(Math.random() * 0xfffffe); }", item["vary"])
                entry = self.queue_current(page, mode, label, 600, late_answer)
                if entry:
                    self.check_reports_after_run(page, mode, label, entry)
                    self.shot(page, f"{mode}-{wf.stem}{'-result-first' if late_answer else ''}")
                    print(f"[{mode}] {label} ran")

    def main(self):
        with urllib.request.urlopen(self.url + "/object_info", timeout=60) as r:
            info = json.loads(r.read())
        prefix = self.cfg["node_prefix"]
        self.nodes = sorted(k for k in info if k.startswith(prefix))
        if not self.nodes:
            sys.exit(f"no {prefix} nodes are registered; run check_backend.py first")
        modes = self.fe.get("modes", ["classic", "nodes2"])
        with sync_playwright() as p:
            browser = p.chromium.launch()
            for mode in modes:
                since = len(self.errors)
                try:
                    page = self.open(browser, mode)
                except Exception as e:  # noqa: BLE001
                    self.fail(mode, f"ComfyUI did not finish loading in the browser: {e}")
                    continue
                for step in (self.check_extensions, self.check_nodes, self.check_examples_load, self.run_examples):
                    try:
                        step(page, mode)
                    except Exception as e:  # noqa: BLE001
                        self.fail(mode, f"{step.__name__} stopped: {e}")
                        self.shot(page, f"{mode}-{step.__name__}-error")
                for text in self.page_errors_from_pack(since):
                    self.fail(mode, text[:800])
                page.close()
            browser.close()
        others = [t for _, t in self.errors if t not in " ".join(self.fails)]
        if others:
            print(f"{len(others)} other console error(s) from the page (not failing the run):")
            for t in others[:20]:
                print("  ", t[:300])
        if self.fails:
            print(f"{len(self.fails)} problem(s)")
            sys.exit(1)
        print("Frontend checks passed.")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:8188")
    ap.add_argument("--pack-dir", required=True)
    ap.add_argument("--config", required=True)
    ap.add_argument("--shots")
    ap.add_argument("--pack-name", help="folder name under custom_nodes, if it differs from --pack-dir")
    a = ap.parse_args()
    Run(a, json.loads(Path(a.config).read_text(encoding="utf-8"))).main()
