"""JARVIS desktop shell: a pywebview window over the existing CLI core.

The CLI stays the source of truth (jarvis.py). This module swaps the
terminal I/O for queues and a recorded Rich console the web UI drains, so
every slash command, tool and guard rail keeps working unchanged.
"""

import base64
import io
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
import traceback
import uuid

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
os.chdir(BASE_DIR)
sys.path.insert(0, BASE_DIR)

if sys.stdout is None:  # pythonw has no console
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = open(os.path.join(BASE_DIR, "JARVIS_MEMORY", "gui_error.log"),
                      "a", encoding="utf-8", buffering=1)

import webview
from rich.console import Console
from rich.markdown import Markdown

import jarvis
import jarvis_mcp


class _Sink(io.TextIOBase):
    def write(self, text):
        return len(text)

    def flush(self):
        pass

    def isatty(self):
        return False


console = Console(file=_Sink(), record=True, width=96)
jarvis.console = console

_lock = threading.Lock()
_startup_lock = threading.Lock()
_confirmation_lock = threading.RLock()
_confirmation_context = threading.local()
_shutdown_event = threading.Event()
_input_q = queue.Queue()
_INPUT_EOF = object()
_input_epoch = 0
_APPROVAL_TIMEOUT = 120.0
_pending_approval = None
_pending_commands = {}
_command_results = []
_state = {"waiting": False, "approval": None, "stream": None,
          "session_active": False, "pull": None}
_worker = None

SETTINGS_FILE = os.path.join(jarvis.MEMORY_DIR, "gui_settings.json")
CODER_MODEL = "qwen2.5-coder:7b"
# id, label, key attribute on jarvis, default model, hint
CLOUD_PROVIDERS = (
    ("groq", "GROQ", "GROQ_API_KEY", jarvis.GROQ_DEFAULT_MODEL, "free · very fast"),
    ("nvidia", "NVIDIA NIM", "NVIDIA_API_KEY", jarvis.NVIDIA_DEFAULT_MODEL, "hosted open models"),
    ("freellm", "FREELLM ROUTER", "FREELLM_API_KEY", "auto", "localhost:3001 · free tiers"),
    ("gemini", "GEMINI", "GEMINI_API_KEY", jarvis.GEMINI_DEFAULT_MODEL, "long context"),
    ("openrouter", "OPENROUTER", "OPENROUTER_API_KEY", jarvis.OPENROUTER_DEFAULT_MODEL, "one key · free models"),
    ("siliconflow", "SILICONFLOW", "SILICONFLOW_API_KEY", jarvis.SILICONFLOW_DEFAULT_MODEL, "china · needs balance"),
    ("zai", "Z.AI / GLM", "ZAI_API_KEY", jarvis.ZAI_DEFAULT_MODEL, "china · needs recharge"),
    ("bluesminds", "BLUESMINDS", "BLUESMINDS_API_KEY", jarvis.BLUESMINDS_DEFAULT_MODEL, "$100 credits · flaky gateway"),
    ("cloudflare", "CLOUDFLARE", "CLOUDFLARE_API_TOKEN", jarvis.CLOUDFLARE_DEFAULT_MODEL, "needs account ID"),
    ("openai", "OPENAI", "OPENAI_API_KEY", "gpt-4o-mini", "paid key"),
    ("kimi", "KIMI / MOONSHOT", "KIMI_API_KEY", "kimi-k2.6", "long context"),
)
# Providers kept in the bay but not selectable. Kimi's account is suspended
# ("insufficient balance"); drop it from this set once the account is topped up.
DISABLED_PROVIDERS = {"kimi": "account suspended"}
_FAST_HINTS = ("granite", ":1b", ":2b", ":3b", "tiny", "phi", "llama3.2:latest")
_CODE_HINTS = ("coder", "codestral", "deepseek", "starcoder", "codeqwen")
_STRONG_HINTS = (":7b", ":8b", ":9b", ":13b", ":14b", ":27b", ":32b",
                 "gemma4", "llama3.1:8b")


def _classify(name):
    low = (name or "").lower()
    if any(h in low for h in _CODE_HINTS):
        return "code"
    if any(h in low for h in _FAST_HINTS):
        return "fast"
    if any(h in low for h in _STRONG_HINTS):
        return "strong"
    return "general"


def _load_settings():
    try:
        with open(SETTINGS_FILE, encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return {}


def _save_settings(data):
    try:
        with open(SETTINGS_FILE, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2)
    except Exception:
        pass


def _installed():
    try:
        res = jarvis.requests.get("http://localhost:11434/api/tags", timeout=3)
        if res.status_code == 200:
            out = []
            for m in res.json().get("models", []):
                name = m.get("name", "")
                out.append({"name": name,
                            "size_gb": round(m.get("size", 0) / 1e9, 1),
                            "kind": _classify(name)})
            return out
    except Exception:
        pass
    return []


def _cloud_providers():
    return [{"id": pid, "label": label, "model": model, "hint": hint,
             "ready": bool(getattr(jarvis, keyattr, "")),
             "disabled": DISABLED_PROVIDERS.get(pid, "")}
            for pid, label, keyattr, model, hint in CLOUD_PROVIDERS]


def _use_cloud(pid):
    """Switch to a cloud backend; returns its model name or None if no key."""
    for item in _cloud_providers():
        if item["id"] == pid and item["ready"] and not item["disabled"]:
            jarvis.BACKEND = pid
            jarvis.CLOUD_MODEL = item["model"]
            return item["model"]
    return None


def _mcp_state():
    return [{"name": name, "enabled": bool(cfg.get("enabled")),
             "description": str(cfg.get("description", ""))}
            for name, cfg in sorted(jarvis_mcp._read_config().get("servers", {}).items())
            if isinstance(cfg, dict)]


def _apply_saved_model():
    data = _load_settings()
    saved = data.get("active")
    available = saved and saved in [m["name"] for m in _installed()]
    with _lock:
        if _shutdown_event.is_set():
            return
        if available:
            jarvis.ACTIVE_MODEL = saved
            jarvis.BACKEND = "local"
        if data.get("mode") == "online":
            _use_cloud(data.get("online"))
        jarvis.VIDEO_MODE = bool(data.get("video_mode"))


def _request_approval(prompt):
    global _pending_approval
    with _lock:
        epoch = _input_epoch
    # Also held by _gui_confirm: metadata and the entire guard lifetime are serial.
    with _confirmation_lock:
        request = {"request_id": uuid.uuid4().hex, "event": threading.Event(),
                   "answer": None, "deadline": time.monotonic() + _APPROVAL_TIMEOUT}
        with _lock:
            if _shutdown_event.is_set():
                raise EOFError
            if jarvis.CANCEL_EVENT.is_set() or epoch != _input_epoch:
                return "n"
            label, detail = getattr(_confirmation_context, "details", ("Confirmation", prompt))
            _pending_approval = request
            _state["approval"] = {"request_id": request["request_id"],
                                  "label": label, "detail": str(detail)[:800]}
        try:
            signalled = request["event"].wait(_APPROVAL_TIMEOUT)
            with _lock:
                if _shutdown_event.is_set():
                    raise EOFError
                return "y" if (signalled and request["answer"] is True
                               and not jarvis.CANCEL_EVENT.is_set()) else "n"
        finally:
            with _lock:
                if _pending_approval is request:
                    _pending_approval = None
                    _state["approval"] = None


def _gui_input(prompt=""):
    # Inspect the CLI prompt, never a queued user's text. Includes macro delete.
    if (re.search(r"\bauthorize\b", prompt or "", re.I) or
            re.search(r"[\[(]\s*(?:y(?:es)?\s*/\s*n(?:o)?|n(?:o)?\s*/\s*y(?:es)?)\s*[\])]",
                      prompt or "", re.I)):
        return _request_approval(prompt)
    with _lock:
        if _shutdown_event.is_set():
            jarvis.CANCEL_EVENT.set()
            raise EOFError
        _state["waiting"] = True
    try:
        while True:
            message = _input_q.get()
            with _lock:
                if message is _INPUT_EOF or _shutdown_event.is_set():
                    jarvis.CANCEL_EVENT.set()
                    raise EOFError
                if message["kind"] == "chat":
                    if message["epoch"] != _input_epoch:
                        continue  # Stop raced with dequeue; discard the old chat.
                    # Only a fresh chat at this turn boundary may resume work.
                    jarvis.CANCEL_EVENT.clear()
                    return message["text"]
            _execute_command(message)
    finally:
        with _lock:
            _state["waiting"] = False


console.input = _gui_input

_orig_confirm = jarvis.confirm_action


def _gui_confirm(label, detail, arguments=None):
    with _lock:
        epoch = _input_epoch
    with _confirmation_lock:
        with _lock:
            if (_shutdown_event.is_set() or jarvis.CANCEL_EVENT.is_set()
                    or epoch != _input_epoch):
                return False
        previous = getattr(_confirmation_context, "details", None)
        _confirmation_context.details = (label, detail)
        try:
            accepted = _orig_confirm(label, detail, arguments)
            with _lock:
                return bool(accepted and epoch == _input_epoch
                            and not _shutdown_event.is_set() and not jarvis.CANCEL_EVENT.is_set())
        finally:
            if previous is None:
                del _confirmation_context.details
            else:
                _confirmation_context.details = previous


jarvis.confirm_action = _gui_confirm


class _GuiRenderer:
    """Streams tokens to the window, then records the finished answer as one
    rendered block so it lands in the log exactly once."""

    def __init__(self):
        self.text = ""

    def add(self, piece):
        self.text += piece
        with _lock:
            _state["stream"] = self.text

    def finish(self):
        if self.text.strip():
            console.print(Markdown(self.text))
            console.print()
        with _lock:
            _state["stream"] = None


jarvis._StreamRenderer = _GuiRenderer

# The streaming backends print this label before the tokens; the UI has its own.
_SKIP_BLOCKS = {"* JARVIS", "✻ JARVIS", "✻ JARVIS PLAN"}


def _drain_html():
    try:
        doc = console.export_html(clear=True, inline_styles=True)
    except Exception:
        return ""
    match = re.search(r"<pre[^>]*>(.*)</pre>", doc, re.S)
    if not match:
        return ""
    fragment = match.group(1)
    plain = re.sub(r"<[^>]+>", "", fragment).replace("&nbsp;", " ").strip()
    if not plain or plain in _SKIP_BLOCKS:
        return ""
    return fragment.replace("background-color: #000000",
                            "background-color: rgba(34, 211, 238, .14)")


def _cancel_approval_locked():
    if _pending_approval is not None:
        _pending_approval["answer"] = False
        _pending_approval["event"].set()
    _state["approval"] = None


def _discard_inputs_locked(keep_commands=False):
    kept = []
    discarded = 0
    while True:
        try:
            message = _input_q.get_nowait()
        except queue.Empty:
            break
        if message is not _INPUT_EOF and message["kind"] == "chat":
            discarded += 1
        elif keep_commands and message is not _INPUT_EOF:
            kept.append(message)
    for message in kept:
        _input_q.put(message)
    if not keep_commands:
        for request in _pending_commands.values():
            _command_results.append({**request, "status": "cancelled"})
        _pending_commands.clear()
    return discarded


def _queue_command(kind, **values):
    with _lock:
        if (_shutdown_event.is_set() or not _state["session_active"]
                or not _worker or not _worker.is_alive()):
            return {"ok": False, "error": "Session is offline; restart first"}
        request = {"kind": kind, "request_id": uuid.uuid4().hex, **values}
        _pending_commands[request["request_id"]] = request
        _input_q.put(request)
        return {"ok": True, "status": "queued", "request_id": request["request_id"]}


def _validate_command(kind, role=None, name=None, provider=None):
    if kind == "set_model":
        if role not in ("fast", "code"):
            return "unknown slot"
        if not isinstance(name, str) or name not in [m["name"] for m in _installed()]:
            return "model not installed"
    elif kind == "set_online":
        if not any(p["id"] == provider and p["ready"] and not p["disabled"]
                   for p in _cloud_providers()):
            return "provider unavailable (disabled, unknown, or no API key)"
    elif kind != "set_offline":
        return "unknown model command"
    return None


def _execute_command(request):
    """Only _gui_input calls this, on the worker between chat turns."""
    request_id = request["request_id"]
    kind = request["kind"]
    try:
        error = _validate_command(kind, request.get("role"), request.get("name"),
                                  request.get("provider"))
        with _lock:
            if _shutdown_event.is_set() or request_id not in _pending_commands:
                return
            if error:
                result = {**request, "status": "error", "error": error}
            else:
                data = _load_settings()
                if kind == "set_model":
                    jarvis.ACTIVE_MODEL = request["name"]
                    jarvis.BACKEND = "local"
                    data.update({request["role"]: request["name"],
                                 "active": request["name"], "mode": "offline"})
                elif kind == "set_online":
                    if not _use_cloud(request["provider"]):
                        raise ValueError("provider no longer available")
                    data.update(mode="online", online=request["provider"])
                else:
                    jarvis.BACKEND = "local"
                    data["mode"] = "offline"
                _save_settings(data)
                result = {**request, "status": "applied"}
            _pending_commands.pop(request_id, None)
            _command_results.append(result)
    except Exception as exc:
        with _lock:
            if _pending_commands.pop(request_id, None) is not None:
                _command_results.append({**request, "status": "error", "error": str(exc)[:200]})


def _shutdown():
    global _input_epoch
    with _lock:
        _shutdown_event.set()
        jarvis.CANCEL_EVENT.set()
        _input_epoch += 1
        _state["session_active"] = False
        _cancel_approval_locked()
        _discard_inputs_locked()
        _input_q.put(_INPUT_EOF)


def _run_session():
    try:
        _apply_saved_model()
        if not _shutdown_event.is_set():
            jarvis.chat_with_jarvis()
    except EOFError:
        pass
    except Exception:
        with open(os.path.join(BASE_DIR, "JARVIS_MEMORY", "gui_error.log"),
                  "a", encoding="utf-8") as fh:
            traceback.print_exc(file=fh)
        console.print("[bold red]Session crashed. See JARVIS_MEMORY/gui_error.log[/bold red]")
    finally:
        with _lock:
            jarvis.CANCEL_EVENT.set()
            _state.update(waiting=False, session_active=False, stream=None)
            _cancel_approval_locked()
            _discard_inputs_locked()


def _start_worker():
    global _worker, _input_epoch
    with _startup_lock, _lock:
        if _shutdown_event.is_set():
            return {"ok": False, "error": "Window is closing"}
        if _worker and _worker.is_alive():
            return {"ok": False, "error": "Session is busy or still running; cannot restart"}
        # Never clear queues or replace a live worker.
        _input_epoch += 1
        _discard_inputs_locked()
        _cancel_approval_locked()
        _state.update(waiting=False, stream=None, session_active=True)
        jarvis.CANCEL_EVENT.clear()
        _worker = threading.Thread(target=_run_session, daemon=True)
        try:
            _worker.start()
        except Exception as exc:
            _worker = None
            _state["session_active"] = False
            jarvis.CANCEL_EVENT.set()
            return {"ok": False, "error": str(exc)[:200]}
        return {"ok": True, "status": "started"}


def _pull_worker(name):
    try:
        proc = subprocess.Popen(["ollama", "pull", name], stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True,
                                encoding="utf-8", errors="replace")
        for line in proc.stdout:
            line = line.strip()
            if line:
                with _lock:
                    _state["pull"] = {"model": name, "status": line[-160:]}
        proc.wait()
        with _lock:
            _state["pull"] = None if proc.returncode == 0 else {
                "model": name, "status": f"pull failed ({proc.returncode})"}
    except Exception as exc:
        with _lock:
            _state["pull"] = {"model": name, "status": f"error: {exc}"}


class Api:
    def poll(self):
        html = _drain_html()
        with _lock:
            stream = _state["stream"]
            approval = dict(_state["approval"]) if _state["approval"] else None
            waiting = _state["waiting"]
            pull = dict(_state["pull"]) if _state["pull"] else None
            pending = list(_pending_commands.values())
            results = list(_command_results)
            _command_results.clear()
            alive = bool(_state["session_active"] and _worker and _worker.is_alive())
            stopping = alive and jarvis.CANCEL_EVENT.is_set() and not waiting
            model = jarvis.ACTIVE_MODEL if jarvis.BACKEND == "local" else jarvis.CLOUD_MODEL
            status = f"{jarvis.BACKEND} · {model}"
        return {
            "html": html,
            "stream": stream,
            "approval": approval,
            "waiting": waiting,
            "alive": alive,
            "stopping": stopping,
            "model_pending": pending,
            "model_results": results,
            "status": status,
            "voice": jarvis.VOICE_ENABLED,
            "guard": not jarvis.AUTO_AUTHORIZE,
            "video": jarvis.VIDEO_MODE,
            "pull": pull,
        }

    def models(self):
        items = _installed()
        saved = _load_settings()
        active = jarvis.ACTIVE_MODEL if jarvis.BACKEND == "local" else None
        return {
            "installed": items,
            "active": active,
            "saved": {"fast": saved.get("fast"), "code": saved.get("code")},
            "coder_model": CODER_MODEL,
            "has_coder": any(m["kind"] == "code" for m in items),
            "cloud": {"providers": _cloud_providers(),
                      "active": jarvis.BACKEND if jarvis.BACKEND != "local" else ""},
            "mcp": _mcp_state(),
        }

    def set_model(self, role, name):
        error = _validate_command("set_model", role=role, name=name)
        if error:
            return {"ok": False, "error": error}
        return _queue_command("set_model", role=role, name=name)

    def set_online(self, provider):
        error = _validate_command("set_online", provider=provider)
        if error:
            return {"ok": False, "error": error}
        return _queue_command("set_online", provider=provider)

    def set_offline(self):
        return _queue_command("set_offline")

    def toggle_mcp(self, name, enabled):
        name = str(name or "").strip()
        if not jarvis_mcp._NAME_RE.match(name):
            return {"ok": False, "error": "unknown server"}
        data = jarvis_mcp._read_config()
        cfg = data.get("servers", {}).get(name)
        if not isinstance(cfg, dict):
            return {"ok": False, "error": "unknown server"}
        cfg["enabled"] = bool(enabled)
        try:
            with open(jarvis_mcp.CONFIG_FILE, "w", encoding="utf-8") as fh:
                json.dump(data, fh, indent=2)
        except Exception as exc:
            return {"ok": False, "error": f"could not save: {exc}"}
        return {"ok": True, "name": name, "enabled": cfg["enabled"]}

    def pull_coder(self):
        if _state.get("pull") or CODER_MODEL in [m["name"] for m in _installed()]:
            return False
        with _lock:
            _state["pull"] = {"model": CODER_MODEL, "status": "starting"}
        threading.Thread(target=_pull_worker, args=(CODER_MODEL,), daemon=True).start()
        return True

    def open_folder(self, kind):
        paths = {"project": BASE_DIR, "memory": jarvis.MEMORY_DIR,
                 "skills": jarvis.SKILLS_DIR}
        path = paths.get(kind)
        if not path or not os.path.isdir(path):
            return False
        os.startfile(path)
        return True

    def save_attachment(self, name, data_url):
        """Store a pasted or dropped image and return its path for see_screen."""
        try:
            head, _, payload = str(data_url or "").partition(",")
            mime = head.split(";")[0].replace("data:", "").strip().lower()
            ext = {"image/png": ".png", "image/jpeg": ".jpg",
                   "image/webp": ".webp", "image/gif": ".gif"}.get(mime)
            if not ext or not payload:
                return {"ok": False, "error": "unsupported image type"}
            raw = base64.b64decode(payload, validate=True)
            if len(raw) > 15 * 1024 * 1024:
                return {"ok": False, "error": "image too large (max 15 MB)"}
            folder = os.path.join(BASE_DIR, "JARVIS_MEMORY", "attachments")
            os.makedirs(folder, exist_ok=True)
            stem = re.sub(r"[^a-z0-9]+", "-", os.path.splitext(str(name))[0].lower())[:30].strip("-")
            path = os.path.join(folder, f"{time.strftime('%Y%m%d-%H%M%S')}-{stem or 'image'}{ext}")
            with open(path, "wb") as fh:
                fh.write(raw)
            return {"ok": True, "path": path, "name": os.path.basename(path)}
        except Exception as exc:
            return {"ok": False, "error": str(exc)[:200]}

    def send(self, text, image_path=""):
        text = (text or "").strip()
        image_path = str(image_path or "").strip()
        if image_path:
            if not os.path.isfile(image_path):
                return False
            note = (f"[The user attached a screenshot saved at {image_path}. "
                    "Call see_screen with image_path set to that path, read it, "
                    "then answer.]")
            text = f"{text}\n\n{note}" if text else note
        if not text:
            return False
        with _lock:
            if (_shutdown_event.is_set() or not _state["session_active"]
                    or not _worker or not _worker.is_alive()):
                return False
            _input_q.put({"kind": "chat", "epoch": _input_epoch, "text": text})
            return True

    def approve(self, ok, request_id=None):
        with _lock:
            request = _pending_approval
            if (type(ok) is not bool or not isinstance(request_id, str)
                    or request is None or request["request_id"] != request_id
                    or request["answer"] is not None
                    or time.monotonic() >= request["deadline"]
                    or _shutdown_event.is_set() or jarvis.CANCEL_EVENT.is_set()):
                return False
            request["answer"] = ok
            _state["approval"] = None
            request["event"].set()
            return True

    def stop(self):
        global _input_epoch
        with _lock:
            if _shutdown_event.is_set():
                return {"ok": False, "error": "Window is closing"}
            jarvis.CANCEL_EVENT.set()
            _input_epoch += 1
            _cancel_approval_locked()
            discarded = _discard_inputs_locked(keep_commands=True)
            return {"ok": True, "status": "stop_requested", "discarded": discarded,
                    "message": "Stop requested; running FFmpeg/network work may finish first"}

    def close(self):
        _shutdown()
        return True

    def mic(self):
        try:
            return jarvis.listen_from_mic(5) or ""
        except Exception as exc:
            return f"Voice Error: {exc}"

    def toggle_voice(self):
        jarvis.VOICE_ENABLED = not jarvis.VOICE_ENABLED
        if jarvis.VOICE_ENABLED:
            jarvis.init_voice()
        return jarvis.VOICE_ENABLED

    def toggle_guard(self):
        jarvis.AUTO_AUTHORIZE = not jarvis.AUTO_AUTHORIZE
        return not jarvis.AUTO_AUTHORIZE

    def toggle_video_mode(self):
        jarvis.VIDEO_MODE = not jarvis.VIDEO_MODE
        data = _load_settings()
        data["video_mode"] = jarvis.VIDEO_MODE
        _save_settings(data)
        return jarvis.VIDEO_MODE

    def restart(self):
        return _start_worker()


def _window_size():
    """pywebview sizes the window in logical pixels; clamp to the DPI-scaled
    work area so the window never opens taller than the screen."""
    try:
        import ctypes
        from ctypes import wintypes
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            pass
        user32 = ctypes.windll.user32
        scale = (user32.GetDpiForSystem() or 96) / 96
        rect = wintypes.RECT()
        user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0)  # SPI_GETWORKAREA
        work_w = (rect.right - rect.left) / scale
        work_h = (rect.bottom - rect.top) / scale
        width = max(int(min(1120, work_w - 60)), 860)
        height = max(int(min(760, work_h - 40)), 560)
        return (width, height,
                max(int((work_w - width) / 2), 0),
                max(int((work_h - height) / 2), 0))
    except Exception:
        return 1120, 700, 120, 80


def _ui_port():
    """pywebview picks any port 1023-65535, and Edge refuses some of them
    (ERR_UNSAFE_PORT). Stay in a range Chromium always allows."""
    import socket
    for port in range(8765, 8800):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    return None


def main():
    index = os.path.join(BASE_DIR, "jarvis_ui", "index.html")
    width, height, x, y = _window_size()
    window = webview.create_window(
        "J.A.R.V.I.S", url=index, js_api=Api(),
        width=width, height=height, x=x, y=y, min_size=(820, 520),
        background_color="#04070d",
    )
    window.events.closing += _shutdown
    window.events.closed += _shutdown
    _start_worker()
    try:
        webview.start(debug=False, http_port=_ui_port())
    finally:
        _shutdown()


if __name__ == "__main__":
    main()
