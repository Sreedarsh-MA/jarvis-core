"""GUI macro recorder for JARVIS.

Records global mouse and keyboard activity while the user works in a target
application, then replays it with pynput. Macros are saved to
JARVIS_MEMORY/macros.dat, DPAPI-encrypted under the current Windows account.

Safety rules:
  - Keyboard capture is opt-in; mouse-only is the default.
  - Keys pressed while a password/login/banking-style window is foreground are
    skipped and never stored.
  - Key contents are never printed or logged; summaries report counts only.
  - Playback can always be aborted with F10 and releases held inputs on exit.
"""
import base64
import ctypes
import json
import os
import re
import threading
import time

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
MEMORY_DIR = os.path.join(BASE_DIR, "JARVIS_MEMORY")
MACROS_FILE = os.path.join(MEMORY_DIR, "macros.dat")

_ENTROPY = b"JARVIS-macros-v1"
_HEADER_DPAPI = "JARVIS-MACRO-1\n"
_HEADER_PLAIN = "JARVIS-MACRO-PLAIN-1\n"
_MAX_EVENTS = 5000
_DRAG_INTERVAL = 0.025
_SENSITIVE_TITLE = re.compile(
    r"(password|passwd|login|log in|sign in|sign-in|1password|bitwarden|keepass|"
    r"lastpass|dashlane|bank|banking|wallet|seed phrase|recovery key|"
    r"two[- ]factor|2fa|authenticator|checkout|payment)",
    re.I,
)
_active_lock = threading.Lock()


# ---- Storage ----------------------------------------------------------------
def _dpapi_encrypt(raw):
    try:
        import win32crypt
        return win32crypt.CryptProtectData(
            raw, "JARVIS macros", _ENTROPY, None, None, 0
        )
    except Exception:
        return None


def _dpapi_decrypt(blob):
    import win32crypt
    _description, raw = win32crypt.CryptUnprotectData(
        blob, _ENTROPY, None, None, 0
    )
    return raw


def _load_store():
    if not os.path.exists(MACROS_FILE):
        return {"version": 1, "macros": {}}
    with open(MACROS_FILE, "r", encoding="utf-8") as f:
        content = f.read()
    header, _, body = content.partition("\n")
    try:
        blob = base64.b64decode(body.strip())
        if header.strip() == _HEADER_DPAPI.strip():
            data = json.loads(_dpapi_decrypt(blob).decode("utf-8"))
        elif header.strip() == _HEADER_PLAIN.strip():
            data = json.loads(blob.decode("utf-8"))
        else:
            raise ValueError("unknown format")
    except Exception as e:
        raise ValueError(
            f"macro store unreadable ({e.__class__.__name__}); file left untouched"
        ) from e
    if not isinstance(data, dict) or not isinstance(data.get("macros"), dict):
        raise ValueError("macro store has an unexpected structure")
    return data


def _save_store(store):
    os.makedirs(MEMORY_DIR, exist_ok=True)
    raw = json.dumps(store, ensure_ascii=False).encode("utf-8")
    blob = _dpapi_encrypt(raw)
    if blob is not None:
        payload = _HEADER_DPAPI + base64.b64encode(blob).decode("ascii")
    else:
        payload = _HEADER_PLAIN + base64.b64encode(raw).decode("ascii")
    tmp = MACROS_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(payload)
    os.replace(tmp, MACROS_FILE)
    return "dpapi" if blob is not None else "plain"


# ---- Helpers ----------------------------------------------------------------
def _clean_name(name):
    cleaned = re.sub(r"[^A-Za-z0-9_-]", "-", str(name or "").strip())
    return cleaned.strip("-_")[:40].lower()


def _screen_bounds():
    """(x, y, width, height) of the virtual desktop, covering all monitors."""
    try:
        u = ctypes.windll.user32
        w = u.GetSystemMetrics(78) or u.GetSystemMetrics(0)
        h = u.GetSystemMetrics(79) or u.GetSystemMetrics(1)
        return (u.GetSystemMetrics(76), u.GetSystemMetrics(77), w, h)
    except Exception:
        return (0, 0, 1920, 1080)


def _safe_title(title):
    title = " ".join(str(title or "").split())[:120]
    if not title or _SENSITIVE_TITLE.search(title):
        return ""
    return title


def _foreground_title():
    try:
        import win32gui
        return win32gui.GetWindowText(win32gui.GetForegroundWindow()) or ""
    except Exception:
        return ""


def is_sensitive_title(title):
    """True when a window title looks like a password/login/banking surface."""
    return bool(title and _SENSITIVE_TITLE.search(str(title)))


def sensitive_window_active():
    """Return (is_sensitive, safe_title) for the current foreground window."""
    title = _foreground_title()
    if is_sensitive_title(title):
        return True, ""
    return False, _safe_title(title)


def _title_at_point(x, y):
    try:
        import win32gui
        hwnd = win32gui.WindowFromPoint((int(x), int(y)))
        root = win32gui.GetAncestor(hwnd, 2) or hwnd
        return win32gui.GetWindowText(root) or ""
    except Exception:
        return ""


def windows_matching(title_substring):
    """Return visible windows whose title contains the text, topmost first."""
    try:
        import win32gui
    except Exception:
        return []
    needle = str(title_substring or "").strip().lower()
    if not needle:
        return []
    found = []

    def _collect(hwnd, _extra):
        if not win32gui.IsWindowVisible(hwnd):
            return
        title = win32gui.GetWindowText(hwnd)
        if title and needle in title.lower():
            found.append((hwnd, title))

    try:
        win32gui.EnumWindows(_collect, None)
    except Exception:
        return []
    return found


def window_title(hwnd):
    try:
        import win32gui
        if win32gui.IsWindow(hwnd):
            return win32gui.GetWindowText(hwnd) or ""
    except Exception:
        pass
    return ""


def _find_window(title_substring):
    found = windows_matching(title_substring)
    return found[0] if found else None


def activate_window(hwnd):
    try:
        import win32api
        import win32con
        import win32gui
        import win32process
    except Exception:
        return False
    if win32gui.IsIconic(hwnd):
        try:
            win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
        except Exception:
            pass
        time.sleep(0.2)
    if win32gui.GetForegroundWindow() == hwnd:
        return True
    try:
        win32gui.SetForegroundWindow(hwnd)
        time.sleep(0.15)
        if win32gui.GetForegroundWindow() == hwnd:
            return True
    except Exception:
        pass
    current = None
    attached = []
    try:
        current = win32api.GetCurrentThreadId()
        fg = win32gui.GetForegroundWindow()
        threads = [win32process.GetWindowThreadProcessId(fg)[0] if fg else 0]
        threads.append(win32process.GetWindowThreadProcessId(hwnd)[0])
        for tid in threads:
            if tid and tid != current and tid not in attached:
                if win32process.AttachThreadInput(tid, current, True):
                    attached.append(tid)
        win32gui.BringWindowToTop(hwnd)
        win32gui.SetForegroundWindow(hwnd)
        time.sleep(0.25)
        return win32gui.GetForegroundWindow() == hwnd
    except Exception:
        return False
    finally:
        if current is not None:
            for tid in attached:
                try:
                    win32process.AttachThreadInput(tid, current, False)
                except Exception:
                    pass


def focus_window_by_title(title_substring, attempts=3, delay=0.35):
    """Focus the topmost window whose title contains the text; return its title or None."""
    for attempt in range(max(1, attempts)):
        found = _find_window(title_substring)
        if found:
            hwnd, title = found
            return title if activate_window(hwnd) else None
        if attempt + 1 < attempts:
            time.sleep(delay)
    return None


def _focus_window(title_substring):
    return bool(focus_window_by_title(title_substring, attempts=1))


def _key_spec(key):
    """Serialize a pynput key without keeping a reference to it."""
    try:
        char = getattr(key, "char", None)
        if char is not None:
            return {"key": str(char), "special": False}
    except Exception:
        pass
    name = getattr(key, "name", None)
    if name:
        return {"key": str(name), "special": True}
    return None


def _to_pynput_key(spec, keyboard_module):
    if spec.get("special"):
        return getattr(keyboard_module.Key, str(spec.get("key", "")), None)
    char = spec.get("key")
    if not char:
        return None
    try:
        return keyboard_module.KeyCode.from_char(str(char))
    except Exception:
        return None


# ---- Recording --------------------------------------------------------------
def macro_record(name, duration_seconds=30, capture_keys=False,
                 description="", overwrite=False):
    """Record global mouse (and opt-in keyboard) events for a few seconds."""
    try:
        from pynput import keyboard, mouse
    except Exception as e:
        return (
            "Error: macro recording needs pynput "
            f"({e.__class__.__name__}). Install: pip install pynput==1.8.2"
        )

    name = _clean_name(name)
    if not name:
        return "Error: macro name must contain letters or digits."
    try:
        duration = max(3, min(300, int(duration_seconds or 30)))
    except (TypeError, ValueError):
        return "Error: duration_seconds must be between 3 and 300."

    if not _active_lock.acquire(blocking=False):
        return "Error: another macro is already recording or playing."

    events = []
    state = {"buttons": set(), "last_drag": 0.0, "skipped_keys": 0,
             "suppressed": set(), "target_title": ""}
    lock = threading.Lock()
    stop = threading.Event()
    title_cache = {"at": 0.0, "sensitive": False, "title": ""}
    start = [0.0]

    def sensitive_now():
        now = time.monotonic()
        if now - title_cache["at"] > 0.5:
            title = _foreground_title()
            title_cache["title"] = title
            title_cache["sensitive"] = bool(title and _SENSITIVE_TITLE.search(title))
            title_cache["at"] = now
        return title_cache["sensitive"]

    def add(event):
        with lock:
            if len(events) >= _MAX_EVENTS:
                stop.set()
                return
            event["t"] = round((time.monotonic() - start[0]) * 1000, 1)
            events.append(event)

    def on_click(x, y, button, pressed):
        if stop.is_set():
            return False
        if pressed and not state["target_title"]:
            state["target_title"] = _safe_title(_title_at_point(x, y))
        if pressed:
            state["buttons"].add(button)
        else:
            state["buttons"].discard(button)
        add({
            "type": "mouse_click", "x": int(x), "y": int(y),
            "button": getattr(button, "name", "left"), "pressed": bool(pressed),
        })

    def on_scroll(x, y, dx, dy):
        if stop.is_set():
            return False
        add({
            "type": "mouse_scroll", "x": int(x), "y": int(y),
            "dx": int(dx), "dy": int(dy),
        })

    def on_move(x, y):
        if stop.is_set() or not state["buttons"]:
            return
        now = time.monotonic()
        if now - state["last_drag"] < _DRAG_INTERVAL:
            return
        state["last_drag"] = now
        add({"type": "mouse_drag", "x": int(x), "y": int(y)})

    def on_press(key):
        if key == keyboard.Key.f9:
            stop.set()
            return False
        if not capture_keys:
            return
        if sensitive_now():
            spec = _key_spec(key)
            if spec:
                state["suppressed"].add(json.dumps(spec, sort_keys=True))
                state["skipped_keys"] += 1
            return
        spec = _key_spec(key)
        if spec:
            add({"type": "key", **spec, "pressed": True})

    def on_release(key):
        if key == keyboard.Key.f9:
            stop.set()
            return False
        if not capture_keys:
            return
        spec = _key_spec(key)
        if not spec:
            return
        token = json.dumps(spec, sort_keys=True)
        if token in state["suppressed"]:
            state["suppressed"].discard(token)
            return
        add({"type": "key", **spec, "pressed": False})

    mode = "plain"
    try:
        store = _load_store()
        if name in store["macros"] and not overwrite:
            return (
                f"Error: macro '{name}' already exists. "
                "Pass overwrite=true to replace it."
            )

        label = f"'{name}'"
        print(f"[JARVIS] Recording {label} in 3 seconds. Press F9 to stop.", flush=True)
        for i in (3, 2, 1):
            print(f"  {i}...", flush=True)
            time.sleep(1.0)
        print(
            f"[JARVIS] RECORDING {label} for up to {duration}s"
            f" ({'mouse + keyboard' if capture_keys else 'mouse only'}).",
            flush=True,
        )

        start[0] = time.monotonic()
        deadline = start[0] + duration
        mouse_listener = mouse.Listener(
            on_click=on_click, on_scroll=on_scroll, on_move=on_move
        )
        key_listener = keyboard.Listener(on_press=on_press, on_release=on_release)
        mouse_listener.start()
        key_listener.start()
        try:
            while not stop.is_set() and time.monotonic() < deadline:
                time.sleep(0.05)
        finally:
            stop.set()
            mouse_listener.stop()
            key_listener.stop()
            mouse_listener.join(timeout=2)
            key_listener.join(timeout=2)

        elapsed = round(time.monotonic() - start[0], 1)
        with lock:
            captured = list(events)
        if not captured:
            return (
                "Error: no input captured, so the macro was not saved. "
                "Interact with the target app during the recording window."
            )

        key_events = sum(1 for e in captured if e["type"] == "key")
        focus_title = state["target_title"] or _safe_title(title_cache["title"])
        store["macros"][name] = {
            "description": " ".join(str(description or "").split())[:200],
            "created": time.strftime("%Y-%m-%d %H:%M:%S"),
            "duration_seconds": elapsed,
            "screen": list(_screen_bounds()),
            "window_title": focus_title,
            "events": captured,
            "key_events": key_events,
            "skipped_key_events": int(state["skipped_keys"]),
            "capture_keys": bool(capture_keys),
        }
        mode = _save_store(store)
    except Exception as e:
        return f"Error recording macro: {e}"
    finally:
        _active_lock.release()

    how = "encrypted with Windows DPAPI" if mode == "dpapi" else "stored locally (DPAPI unavailable)"
    skipped = (
        f", {state['skipped_keys']} key events skipped in sensitive windows"
        if state["skipped_keys"] else ""
    )
    return (
        f"Recorded macro '{name}': {len(captured)} events in {elapsed}s "
        f"({key_events} key events{skipped}). Saved {how}. "
        f"Replay with macro_play."
    )


# ---- Playback ---------------------------------------------------------------
def _replay_events(events, speed, repeat, abort, keyboard_module,
                   keyboard_controller, mouse_controller, buttons, bounds,
                   sleep=time.sleep):
    """Replay events; return (played, skipped, aborted). Controllers are
    injected so the sequence can be tested without touching real input."""
    x_origin, y_origin, width, height = bounds
    pressed_keys = set()
    pressed_buttons = set()
    played = 0
    skipped = 0
    aborted = False
    try:
        for _ in range(repeat):
            prev_t = 0.0
            for event in events:
                if abort.is_set():
                    aborted = True
                    break
                t = float(event.get("t", 0.0))
                delay = max(0.0, (t - prev_t) / 1000.0 / speed)
                prev_t = t
                if delay > 5.0:
                    delay = 5.0
                end = time.monotonic() + delay
                while time.monotonic() < end:
                    if abort.is_set():
                        aborted = True
                        break
                    sleep(min(0.05, max(0.0, end - time.monotonic())))
                if aborted:
                    break

                kind = event.get("type")
                if kind not in ("mouse_click", "mouse_scroll", "mouse_drag", "key"):
                    skipped += 1
                    continue

                if kind.startswith("mouse_"):
                    x, y = int(event.get("x", 0)), int(event.get("y", 0))
                    if not (x_origin <= x < x_origin + width
                            and y_origin <= y < y_origin + height):
                        skipped += 1
                        continue
                    if kind == "mouse_click":
                        mouse_controller.position = (x, y)
                        button = getattr(
                            buttons, str(event.get("button", "left")), buttons.left
                        )
                        if event.get("pressed"):
                            mouse_controller.press(button)
                            pressed_buttons.add(button)
                        else:
                            mouse_controller.release(button)
                            pressed_buttons.discard(button)
                        played += 1
                    elif kind == "mouse_scroll":
                        mouse_controller.position = (x, y)
                        mouse_controller.scroll(
                            int(event.get("dx", 0)), int(event.get("dy", 0))
                        )
                        played += 1
                    else:
                        mouse_controller.position = (x, y)
                        played += 1
                    continue

                key = _to_pynput_key(event, keyboard_module)
                if key is None:
                    skipped += 1
                    continue
                if event.get("pressed"):
                    keyboard_controller.press(key)
                    pressed_keys.add(key)
                else:
                    keyboard_controller.release(key)
                    pressed_keys.discard(key)
                played += 1
            if aborted:
                break
            if repeat > 1:
                sleep(0.5)
    finally:
        for key in list(pressed_keys):
            try:
                keyboard_controller.release(key)
            except Exception:
                pass
        for button in list(pressed_buttons):
            try:
                mouse_controller.release(button)
            except Exception:
                pass
    return played, skipped, aborted


def macro_play(name, speed=1.0, repeat=1, focus_window=True):
    """Replay a saved macro. F10 aborts; held inputs are released on exit."""
    try:
        from pynput import keyboard, mouse
    except Exception as e:
        return (
            "Error: macro playback needs pynput "
            f"({e.__class__.__name__}). Install: pip install pynput==1.8.2"
        )

    name = _clean_name(name)
    if not name:
        return "Error: macro name must contain letters or digits."
    try:
        speed = max(0.25, min(4.0, float(1.0 if speed is None else speed)))
    except (TypeError, ValueError):
        return "Error: speed must be a number between 0.25 and 4."
    try:
        repeat = max(1, min(10, int(1 if repeat is None else repeat)))
    except (TypeError, ValueError):
        return "Error: repeat must be between 1 and 10."

    if not _active_lock.acquire(blocking=False):
        return "Error: another macro is already recording or playing."

    listener = None
    try:
        store = _load_store()
        macro = store["macros"].get(name)
        if not macro:
            return f"Error: macro '{name}' not found. Use macro_list to see saved macros."
        events = macro.get("events") or []
        if not events:
            return f"Error: macro '{name}' has no recorded events."

        focused = ""
        if focus_window and macro.get("window_title"):
            if _focus_window(macro["window_title"]):
                focused = f" Focused window '{macro['window_title']}'."

        abort = threading.Event()

        def on_press(key):
            if key == keyboard.Key.f10:
                abort.set()
                return False

        listener = keyboard.Listener(on_press=on_press)
        listener.start()
        print(
            f"[JARVIS] Replaying '{name}' in 3 seconds. Press F10 to abort.",
            flush=True,
        )
        for _ in (3, 2, 1):
            if abort.wait(1.0):
                break
            print("  ...", flush=True)

        played = skipped = 0
        aborted = abort.is_set()
        if not aborted:
            print(
                f"[JARVIS] PLAYING '{name}' at {speed:g}x, {repeat} repeat(s).",
                flush=True,
            )
            played, skipped, aborted = _replay_events(
                events, speed, repeat, abort, keyboard,
                keyboard.Controller(), mouse.Controller(), mouse.Button,
                _screen_bounds(),
            )
        if aborted:
            return (
                f"Playback of '{name}' was aborted. "
                "All held keys and mouse buttons were released."
                + focused
            )
        extra = (
            f" {skipped} events skipped (off-screen or unsupported keys)."
            if skipped else ""
        )
        return (
            f"Played macro '{name}': {played} events at {speed:g}x, "
            f"{repeat} repeat(s).{extra}{focused}"
        )
    except KeyboardInterrupt:
        return "Playback aborted by keyboard interrupt."
    except Exception as e:
        return f"Error playing macro: {e}"
    finally:
        if listener is not None:
            try:
                listener.stop()
            except Exception:
                pass
        _active_lock.release()


# ---- Management -------------------------------------------------------------
def macro_list():
    try:
        store = _load_store()
    except Exception as e:
        return f"Error: {e}"
    macros = store.get("macros", {})
    if not macros:
        return "No GUI macros saved yet. Record one with macro_record."
    lines = []
    for name in sorted(macros):
        macro = macros[name] or {}
        events = macro.get("events") or []
        keys = int(macro.get("key_events", 0))
        parts = [
            f"{int(float(macro.get('duration_seconds', 0)))}s",
            f"{len(events)} events",
            f"{keys} keys",
        ]
        if macro.get("window_title"):
            parts.append(f"window: {macro['window_title']}")
        if macro.get("created"):
            parts.append(f"saved {macro['created']}")
        line = f"• {name}: " + ", ".join(parts)
        if macro.get("description"):
            line += f" — {macro['description']}"
        lines.append(line)
    return "\n".join(lines)


def macro_delete(name):
    name = _clean_name(name)
    if not name:
        return "Error: macro name must contain letters or digits."
    if not _active_lock.acquire(blocking=False):
        return "Error: another macro is already recording or playing."
    try:
        store = _load_store()
        if name not in store["macros"]:
            return f"Error: macro '{name}' not found."
        del store["macros"][name]
        _save_store(store)
        return f"Deleted macro '{name}'."
    except Exception as e:
        return f"Error deleting macro: {e}"
    finally:
        _active_lock.release()
