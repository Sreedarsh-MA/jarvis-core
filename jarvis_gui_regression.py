"""GUI reliability tests: stubbed core/bridge, no model, network or user actions."""
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time
import types
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parent


def load_gui():
    core = types.ModuleType("jarvis")
    core.CANCEL_EVENT = threading.Event()
    core.MEMORY_DIR = core.SKILLS_DIR = str(ROOT)
    core.ACTIVE_MODEL, core.BACKEND, core.CLOUD_MODEL = "old", "local", "cloud"
    core.VOICE_ENABLED = core.AUTO_AUTHORIZE = core.VIDEO_MODE = False
    for provider in ("GROQ", "NVIDIA", "GEMINI", "OPENROUTER", "SILICONFLOW",
                     "ZAI", "BLUESMINDS", "CLOUDFLARE"):
        setattr(core, provider + "_DEFAULT_MODEL", provider.lower() + "-mock")
    core.GROQ_API_KEY = core.KIMI_API_KEY = "mock-only"
    core.requests = Mock()
    core.requests.get.side_effect = AssertionError("Network forbidden in regression tests")
    core.confirm_action = lambda label, detail, arguments=None: (
        core.console.input("Authorize execution? (y/N): ") == "y")
    core.chat_with_jarvis = lambda: None
    rich_console = types.ModuleType("rich.console")
    rich_console.Console = Mock()
    rich_console.Console.return_value.export_html.return_value = "<pre></pre>"
    rich_markdown = types.ModuleType("rich.markdown")
    rich_markdown.Markdown = str
    modules = {"jarvis": core, "jarvis_mcp": types.ModuleType("jarvis_mcp"),
               "webview": types.ModuleType("webview"), "rich": types.ModuleType("rich"),
               "rich.console": rich_console, "rich.markdown": rich_markdown}
    spec = importlib.util.spec_from_file_location("gui_under_test", ROOT / "jarvis_gui.py")
    gui = importlib.util.module_from_spec(spec)
    old_path = list(sys.path)
    try:
        with patch.dict(sys.modules, modules), patch.object(os, "chdir"):
            spec.loader.exec_module(gui)
    finally:
        sys.path[:] = old_path
    gui._installed = Mock(return_value=[{"name": "new", "kind": "fast"}])
    gui._load_settings = Mock(return_value={})
    gui._save_settings = Mock()
    return gui


class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.g = load_gui()
        self.api = self.g.Api()
        self.threads = []
        self.errors = []

    def tearDown(self):
        self.g._shutdown()
        for thread in self.threads:
            thread.join(2)
            self.assertFalse(thread.is_alive(), "Test thread did not exit")
        if isinstance(self.g._worker, threading.Thread):
            self.g._worker.join(2)
            self.assertFalse(self.g._worker.is_alive())
        self.assertEqual(self.errors, [])

    def spawn(self, fn):
        result = []
        def run():
            try:
                result.append(fn())
            except EOFError:
                result.append("EOF")
            except Exception as exc:
                self.errors.append(exc)
        thread = threading.Thread(target=run, daemon=True)
        self.threads.append(thread)
        thread.start()
        return thread, result

    def wait_for(self, predicate):
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            result = predicate()
            if result:
                return result
            threading.Event().wait(.001)
        self.fail("Timed out waiting for test state")

    def approval(self, previous=None):
        def current():
            with self.g._lock:
                value = self.g._state["approval"]
                return dict(value) if value and value["request_id"] != previous else None
        return self.wait_for(current)

    def online(self):
        self.g._worker = Mock()
        self.g._worker.is_alive.return_value = True
        self.g._state["session_active"] = True

    def test_approval_ids_duplicates_and_serial_metadata(self):
        first, answer1 = self.spawn(lambda: self.g._gui_confirm("one", "first detail"))
        req1 = self.approval()
        second, answer2 = self.spawn(lambda: self.g._gui_confirm("two", "second detail"))
        self.assertEqual(self.g._state["approval"], req1)
        self.assertFalse(self.api.approve(True))
        self.assertFalse(self.api.approve(True, "stale"))
        self.assertFalse(self.api.approve("yes", req1["request_id"]))
        self.assertTrue(self.api.approve(True, req1["request_id"]))
        self.assertFalse(self.api.approve(True, req1["request_id"]))
        first.join(1)
        req2 = self.approval(req1["request_id"])
        self.assertEqual((req2["label"], req2["detail"]), ("two", "second detail"))
        self.assertFalse(self.api.approve(True, req1["request_id"]))
        self.assertTrue(self.api.approve(False, req2["request_id"]))
        second.join(1)
        self.assertEqual((answer1, answer2), ([True], [False]))

    def test_timeout_and_generic_prompts_never_consume_chat(self):
        self.online()
        self.g._APPROVAL_TIMEOUT = .02
        self.assertTrue(self.api.send("yes, authorize (y/N)"))
        for prompt in ("Delete macro 'test' permanently? (y/N): ",
                       "Record keys? [Y/n]", "Continue? (yes/no)", "Continue? (N/y)"):
            self.assertEqual(self.g._gui_input(prompt), "n")
            self.assertEqual(self.g._input_q.qsize(), 1)
        self.assertIsNone(self.g._state["approval"])
        self.assertEqual(self.g._gui_input("Chat > "), "yes, authorize (y/N)")

    def test_expired_response_rejected_even_before_waiter_cleans_up(self):
        thread, answer = self.spawn(lambda: self.g._gui_input("Confirm? (y/N)"))
        req = self.approval()
        with self.g._lock:
            self.g._pending_approval["deadline"] = time.monotonic() - 1
        self.assertFalse(self.api.approve(True, req["request_id"]))
        self.api.stop()
        thread.join(1)
        self.assertEqual(answer, ["n"])

    def test_stop_denies_approval_discards_chat_but_keeps_commands_and_sources(self):
        self.online()
        with patch.object(self.g.os.path, "isfile", return_value=True), \
                patch.object(self.g.os, "remove") as remove:
            self.assertTrue(self.api.send("inspect", "C:/mock/source.png"))
            queued = self.api.set_online("groq")
            thread, answer = self.spawn(lambda: self.g._gui_confirm("delete", "source"))
            req = self.approval()
            result = self.api.stop()
            thread.join(1)
            self.assertEqual(result["discarded"], 1)
            self.assertEqual(answer, [False])
            self.assertTrue(self.g.jarvis.CANCEL_EVENT.is_set())
            self.assertFalse(self.api.approve(True, req["request_id"]))
            self.assertIn(queued["request_id"], self.g._pending_commands)
            self.assertEqual(self.g._input_q.get_nowait()["kind"], "set_online")
            remove.assert_not_called()

    def test_stop_racing_dequeue_discards_old_input(self):
        self.online()
        self.api.send("old")
        original_get = self.g._input_q.get
        def get(*args, **kwargs):
            item = original_get(*args, **kwargs)
            if isinstance(item, dict) and item.get("text") == "old":
                self.api.stop()
                self.api.send("fresh")
            return item
        with patch.object(self.g._input_q, "get", side_effect=get):
            self.assertEqual(self.g._gui_input("Chat > "), "fresh")
        self.assertFalse(self.g.jarvis.CANCEL_EVENT.is_set())

    def test_close_wakes_input_and_preserves_cancel_at_eof(self):
        thread, answer = self.spawn(lambda: self.g._gui_input("Chat > "))
        self.wait_for(lambda: self.g._state["waiting"])
        self.api.close()
        self.assertFalse(self.api.stop()["ok"])
        thread.join(1)
        self.assertEqual(answer, ["EOF"])
        self.assertTrue(self.g.jarvis.CANCEL_EVENT.is_set())
        self.assertFalse(self.api.send("late"))
        self.assertFalse(self.api.restart()["ok"])

    def test_close_wakes_approval(self):
        thread, answer = self.spawn(lambda: self.g._gui_input("Delete? (y/N)"))
        req = self.approval()
        self.api.close()
        thread.join(1)
        self.assertEqual(answer, ["EOF"])
        self.assertFalse(self.api.approve(True, req["request_id"]))
        self.assertTrue(self.g.jarvis.CANCEL_EVENT.is_set())

    def test_sentinel_does_not_clear_cancellation(self):
        self.g.jarvis.CANCEL_EVENT.set()
        self.g._input_q.put(self.g._INPUT_EOF)
        with self.assertRaises(EOFError):
            self.g._gui_input("Chat > ")
        self.assertTrue(self.g.jarvis.CANCEL_EVENT.is_set())

    def test_model_commands_apply_only_at_worker_boundary(self):
        self.online()
        self.assertFalse(self.api.set_model("bad", "new")["ok"])
        self.assertFalse(self.api.set_model("fast", "missing")["ok"])
        self.assertFalse(self.api.set_online("kimi")["ok"])
        self.assertFalse(self.api.set_online("__import__('os')")["ok"])
        replies = [self.api.set_model("fast", "new"), self.api.set_online("groq"),
                   self.api.set_offline()]
        self.assertTrue(all(reply["status"] == "queued" for reply in replies))
        self.assertEqual((self.g.jarvis.ACTIVE_MODEL, self.g.jarvis.BACKEND), ("old", "local"))
        self.g._save_settings.assert_not_called()
        self.assertEqual(len(self.api.poll()["model_pending"]), 3)
        saved_threads = []
        self.g._save_settings.side_effect = lambda data: saved_threads.append(threading.get_ident())
        self.api.send("next turn")
        thread, answer = self.spawn(lambda: self.g._gui_input("Chat > "))
        thread.join(1)
        self.assertEqual(answer, ["next turn"])
        self.assertEqual(saved_threads, [thread.ident] * 3)
        self.assertEqual((self.g.jarvis.ACTIVE_MODEL, self.g.jarvis.BACKEND), ("new", "local"))
        state = self.api.poll()
        self.assertEqual(state["model_pending"], [])
        self.assertTrue(all(r["status"] == "applied" for r in state["model_results"]))
        self.assertEqual(len(state["model_results"]), 3)

    def test_worker_revalidates_queued_models(self):
        self.online()
        self.api.set_model("fast", "new")
        self.g._installed.return_value = []
        self.api.send("continue")
        self.assertEqual(self.g._gui_input("Chat > "), "continue")
        self.assertEqual(self.g.jarvis.ACTIVE_MODEL, "old")
        self.assertEqual(self.api.poll()["model_results"][0]["status"], "error")

    def test_restart_busy_dead_and_concurrent_start(self):
        self.assertFalse(self.api.send("offline"))
        self.assertFalse(self.api.set_offline()["ok"])
        self.g.jarvis.chat_with_jarvis = lambda: self.g._gui_input("Chat > ")
        self.g._input_q.put({"kind": "chat", "epoch": 0, "text": "stale"})
        barrier = threading.Barrier(3)
        def start():
            barrier.wait(2)
            return self.api.restart()
        t1, first = self.spawn(start)
        t2, second = self.spawn(start)
        barrier.wait(2)
        t1.join(1)
        t2.join(1)
        self.assertEqual(sum(r[0]["ok"] for r in (first, second)), 1)
        self.wait_for(lambda: self.g._state["waiting"])
        self.assertTrue(self.g._input_q.empty())
        worker = self.g._worker
        self.assertFalse(self.api.restart()["ok"])
        self.assertIs(self.g._worker, worker)
        self.api.send("exit mocked session")
        worker.join(1)
        self.assertFalse(self.api.send("dead worker"))
        self.assertTrue(self.g.jarvis.CANCEL_EVENT.is_set())
        self.assertTrue(self.api.restart()["ok"])
        self.assertIsNot(self.g._worker, worker)

    def test_original_guard_decision_is_preserved(self):
        self.g._orig_confirm = Mock(return_value=False)
        self.assertFalse(self.g._gui_confirm("guarded", "detail", {"arg": "value"}))
        self.g._orig_confirm.assert_called_once_with("guarded", "detail", {"arg": "value"})
        self.g._orig_confirm.return_value = True
        self.assertTrue(self.g._gui_confirm("safe", "detail"))
        self.api.stop()
        self.assertFalse(self.g._gui_confirm("safe", "detail"))


FRONTEND_TEST = r'''
const assert = require('node:assert/strict');
const vm = require('node:vm');
const source = require('node:fs').readFileSync(0, 'utf8');
const elements = new Map();
function element() {
  const classes = new Set();
  return {value: '', textContent: '', style: {}, children: [], listeners: {},
    scrollHeight: 100, scrollTop: 0, clientHeight: 100,
    classList: {add: x => classes.add(x), remove: x => classes.delete(x),
      contains: x => classes.has(x), toggle: (x, on) => on ? classes.add(x) : classes.delete(x)},
    addEventListener(name, fn) { this.listeners[name] = fn; },
    appendChild(node) { this.children.push(node); }, focus() {}, remove() {}};
}
function get(id) { if (!elements.has(id)) elements.set(id, element()); return elements.get(id); }
const context = {document: {getElementById: get, createElement: element, addEventListener() {}},
  window: {addEventListener() {}}, setTimeout() {}, clearTimeout() {}};
const hooks = `globalThis.ui = {send, approve, setApproval, poll, modelQueued,
  bind(value) {api = value; setStatus({alive:true, waiting:true, guard:true});},
  shot(value) {attachment = value; renderShot();}, getShot() {return attachment;}};`;
vm.runInNewContext(source.replace(/\}\)\(\);\s*$/, hooks + '})();'), context);
(async () => {
  const ui = context.ui;
  assert.equal(get('statusText').textContent, 'DISCONNECTED');
  const snapshot = {alive:true, waiting:true, guard:true, model_pending:[], model_results:[]};
  let calls = 0;
  const api = {send: async () => {calls++; return false;}, poll: async () => snapshot};
  ui.bind(api);
  const shot = {path:'mock.png', name:'mock', preview:'mock'};
  get('input').value = 'original'; ui.shot(shot);
  await ui.send();
  assert.equal(get('input').value, 'original'); assert.equal(ui.getShot(), shot);
  assert.equal(get('thread').children.length, 0);
  api.send = async () => {throw Error('disconnected');};
  await ui.send();
  assert.equal(get('statusText').textContent, 'DISCONNECTED');
  assert.equal(ui.getShot(), shot); assert.equal(get('input').value, 'original');
  ui.bind(api);
  let resolveSend;
  api.send = () => {calls++; return new Promise(resolve => {resolveSend = resolve;});};
  const sending = ui.send();
  get('input').value = 'typed while pending'; get('input').listeners.input();
  await ui.send(); assert.equal(calls, 2);
  resolveSend(true); await sending;
  assert.equal(get('input').value, 'typed while pending');
  assert.equal(ui.getShot(), null); assert.equal(get('thread').children.length, 1);
  const req = id => ({request_id:id, label:'same label', detail:id});
  ui.setApproval(req('A'));
  api.approve = async () => false;
  await ui.approve(true);
  assert.equal(get('scrim').classList.contains('open'), true);
  assert.match(get('toast').textContent, /not accepted/);
  ui.setApproval(req('B'));
  assert.equal(get('guardDetail').textContent, 'B');
  let resolveApproval, approvalCalls = 0;
  api.approve = (ok, id) => {
    approvalCalls++; assert.equal(ok, true); assert.equal(id, 'B');
    return new Promise(resolve => {resolveApproval = resolve;});
  };
  const approving = ui.approve(true);
  await ui.approve(true); assert.equal(approvalCalls, 1);
  ui.setApproval(req('C'));
  resolveApproval(true); await approving;
  assert.equal(get('guardDetail').textContent, 'C');
  assert.equal(get('scrim').classList.contains('open'), true);
  ui.setApproval(req('B')); // An older in-flight poll cannot reopen an acknowledged modal.
  assert.equal(get('guardDetail').textContent, 'C');
  api.restart = async () => ({ok:false, error:'busy'});
  await get('btnRestart').listeners.click();
  assert.equal(get('scrim').classList.contains('open'), true);
  assert.equal(get('thread').children.length, 1);
  assert.equal(get('toast').textContent, 'busy');
  ui.modelQueued({ok:true, status:'queued', request_id:'model'});
  assert.match(get('modelPending').textContent, /pending/);
  assert.match(get('toast').textContent, /not active/);
  snapshot.model_results = [{status:'applied'}];
  await ui.poll();
  assert.equal(get('modelPending').textContent, '');
  assert.equal(get('toast').textContent, 'Model change applied');
  api.poll = async () => {throw Error('offline');}; await ui.poll();
  assert.equal(get('statusText').textContent, 'DISCONNECTED');
  console.log('Frontend mocked-promise regressions passed');
})().catch(error => {console.error(error); process.exitCode = 1;});
'''


class FrontendTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "Node not installed; no dependency is added")
    def test_frontend_mocked_promises(self):
        html = (ROOT / "jarvis_ui" / "index.html").read_text(encoding="utf-8")
        script = html.split("<script>", 1)[1].split("</script>", 1)[0]
        result = subprocess.run([shutil.which("node"), "-e", FRONTEND_TEST], input=script,
                                encoding="utf-8", capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
