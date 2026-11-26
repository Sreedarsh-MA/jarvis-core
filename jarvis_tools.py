import os
import sys
import re
import shutil
import hashlib
import tempfile
import time
import platform
import psutil
import subprocess
import json
import ctypes

# Fix Windows DPI scaling for accurate clicks
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(1)
except Exception:
    pass

# Inline run_macro implementation (previously in jarvis_tools/run_macro.py)
def run_macro(macro_json: str) -> str:
    """Execute a list of OS actions described in JSON.

    JSON format:
      {"actions": [
        {"type": "mkdir",   "path": "C:\\\\Some\\\\Folder"},
        {"type": "move",    "src": "C:\\\\src.txt", "dst": "C:\\\\dst.txt"},
        {"type": "delete",  "path": "C:\\\\file.txt"},
        {"type": "open",    "path": "C:\\\\file.pdf or URL"},
        {"type": "launch",  "app": "notepad.exe", "args": []}
      ]}
    Returns a line-by-line summary of every step.
    """
    import json as _json
    try:
        data = _json.loads(macro_json) if isinstance(macro_json, str) else macro_json
    except _json.JSONDecodeError as e:
        return f"Macro JSON decode error: {e}"

    actions = data.get("actions", [])
    if not isinstance(actions, list) or not actions:
        return "Macro error: 'actions' must be a non-empty list."

    logs = []
    for idx, act in enumerate(actions, start=1):
        if not isinstance(act, dict):
            logs.append(f"#{idx}: Invalid action format, skipping.")
            continue
        typ = str(act.get("type", "")).lower()
        try:
            if typ == "mkdir":
                path = str(act.get("path", "")).strip()
                if not path:
                    raise ValueError("Missing 'path'.")
                os.makedirs(path, exist_ok=True)
                logs.append(f"#{idx} OK  Created folder '{path}'.")

            elif typ == "move":
                src = str(act.get("src", "")).strip()
                dst = str(act.get("dst", "")).strip()
                if not src or not dst:
                    raise ValueError("Missing 'src' or 'dst'.")
                shutil.move(src, dst)
                logs.append(f"#{idx} OK  Moved '{src}' -> '{dst}'.")

            elif typ == "delete":
                path = str(act.get("path", "")).strip()
                if not path:
                    raise ValueError("Missing 'path'.")
                if os.path.isdir(path):
                    shutil.rmtree(path)
                    logs.append(f"#{idx} OK  Deleted folder '{path}'.")
                else:
                    os.remove(path)
                    logs.append(f"#{idx} OK  Deleted file '{path}'.")

            elif typ == "open":
                path = str(act.get("path", "")).strip()
                if not path:
                    raise ValueError("Missing 'path'.")
                subprocess.Popen(["cmd", "/c", "start", "", path], shell=False)
                logs.append(f"#{idx} OK  Opened '{path}'.")

            elif typ == "launch":
                app = str(act.get("app", "")).strip()
                args = act.get("args", [])
                if not app:
                    raise ValueError("Missing 'app'.")
                if not isinstance(args, list):
                    args = [str(args)]
                subprocess.Popen([app] + [str(a) for a in args], shell=False)
                logs.append(f"#{idx} OK  Launched '{app}'.")

            elif typ == "write":
                path = str(act.get("path", "")).strip()
                content = str(act.get("content", ""))
                mode = str(act.get("mode", "w"))
                if not path:
                    raise ValueError("Missing 'path'.")
                os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
                with open(path, mode, encoding="utf-8") as f:
                    f.write(content)
                logs.append(f"#{idx} OK  Written to '{path}'.")

            elif typ == "copy":
                src = str(act.get("src", "")).strip()
                dst = str(act.get("dst", "")).strip()
                if not src or not dst:
                    raise ValueError("Missing 'src' or 'dst'.")
                if os.path.isdir(src):
                    shutil.copytree(src, dst)
                else:
                    shutil.copy2(src, dst)
                logs.append(f"#{idx} OK  Copied '{src}' -> '{dst}'.")

            elif typ == "rename":
                src = str(act.get("src", "")).strip()
                dst = str(act.get("dst", "")).strip()
                if not src or not dst:
                    raise ValueError("Missing 'src' or 'dst'.")
                os.rename(src, dst)
                logs.append(f"#{idx} OK  Renamed '{src}' -> '{dst}'.")

            elif typ == "run":
                cmd = act.get("cmd", "")
                if not cmd:
                    raise ValueError("Missing 'cmd'.")
                if isinstance(cmd, list):
                    result = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
                else:
                    result = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=30)
                out = (result.stdout or "").strip() or (result.stderr or "").strip() or "Done."
                logs.append(f"#{idx} OK  Run '{str(cmd)[:60]}' -> {out[:120]}")

            else:
                logs.append(f"#{idx} ERR Unknown action type '{typ}'. Skipped.")
        except Exception as e:
            logs.append(f"#{idx} ERR Error in {typ}: {e}")

    return "\n".join(logs)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SKILLS_DIR = os.path.join(BASE_DIR, "JARVIS_SKILLS")
os.makedirs(SKILLS_DIR, exist_ok=True)

def get_screen_coordinates(x_norm, y_norm):
    """
    Maps normalized 0-1000 coordinates to actual screen resolution.
    Used for 'Computer Use' patterns.
    """
    try:
        import pyautogui
        screen_w, screen_h = pyautogui.size()
        real_x = int((x_norm / 1000) * screen_w)
        real_y = int((y_norm / 1000) * screen_h)
        return real_x, real_y
    except Exception as e:
        return None

def win_click_coord(x_norm, y_norm):
    """Click screen using normalized coordinates (0-1000)."""
    try:
        import pyautogui
        coords = get_screen_coordinates(x_norm, y_norm)
        if coords:
            pyautogui.click(coords[0], coords[1])
            return f"Success: Clicked at {coords}"
        return "Error: Could not calculate coordinates."
    except Exception as e:
        return f"Click Error: {e}"

def win_verify_and_act(window_title, action_type, element_name, value=None, button_text=None):
    """
    Validation Loop: Foreground Check -> Element Verify -> Action.
    Prevents clicking wrong things.
    """
    try:
        from pywinauto import Application
        import pyautogui

        # 1. Foreground Check
        app = Application(backend="uia").connect(title_re=f".*{window_title}.*", timeout=5)
        window = app.window(title_re=f".*{window_title}.*")
        if not window.is_visible():
            window.set_focus()

        # 2. Element Verification
        if button_text:
            element = window.child_window(title=button_text, control_type="Button")
        else:
            element = window.child_window(auto_id=element_name)

        if not element.exists():
            return f"Error: Element {element_name} not found in {window_title}."

        # 3. Action
        if action_type == "click":
            try:
                element.invoke()
            except Exception:
                element.click_input()
            return f"Success: Verified and clicked {element_name}."
        elif action_type == "type":
            blocked = _uia_sensitive_block(window)
            if blocked:
                return blocked
            element.set_text(value)
            return f"Success: Verified and typed into {element_name}."

        return "Error: Invalid action_type."
    except Exception as e:
        return f"Validation Error: {e}"

def win_click_element(window_title, element_name, button_text=None):
    """
    Clicks a UI element using the Microsoft UI Automation (UIA) backend.
    More reliable than pixel coordinates.
    """
    try:
        from pywinauto import Application
        app = Application(backend="uia").connect(title_re=f".*{window_title}.*", timeout=5)
        window = app.window(title_re=f".*{window_title}.*")

        if button_text:
            element = window.child_window(title=button_text, control_type="Button")
        else:
            element = window.child_window(auto_id=element_name)
            if not element.exists():
                element = window.child_window(title=element_name, control_type="Button")
            if not element.exists():
                element = window.child_window(title=element_name)

        try:
            element.invoke()
        except Exception:
            element.click_input()
        return f"Success: Clicked {element_name if not button_text else button_text} in {window_title}."
    except Exception as e:
        return f"UIA Error: {e}"

def win_type_text(window_title, element_name, text, button_text=None):
    """Types text into a specific UI element."""
    try:
        from pywinauto import Application
        app = Application(backend="uia").connect(title_re=f".*{window_title}.*", timeout=5)
        window = app.window(title_re=f".*{window_title}.*")

        blocked = _uia_sensitive_block(window)
        if blocked:
            return blocked

        if button_text:
            element = window.child_window(title=button_text, control_type="Edit")
        else:
            element = window.child_window(auto_id=element_name)

        element.set_text(text)
        return f"Success: Typed {len(str(text))} character(s) into {element_name}."
    except Exception as e:
        return f"UI Typing Error: {e}"

def win_get_ui_tree(window_title):
    """Dumps the UI tree of a window to help Jarvis find element IDs."""
    try:
        from pywinauto import Application
        app = Application(backend="uia").connect(title_re=f".*{window_title}.*", timeout=5)
        window = app.window(title_re=f".*{window_title}.*")
        return window.print_control_identifiers()
    except Exception as e:
        return f"UI Tree Error: {e}"

# ----------------- MoviePy & Media Helpers -----------------
def _configure_clip(clip, start=None, duration=None, position=None):
    if start is not None:
        if hasattr(clip, "with_start"):
            clip = clip.with_start(start)
        elif hasattr(clip, "set_start"):
            clip = clip.set_start(start)
    if duration is not None:
        if hasattr(clip, "with_duration"):
            clip = clip.with_duration(duration)
        elif hasattr(clip, "set_duration"):
            clip = clip.set_duration(duration)
    if position is not None:
        if hasattr(clip, "with_position"):
            clip = clip.with_position(position)
        elif hasattr(clip, "set_position"):
            clip = clip.set_position(position)
    return clip

def video_edit(operation, input_path="", output_path="", params_json="{}"):
    """Edit a video through the local FFmpeg MCP server (server: video).
    operation: info, trim, join, add_audio, add_sfx, color_grade, add_text,
    overlay, delogo, vertical, speed, subtitles, auto_captions, convert,
    extract_audio, extract_frame, silence_cut, loudnorm, pipeline,
    transition, stabilize, lut, freeze, ramp, stack, preview, export.
    input_path takes ';' between files for join, transition and stack.
    Operation options go in params_json, e.g. {"start":"3","end":"9","accurate":true}
    for trim, {"audio_path":"...","mode":"duck","volume":0.3} for add_audio,
    {"effects_json":[{"path":"...","time":"2.5","volume":0.8}]} for add_sfx,
    {"mode":"blur"} for vertical, {"speed":1.5} for speed,
    {"srt_path":"...","font_size":42} for subtitles,
    {"language":"ml","model":"tiny"} for auto_captions,
    {"x":10,"y":10,"w":120,"h":60,"start":"2","end":"9"} for delogo,
    {"threshold":"-35dB","min_silence":0.8,"padding":0.25} for silence_cut,
    {"lufs":-14,"true_peak":-1.5} for loudnorm,
    {"transition":"fade","duration":0.6} for transition,
    {"shakiness":5,"smoothing":10} for stabilize, {"lut_path":"...cube","strength":0.7} for lut,
    {"at":"4.5","duration":2} for freeze,
    {"sections":[{"start":0,"end":2,"speed":2}]} for ramp,
    {"layout":"hstack|vstack|grid"} for stack,
    {"platform":"shorts|reel|youtube1080|youtube4k|square|whatsapp|archive","fit":"pad|crop"} for export,
    {"start":"2.5","end":"6"} for a timed overlay,
    {"steps":[{"op":"trim","start":"3","end":"9"},{"op":"vertical","mode":"crop"}]}
    for pipeline (several edits in one call, output_path receives the result)."""
    ops = {
        "info": "video_info",
        "trim": "trim_video",
        "join": "concat_videos",
        "add_audio": "add_audio",
        "add_sfx": "add_sfx",
        "color_grade": "color_grade",
        "add_text": "add_text",
        "text_anim": "add_text",
        "overlay": "overlay_image",
        "delogo": "delogo",
        "vertical": "vertical_video",
        "autocrop": "autocrop_video",
        "speed": "change_speed",
        "subtitles": "burn_subtitles",
        "auto_captions": "auto_captions",
        "convert": "convert_video",
        "extract_audio": "extract_audio",
        "extract_frame": "extract_frame",
        "pipeline": "pipeline",
        "silence_cut": "silence_cut",
        "loudnorm": "normalize_loudness",
        "transition": "transition_videos",
        "stabilize": "stabilize_video",
        "lut": "apply_lut",
        "freeze": "freeze_frame",
        "ramp": "speed_ramp",
        "stack": "stack_videos",
        "preview": "preview_video",
        "export": "export_video",
    }
    op = str(operation or "").strip().lower()
    op = {"remove_logo": "delogo", "remove_watermark": "delogo",
          "remove_watermarks": "delogo", "logo_removal": "delogo",
          "watermark_removal": "delogo", "delogo": "delogo",
          "reframe": "vertical", "shorts": "vertical", "reels": "vertical",
          "crop_bars": "autocrop", "remove_bars": "autocrop",
          "black_bars": "autocrop", "letterbox": "autocrop", "pillarbox": "autocrop",
          "slowmo": "speed", "slow_mo": "speed", "speed_change": "speed",
          "caption": "subtitles", "captions": "subtitles",
          "autocaption": "auto_captions", "auto_caption": "auto_captions",
          "transcribe": "auto_captions", "sfx": "add_sfx",
          "sound_effect": "add_sfx", "sound_effects": "add_sfx",
          "crossfade": "transition", "dissolve": "transition", "xfade": "transition",
          "deshake": "stabilize", "steady": "stabilize", "stabilise": "stabilize",
          "lut3d": "lut", "freeze_frame": "freeze", "freezeframe": "freeze",
          "speed_ramp": "ramp", "speedramp": "ramp",
          "splitscreen": "stack", "split_screen": "stack", "side_by_side": "stack",
          "draft": "preview", "render": "export"}.get(op, op)
    op = {"remove_silence": "silence_cut", "cut_silence": "silence_cut",
          "dead_air": "silence_cut", "trim_silence": "silence_cut",
          "normalize": "loudnorm", "normalise": "loudnorm",
          "normalize_audio": "loudnorm", "louder": "loudnorm",
          "text_animation": "text_anim", "typewriter": "text_anim",
          "typewriter_text": "text_anim", "typing_text": "text_anim",
          "kinetic_text": "text_anim"}.get(op, op)
    if op not in ops:
        return "Error: operation must be one of: " + ", ".join(ops)
    try:
        args = json.loads(params_json or "{}") if isinstance(params_json, str) else dict(params_json)
    except (TypeError, ValueError):
        return "Error: params_json must be a JSON object."
    if not isinstance(args, dict):
        return "Error: params_json must be a JSON object."
    if op == "delogo" and any(k not in args for k in ("x", "y", "w", "h")):
        return "Error: delogo needs x, y, w and h (pixel box around the logo) in params_json."
    if op == "info":
        args["path"] = str(input_path or "").strip()
    elif op in ("join", "transition", "stack"):
        args["input_paths"] = [p.strip() for p in re.split(r"[;,]", str(input_path or "")) if p.strip()]
    else:
        args["input_path"] = str(input_path or "").strip()
    if op != "info":
        args["output_path"] = str(output_path or "").strip()
        if not args["output_path"]:
            return "Error: output_path is required."
    for key in ("start", "end", "duration", "timestamp", "offset"):
        if key in args and not isinstance(args[key], str):
            args[key] = str(args[key])
    if "effects_json" in args and not isinstance(args["effects_json"], str):
        args["effects_json"] = json.dumps(args["effects_json"])
    if op == "pipeline":
        steps = args.pop("steps", args.get("steps_json"))
        if not isinstance(steps, str):
            steps = json.dumps(steps)
        args["steps_json"] = steps
    if op in ("add_text", "text_anim") and "effect" in args:
        args.setdefault("animation", args.pop("effect"))
    elif op == "text_anim":
        args.setdefault("animation", "typewriter")
    return jarvis_mcp.mcp_call("video", ops[op], json.dumps(args), 290)


def voice_over(input_path, text, output_path="", voice="", language="Auto",
               mode="duck", offset="0", volume=1.0, instruct="", steps=8):
    """Narrate a clip in one call: VoiceStudio speaks the text, then FFmpeg lays it under the video.
    mode duck lowers the existing music under the narration, mix keeps both at full level,
    replace drops the original audio. voice is a VoiceStudio profile id (list_voices).
    Returns the new file path and the narration length."""
    video = str(input_path or "").strip()
    line = str(text or "").strip()
    if not video:
        return "Error: input_path is required."
    if not line:
        return "Error: text is required."
    dst = str(output_path or "").strip()
    if not dst:
        stem = os.path.splitext(os.path.basename(video))[0]
        dst = os.path.join(os.path.dirname(os.path.abspath(video)), f"{stem}_voiceover.mp4")
    try:
        asked = {"text": line, "steps": max(1, min(int(steps or 8), 32))}
    except (TypeError, ValueError):
        asked = {"text": line, "steps": 8}
    for key, value in (("language", language), ("profile_id", voice), ("instruct", instruct)):
        if str(value or "").strip():
            asked[key] = str(value).strip()
    made = jarvis_mcp.mcp_call("voicestudio", "generate_speech", json.dumps(asked), 300)
    try:
        info = json.loads(made)
    except (TypeError, ValueError):
        return f"Error: VoiceStudio returned no audio: {str(made)[:300]}"
    if not isinstance(info, dict) or not (info.get("output_path") or info.get("audio_url")):
        return f"Error: VoiceStudio returned no file path (set OMNIVOICE_MCP_OUTPUT_MODE=files): {str(made)[:300]}"
    audio_path = str(info.get("output_path") or "").strip()
    if not audio_path:
        # VoiceStudio without OMNIVOICE_MCP_BASE_PATH returns a local URL instead of a path.
        import tempfile
        import urllib.request
        fd, audio_path = tempfile.mkstemp(prefix="jarvis_vo_", suffix=".wav")
        os.close(fd)
        try:
            urllib.request.urlretrieve(info["audio_url"], audio_path)
        except Exception as exc:
            return f"Error: could not fetch narrated audio: {exc}"
    result = video_edit("add_audio", video, dst, json.dumps({
        "audio_path": audio_path,
        "mode": mode,
        "offset": offset,
        "volume": volume,
    }))
    if result.startswith("Error:"):
        return result
    return f"{result}\nNarration: {info.get('audio_duration_s', '?')}s. Source WAV: {audio_path}"


def _media_seconds(path):
    probe = shutil.which("ffprobe") or "ffprobe"
    try:
        proc = subprocess.run(
            [probe, "-v", "error", "-show_entries", "format=duration",
             "-of", "default=nw=1:nk=1", path],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=30, creationflags=0x08000000)
        return float((proc.stdout or "").strip() or 0)
    except (TypeError, ValueError, OSError, subprocess.SubprocessError):
        return 0.0


def music_for_video(video_path, theme, output_path="", volume=0.18, pick=1, fade_out=3.0):
    """Find and place background music for a video from a plain theme.
    Searches Openverse music with reusable licences, prefers a track long enough
    to cover the clip, downloads it, then ducks it under the existing audio.
    pick is 1-based; volume 0-4; fade_out in seconds."""
    video = str(video_path or "").strip().strip('"')
    if not video:
        return "Error: video_path is required."
    video = os.path.abspath(os.path.expanduser(video))
    if not os.path.isfile(video):
        return f"Error: video not found: {video}"
    try:
        volume = float(volume)
        fade_out = float(fade_out)
        pick = int(pick)
    except (TypeError, ValueError):
        return "Error: volume, pick and fade_out must be numbers."
    if not 0 <= volume <= 4:
        return "Error: volume must be between 0 and 4."
    if not 0 <= fade_out <= 60:
        return "Error: fade_out must be between 0 and 60 seconds."
    total = _media_seconds(video)
    if total <= 0:
        return "Error: could not read the video duration."
    items, error = jarvis_sfx.music_for_theme(theme, min_seconds=total * 0.9)
    if error:
        return error
    pick = max(1, min(pick, len(items)))
    track = items[pick - 1]
    path, message = jarvis_sfx.download_music(track)
    if not path:
        return message
    dst = str(output_path or "").strip()
    if not dst:
        stem = os.path.splitext(os.path.basename(video))[0]
        dst = os.path.join(os.path.dirname(video), f"{stem}_music.mp4")
    result = video_edit("add_audio", video, dst, json.dumps({
        "audio_path": path, "mode": "duck", "volume": volume,
        "loop_music": True, "fade_out": fade_out,
    }))
    if result.startswith("Error:"):
        return result
    listing = "\n".join(f"{index}. {jarvis_sfx.describe_track(item)}"
                        for index, item in enumerate(items, 1))
    return (f"{result}\nMusic: {jarvis_sfx.describe_track(track)}\n"
            f"Volume {volume}, ducked under the original audio, {fade_out:g}s fade-out.\n"
            f"Results for '{str(theme).strip()}':\n{listing}\n"
            f"Credit the track in the video description. Rerun with pick=N for another one.")


RESOLVE_SCRIPTS_DIR = os.path.join(
    os.environ.get("APPDATA", ""), "Blackmagic Design", "DaVinci Resolve",
    "Support", "Fusion", "Scripts", "Utility")
RESOLVE_BRIDGE_SRC = os.path.join(BASE_DIR, "jarvis_tools", "resolve_bridge.py")
RESOLVE_BRIDGE = os.path.join(RESOLVE_SCRIPTS_DIR, "jarvis_bridge.py")
RESOLVE_CONFIG = os.path.join(RESOLVE_SCRIPTS_DIR, "jarvis_bridge.json")


def resolve_edit(operation, params_json="{}"):
    """Drive the DaVinci Resolve project that is open right now.
    operation: install, status, import, timeline or render.
    install copies a small bridge into Resolve's Scripts/Utility folder; in
    Resolve choose Workspace > Scripts > Utility > jarvis_bridge once per
    session to start it. Then: status (no params), import {"paths":[...]},
    timeline {"name":"...","clips":["name"]} and render
    {"target_dir":"...","name":"..."} act on the live project."""
    import secrets
    import urllib.request
    ops = ("install", "status", "import", "timeline", "render")
    op = str(operation or "").strip().lower()
    op = {"check": "status", "ping": "status", "setup": "install"}.get(op, op)
    if op not in ops:
        return "Error: operation must be install, status, import, timeline or render."
    try:
        args = json.loads(params_json or "{}") if isinstance(params_json, str) else dict(params_json)
    except (TypeError, ValueError):
        return "Error: params_json must be a JSON object."
    if not isinstance(args, dict):
        return "Error: params_json must be a JSON object."
    if op == "install":
        try:
            os.makedirs(RESOLVE_SCRIPTS_DIR, exist_ok=True)
            with open(RESOLVE_BRIDGE_SRC, "r", encoding="utf-8") as handle:
                source = handle.read()
            with open(RESOLVE_BRIDGE, "w", encoding="utf-8") as handle:
                handle.write('CONFIG_PATH = %r\n' % RESOLVE_CONFIG)
                handle.write(source)
            config = {"token": secrets.token_hex(24), "port": 8731}
            if os.path.isfile(RESOLVE_CONFIG):
                try:
                    with open(RESOLVE_CONFIG, "r", encoding="utf-8") as handle:
                        old = json.load(handle)
                    if isinstance(old, dict) and old.get("token"):
                        config = {"token": str(old["token"]), "port": int(old.get("port", 8731))}
                except (OSError, ValueError):
                    pass
            with open(RESOLVE_CONFIG, "w", encoding="utf-8") as handle:
                json.dump(config, handle)
            return ("Installed the Resolve bridge in %s. In DaVinci Resolve open "
                    "Workspace > Scripts > Utility > jarvis_bridge once per session, "
                    "then run resolve_edit status." % RESOLVE_SCRIPTS_DIR)
        except OSError as exc:
            return f"Error: cannot install the Resolve bridge: {exc}"
    try:
        with open(RESOLVE_CONFIG, "r", encoding="utf-8") as handle:
            config = json.load(handle)
        token = str(config["token"])
        port = int(config.get("port", 8731))
    except (OSError, ValueError, KeyError):
        return "Error: the Resolve bridge is not installed. Run resolve_edit install first."
    timeout = 1800 if op == "render" else 60
    request = urllib.request.Request(
        "http://127.0.0.1:%d/%s" % (port, op),
        data=json.dumps(args).encode("utf-8"),
        headers={"X-Jarvis-Token": token, "Content-Type": "application/json"},
        method="POST")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as exc:
        try:
            payload = json.loads(exc.read().decode("utf-8") or "{}")
        except ValueError:
            payload = {"error": str(exc)}
        return "Error: Resolve bridge rejected %s: %s" % (op, payload.get("error", exc))
    except (urllib.error.URLError, OSError):
        return ("Error: the Resolve bridge is not running. In DaVinci Resolve open "
                "Workspace > Scripts > Utility > jarvis_bridge, then retry.")
    if not payload.get("ok"):
        return "Error: Resolve bridge rejected %s: %s" % (op, payload.get("error", "unknown error"))
    result = payload.get("result") or {}
    if op == "status":
        if not result.get("project"):
            return ("Resolve %s is running on page '%s' but no project is open."
                    % (result.get("version", ""), result.get("page", "")))
        return ("Resolve %s, page %s, project '%s', %s timeline(s), %s media pool clip(s)."
                % (result.get("version", ""), result.get("page", ""), result["project"],
                   result.get("timelines", 0), result.get("media_pool_clips", 0)))
    if op == "import":
        return "Imported %s clip(s) into the Resolve media pool: %s." % (
            result.get("count", 0), ", ".join(result.get("imported", [])))
    if op == "timeline":
        return "Created timeline '%s' with %s clip(s): %s (%s frames at %s fps)." % (
            result.get("timeline", ""), len(result.get("clips", [])),
            ", ".join(result.get("clips", [])), result.get("frames", "?"),
            result.get("fps", "?"))
    return ("Queued render '%s' into %s (%s); check the Deliver page for progress."
            % (result.get("name") or "timeline", result.get("target_dir", ""),
               "rendering now" if result.get("rendering") else "job queued"))


TEGAKI_FONTS = {
    "caveat", "italianno", "tangerine", "parisienne", "suez-one", "amiri",
    "tillana", "klee-one", "nanum-pen-script", "lxgw-wenkai", "atma",
    "hershey-script", "ems-allure",
}


def handwriting_title(text, output_path="", video_path="", font="caveat",
                      color="#ffffff", size=160, duration=0, position="center",
                      start=0):
    """Animate text as handwriting stroke by stroke (Tegaki + headless Chrome).
    Without video_path it writes a transparent MOV title clip; with video_path
    it overlays the title on that clip starting at `start` seconds."""
    import tempfile
    words = str(text or "").strip()
    if not words:
        return "Error: text is required."
    if words.startswith("-"):
        return "Error: text cannot start with a dash."
    if len(words) > 200:
        return "Error: text is limited to 200 characters."
    font = str(font or "caveat").strip().lower()
    if font not in TEGAKI_FONTS:
        return "Error: font must be one of: " + ", ".join(sorted(TEGAKI_FONTS))
    color = str(color or "#ffffff").strip()
    if not re.match(r"^#[0-9a-fA-F]{3,8}$", color):
        return "Error: color must be a hex value like #ffffff."
    try:
        size = int(size)
        start = float(start or 0)
        duration = float(duration or 0)
    except (TypeError, ValueError):
        return "Error: size, duration and start must be numbers."
    if not 20 <= size <= 600:
        return "Error: size must be between 20 and 600."
    if duration < 0 or duration > 120 or start < 0:
        return "Error: duration must be 0-120 seconds and start must be 0 or more."
    position = str(position or "center").strip().lower()
    if position not in ("center", "top", "bottom"):
        return "Error: position must be center, top or bottom."
    node = shutil.which("node")
    npx = shutil.which("npx")
    npm = shutil.which("npm")
    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")
    if not node or not npx or not npm:
        return "Error: Node.js is required for handwriting titles; install it from nodejs.org."
    if not ffmpeg:
        return "Error: ffmpeg was not found on PATH."
    target = str(video_path or "").strip()
    if target:
        target = os.path.abspath(os.path.expanduser(target))
        if not os.path.isfile(target):
            return f"Error: video not found: {target}"
    slug = re.sub(r"[^A-Za-z0-9_-]+", "", words)[:40] or "title"
    if output_path:
        dest = os.path.abspath(os.path.expanduser(str(output_path)))
    elif target:
        dest = os.path.join(os.path.dirname(target),
                            os.path.splitext(os.path.basename(target))[0] + "_handwriting.mp4")
    else:
        dest = os.path.join(os.path.expanduser("~"), "Videos", "JARVIS_Titles", slug + ".mov")
    if os.path.exists(dest):
        return f"Error: refusing to overwrite {dest}."
    try:
        os.makedirs(os.path.dirname(dest) or ".", exist_ok=True)
    except OSError as exc:
        return f"Error: cannot create output folder: {exc}"
    width, height = 1920, 1080
    if target and ffprobe:
        probe = subprocess.run(
            [ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries",
             "stream=width,height", "-of", "csv=p=0:s=x", target],
            capture_output=True, text=True, timeout=30,
            creationflags=0x08000000 if os.name == "nt" else 0)
        if re.match(r"^\d+x\d+", (probe.stdout or "").strip()):
            width, height = (int(v) for v in probe.stdout.strip().split("x")[:2])
    else:
        try:
            width, height = (int(v) for v in str(os.environ.get("JARVIS_TITLE_CANVAS", "1920x1080")).split("x"))
        except ValueError:
            width, height = 1920, 1080
    work = tempfile.mkdtemp(prefix="jarvis_tegaki_")
    try:
        svg_path = os.path.join(work, "title.svg")
        cmd = [npx, "-y", "tegaki", words, "--font", font, "--mode", "once",
               "--size", str(size), "--color", color, "-o", svg_path]
        try:
            made = subprocess.run(cmd, cwd=work, capture_output=True, text=True,
                                  encoding="utf-8", errors="replace", timeout=180,
                                  creationflags=0x08000000 if os.name == "nt" else 0)
        except subprocess.TimeoutExpired:
            return "Error: tegaki timed out after 180s."
        if made.returncode != 0 or not os.path.isfile(svg_path):
            tail = " | ".join((made.stderr or "").strip().splitlines()[-3:])
            return f"Error: tegaki failed: {tail or 'no SVG produced'}"
        deps = os.path.join(BASE_DIR, "JARVIS_MEMORY", "tegaki")
        if not os.path.isdir(os.path.join(deps, "node_modules", "puppeteer-core")):
            install = subprocess.run(
                [npm, "install", "--prefix", deps, "puppeteer-core",
                 "--no-audit", "--no-fund"],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=300, creationflags=0x08000000 if os.name == "nt" else 0)
            if install.returncode != 0:
                tail = " | ".join((install.stderr or "").strip().splitlines()[-3:])
                return f"Error: could not install puppeteer-core: {tail or 'npm failed'}"
        frames_dir = os.path.join(work, "frames")
        env = dict(os.environ, NODE_PATH=os.path.join(deps, "node_modules"))
        helper = os.path.join(BASE_DIR, "jarvis_tools", "tegaki_frames.cjs")
        try:
            rendered = subprocess.run(
                [node, helper, "--svg", svg_path, "--out", frames_dir,
                 "--width", str(width), "--height", str(height), "--fps", "30",
                 "--duration", str(duration), "--position", position],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=300, env=env,
                creationflags=0x08000000 if os.name == "nt" else 0)
        except subprocess.TimeoutExpired:
            return "Error: frame capture timed out after 300s."
        if rendered.returncode != 0:
            tail = " | ".join((rendered.stderr or "").strip().splitlines()[-2:])
            return f"Error: frame capture failed: {tail or 'Chrome failed'}"
        lines = [ln for ln in (rendered.stdout or "").splitlines() if ln.strip().startswith("{")]
        frames = 0
        if lines:
            try:
                frames = int(json.loads(lines[-1]).get("frames", 0))
            except ValueError:
                frames = 0
        pattern = os.path.join(frames_dir, "frame_%05d.png")
        if target:
            graph = ("[1:v]setpts=PTS+%.3f/TB[t];[0:v][t]overlay=0:0:"
                     "eof_action=pass:format=auto[out]" % start)
            out = subprocess.run(
                [ffmpeg, "-hide_banner", "-loglevel", "error", "-n", "-i", target,
                 "-framerate", "30", "-i", pattern, "-filter_complex", graph,
                 "-map", "[out]", "-map", "0:a?", "-c:v", "libx264", "-preset", "medium",
                 "-crf", "18", "-c:a", "copy", "-movflags", "+faststart", dest],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=600, creationflags=0x08000000 if os.name == "nt" else 0)
        else:
            out = subprocess.run(
                [ffmpeg, "-hide_banner", "-loglevel", "error", "-n",
                 "-framerate", "30", "-i", pattern, "-c:v", "qtrle",
                 "-pix_fmt", "argb", "-an", dest],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=300, creationflags=0x08000000 if os.name == "nt" else 0)
        if out.returncode != 0 or not os.path.isfile(dest):
            tail = " | ".join((out.stderr or "").strip().splitlines()[-3:])
            return f"Error: ffmpeg failed: {tail or 'no output file'}"
        seconds = frames / 30.0
        if target:
            return (f"Wrote {dest}: handwriting title '{words}' ({seconds:.1f}s) "
                    f"overlaid on {os.path.basename(target)} from {start:.1f}s.")
        return (f"Wrote {dest}: transparent handwriting title '{words}' "
                f"({frames} frames, {seconds:.1f}s, {width}x{height}).")
    finally:
        shutil.rmtree(work, ignore_errors=True)


HYPERFRAMES_HOME = os.path.join(BASE_DIR, "JARVIS_MEMORY", "hyperframes")
HYPERFRAMES_CLI = os.path.join(HYPERFRAMES_HOME, "node_modules", "hyperframes", "bin",
                               "hyperframes.mjs")
_SIZES = ("auto", "landscape", "portrait", "square", "landscape-4k", "portrait-4k",
          "square-4k", "1080p", "4k", "uhd")


def _hyperframes_gsap():
    """Path to the GSAP copy vendored inside the pinned HyperFrames package."""
    vendor = os.path.join(HYPERFRAMES_HOME, "node_modules", "hyperframes", "dist",
                          "vendor", "npm")
    try:
        for name in sorted(os.listdir(vendor), reverse=True):
            path = os.path.join(vendor, name, "dist", "gsap.min.js")
            if os.path.isfile(path):
                return path
    except OSError:
        pass
    return ""


def motion_video(html, output_path="", size="auto", fps=30, quality="looks",
                 transparent=False, timeout=600):
    """Render an HTML + GSAP composition to MP4/MOV with the local HyperFrames CLI."""
    import tempfile
    node = shutil.which("node")
    if not node:
        return "Error: Node.js 22+ is required for motion graphics; install it from nodejs.org."
    if not os.path.isfile(HYPERFRAMES_CLI):
        return (f"Error: HyperFrames is not installed. Run: npm install --prefix "
                f"\"{HYPERFRAMES_HOME}\" hyperframes@0.9.19")
    markup = str(html or "").strip()
    if not markup:
        return "Error: pass the composition HTML, or a path to an .html file."
    if "<" not in markup:
        source = os.path.abspath(os.path.expanduser(markup))
        if not os.path.isfile(source):
            return f"Error: not HTML and no such file: {source}"
        try:
            with open(source, "r", encoding="utf-8") as fh:
                markup = fh.read()
        except OSError as exc:
            return f"Error: cannot read {source}: {exc}"
    if "data-composition-id" not in markup:
        return ("Error: the root element needs data-composition-id, data-start, "
                "data-duration, data-width and data-height.")
    size = str(size or "auto").strip().lower()
    if size not in _SIZES:
        return "Error: size must be auto, landscape, portrait, square, 1080p, 4k or a -4k variant."
    quality = str(quality or "looks").strip().lower()
    if quality not in ("draft", "looks", "delivery", "standard", "high"):
        return "Error: quality must be draft, looks, delivery, standard or high."
    try:
        fps = int(fps)
        timeout = min(max(int(timeout), 60), 1800)
    except (TypeError, ValueError):
        return "Error: fps and timeout must be whole numbers."
    if not 1 <= fps <= 120:
        return "Error: fps must be between 1 and 120."
    import time as _time
    ext = ".mov" if transparent else ".mp4"
    if output_path:
        dest = os.path.abspath(os.path.expanduser(str(output_path)))
        root, current = os.path.splitext(dest)
        if current.lower() not in (".mp4", ".mov", ".webm"):
            dest += ext
        elif transparent and current.lower() != ".mov":
            dest = root + ".mov"
    else:
        dest = os.path.join(os.path.expanduser("~"), "Videos", "JARVIS_Motion",
                            "motion_" + _time.strftime("%Y%m%d_%H%M%S") + ext)
    if os.path.exists(dest):
        return f"Error: refusing to overwrite {dest}."
    try:
        os.makedirs(os.path.dirname(dest) or ".", exist_ok=True)
    except OSError as exc:
        return f"Error: cannot create output folder: {exc}"
    work = tempfile.mkdtemp(prefix="jarvis_motion_")
    try:
        gsap = _hyperframes_gsap()
        if gsap:
            shutil.copy2(gsap, os.path.join(work, "gsap.min.js"))
            markup = re.sub(
                r"""(['"])https?://(?:cdn\.jsdelivr\.net/npm/gsap|unpkg\.com/gsap)[^'"]*\1""",
                r"\1./gsap.min.js\1", markup)
        with open(os.path.join(work, "index.html"), "w", encoding="utf-8") as fh:
            fh.write(markup)
        args = [node, HYPERFRAMES_CLI, "render", work, "-o", dest,
                "--format", "mov" if transparent else "mp4", "--fps", str(fps),
                "--quality", quality, "--no-wait", "--quiet"]
        if size != "auto":
            args += ["--resolution", size]
        try:
            result = subprocess.run(
                args, capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=timeout, cwd=work,
                env=dict(os.environ, HYPERFRAMES_NO_TELEMETRY="1"),
                creationflags=0x08000000 if os.name == "nt" else 0)
        except subprocess.TimeoutExpired:
            return (f"Error: motion render timed out after {timeout}s; shorten the "
                    "composition, lower fps, or use quality=draft.")
        if result.returncode != 0 or not os.path.isfile(dest) or not os.path.getsize(dest):
            tail = " | ".join(
                ln.strip() for ln in ((result.stderr or "") + "\n" + (result.stdout or "")).splitlines()
                if ln.strip())[-400:]
            return f"Error: HyperFrames render failed: {tail or 'no output file'}"
        seconds = _media_seconds(dest)
        mb = os.path.getsize(dest) / (1024 * 1024)
        kind = "transparent ProRes 4444 MOV" if transparent else "MP4"
        return (f"Rendered {dest}: {kind}, {seconds:.1f}s, {mb:.1f} MB. Overlay it on a "
                "clip with video_edit operation=overlay, image_path=<this file>, "
                "scale=1, position=center.")
    finally:
        shutil.rmtree(work, ignore_errors=True)


ARTCRAFT_DIR = os.path.join(os.path.expanduser("~"), "Downloads", "ArtCraft")
ARTCRAFT_APPS = {
    "artcraft": ("ArtCraft", "storytold/artcraft"),
    "photocraft": ("PhotoCraft", "storytold/photocraft"),
    "vectorcraft": ("VectorCraft", "storytold/vectorcraft"),
    "filmcraft": ("FilmCraft", "storytold/filmcraft"),
    "lightcraft": ("LightCraft", "storytold/lightcraft"),
    "pdfcraft": ("PdfCraft", "storytold/pdfcraft"),
    "effectcraft": ("EffectCraft", "storytold/effectcraft"),
    "designcraft": ("DesignCraft", "storytold/designcraft"),
    "figcraft": ("FigCraft", "storytold/figcraft"),
    "wordcraft": ("WordCraft", "storytold/wordcraft"),
    "soundcraft": ("SoundCraft", "storytold/soundcraft"),
    "deckcraft": ("DeckCraft", "storytold/deckcraft"),
    "cadcraft": ("CADCraft", "storytold/cadcraft"),
    "gridcraft": ("GridCraft", "storytold/gridcraft"),
    "texturecraft": ("TextureCraft", "storytold/texturecraft"),
    "materialcraft": ("MaterialCraft", "storytold/materialcraft"),
    "craft-anything": ("Craft Anything", "storytold/craft-anything"),
    "solidcraft": ("SolidCraft", "tangency-labs/solidcraft"),
    "artcraft-launcher": ("ArtCraft Launcher", "storytold/craft-launcher"),
}


def _artcraft_release(repo):
    """Latest Windows x64 MSI for a repo: (entry, None) or (None, error)."""
    import time
    import urllib.request
    cache_path = os.path.join(BASE_DIR, "JARVIS_MEMORY", "artcraft_releases.json")
    try:
        with open(cache_path, "r", encoding="utf-8") as fh:
            cache = json.load(fh)
    except (OSError, ValueError):
        cache = {}
    hit = cache.get(repo)
    if hit and time.time() - float(hit.get("fetched", 0)) < 21600:
        return hit, None
    request = urllib.request.Request(
        "https://api.github.com/repos/%s/releases/latest" % repo,
        headers={"User-Agent": "JARVIS", "Accept": "application/vnd.github+json"})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            data = json.loads(response.read().decode("utf-8"))
    except Exception as exc:
        if hit:
            return hit, None
        return None, f"GitHub lookup failed for {repo}: {exc}"
    assets = [a for a in data.get("assets", [])
              if str(a.get("name", "")).lower().endswith(".msi")
              and ("windows-x64" in a["name"] or "_x64_en-us.msi" in a["name"].lower())]
    if not assets:
        return None, f"no Windows x64 MSI in {repo} {data.get('tag_name', '')}"
    asset = assets[0]
    entry = {"tag": data.get("tag_name", ""), "name": asset["name"],
             "size": asset.get("size", 0),
             "digest": str(asset.get("digest") or "").replace("sha256:", ""),
             "url": asset.get("browser_download_url", ""), "fetched": time.time()}
    cache[repo] = entry
    try:
        os.makedirs(os.path.dirname(cache_path), exist_ok=True)
        with open(cache_path, "w", encoding="utf-8") as fh:
            json.dump(cache, fh)
    except OSError:
        pass
    return entry, None


def _artcraft_installed():
    """DisplayName -> DisplayVersion from the Windows uninstall registry."""
    try:
        import winreg
    except ImportError:
        return {}
    found = {}
    roots = [
        (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"Software\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE,
         r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
    ]
    for root, path in roots:
        try:
            key = winreg.OpenKey(root, path)
        except OSError:
            continue
        with key:
            for index in range(winreg.QueryInfoKey(key)[0]):
                try:
                    sub = winreg.OpenKey(key, winreg.EnumKey(key, index))
                except OSError:
                    continue
                with sub:
                    try:
                        name = str(winreg.QueryValueEx(sub, "DisplayName")[0])
                        version = str(winreg.QueryValueEx(sub, "DisplayVersion")[0])
                    except OSError:
                        continue
                found[name] = version
    return found


def _artcraft_version(name, installed):
    for display, version in installed.items():
        if display.lower().startswith(name.lower()):
            return version
    return ""


def artcraft(action="status", app="all"):
    """Inspect, download or install the ArtCraft Craft App Suite (Windows MSIs)."""
    import hashlib
    import urllib.request
    action = str(action or "status").strip().lower()
    if action not in ("status", "download", "install"):
        return "Error: action must be status, download or install."
    installers = os.path.join(ARTCRAFT_DIR, "installers")
    if action == "status":
        installed = _artcraft_installed()
        ready = installed_count = 0
        lines = []
        for key, (name, repo) in ARTCRAFT_APPS.items():
            entry, error = _artcraft_release(repo)
            have = bool(entry) and os.path.isfile(os.path.join(installers, entry["name"]))
            ready += 1 if have else 0
            version = _artcraft_version(name, installed)
            installed_count += 1 if version else 0
            latest = (entry["tag"] if entry else "?").replace("artcraft-", "").lstrip("v")
            if version:
                state = "installed " + version
                if latest != "?" and version != latest:
                    state += " -> " + latest
            else:
                state = "downloaded" if have else ("missing" if not error else "lookup failed")
            lines.append(f"{key}: {state} (latest {latest})")
        return (f"ArtCraft: {installed_count} installed, {ready} downloaded of "
                f"{len(ARTCRAFT_APPS)}. Installers: {installers}\n" + "\n".join(lines))
    key = str(app or "").strip().lower()
    if key == "all":
        keys = list(ARTCRAFT_APPS)
    elif key in ARTCRAFT_APPS:
        keys = [key]
    else:
        return "Error: unknown app. Use one of: " + ", ".join(ARTCRAFT_APPS) + ", or all."
    installed = _artcraft_installed() if action == "install" else {}
    os.makedirs(installers, exist_ok=True)
    done, failed = [], []
    for key in keys:
        name, repo = ARTCRAFT_APPS[key]
        entry, error = _artcraft_release(repo)
        if error:
            failed.append(f"{key}: {error}")
            continue
        latest = entry["tag"].replace("artcraft-", "").lstrip("v")
        current = _artcraft_version(name, installed)
        if action == "install" and current and current == latest:
            done.append(f"{key} already {current}")
            continue
        dest = os.path.join(installers, entry["name"])
        digest = entry.get("digest") or ""
        good = False
        if os.path.isfile(dest):
            with open(dest, "rb") as fh:
                good = not digest or hashlib.sha256(fh.read()).hexdigest() == digest
        if not good:
            tmp = dest + ".part"
            try:
                request = urllib.request.Request(entry["url"], headers={"User-Agent": "JARVIS"})
                hasher = hashlib.sha256()
                with urllib.request.urlopen(request, timeout=300) as response, \
                        open(tmp, "wb") as fh:
                    while True:
                        chunk = response.read(262144)
                        if not chunk:
                            break
                        hasher.update(chunk)
                        fh.write(chunk)
                if digest and hasher.hexdigest() != digest:
                    os.unlink(tmp)
                    failed.append(f"{key}: checksum mismatch, discarded")
                    continue
                os.replace(tmp, dest)
            except Exception as exc:
                failed.append(f"{key}: download failed: {exc}")
                continue
        if action == "download":
            done.append(f"{key} {latest} saved")
            continue
        result = subprocess.run(["msiexec", "/i", dest, "/qn", "/norestart"],
                                timeout=600,
                                creationflags=0x08000000 if os.name == "nt" else 0)
        if result.returncode in (0, 3010):
            done.append(f"{key} {latest} installed"
                        + (" (restart needed)" if result.returncode == 3010 else ""))
        else:
            failed.append(f"{key}: msiexec exit {result.returncode}")
    summary = ", ".join(done) if done else "nothing done"
    if failed:
        summary += ". Failed: " + "; ".join(failed)
    return summary


ARTCRAFT_CLI_ROOTS = (
    os.environ.get("ProgramFiles") or r"C:\Program Files",
    os.path.join(os.path.expanduser("~"), "AppData", "Local", "Programs", "ArtCraft"),
)


def _artcraft_cli(key):
    name = ARTCRAFT_APPS[key][0]
    folder = "Launcher" if key == "artcraft-launcher" else name
    slug = name.lower().replace(" ", "-")
    names = [slug + "-cli.exe"]
    if key == "artcraft-launcher":
        names.append(slug + ".exe")
    for root in ARTCRAFT_CLI_ROOTS:
        for exe in names:
            path = os.path.join(root, folder, exe)
            if os.path.isfile(path):
                return path
    return ""


def artcraft_run(app, args="--help", timeout=120):
    """Run an ArtCraft app's headless CLI and return its output."""
    import shlex

    key = str(app or "").strip().lower()
    if key not in ARTCRAFT_APPS:
        return "Error: unknown app. Use one of: " + ", ".join(ARTCRAFT_APPS)
    exe = _artcraft_cli(key)
    if not exe:
        return (f"Error: {ARTCRAFT_APPS[key][0]} has no headless CLI here. ArtCraft Studio "
                "is a GUI/cloud app; launch it from the Start menu instead.")
    try:
        argv = [t.strip("\"'") for t in shlex.split(str(args or ""), posix=False)]
    except ValueError as exc:
        return f"Error: could not parse args: {exc}"
    if not argv:
        return "Error: args is empty; start with 'commands' or '--help'."
    if argv[0] in ("serve", "mcp"):
        return "Error: serve and mcp start long-running servers; JARVIS cannot hold them open."
    timeout = max(5, min(int(timeout), 600))
    try:
        result = subprocess.run([exe] + argv, capture_output=True, text=True,
                                encoding="utf-8", errors="replace", timeout=timeout,
                                creationflags=0x08000000 if os.name == "nt" else 0)
    except subprocess.TimeoutExpired:
        return f"Error: {key} {argv[0]} timed out after {timeout}s."
    output = ((result.stdout or "").strip() + "\n" + (result.stderr or "").strip()).strip()
    if len(output) > 4000:
        output = output[:4000] + "\n... (truncated)"
    status = "ok" if result.returncode == 0 else f"exit {result.returncode}"
    return f"{key} {argv[0]} [{status}]\n{output or '(no output)'}"


def remotion_render(project, composition="", output="", entry="src/index.ts",
                    crf=18, concurrency=0, timeout=1200):
    """List a Remotion project's compositions, or render one to MP4 with npx."""
    raw = str(project or "").strip().strip("\"'")
    if not raw:
        return "Error: pass project= the folder that holds the Remotion project."
    root = os.path.abspath(os.path.expanduser(raw))
    if not os.path.isdir(root):
        return f"Error: no such folder: {root}"
    comp = str(composition or "").strip().strip("\"'")
    entry = str(entry or "").strip().strip("\"'") or "src/index.ts"
    out = str(output or "").strip().strip("\"'")
    if os.sep in comp or "/" in comp:
        return "Error: composition is an id like Diwali, not a path."
    entry_path = os.path.join(root, entry)
    if not os.path.isfile(entry_path):
        return f"Error: no entry file at {entry_path}; pass entry= the right path."
    node, npx = shutil.which("node"), shutil.which("npx")
    if not node or not npx:
        return "Error: Node.js 18+ is required for Remotion; install it from nodejs.org."
    if not os.path.isdir(os.path.join(root, "node_modules")):
        return f"Error: {root} has no node_modules. Run: cd /d \"{root}\" && npm install"
    try:
        crf = min(max(int(crf), 1), 51)
        concurrency = max(int(concurrency or 0), 0)
        timeout = min(max(int(timeout), 60), 3600)
    except (TypeError, ValueError):
        return "Error: crf, concurrency and timeout must be whole numbers."
    dest = ""
    if comp:
        dest = os.path.abspath(os.path.join(root, out or os.path.join("out", comp + ".mp4")))
        argv = ["render", entry, comp, dest, "--codec=h264", f"--crf={crf}"]
        if concurrency:
            argv.append(f"--concurrency={concurrency}")
    else:
        argv = ["compositions", entry]
    args = [npx, "remotion"] + argv
    try:
        result = subprocess.run(args, cwd=root, capture_output=True, text=True,
                                encoding="utf-8", errors="replace", timeout=timeout,
                                creationflags=0x08000000 if os.name == "nt" else 0)
    except subprocess.TimeoutExpired:
        return f"Error: remotion {argv[0]} timed out after {timeout}s."
    except OSError as exc:
        return f"Error: could not start npx: {exc}"
    log = re.sub(r"\x1b\[[0-9;]*m", "", (result.stdout or "") + "\n" + (result.stderr or "")).strip()
    enc = getattr(sys.stdout, "encoding", None) or "utf-8"
    log = log.encode(enc, "replace").decode(enc, "replace")
    # Remotion redraws progress bars with \r; keep the final text lines only.
    lines = [ln.strip() for ln in log.replace("\r", "\n").splitlines()]
    log = "\n".join(ln for ln in lines if ln and not re.search(r"\d%$", ln))
    log = log[-2000:] if len(log) > 2000 else log
    status = "ok" if result.returncode == 0 else f"exit {result.returncode}"
    head = f"remotion {argv[0]} [{status}]"
    if comp:
        if os.path.isfile(dest):
            size = os.path.getsize(dest)
            shown = f"{size / 1048576:.1f} MB" if size >= 1048576 else f"{size / 1024:.0f} kB"
            head += f"\n{shown} -> {dest}"
        else:
            head += f"\nno file at {dest}"
    else:
        head += "\nPick an id above, then call again with composition=<id> (and output= for the mp4)."
    return head + "\n" + (log or "(no output)")


def youtube_download(url, output_dir="", audio_only=False, quality="1080"):
    """Download a YouTube video (or MP3 audio) with yt-dlp into output_dir."""
    try:
        import yt_dlp  # noqa: F401
    except ImportError:
        return "Error: yt-dlp is not installed. Run: pip install yt-dlp"
    link = str(url or "").strip()
    if not re.match(r"^https?://(?:www\.|m\.|music\.)?(?:youtube\.com|youtu\.be)/", link, re.I):
        return "Error: only YouTube links are supported."
    heights = {"480": 480, "720": 720, "1080": 1080, "1440": 1440, "2160": 2160}
    q = str(quality or "1080").strip().lower()
    if q != "best" and q not in heights:
        return "Error: quality must be best, 480, 720, 1080, 1440, or 2160."
    folder = str(output_dir or "").strip() or os.path.join(
        os.path.expanduser("~"), "Downloads", "JARVIS_YouTube")
    folder = os.path.abspath(os.path.expanduser(folder))
    try:
        os.makedirs(folder, exist_ok=True)
    except OSError as exc:
        return f"Error: cannot create output folder: {exc}"
    args = [sys.executable, "-m", "yt_dlp", "--ignore-config", "--no-playlist",
            "--no-warnings", "--newline", "--print", "after_move:filepath",
            "-o", os.path.join(folder, "%(title).120s [%(id)s].%(ext)s")]
    if audio_only:
        args += ["-x", "--audio-format", "mp3", "--audio-quality", "0"]
    else:
        fmt = "bv*+ba/b" if q == "best" else f"bv*[height<={heights[q]}]+ba/b[height<={heights[q]}]"
        args += ["-f", fmt, "--merge-output-format", "mp4"]
    args.append(link)
    try:
        proc = subprocess.run(args, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=600,
                              creationflags=0x08000000 if os.name == "nt" else 0)
    except subprocess.TimeoutExpired:
        return "Error: download timed out after 600s."
    except FileNotFoundError:
        return "Error: yt-dlp could not start."
    lines = [ln.strip() for ln in (proc.stdout or "").splitlines() if ln.strip()]
    saved = lines[-1] if lines else ""
    if proc.returncode != 0 or not saved or not os.path.isfile(saved):
        tail = " | ".join((proc.stderr or "").strip().splitlines()[-3:])
        return f"Error: download failed: {tail or 'no output file'}"
    mb = os.path.getsize(saved) / 1e6
    return f"Saved {os.path.basename(saved)} ({mb:.1f} MB) to {folder}."


YOUTUBE_SCOPE = "https://www.googleapis.com/auth/youtube.upload"
YOUTUBE_OAUTH = os.path.join(BASE_DIR, "JARVIS_MEMORY", "youtube_oauth.json")
YOUTUBE_DEVICE_URL = "https://oauth2.googleapis.com/device/code"
YOUTUBE_TOKEN_URL = "https://oauth2.googleapis.com/token"
YOUTUBE_UPLOAD_URL = "https://www.googleapis.com/upload/youtube/v3/videos"


def _yt_load():
    if not os.path.isfile(YOUTUBE_OAUTH):
        return {}
    try:
        with open(YOUTUBE_OAUTH, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _yt_save(data):
    os.makedirs(os.path.dirname(YOUTUBE_OAUTH), exist_ok=True)
    with open(YOUTUBE_OAUTH, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2)
    try:
        os.chmod(YOUTUBE_OAUTH, 0o600)
    except OSError:
        pass


def _yt_access_token(requests, cfg):
    res = requests.post(YOUTUBE_TOKEN_URL, data={
        "client_id": cfg["client_id"], "client_secret": cfg["client_secret"],
        "refresh_token": cfg["refresh_token"], "grant_type": "refresh_token"}, timeout=30)
    if res.status_code == 200:
        return res.json().get("access_token", ""), None
    if "invalid_grant" in (res.text or ""):
        cfg.pop("refresh_token", None)
        _yt_save(cfg)
        return None, "YouTube authorization expired. Run youtube_upload again to reconnect."
    return None, f"YouTube token error ({res.status_code}): {res.text[:200]}"


def _yt_poll_token(requests, cfg, time):
    pending = cfg.get("pending") if isinstance(cfg.get("pending"), dict) else {}
    if not pending.get("device_code") or time.time() > float(pending.get("expires_at", 0)):
        return None, "AUTH_EXPIRED"
    payload = {"client_id": cfg["client_id"], "client_secret": cfg["client_secret"],
               "device_code": pending["device_code"],
               "grant_type": "urn:ietf:params:oauth:grant-type:device_code"}
    interval = max(2, min(int(pending.get("interval") or 5), 10))
    for _ in range(3):
        res = requests.post(YOUTUBE_TOKEN_URL, data=payload, timeout=30)
        data = res.json() if res.content else {}
        if res.status_code == 200 and data.get("access_token"):
            if data.get("refresh_token"):
                cfg["refresh_token"] = data["refresh_token"]
            cfg.pop("pending", None)
            _yt_save(cfg)
            return data["access_token"], None
        err = str(data.get("error", ""))
        if err == "authorization_pending":
            time.sleep(interval)
            continue
        if err == "slow_down":
            time.sleep(interval + 3)
            continue
        if err in ("access_denied", "expired_token"):
            cfg.pop("pending", None)
            _yt_save(cfg)
            return None, err
        return None, f"YouTube auth error: {err or res.text[:200]}"
    return None, "AUTH_PENDING"


def youtube_upload(video_path, title="", description="", tags="", privacy="private"):
    """Upload a finished video to YouTube (private by default) via the Data API v3.
    First call returns a device code to authorize with a Google OAuth client."""
    try:
        import requests
        import time
    except ImportError as exc:
        return f"Error: requests unavailable: {exc}"
    path = os.path.abspath(os.path.expanduser(str(video_path or "").strip().strip('"')))
    if not os.path.isfile(path):
        return f"Error: video not found: {path}"
    title = str(title or "").strip() or os.path.splitext(os.path.basename(path))[0]
    if len(title) > 100:
        return "Error: title must be 100 characters or fewer."
    description = str(description or "").strip()
    if len(description) > 5000:
        return "Error: description must be 5000 characters or fewer."
    privacy = str(privacy or "private").strip().lower()
    if privacy not in ("private", "unlisted", "public"):
        return "Error: privacy must be private, unlisted, or public."
    tag_list = [t.strip() for t in re.split(r"[,;]", str(tags or "")) if t.strip()][:30]
    if sum(len(t) + 1 for t in tag_list) > 500:
        return "Error: tags must total 500 characters or fewer."
    cfg = _yt_load()
    if not cfg.get("client_id") or not cfg.get("client_secret"):
        return ("Error: YouTube is not connected. Create an OAuth client of type "
                "'TVs and Limited Input devices' in Google Cloud Console with the YouTube Data API v3 "
                f"enabled, then save client_id and client_secret in {YOUTUBE_OAUTH}.")
    token = ""
    if cfg.get("refresh_token"):
        token, err = _yt_access_token(requests, cfg)
        if err:
            return f"Error: {err}"
    else:
        pending = cfg.get("pending")
        if isinstance(pending, dict) and pending.get("device_code"):
            token, err = _yt_poll_token(requests, cfg, time)
            if err == "AUTH_PENDING":
                return (f"Still waiting for authorization at {pending.get('verification_url', 'https://www.google.com/device')} "
                        f"(code {pending.get('user_code')}). Finish it, then ask me to upload again.")
            if err == "AUTH_EXPIRED":
                cfg.pop("pending", None)
                _yt_save(cfg)
                token = ""
            elif err:
                return f"Error: {err}"
        if not token:
            res = requests.post(YOUTUBE_DEVICE_URL, data={
                "client_id": cfg["client_id"], "scope": YOUTUBE_SCOPE}, timeout=30)
            data = res.json() if res.content else {}
            if res.status_code != 200 or not data.get("user_code"):
                detail = data.get("error_description") or data.get("error") or res.text[:200]
                return f"Error: Google device auth failed ({res.status_code}): {detail}"
            cfg["pending"] = {
                "device_code": data["device_code"],
                "user_code": data.get("user_code"),
                "verification_url": data.get("verification_url") or data.get("verification_uri"),
                "interval": data.get("interval", 5),
                "expires_at": time.time() + int(data.get("expires_in", 600)),
            }
            _yt_save(cfg)
            return (f"YouTube needs one-time authorization. Open {cfg['pending']['verification_url']} "
                    f"and enter code {cfg['pending']['user_code']}, then ask me to upload again "
                    f"(the code expires in {int(data.get('expires_in', 600)) // 60} minutes).")
    size = os.path.getsize(path)
    meta = {
        "snippet": {"title": title, "description": description,
                    "tags": tag_list, "categoryId": "22"},
        "status": {"privacyStatus": privacy, "selfDeclaredMadeForKids": False},
    }
    init = requests.post(YOUTUBE_UPLOAD_URL, params={"uploadType": "resumable",
                                                     "part": "snippet,status"},
                         headers={"Authorization": f"Bearer {token}",
                                  "Content-Type": "application/json; charset=UTF-8",
                                  "X-Upload-Content-Type": "video/*",
                                  "X-Upload-Content-Length": str(size)},
                         json=meta, timeout=60)
    location = init.headers.get("Location", "")
    if init.status_code not in (200, 201) or not location:
        return f"Error: YouTube refused the upload ({init.status_code}): {init.text[:300]}"
    # shortcut: one-shot resumable upload; add chunked resume if large uploads fail.
    with open(path, "rb") as fh:
        up = requests.put(location, data=fh, headers={
            "Authorization": f"Bearer {token}", "Content-Type": "video/*",
            "Content-Length": str(size)}, timeout=(30, 900))
    if up.status_code not in (200, 201):
        return f"Error: upload failed ({up.status_code}): {up.text[:300]}"
    video_id = (up.json() or {}).get("id", "")
    return (f"Uploaded to YouTube ({privacy}): https://youtu.be/{video_id} | {title} | "
            f"{size / 1e6:.1f} MB. Set a thumbnail and end screen in YouTube Studio if needed.")


def video_trim(input_path, output_path, start_sec, end_sec):
    clip = None
    sub = None
    try:
        from moviepy import VideoFileClip
        clip = VideoFileClip(input_path)
        if hasattr(clip, "subclipped"):
            sub = clip.subclipped(start_sec, end_sec)
        else:
            sub = clip.subclip(start_sec, end_sec)
        sub.write_videofile(output_path, codec="libx264")
        return f"Success: Video trimmed and saved to {output_path}"
    except Exception as e:
        return f"Video Error: {e}"
    finally:
        try:
            if sub: sub.close()
            if clip: clip.close()
        except Exception:
            pass

REFRAME_PRESETS = {
    "portrait": (9, 16, 1080, 1920),
    "vertical": (9, 16, 1080, 1920),
    "vertical_4_5": (4, 5, 1080, 1350),
    "square": (1, 1, 1080, 1080),
    "landscape": (16, 9, 1920, 1080),
}
FACE_MODEL = os.path.join(BASE_DIR, "JARVIS_MEMORY", "face_detection_yunet_2023mar.onnx")
FACE_MODEL_URL = ("https://github.com/opencv/opencv_zoo/raw/main/models/"
                  "face_detection_yunet/face_detection_yunet_2023mar.onnx")
NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def _track_faces(cv2, src, sw, cw, ffmpeg, duration):
    """Return (x offsets [(t, x)], note). Raises nothing; note explains fallbacks."""
    import tempfile
    model = FACE_MODEL
    if not os.path.isfile(model):
        try:
            os.makedirs(os.path.dirname(model), exist_ok=True)
            import urllib.request
            with urllib.request.urlopen(FACE_MODEL_URL, timeout=60) as response:
                with open(model, "wb") as handle:
                    shutil.copyfileobj(response, handle)
        except Exception:
            return None, "centre crop (face model download failed)"
    interval = max(0.5, float(duration or 1) / 300.0)
    work = tempfile.mkdtemp(prefix="jarvis_reframe_")
    try:
        scale = ",scale=960:-2" if sw > 960 else ""
        sampled = subprocess.run(
            [ffmpeg, "-v", "info", "-y", "-i", src, "-vf",
             "select='isnan(prev_selected_t)+gte(t-prev_selected_t\\,%.3f)'%s,showinfo"
             % (interval, scale),
             "-fps_mode", "passthrough", "-q:v", "4",
             os.path.join(work, "sample_%05d.jpg")],
            capture_output=True, text=True, timeout=600, creationflags=NO_WINDOW)
        names = sorted(name for name in os.listdir(work) if name.endswith(".jpg"))
        if not names:
            return None, "centre crop (could not sample frames)"
        times = [float(value) for value in
                 re.findall(r"showinfo[^\n]*?pts_time:([0-9.]+)", sampled.stderr or "")]
        if len(times) != len(names):
            times = [index * interval for index in range(len(names))]
        detector = cv2.FaceDetectorYN_create(model, "", (960, 960), 0.7, 0.3, 50)
        centers = []
        for index, name in enumerate(names):
            image = cv2.imread(os.path.join(work, name))
            if image is None:
                centers.append(None)
                continue
            height, width = image.shape[:2]
            detector.setInputSize((width, height))
            if index == 0:
                detector.detect(image)
            _, faces = detector.detect(image)
            if faces is None or len(faces) == 0:
                centers.append(None)
                continue
            best = max(faces, key=lambda face: float(face[2]) * float(face[3]))
            box = float(best[0]) + float(best[2]) / 2.0
            landmarks = [float(best[4 + 2 * slot]) for slot in range(5)]
            centre = sum(landmarks) / 5.0
            # YuNet lands on visible features, so a profile drags the mean
            # toward the facing side; fall back to the box when it drifts.
            if not all(v > 0 for v in landmarks) or abs(centre - box) > float(best[2]) * 0.2:
                centre = box
            centers.append(centre * (sw / float(width)))
        known = [value for value in centers if value is not None]
        if not known:
            return None, "centre crop (no face found)"
        filled = []
        for value in centers:
            if value is not None:
                filled.append(value)
            else:
                filled.append(filled[-1] if filled else known[0])
        offsets = []
        for when, value in zip(times, filled):
            x = min(max(value - cw / 2.0, 0.0), float(sw - cw))
            offsets.append((when, x))
        return offsets, "face tracking (%d/%d samples)" % (len(known), len(centers))
    finally:
        shutil.rmtree(work, ignore_errors=True)


def auto_reframe(video_path, output_path="", aspect="portrait", face=True):
    """Reframe a clip to another aspect ratio, keeping the largest face centred.
    Falls back to a centre crop when OpenCV, the face model or a face is missing."""
    src = os.path.abspath(os.path.expanduser(str(video_path or "").strip().strip('"')))
    if not os.path.isfile(src):
        return f"Error: video not found: {src}"
    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")
    if not ffmpeg or not ffprobe:
        return "Error: ffmpeg and ffprobe are required."
    key = str(aspect or "portrait").strip().lower().replace("-", "_")
    custom = re.match(r"^(\d{1,3})\s*[:x/]\s*(\d{1,3})$", key)
    if key in REFRAME_PRESETS:
        ar_w, ar_h, out_w, out_h = REFRAME_PRESETS[key]
        label = key
    elif custom:
        ar_w, ar_h = int(custom.group(1)), int(custom.group(2))
        if ar_w < 1 or ar_h < 1:
            return "Error: aspect parts must be positive."
        out_w = out_h = 0
        label = "%d:%d" % (ar_w, ar_h)
    else:
        return ("Error: aspect must be portrait, vertical, vertical_4_5, square, "
                "landscape or a ratio like 9:16.")
    try:
        probe = subprocess.run(
            [ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries",
             "stream=width,height:stream_tags=rotate:stream_side_data=rotation:format=duration",
             "-of", "json", src],
            capture_output=True, text=True, timeout=30, creationflags=NO_WINDOW)
        info = json.loads(probe.stdout or "{}")
        stream = (info.get("streams") or [{}])[0]
        sw, sh = int(stream.get("width") or 0), int(stream.get("height") or 0)
        rotation = 0.0
        for item in stream.get("side_data_list") or []:
            if item.get("rotation") is not None:
                rotation = float(item["rotation"])
        if not rotation:
            rotation = float((stream.get("tags") or {}).get("rotate") or 0)
        if int(round(abs(rotation))) % 180 == 90:
            sw, sh = sh, sw
        duration = float((info.get("format") or {}).get("duration") or 0)
    except (OSError, ValueError, TypeError, subprocess.TimeoutExpired):
        return "Error: could not read video metadata."
    if sw < 2 or sh < 2:
        return "Error: no video stream found."
    cw = min(sw, int(round(sh * ar_w / ar_h)))
    ch = min(sh, int(round(sw * ar_h / ar_w)))
    cw -= cw % 2
    ch -= ch % 2
    if cw < 2 or ch < 2:
        return "Error: the crop would be empty; check the aspect ratio."
    slug = re.sub(r"[^A-Za-z0-9_-]+", "", key)[:16] or "reframe"
    if output_path:
        dest = os.path.abspath(os.path.expanduser(str(output_path)))
    else:
        dest = os.path.join(os.path.dirname(src),
                            os.path.splitext(os.path.basename(src))[0] + "_" + slug + ".mp4")
    if os.path.exists(dest):
        return f"Error: refusing to overwrite {dest}."
    try:
        os.makedirs(os.path.dirname(dest) or ".", exist_ok=True)
    except OSError as exc:
        return f"Error: cannot create output folder: {exc}"
    note = "centre crop"
    offsets = None
    if cw >= sw:
        note = "crop uses the full width, no horizontal tracking"
    elif str(face).strip().lower() not in ("0", "false", "no", "off", ""):
        try:
            import cv2
        except Exception:
            cv2 = None
            note = "centre crop (opencv-python-headless not installed)"
        if cv2 is not None:
            try:
                offsets, note = _track_faces(cv2, src, sw, cw, ffmpeg, duration)
            except Exception as exc:
                offsets = None
                note = "centre crop (face tracking failed: %s)" % exc
    x_arg = str((sw - cw) // 2)
    if offsets:
        points = []
        for when, value in offsets:
            even = int(round(value))
            even -= even % 2
            if points and points[-1][1] == even:
                continue
            points.append((when, even))
        if len(points) == 1:
            x_arg = str(points[0][1])
        elif len(points) > 1:
            expression = str(points[-1][1])
            for index in range(len(points) - 2, -1, -1):
                t0, x0 = points[index]
                t1, x1 = points[index + 1]
                span = max(0.001, t1 - t0)
                expression = ("if(lt(t,%.2f),%.0f+(%.0f)*(t-%.2f)/%.2f,%s)"
                              % (t1, x0, x1 - x0, t0, span, expression))
            x_arg = "'%s'" % expression
    chain = "crop=w=%d:h=%d:x=%s:y=%d,setsar=1" % (cw, ch, x_arg, (sh - ch) // 2)
    if out_w and out_h:
        chain += ",scale=%d:%d:flags=lanczos" % (out_w, out_h)
    out = subprocess.run(
        [ffmpeg, "-hide_banner", "-loglevel", "error", "-n", "-i", src,
         "-map", "0:v:0", "-map", "0:a?", "-vf", chain,
         "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p",
         "-c:a", "copy", "-movflags", "+faststart", dest],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=900, creationflags=NO_WINDOW)
    if out.returncode != 0 or not os.path.isfile(dest):
        tail = " | ".join((out.stderr or "").strip().splitlines()[-3:])
        return f"Error: ffmpeg failed: {tail or 'no output file'}"
    size = ("%dx%d" % (out_w, out_h)) if out_w else ("%dx%d" % (cw, ch))
    return (f"Wrote {dest}: {sw}x{sh} -> {size} ({label}), {note}, "
            f"crop {cw}x{ch}.")


def image_resize(input_path, output_path, width, height):
    try:
        from PIL import Image
        img = Image.open(input_path)
        img = img.resize((int(width), int(height)))
        img.save(output_path)
        return f"Success: Image resized and saved to {output_path}"
    except Exception as e:
        return f"Image Error: {e}"

def image_generate(prompt, output_path="", steps=4):
    """Generate a 1024x1024 JPEG with Cloudflare Workers AI FLUX.1 [schnell]."""
    prompt = str(prompt or "").strip()
    if not prompt:
        return "Error: image_generate needs a prompt."
    try:
        from dotenv import load_dotenv
        load_dotenv(os.path.join(BASE_DIR, ".env"))
    except Exception:
        pass
    token = os.getenv("CLOUDFLARE_API_TOKEN", "").strip()
    account = os.getenv("CLOUDFLARE_ACCOUNT_ID", "").strip()
    if not token or not account:
        return "Error: set CLOUDFLARE_API_TOKEN and CLOUDFLARE_ACCOUNT_ID in .env."
    try:
        steps = max(1, min(8, int(steps)))
    except Exception:
        steps = 4
    try:
        import base64
        import time
        import requests
        url = (f"https://api.cloudflare.com/client/v4/accounts/{account}"
               "/ai/run/@cf/black-forest-labs/flux-1-schnell")
        res = requests.post(url, headers={"Authorization": f"Bearer {token}"},
                            json={"prompt": prompt[:2000], "steps": steps}, timeout=120)
        try:
            data = res.json()
        except Exception:
            return f"Error: image generation failed (HTTP {res.status_code}): {res.text[:200]}"
        if res.status_code != 200 or not data.get("result", {}).get("image"):
            return f"Error: image generation failed (HTTP {res.status_code}): {str(data.get('errors') or data)[:300]}"
        out = str(output_path or "").strip().strip("'\"")
        if out:
            os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
        else:
            folder = os.path.join(os.path.expanduser("~"), "Pictures", "JARVIS_Images")
            os.makedirs(folder, exist_ok=True)
            slug = re.sub(r"[^a-z0-9]+", "-", prompt.lower())[:40].strip("-") or "image"
            out = os.path.join(folder, f"{time.strftime('%Y%m%d-%H%M%S')}-{slug}.jpg")
        with open(out, "wb") as fh:
            fh.write(base64.b64decode(data["result"]["image"]))
        return f"Image saved: {out} (1024x1024 JPEG, flux-1-schnell, {steps} steps)"
    except Exception as exc:
        return f"Error: image generation failed: {exc}"


def merge_pdfs(pdf_list, output_path):
    try:
        import PyPDF2
        merger = PyPDF2.PdfMerger()
        items = []
        if isinstance(pdf_list, str):
            clean = pdf_list.strip()
            if clean.startswith("[") and clean.endswith("]"):
                try:
                    import json
                    items = json.loads(clean)
                except Exception:
                    items = [p.strip().strip("'\"") for p in clean[1:-1].split(",") if p.strip()]
            else:
                items = [p.strip().strip("'\"") for p in clean.replace("\n", ",").split(",") if p.strip()]
        elif isinstance(pdf_list, (list, tuple)):
            items = list(pdf_list)
        else:
            items = [str(pdf_list)]

        for pdf in items:
            pdf_path = os.path.expanduser(str(pdf).strip("'\""))
            if not os.path.exists(pdf_path):
                return f"PDF Error: File '{pdf_path}' not found."
            merger.append(pdf_path)

        merger.write(output_path)
        merger.close()
        return f"Success: {len(items)} PDFs merged into {output_path}"
    except Exception as e:
        return f"PDF Error: {e}"

def network_scan(ip_range):
    try:
        from scapy.all import ARP, Ether, srp
        ans, _ = srp(Ether(dst="ff:ff:ff:ff:ff:ff")/ARP(pdst=ip_range), timeout=2, verbose=False)
        devices = []
        for sent, received in ans:
            devices.append(f"IP: {received.psrc}, MAC: {received.hwsrc}")
        return "Devices found:\n" + "\n".join(devices) if devices else "No devices found."
    except Exception as e:
        return f"Network Error: {e}"

def mouse_move(x, y):
    try:
        import pyautogui
        pyautogui.moveTo(int(x), int(y), duration=0.5)
        return f"Success: Mouse moved to {x}, {y}"
    except Exception as e:
        return f"PyAutoGUI Error: {e}"

def auto_video_creator(script_text, background_video_path, output_path):
    video = None
    final_video = None
    try:
        print("Processing automated video...")
        from moviepy import VideoFileClip, TextClip, CompositeVideoClip
        video = VideoFileClip(background_video_path)
        scenes = [s.strip() for s in script_text.split('.') if len(s.strip()) > 5]

        if not scenes:
            return "Error: Script text is too short to create scenes."

        duration_per_scene = video.duration / len(scenes)
        clips = [video]

        for i, text in enumerate(scenes):
            start_t = i * duration_per_scene
            try:
                try:
                    txt = TextClip(text=text, font_size=50, color='white', font='Arial')
                except TypeError:
                    txt = TextClip(text=text, fontsize=50, color='white', font='Arial')
                txt = _configure_clip(txt, start=start_t, duration=duration_per_scene, position='center')
                clips.append(txt)
            except Exception as e:
                print(f"Caption fail: {e}")

        final_video = CompositeVideoClip(clips)
        final_video.write_videofile(output_path, codec="libx264", audio_codec="aac")
        return f"Success: AI-Generated video saved to {output_path}"
    except Exception as e:
        return f"Automation Error: {e}"
    finally:
        try:
            if final_video: final_video.close()
            if video: video.close()
        except Exception:
            pass

def get_system_stats():
    try:
        cpu_usage = psutil.cpu_percent(interval=0.5)
        ram = psutil.virtual_memory()
        disk = psutil.disk_usage('C:\\')
        return (
            f"OS: {platform.system()} {platform.release()} | "
            f"CPU: {cpu_usage}% | "
            f"RAM: {ram.percent}% ({round(ram.used / (1024**3), 1)}GB / {round(ram.total / (1024**3), 1)}GB) | "
            f"Disk C: {disk.percent}% used"
        )
    except Exception as e:
        return f"System Stats Error: {e}"

# ----------------- 1. Skill Learning Engine -----------------
def learn_skill(skill_name, python_code, description="Custom automated routine"):
    """
    Teaches JARVIS a new custom automation skill by saving an executable
    script in JARVIS_SKILLS.
    """
    try:
        skill_name = re.sub(r'[^a-zA-Z0-9_]', '', str(skill_name).strip().lower())
        if not skill_name:
            return "Error: Invalid skill name. Use letters, numbers, and underscores."
        
        file_path = os.path.join(SKILLS_DIR, f"{skill_name}.py")
        header = f'"""\nJARVIS Skill: {skill_name}\nDescription: {description}\n"""\n\n'
        
        code = str(python_code).strip()
        if code.startswith("```"):
            lines = code.splitlines()
            if len(lines) > 2:
                code = "\n".join(lines[1:-1])

        if "def main(" in code and '__name__' not in code:
            code += '\n\nif __name__ == "__main__":\n    import sys\n    print(main(*sys.argv[1:]))\n'

        full_content = header + code
        with open(file_path, "w", encoding="utf-8") as f:
            f.write(full_content)

        return f"Success: Skill '{skill_name}' successfully learned and registered in JARVIS_SKILLS/{skill_name}.py."
    except Exception as e:
        return f"Error learning skill: {e}"

def run_skill(skill_name, *args):
    """Runs a previously learned skill from JARVIS_SKILLS."""
    try:
        skill_name = re.sub(r'[^a-zA-Z0-9_]', '', str(skill_name).strip().lower())
        file_path = os.path.join(SKILLS_DIR, f"{skill_name}.py")
        if not os.path.exists(file_path):
            return f"Error: Skill '{skill_name}' not found. Use list_skills to see available skills."

        cmd = [sys.executable, file_path] + [str(a) for a in args]
        res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
        if res.returncode == 0:
            out = res.stdout.strip()
            return f"Skill '{skill_name}' Output:\n{out}" if out else f"Skill '{skill_name}' completed successfully with no output."
        else:
            return f"Skill '{skill_name}' Error:\n{res.stderr.strip()}"
    except Exception as e:
        return f"Error running skill: {e}"

def list_skills():
    """Lists all learned skills and descriptions."""
    skills = []
    if os.path.exists(SKILLS_DIR):
        for f in os.listdir(SKILLS_DIR):
            if f.endswith(".py"):
                name = f[:-3]
                desc = "Custom automated routine."
                try:
                    with open(os.path.join(SKILLS_DIR, f), "r", encoding="utf-8") as fp:
                        content = fp.read()
                        m = re.search(r'Description:\s*(.*?)(?:\n|""")', content)
                        if m:
                            desc = m.group(1).strip()
                except Exception:
                    pass
                skills.append(f"• {name}: {desc}")
    return "\n".join(skills) if skills else "No learned skills found."


def skill_from_trace(skill_name, description="", steps_json="", python_code=""):
    """Save a completed tool sequence as a replayable skill.

    steps_json: {"steps": [{"tool": "create_folder", "args": {"path": "{{folder}}"}}, ...]}
    Placeholders like {{folder}} are filled from key=value arguments at run time.
    """
    import ast
    import time

    try:
        skill = re.sub(r'[^a-zA-Z0-9_]', '', str(skill_name).strip().lower())
        if not skill:
            return "Error: invalid skill name. Use letters, numbers, and underscores."

        if str(python_code).strip():
            code = str(python_code).strip()
            if code.startswith("```"):
                lines = code.splitlines()
                if len(lines) > 2:
                    code = "\n".join(lines[1:-1])
            try:
                ast.parse(code)
            except SyntaxError as se:
                return f"Error: python_code has a syntax error: {se}"
            return learn_skill(skill, code, description or "Saved from a completed task")

        raw = str(steps_json).strip()
        if not raw:
            return "Error: provide steps_json or python_code."
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as e:
            return f"Error: steps_json is not valid JSON ({e})."

        steps = data.get("steps") if isinstance(data, dict) else data
        if not isinstance(steps, list) or not steps:
            return 'Error: steps_json must be a non-empty list or {"steps": [...]}.'
        if len(steps) > 20:
            return "Error: a recipe is limited to 20 steps."

        cleaned = []
        for idx, st in enumerate(steps, 1):
            if not isinstance(st, dict):
                return f"Error: step {idx} is not an object."
            tool = str(st.get("tool", "")).strip()
            args = st.get("args") or {}
            if tool == "skill_from_trace":
                return f"Error: step {idx} cannot call skill_from_trace."
            if tool not in TOOL_MAP:
                return f"Error: step {idx} uses unknown tool '{tool}'."
            if not isinstance(args, dict):
                return f"Error: step {idx} args must be an object."
            cleaned.append({"tool": tool, "args": args})

        template = '''"""JARVIS Skill: __NAME__
Description: __DESC__
Auto-generated by skill_from_trace. Replays the recorded tool calls.
"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import jarvis_tools

STEPS = __STEPS__


def _fill(value, params):
    if isinstance(value, str):
        return re.sub(r"\\{\\{(\\w+)\\}\\}", lambda m: str(params.get(m.group(1), m.group(0))), value)
    if isinstance(value, list):
        return [_fill(v, params) for v in value]
    if isinstance(value, dict):
        return {k: _fill(v, params) for k, v in value.items()}
    return value


def run(**params):
    results = []
    for step in STEPS:
        fn = getattr(jarvis_tools, step["tool"], None)
        if fn is None:
            results.append(f"SKIP {step['tool']}: not available")
            continue
        args = _fill(step.get("args", {}), params)
        results.append(f"[{step['tool']}] {fn(**args)}")
    return "\\n".join(results)


if __name__ == "__main__":
    params = {}
    for arg in sys.argv[1:]:
        if "=" in arg:
            k, v = arg.split("=", 1)
            params[k] = v
    print(run(**params))
'''
        desc = (description or "Replays recorded tool calls.").replace('"""', "'''")
        source = (template
                  .replace("__NAME__", skill)
                  .replace("__DESC__", desc)
                  .replace("__STEPS__", repr(cleaned)))
        try:
            ast.parse(source)
        except SyntaxError as se:
            return f"Error: generated skill failed syntax validation: {se}"

        file_path = os.path.join(SKILLS_DIR, f"{skill}.py")
        if os.path.exists(file_path):
            try:
                backup_dir = os.path.join(BASE_DIR, "JARVIS_BACKUPS")
                os.makedirs(backup_dir, exist_ok=True)
                stamp = time.strftime("%Y%m%d_%H%M%S")
                shutil.copy2(file_path, os.path.join(backup_dir, f"{skill}.py.{stamp}.bak"))
            except Exception:
                pass
        with open(file_path, "w", encoding="utf-8") as f:
            f.write(source)

        jself = None
        critical = []
        try:
            import jarvis_self as jself
            critical = sorted({s["tool"] for s in cleaned if s["tool"] in jself.CRITICAL_TOOLS})
            jself.audit_log("skill_from_trace", f"{skill}: {len(cleaned)} steps")
        except Exception:
            pass

        note = f" Includes CRITICAL steps: {', '.join(critical)}." if critical else ""
        return (f"Success: skill '{skill}' saved with {len(cleaned)} step(s) "
                f"({', '.join(s['tool'] for s in cleaned)}).{note} "
                f"Run it with /run {skill} or run_skill; pass key=value for any {{{{placeholder}}}}.")
    except Exception as e:
        return f"Error generating skill from trace: {e}"

# ----------------- 2. Screen Eyes (Vision) -----------------
def _ocr_image(path):
    """Read text from an image with Windows' built-in OCR (no extra install)."""
    script = os.path.join(BASE_DIR, "jarvis_tools", "win_ocr.ps1")
    if os.name != "nt" or not os.path.isfile(script):
        return ""
    for _ in range(2):
        try:
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", script, "-Path", path],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=25, creationflags=0x08000000)
            if proc.returncode != 0:
                continue
            text = (proc.stdout or "").strip()
            if text == "NO_OCR_ENGINE":
                return ""
            if text:
                return text
        except Exception:
            continue
    return ""


def _local_vision(path, question):
    """Describe an image with the first local Ollama vision model, or (None, None)."""
    try:
        import base64
        import io
        import requests
        from PIL import Image

        img = Image.open(path)
        img.thumbnail((768, 768), Image.Resampling.LANCZOS)
        buffered = io.BytesIO()
        img.convert("RGB").save(buffered, format="JPEG", quality=82)
        payload_image = base64.b64encode(buffered.getvalue()).decode("utf-8")

        tags = requests.get("http://localhost:11434/api/tags", timeout=3).json()
        models = [m.get("name", "") for m in tags.get("models", [])]
        vision_model = None
        for name in ("qwen3.5", "gemma4", "llama3.2-vision", "llava", "moondream"):
            matches = [m for m in models if name in m]
            if matches:
                vision_model = matches[0]
                break
        if not vision_model:
            return None, None

        res = requests.post("http://localhost:11434/api/generate", json={
            "model": vision_model,
            "prompt": question,
            "images": [payload_image],
            "stream": False,
            "think": False,
            "keep_alive": "5m",
            "options": {"num_predict": 160, "temperature": 0.2},
        }, timeout=180)
        if res.status_code == 200:
            text = res.json().get("response", "").strip()
            return (text or None), vision_model
        return None, vision_model
    except Exception:
        return None, None


def see_screen(question="What is visible here?", image_path=None, describe=False):
    """Capture the screen (or read an image), save it, and extract visible text with
    Windows OCR. describe=True also runs the local vision model when it is available."""
    try:
        from PIL import Image

        saved = ""
        if image_path and os.path.exists(str(image_path).strip("'\"")):
            saved = os.path.abspath(str(image_path).strip("'\""))
            img = Image.open(saved)
        else:
            try:
                from PIL import ImageGrab
                img = ImageGrab.grab(all_screens=True)
            except Exception:
                try:
                    import pyautogui
                    img = pyautogui.screenshot()
                except Exception:
                    return (
                        "Screen Capture Notice: Could not capture the desktop "
                        "(the session may be locked or non-interactive). "
                        "You can pass a file path instead: see_screen('question', 'path/to/image.png')"
                    )
            folder = os.path.join(os.path.expanduser("~"), "Pictures", "JARVIS_Screenshots")
            try:
                os.makedirs(folder, exist_ok=True)
                from datetime import datetime
                saved = os.path.join(folder, datetime.now().strftime("screen_%Y%m%d_%H%M%S_%f")[:-3] + ".png")
                img.save(saved)
            except Exception:
                saved = ""

        text = _ocr_image(saved) if saved else ""
        lines = []
        if saved:
            lines.append(f"Screenshot saved: {saved}")
        if text:
            lines.append(f"VISIBLE TEXT:\n{text[:3000]}")
        else:
            lines.append("VISIBLE TEXT: none detected (Windows OCR may lack this screen's language).")

        if describe:
            vision, model = _local_vision(saved, question) if saved else (None, None)
            if vision:
                lines.append(f"VISUAL DESCRIPTION ({model}):\n{vision}")
            else:
                lines.append("VISUAL DESCRIPTION: no local vision model answered; use the visible text.")
        return "\n".join(lines)
    except Exception as e:
        return f"Screen Vision Error: {e}"


def _timestamp(value, default):
    text = str(value or "").strip()
    if not text:
        return default
    try:
        parts = [float(p) for p in text.split(":")]
    except ValueError:
        return default
    if len(parts) == 3:
        return parts[0] * 3600 + parts[1] * 60 + parts[2]
    if len(parts) == 2:
        return parts[0] * 60 + parts[1]
    return parts[0]


def _clock(seconds):
    return f"{int(seconds // 60):02d}:{int(seconds % 60):02d}"


def video_see(input_path, frames=8, start=0, end=0, question="", describe=True):
    """Sample frames from a video, OCR their on-screen text, and describe each
    frame with the local vision model. Returns a timestamped storyboard."""
    try:
        from datetime import datetime

        path = os.path.abspath(os.path.expanduser(str(input_path or "").strip().strip('"')))
        if not os.path.isfile(path):
            return f"Error: file not found: {path}"
        try:
            frames = max(1, min(12, int(frames)))
        except (TypeError, ValueError):
            frames = 8
        probe = subprocess.run(
            [shutil.which("ffprobe") or "ffprobe", "-v", "error", "-show_entries",
             "format=duration", "-of", "default=nw=1:nk=1", path],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=30, creationflags=0x08000000)
        try:
            total = float((probe.stdout or "").strip())
        except ValueError:
            return "Error: could not read the video duration."
        if total <= 0:
            return "Error: could not read the video duration."
        begin = max(0.0, _timestamp(start, 0.0))
        stop = min(total, _timestamp(end, total))
        if stop <= begin:
            return "Error: end must be after start."

        stem = re.sub(r"[^A-Za-z0-9._-]+", "_", os.path.splitext(os.path.basename(path))[0])[:50]
        folder = os.path.join(os.path.expanduser("~"), "Pictures", "JARVIS_Frames",
                              f"{stem}_{datetime.now().strftime('%Y%m%d_%H%M%S')}")
        os.makedirs(folder, exist_ok=True)
        ffmpeg = shutil.which("ffmpeg") or "ffmpeg"
        span = stop - begin
        times = [begin + span * (i + 0.5) / frames for i in range(frames)]
        ask = str(question or "").strip() or (
            "Describe this video frame for a film editor: who and what is visible, "
            "the setting, the action, and the mood. Two sentences, no preamble.")

        lines = [f"Video: {os.path.basename(path)} ({total:.1f}s). "
                 f"Sampling {frames} frame(s) from {_clock(begin)} to {_clock(stop)}."]
        model = None
        for index, moment in enumerate(times, 1):
            frame_path = os.path.join(folder, f"frame_{index:02d}.jpg")
            made = subprocess.run(
                [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{moment:.2f}",
                 "-i", path, "-frames:v", "1", "-vf", "scale=768:-2", "-q:v", "3", frame_path],
                capture_output=True, timeout=60, creationflags=0x08000000)
            if made.returncode != 0 or not os.path.isfile(frame_path):
                lines.append(f"[{_clock(moment)}] frame extraction failed.")
                continue
            text = _ocr_image(frame_path)
            head = f"[{_clock(moment)}]"
            if describe:
                vision, found = _local_vision(frame_path, ask)
                model = model or found
                head += f" {vision}" if vision else " (no visual description)"
            if text:
                head += f" | TEXT: {' '.join(text.split())[:400]}"
            lines.append(head)
        if describe:
            lines.append(f"Frames: {folder}")
            lines.append(f"Vision: {model}" if model else
                         "Vision: no local vision model answered; OCR text only.")
        return "\n".join(lines)
    except Exception as e:
        return f"Video Vision Error: {e}"

def _skill_output(name, *args):
    out = run_skill(name, *args)
    if " Error:\n" in out:
        return "Error: " + out.split(" Error:\n", 1)[1].strip()
    return out.split(" Output:\n", 1)[-1].strip()


def video_shots(input_path, threshold=0.3, start=0, seconds=0):
    """Detect scene cuts in a video and return timestamped cut points."""
    path = os.path.abspath(os.path.expanduser(str(input_path or "").strip().strip('"')))
    if not os.path.isfile(path):
        return f"Error: file not found: {path}"
    try:
        threshold = min(0.9, max(0.1, float(threshold)))
        begin = max(0.0, _timestamp(start, 0.0))
        span = max(0.0, _timestamp(seconds, 0.0))
    except (TypeError, ValueError):
        return "Error: threshold must be 0.1-0.9; start and seconds must be numbers."
    return _skill_output("video_shots", path, f"threshold={threshold}",
                         f"start={begin}", f"seconds={span}")


def video_thumbs(input_path, count=6, start=0, end=0):
    """Extract thumbnail candidates and build a numbered contact sheet."""
    path = os.path.abspath(os.path.expanduser(str(input_path or "").strip().strip('"')))
    if not os.path.isfile(path):
        return f"Error: file not found: {path}"
    try:
        count = min(12, max(3, int(count)))
        begin = max(0.0, _timestamp(start, 0.0))
        stop = max(0.0, _timestamp(end, 0.0))
    except (TypeError, ValueError):
        return "Error: count must be 3-12; start and end must be numbers."
    return _skill_output("video_thumbs", path, f"count={count}",
                         f"start={begin}", f"end={stop}")


def _audio_report(path):
    """Mean/peak level plus silent gaps, so a trim plan can name dead air."""
    ffmpeg = shutil.which("ffmpeg") or "ffmpeg"
    try:
        proc = subprocess.run(
            [ffmpeg, "-hide_banner", "-nostats", "-i", path, "-af",
             "volumedetect,silencedetect=noise=-40dB:d=0.6", "-f", "null", "-"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=120, creationflags=0x08000000)
    except (OSError, subprocess.SubprocessError) as exc:
        return f"Audio analysis skipped: {exc}"
    log = proc.stderr or ""
    mean = re.search(r"mean_volume:\s*(-?[\d.]+) dB", log)
    peak = re.search(r"max_volume:\s*(-?[\d.]+) dB", log)
    if not mean:
        return "No audio track."
    starts = [float(v) for v in re.findall(r"silence_start:\s*(-?[\d.]+)", log)]
    ends = [float(v) for v in re.findall(r"silence_end:\s*(-?[\d.]+)", log)]
    gaps = [(s, e) for s, e in zip(starts, ends) if e > s]
    head = f"Mean {float(mean.group(1)):.1f} dB"
    if peak:
        head += f", peak {float(peak.group(1)):.1f} dB"
    if not gaps:
        return f"{head}. No silent gaps over 0.6s."
    shown = ", ".join(f"{_clock(s)}-{_clock(e)} ({e - s:.1f}s)" for s, e in gaps[:12])
    more = f" (+{len(gaps) - 12} more)" if len(gaps) > 12 else ""
    return f"{head}. {len(gaps)} silent gap(s) over 0.6s: {shown}{more}"


def edit_plan(video_path, frames=6):
    """Study a clip in one call and return what an edit needs: technical info,
    scene cuts, sampled frames with on-screen text, and audio levels plus silent
    gaps. Use the report to give timecoded instructions, then execute them with
    video_edit (trim, silence_cut, add_text, pipeline) and music_for_video."""
    path = os.path.abspath(os.path.expanduser(str(video_path or "").strip().strip('"')))
    if not os.path.isfile(path):
        return f"Error: video not found: {path}"
    try:
        frames = max(3, min(12, int(frames)))
    except (TypeError, ValueError):
        frames = 8
    total = _media_seconds(path)
    if total <= 0:
        return "Error: could not read the video duration."
    parts = [f"EDIT STUDY: {os.path.basename(path)} ({_clock(total)})",
             "TECHNICAL\n" + video_edit("info", path),
             "SCENE CUTS\n" + video_shots(path),
             f"FRAMES (one every {total / frames:.1f}s)\n" + video_see(
                 path, frames=frames,
                 question="For a video editor: what is visible, the main subject and action, "
                          "and the mood. One sentence, no preamble."),
             "AUDIO\n" + _audio_report(path),
             "NEXT: state the plan as timecoded instructions (trim 0:03-0:41, music "
             "'lofi' from 0:02, title at 0:00), then run it with video_edit "
             "operations trim/silence_cut/add_text/pipeline and music_for_video. "
             "Only use timings that appear above."]
    return "\n\n".join(parts)


_TRANSCRIPT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                              "JARVIS_MEMORY", "transcripts")
_WHISPER_MODELS = {}
_FILLER_WORDS = {"um", "umm", "umm.", "uh", "uhh", "er", "erm", "hmm", "mm", "mhm", "eh"}


def _transcript_file(source):
    digest = hashlib.md5(os.path.normcase(source).encode("utf-8")).hexdigest()[:8]
    name = os.path.splitext(os.path.basename(source))[0]
    return os.path.join(_TRANSCRIPT_DIR, f"{name}-{digest}.json")


def _srt_clock(seconds):
    ms = int(round(float(seconds) * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def video_transcript(input_path, language="auto", model="small"):
    """Transcribe a video or audio file with faster-whisper and cache word-level
    timings. Returns numbered cue lines (word index range, start-end, text) that
    transcript_cut uses by number. The full transcript is saved as JSON and SRT."""
    src = os.path.abspath(os.path.expanduser(str(input_path or "").strip().strip('"')))
    if not os.path.isfile(src):
        return f"Error: file not found: {src}"
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        return "Error: faster-whisper is not installed. Run: pip install faster-whisper"
    name = str(model or "small").strip().lower()
    if name not in ("tiny", "tiny.en", "base", "base.en", "small", "small.en",
                    "medium", "medium.en"):
        return ("Error: model must be tiny, base, small or medium (.en variants allowed); "
                "larger models do not fit comfortably in 8 GB RAM.")
    total = _media_seconds(src)
    if total <= 0:
        return "Error: could not read the media duration."
    if total > 1800:
        return "Error: clips over 30 minutes are too slow here; trim the part you need first."
    lang = str(language or "auto").strip().lower()
    lang = None if lang in ("", "auto") else lang
    try:
        loaded = _WHISPER_MODELS.get(name)
        if loaded is None:
            loaded = WhisperModel(name, device="cpu", compute_type="int8")
            _WHISPER_MODELS[name] = loaded
        segments, info = loaded.transcribe(src, language=lang, word_timestamps=True,
                                           vad_filter=True, beam_size=1)
        words, cues = [], []
        for seg in segments:
            first = None
            for word in (seg.words or []):
                text = str(word.word or "").strip()
                if not text:
                    continue
                if first is None:
                    first = len(words)
                words.append({"start": round(float(word.start), 3),
                              "end": round(float(word.end), 3), "word": text})
                last = len(words) - 1
            if first is not None:
                cues.append({"start": round(float(seg.start), 3),
                             "end": round(float(seg.end), 3),
                             "text": str(seg.text or "").strip(),
                             "first": first, "last": last})
    except Exception as exc:
        return f"Error: transcription failed: {exc}"
    if not words:
        return (f"No speech found in {os.path.basename(src)} ({_clock(total)}). "
                "Nothing to cut by transcript.")
    os.makedirs(_TRANSCRIPT_DIR, exist_ok=True)
    cache = _transcript_file(src)
    payload = {"source": src, "model": name, "language": info.language,
               "duration": round(total, 3), "words": words, "cues": cues}
    try:
        with open(cache, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False)
        srt = os.path.splitext(cache)[0] + ".srt"
        with open(srt, "w", encoding="utf-8") as fh:
            for i, cue in enumerate(cues, 1):
                fh.write(f"{i}\n{_srt_clock(cue['start'])} --> {_srt_clock(cue['end'])}\n"
                         f"{cue['text']}\n\n")
    except OSError as exc:
        return f"Error: could not save the transcript: {exc}"
    lines = [f"TRANSCRIPT {os.path.basename(src)} ({_clock(total)}, "
             f"language {info.language}, {len(words)} words)",
             f"cache: {cache}"]
    for cue in cues:
        lines.append(f"{cue['first']}-{cue['last']}  "
                     f"{_clock(cue['start'])}-{_clock(cue['end'])}  {cue['text']}")
    body = "\n".join(lines)
    if len(body) > 4000:
        body = body[:4000] + f"\n... (truncated, full text in {cache})"
    return body + "\nDrop words with transcript_cut drop=\"12-18, 40\"."


def transcript_cut(input_path, output_path="", drop="", fillers=True, pad=0.05):
    """Cut words out of a talking-head clip using the cached transcript.
    drop takes word indices/ranges from video_transcript (12-18, 40); fillers=True
    also removes um/uh/er/hmm. Remaining speech is kept, silence is untouched."""
    src = os.path.abspath(os.path.expanduser(str(input_path or "").strip().strip('"')))
    if not os.path.isfile(src):
        return f"Error: file not found: {src}"
    cache = _transcript_file(src)
    if not os.path.isfile(cache):
        return "Error: no transcript cached for this file. Run video_transcript first."
    try:
        with open(cache, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        words = data["words"]
        total = float(data["duration"])
        pad = min(0.3, max(0.0, float(pad)))
    except (OSError, ValueError, KeyError) as exc:
        return f"Error: could not read the transcript cache: {exc}"
    if not words:
        return "Error: the cached transcript is empty."
    picked = set()
    for token in re.split(r"[,;\s]+", str(drop or "")):
        token = token.strip()
        if not token:
            continue
        match = re.fullmatch(r"(\d+)-(\d+)", token)
        if match:
            start, end = sorted((int(match.group(1)), int(match.group(2))))
            picked.update(range(start, end + 1))
        elif token.isdigit():
            picked.add(int(token))
        else:
            return f"Error: drop takes word numbers like 12-18 or 40, not {token!r}."
    bad = [i for i in picked if not 0 <= i < len(words)]
    if bad:
        return f"Error: word {bad[0]} is outside 0-{len(words) - 1}."
    filler_hits = 0
    if fillers:
        for i, word in enumerate(words):
            token = re.sub(r"[^\w']", "", word["word"]).lower()
            if token in _FILLER_WORDS:
                picked.add(i)
                filler_hits += 1
    if not picked:
        return "Nothing to cut: no filler words and no drop indices were given."
    spans = sorted((max(0.0, words[i]["start"] - pad), min(total, words[i]["end"] + pad))
                   for i in picked)
    merged = []
    for start, end in spans:
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    keeps, cursor = [], 0.0
    for start, end in merged:
        if start - cursor > 0.2:
            keeps.append((cursor, start))
        cursor = max(cursor, end)
    if total - cursor > 0.2:
        keeps.append((cursor, total))
    if not keeps:
        return "Error: everything would be cut; nothing left to render."
    if len(keeps) > 120:
        return "Error: that would leave more than 120 pieces; cut a shorter range."
    dst = os.path.abspath(os.path.expanduser(str(output_path or "").strip().strip('"'))) \
        if output_path else os.path.splitext(src)[0] + ".cut.mp4"
    if os.path.exists(dst):
        return f"Error: refusing to overwrite {dst}; pass another output_path."
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return "Error: ffmpeg was not found on PATH."
    try:
        probe = subprocess.run([shutil.which("ffprobe") or "ffprobe", "-v", "error",
                                "-select_streams", "a", "-show_entries", "stream=index",
                                "-of", "csv=p=0", src],
                               capture_output=True, text=True, timeout=30,
                               creationflags=0x08000000)
        has_audio = bool((probe.stdout or "").strip())
    except (OSError, subprocess.SubprocessError):
        has_audio = False
    chains, labels = [], []
    for i, (start, end) in enumerate(keeps):
        chains.append(f"[0:v]trim=start={start:.3f}:end={end:.3f},"
                      f"setpts=PTS-STARTPTS[v{i}]")
        labels.append(f"[v{i}]")
        if has_audio:
            chains.append(f"[0:a]atrim=start={start:.3f}:end={end:.3f},"
                          f"asetpts=PTS-STARTPTS[a{i}]")
            labels.append(f"[a{i}]")
    graph = ";".join(chains) + ";" + "".join(labels) + \
        f"concat=n={len(keeps)}:v=1:a={1 if has_audio else 0}[outv]" + ("[outa]" if has_audio else "")
    args = [ffmpeg, "-hide_banner", "-loglevel", "error", "-n", "-i", src,
            "-filter_complex", graph, "-map", "[outv]"]
    if has_audio:
        args += ["-map", "[outa]"]
    args += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
             "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", dst]
    try:
        proc = subprocess.run(args, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=600, creationflags=0x08000000)
    except subprocess.TimeoutExpired:
        return "Error: the cut timed out after 10 minutes."
    if proc.returncode != 0:
        tail = " | ".join((proc.stderr or "").strip().splitlines()[-2:])
        return f"Error: ffmpeg failed: {tail or 'no output'}"
    kept = sum(end - start for start, end in keeps)
    removed = total - kept
    return (f"Cut {len(picked)} words ({filler_hits} fillers) in {len(keeps)} pieces. "
            f"{_clock(total)} -> {_clock(kept)} ({removed:.1f}s removed). Saved {dst}.")


def _ffprobe_json(path):
    probe = shutil.which("ffprobe") or "ffprobe"
    try:
        proc = subprocess.run([probe, "-v", "error", "-print_format", "json",
                               "-show_format", "-show_streams", path],
                              capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=60, creationflags=0x08000000)
        return json.loads(proc.stdout or "{}"), ""
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        return {}, str(exc)


def video_qa(input_path, target_lufs=-14, true_peak=-1.5):
    """Check a finished render before publishing: resolution, fps, black frames,
    frozen stretches, loudness and true peak. Returns issues with the fix to run."""
    src = os.path.abspath(os.path.expanduser(str(input_path or "").strip().strip('"')))
    if not os.path.isfile(src):
        return f"Error: file not found: {src}"
    try:
        target = float(target_lufs)
        ceiling = float(true_peak)
        if not -40 <= target <= -5 or not -9 <= ceiling <= 0:
            raise ValueError
    except (TypeError, ValueError):
        return "Error: target_lufs must be between -40 and -5; true_peak between -9 and 0."
    data, error = _ffprobe_json(src)
    if error or not data:
        return f"Error: could not read {src}: {error or 'no streams'}"
    fmt = data.get("format", {})
    streams = data.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if not video:
        return "Error: no video stream in that file."
    total = float(fmt.get("duration") or 0)
    width, height = int(video.get("width") or 0), int(video.get("height") or 0)
    try:
        num, den = str(video.get("avg_frame_rate") or "0/1").split("/")
        fps = float(num) / float(den or 1)
    except (ValueError, ZeroDivisionError):
        fps = 0.0
    issues = []
    if width < 640 or height < 360:
        issues.append(f"low resolution {width}x{height}; export at 1080p or higher.")
    if width % 2 or height % 2:
        issues.append("odd frame size; some players refuse odd dimensions.")
    if 0 < fps < 24:
        issues.append(f"{fps:.1f} fps is below 24; motion will look choppy.")
    if total <= 0:
        issues.append("duration reads as zero; the file may be truncated.")
    bitrate = float(fmt.get("bit_rate") or 0)
    if bitrate and width >= 1920 and bitrate < 4e6:
        issues.append(f"{bitrate / 1e6:.1f} Mbps is thin for 1080p; "
                      "YouTube re-encodes and it will look soft.")
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return "Error: QA incomplete: ffmpeg is not installed or not on PATH."
    checks = "blackdetect=d=0.3:pix_th=0.10,freezedetect=n=-60dB:d=2.0"
    args = [ffmpeg, "-hide_banner", "-nostats", "-i", src, "-map", "0:v:0"]
    args += (["-map", "0:a:0", "-vf", checks, "-af", "ebur128=peak=true"] if audio
             else ["-vf", checks])
    try:
        proc = subprocess.run(args + ["-f", "null", "-"], capture_output=True,
                              text=True, encoding="utf-8", errors="replace",
                              timeout=300, creationflags=0x08000000)
    except (OSError, subprocess.SubprocessError) as exc:
        return f"Error: QA incomplete: {exc}"
    log = proc.stderr or ""
    if proc.returncode:
        return f"Error: QA analysis failed: {log[-500:]}"
    blacks = [float(v) for v in re.findall(r"black_duration:\s*([\d.]+)", log)]
    black_at = [float(v) for v in re.findall(r"black_start:\s*([\d.]+)", log)]
    freezes = [float(v) for v in re.findall(r"freeze_duration:\s*([\d.]+)", log)]
    freeze_at = [float(v) for v in re.findall(r"freeze_start:\s*([\d.]+)", log)]
    # A stretch that runs to the end of the file never gets a *_duration line.
    if len(black_at) > len(blacks) and total > black_at[-1]:
        blacks.append(total - black_at[-1])
    if len(freeze_at) > len(freezes) and total > freeze_at[-1]:
        freezes.append(total - freeze_at[-1])
    lufs_vals = re.findall(r"I:\s*(-?(?:[\d.]+|inf))\s*LUFS", log)
    peak_vals = re.findall(r"Peak:\s*(-?(?:[\d.]+|inf))\s*dBFS", log)
    lufs = float(lufs_vals[-1]) if lufs_vals else None
    peak = float(peak_vals[-1]) if peak_vals else None
    if audio and (lufs is None or peak is None):
        return "Error: QA incomplete: loudness or decoded true peak could not be measured."
    if not audio:
        issues.append("no audio track; captions will be silent and platforms expect audio.")
    elif lufs is not None and abs(lufs - target) > 3:
        where = "quiet" if lufs < target else "loud"
        issues.append(f"audio is {lufs:.1f} LUFS ({where} for {target:g}); "
                      f'run video_edit loudnorm with {{"lufs":{target:g}}}.')
    if peak is not None and peak > ceiling:
        issues.append(f"true peak {peak:.1f} dBTP exceeds the {ceiling:g} dBTP ceiling; "
                      f'run video_edit loudnorm with {{"lufs":{target:g},"true_peak":{ceiling:g}}}.')
    if blacks:
        worst = max(blacks)
        issues.append(f"{len(blacks)} black stretch(es), longest {worst:.1f}s at "
                      f"{_clock(black_at[blacks.index(worst)])}; trim them or replace the gap.")
    notes = []
    if freezes:
        notes.append(f"{len(freezes)} static stretch(es) of 2s or more at "
                     f"{', '.join(_clock(t) for t in freeze_at[:4])}; "
                     "expected for a still or slide, a stuck render otherwise.")
    if not audio:
        notes.append("captions need audio; check the source before publishing silently.")
    audio_text = "none"
    if audio:
        audio_text = " ".join([str(audio.get("codec_name") or "?"),
                               f"{audio.get('sample_rate')} Hz",
                               f"{audio.get('channels')} ch"])
    size = float(fmt.get("size") or 0) / 1e6
    head = [f"QA {os.path.basename(src)}",
            f"{width}x{height} {fps:.2f} fps, {_clock(total)}, {size:.1f} MB"
            + (f", {bitrate / 1e6:.1f} Mbps" if bitrate else ""),
            f"audio {audio_text}"]
    if lufs is not None:
        head.append(f"loudness {lufs:.1f} LUFS (target {target:g})"
                    + (f", peak {peak:.1f} dBFS" if peak is not None else ""))
    else:
        head.append("loudness not measured")
    body = "\n".join(head)
    if issues:
        body += "\n\n" + "\n".join(f"- {item}" for item in issues)
    if notes:
        body += "\n\nNotes\n" + "\n".join(f"- {item}" for item in notes)
    verdict = "PASS" if not issues else f"{len(issues)} issue(s)"
    return f"{body}\n\n{verdict}."


def _beat_analysis(path, rate=22050, hop=512):
    """Return (bpm, beat_times) from the audio track using a spectral-flux onset
    envelope and tempo autocorrelation. Standard library numpy only."""
    import numpy as np

    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return 0.0, [], "ffmpeg was not found on PATH."
    try:
        proc = subprocess.run([ffmpeg, "-v", "error", "-i", path, "-vn", "-ac", "1",
                               "-ar", str(rate), "-f", "f32le", "-"],
                              capture_output=True, timeout=300,
                              creationflags=0x08000000)
    except (OSError, subprocess.SubprocessError) as exc:
        return 0.0, [], str(exc)
    if proc.returncode != 0 or not proc.stdout:
        return 0.0, [], "could not read the audio track."
    samples = np.frombuffer(proc.stdout, dtype=np.float32)
    if samples.size < rate:
        return 0.0, [], "audio is shorter than one second."
    window = np.hanning(hop * 2).astype(np.float32)
    frames = 1 + (samples.size - window.size) // hop
    if frames < 4:
        return 0.0, [], "audio is too short to analyse."
    mags = np.abs(np.fft.rfft(
        np.lib.stride_tricks.as_strided(
            samples, shape=(frames, window.size),
            strides=(samples.strides[0] * hop, samples.strides[0])).astype(np.float32)
        * window, axis=1))
    flux = np.maximum(0.0, np.diff(mags, axis=0)).sum(axis=1)
    if not np.any(flux):
        return 0.0, [], "no rhythm found (silent or a single steady tone)."
    fps = rate / hop
    norm = flux - flux.mean()
    corr = np.correlate(norm, norm, mode="full")[norm.size - 1:]
    # A 3-lag smoothing tolerates onsets that fall between analysis frames,
    # otherwise alternating peaks make the true pulse look like half tempo.
    smooth = np.convolve(corr, np.ones(3), mode="same")
    low = max(2, int(round(fps * 60 / 180)))
    high = min(smooth.size - 1, int(round(fps * 60 / 60)))
    if high <= low:
        return 0.0, [], "could not estimate a tempo."
    lag = low + int(np.argmax(smooth[low:high + 1]))
    half = int(round(lag / 2.0))
    if half >= low and smooth[half] >= 0.7 * smooth[lag]:
        lag = half
    if 0 < lag < smooth.size - 1:
        y0, y1, y2 = smooth[lag - 1], smooth[lag], smooth[lag + 1]
        denom = y0 - 2 * y1 + y2
        if denom:
            lag += max(-0.5, min(0.5, 0.5 * (y0 - y2) / denom))
    bpm = fps * 60.0 / lag
    spaced = max(1, int(round(lag * 0.45)))
    peaks = [i for i in range(1, flux.size - 1)
             if flux[i] >= flux[i - 1] and flux[i] > flux[i + 1]
             and flux[i] > flux.mean() + 0.5 * flux.std()]
    kept = []
    for idx in peaks:
        if not kept or idx - kept[-1] >= spaced:
            kept.append(idx)
    times = [round(float(i * hop) / rate, 3) for i in kept]
    return bpm, times, ""


def beat_map(input_path, beats=32):
    """Report the tempo and beat/onset times of a music track (or a clip's audio)
    so cuts can land on the beat. Use the times with video_edit trim/pipeline, or
    call beat_cut to assemble a clip to the music automatically."""
    path = os.path.abspath(os.path.expanduser(str(input_path or "").strip().strip('"')))
    if not os.path.isfile(path):
        return f"Error: file not found: {path}"
    try:
        beats = min(120, max(4, int(beats)))
    except (TypeError, ValueError):
        beats = 32
    bpm, times, error = _beat_analysis(path)
    if error:
        return f"Error: {error}"
    if len(times) < 2:
        return "Error: fewer than two beats found; pick a track with a clear pulse."
    interval = (times[-1] - times[0]) / (len(times) - 1) if len(times) > 1 else 0
    shown = times[:beats]
    body = (f"BEATS {os.path.basename(path)}\ntempo {bpm:.1f} BPM, "
            f"{_media_seconds(path):.1f}s, {len(times)} hits, "
            f"about {interval:.3f}s apart\n"
            + " ".join(f"{t:.2f}" for t in shown))
    if len(times) > beats:
        body += f" ... (+{len(times) - beats} more)"
    return body


def beat_cut(input_path, music_path, output_path="", slots=0):
    """Assemble clips onto the beat grid of a music track: one clip per beat,
    scaled to the first clip's frame, music as the audio bed. input_path takes
    ';' or ',' between clips. slots=0 uses every beat the music has."""
    clips = [p.strip().strip('"') for p in re.split(r"[;,]", str(input_path or "")) if p.strip()]
    if not clips:
        return "Error: pass the clips in input_path, separated by ';'."
    resolved = []
    for clip in clips:
        path = os.path.abspath(os.path.expanduser(clip))
        if not os.path.isfile(path):
            return f"Error: clip not found: {path}"
        resolved.append(path)
    music = os.path.abspath(os.path.expanduser(str(music_path or "").strip().strip('"')))
    if not os.path.isfile(music):
        return f"Error: music not found: {music}"
    bpm, times, error = _beat_analysis(music)
    if error:
        return f"Error: {error}"
    if len(times) < 3:
        return "Error: fewer than three beats in the music; nothing to cut on."
    try:
        slots = int(slots or 0)
    except (TypeError, ValueError):
        return "Error: slots must be a whole number."
    ends = times + [_media_seconds(music)]
    intervals = [ends[i + 1] - ends[i] for i in range(len(times))]
    intervals = [d for d in intervals if 0.08 <= d <= 3.0]
    if not intervals:
        return "Error: beat spacing is unusable."
    limit = min(len(intervals), slots or len(intervals), 48)
    dst = os.path.abspath(os.path.expanduser(str(output_path or "").strip().strip('"'))) \
        if output_path else os.path.join(os.path.dirname(resolved[0]),
                                         os.path.splitext(os.path.basename(resolved[0]))[0]
                                         + "-beatcut.mp4")
    if os.path.exists(dst):
        return f"Error: refusing to overwrite {dst}; pass another output_path."
    ffmpeg = shutil.which("ffmpeg"); ffprobe = shutil.which("ffprobe")
    if not ffmpeg or not ffprobe:
        return "Error: ffmpeg and ffprobe are required."
    data, probe_error = _ffprobe_json(resolved[0])
    video = next((s for s in data.get("streams", []) if s.get("codec_type") == "video"), None)
    if probe_error or not video:
        return f"Error: could not read {resolved[0]}: {probe_error or 'no video stream'}"
    width, height = int(video.get("width") or 0), int(video.get("height") or 0)
    width, height = width - width % 2, height - height % 2
    try:
        num, den = str(video.get("avg_frame_rate") or "0/1").split("/")
        fps = float(num) / float(den or 1)
    except (ValueError, ZeroDivisionError):
        fps = 30.0
    chains, labels = [], []
    for i in range(limit):
        slot = intervals[i]
        clip = resolved[i % len(resolved)]
        chains.append(
            f"[{i}:v]scale={width}:{height}:force_original_aspect_ratio=decrease,"
            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps={fps:.3f},"
            f"tpad=stop_mode=clone:stop_duration={slot:.3f},"
            f"trim=duration={slot:.3f},setpts=PTS-STARTPTS[v{i}]")
        labels.append(f"[v{i}]")
    total = sum(intervals[:limit])
    graph = (";".join(chains) + ";" + "".join(labels)
             + f"concat=n={limit}:v=1:a=0[outv]")
    args = [ffmpeg, "-hide_banner", "-loglevel", "error", "-n"]
    for i in range(limit):
        args += ["-i", resolved[i % len(resolved)]]
    args += ["-i", music, "-filter_complex", graph, "-map", "[outv]", "-map", f"{limit}:a:0",
             "-t", f"{total:.3f}", "-af", f"afade=t=out:st={max(0.0, total - 1):.3f}:d=1",
             "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
             "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", dst]
    try:
        proc = subprocess.run(args, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=900, creationflags=0x08000000)
    except subprocess.TimeoutExpired:
        return "Error: the beat cut timed out after 15 minutes."
    if proc.returncode != 0:
        tail = " | ".join((proc.stderr or "").strip().splitlines()[-2:])
        return f"Error: ffmpeg failed: {tail or 'no output'}"
    return (f"Cut {limit} beats ({bpm:.1f} BPM) from {len(resolved)} clip(s), "
            f"{_clock(total)}. Saved {dst}.")


_VIDEO_PROJECT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                  "JARVIS_MEMORY", "video_projects")


def _video_project_file(name):
    key = str(name or "").strip().lower()
    if not re.fullmatch(r"[a-z0-9_-]{1,40}", key):
        return ""
    return os.path.join(_VIDEO_PROJECT_DIR, key + ".json")


def _load_project(name):
    path = _video_project_file(name)
    if not path:
        return None, "Error: project name must be 1-40 letters, digits, - or _."
    if not os.path.isfile(path):
        return None, (f"Error: no project called {name!r}. Create it with "
                      'video_project action=new name=... params_json={"source":"<video>"}.')
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as exc:
        return None, f"Error: could not read the project: {exc}"
    return data, ""


def _save_project(data):
    os.makedirs(_VIDEO_PROJECT_DIR, exist_ok=True)
    data["updated"] = time.strftime("%Y-%m-%d %H:%M")
    path = _video_project_file(data["name"])
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=1, ensure_ascii=False)
    return path


def video_project(action, name="", params_json="{}"):
    """Keep an edit as a reusable project: source clip plus an ordered list of
    video_edit steps, so a change means editing one step and re-rendering.
    action: new ({"source":path,"output":path}), add ({"op":...,"params":{...}} or
    {"steps":[...]}), set ({"output":path}), show, list, render."""
    op = str(action or "").strip().lower()
    if op == "list":
        if not os.path.isdir(_VIDEO_PROJECT_DIR):
            return "No video projects yet."
        rows = []
        for entry in sorted(os.listdir(_VIDEO_PROJECT_DIR)):
            if not entry.endswith(".json"):
                continue
            data, _ = _load_project(entry[:-5])
            if data:
                rows.append(f"{data['name']}: {len(data.get('steps', []))} step(s) "
                            f"from {os.path.basename(str(data.get('source', '')))}")
        return "VIDEO PROJECTS\n" + "\n".join(rows) if rows else "No video projects yet."
    try:
        params = json.loads(params_json or "{}") if isinstance(params_json, str) else dict(params_json)
    except (TypeError, ValueError):
        return "Error: params_json must be a JSON object."
    if not isinstance(params, dict):
        return "Error: params_json must be a JSON object."
    if op == "new":
        key = str(name or "").strip().lower()
        if not _video_project_file(key):
            return "Error: project name must be 1-40 letters, digits, - or _."
        source = os.path.abspath(os.path.expanduser(str(params.get("source") or "").strip()))
        if not os.path.isfile(source):
            return f"Error: source video not found: {source}"
        existing, _ = _load_project(key)
        if existing and existing.get("steps") and not params.get("overwrite"):
            return (f"Error: project {key!r} already has {len(existing['steps'])} step(s); "
                    "add to it, or pass {\"overwrite\":true} to start over.")
        data = {"name": key, "source": source,
                "output": str(params.get("output") or "").strip(), "steps": []}
        _save_project(data)
        return f"Project {key} started from {os.path.basename(source)}. Add steps with action=add."
    data, error = _load_project(name)
    if error:
        return error
    if op == "add":
        steps = params.get("steps") or [params]
        if not isinstance(steps, list):
            return "Error: pass one step or a list of steps."
        added = []
        for item in steps:
            if not isinstance(item, dict):
                return "Error: each step must be an object with op and params."
            step_op = str(item.get("op") or "").strip().lower()
            if not step_op:
                return "Error: each step needs op, for example {\"op\":\"trim\",\"params\":{...}}."
            step_params = item.get("params") or {k: v for k, v in item.items()
                                                 if k not in ("op", "params")}
            if not isinstance(step_params, dict):
                return "Error: step params must be an object."
            data.setdefault("steps", []).append({"op": step_op, "params": step_params})
            added.append(step_op)
        if len(data["steps"]) > 20:
            return "Error: 20 steps is the limit; split the edit into two projects."
        _save_project(data)
        return f"Added {', '.join(added)}. {len(data['steps'])} step(s) now."
    if op == "set":
        changes = []
        if "output" in params:
            output = str(params["output"] or "").strip()
            if not output:
                return "Error: output must be a nonempty path."
            data["output"] = output
            changes.append(f"Output set to {output}")
        if "index" in params:
            index = params["index"]
            steps = data.get("steps", [])
            if type(index) is not int or not 1 <= index <= len(steps):
                return f"Error: index must be a step number between 1 and {len(steps)}."
            if params.get("remove") is True:
                if "step" in params:
                    return "Error: choose step replacement or remove, not both."
                del steps[index - 1]
                changes.append(f"Removed step {index}")
            else:
                replacement = params.get("step")
                if not isinstance(replacement, dict) or not str(replacement.get("op") or "").strip():
                    return 'Error: step needs {"op":"trim","params":{...}}.'
                options = replacement.get("params", {})
                if not isinstance(options, dict):
                    return "Error: step params must be an object."
                steps[index - 1] = {"op": str(replacement["op"]).strip().lower(), "params": options}
                changes.append(f"Replaced step {index}")
        elif "step" in params or "remove" in params:
            return "Error: provide the 1-based index of the step to change."
        if not changes:
            return 'Error: set needs output, or index with step/remove.'
        _save_project(data)
        return ". ".join(changes) + "."
    if op == "show":
        lines = [f"PROJECT {data['name']}", f"source: {data['source']}",
                 f"output: {data.get('output') or '(default)'}"]
        for i, step in enumerate(data.get("steps", []), 1):
            args = json.dumps(step.get("params") or {}, ensure_ascii=False)
            lines.append(f"{i}. {step.get('op')} {args}")
        return "\n".join(lines)
    if op != "render":
        return "Error: action must be new, add, set, show, list or render."
    steps = data.get("steps") or []
    if not steps:
        return "Error: the project has no steps yet; use action=add."
    source = str(data.get("source") or "")
    if not os.path.isfile(source):
        return f"Error: source video is gone: {source}"
    dst = os.path.abspath(os.path.expanduser(str(data.get("output") or "").strip())) \
        if data.get("output") else os.path.splitext(source)[0] + "-edit.mp4"
    if os.path.exists(dst):
        return f"Error: refusing to overwrite {dst}; change it with action=set."
    work = tempfile.mkdtemp(prefix="jarvis_project_")
    try:
        current = source
        for i, step in enumerate(steps, 1):
            target = dst if i == len(steps) else os.path.join(work, f"step{i}.mp4")
            result = video_edit(str(step.get("op") or ""), current, target,
                                json.dumps(step.get("params") or {}))
            if str(result).startswith("Error"):
                return f"Error: step {i} ({step.get('op')}): {result}"
            if not os.path.isfile(target) or os.path.getsize(target) == 0:
                return f"Error: step {i} ({step.get('op')}) did not produce {target}."
            current = target
        if os.path.isfile(dst):
            size = os.path.getsize(dst) / 1e6
            return f"Rendered {len(steps)} step(s) -> {dst} ({size:.1f} MB)."
        return f"Error: no output at {dst}. Last step: {result}"
    finally:
        shutil.rmtree(work, ignore_errors=True)


def broll_search(query, count=6, orientation="landscape", download_to=""):
    """Find free stock b-roll on Pexels for a shot description ('empty street at
    night'), and optionally download the files. Needs PEXELS_API_KEY in the env;
    Pexels asks for credit to the creator when a clip is used."""
    import urllib.parse
    import urllib.request

    text = str(query or "").strip()
    if not text:
        return "Error: pass a search query, for example 'city traffic timelapse'."
    try:
        count = min(12, max(1, int(count)))
    except (TypeError, ValueError):
        count = 6
    orient = str(orientation or "landscape").strip().lower()
    if orient not in ("landscape", "portrait", "square", "any"):
        return "Error: orientation must be landscape, portrait, square or any."
    key = os.environ.get("PEXELS_API_KEY", "").strip()
    if not key:
        return ("Error: PEXELS_API_KEY is not set. Get a free key at "
                "https://www.pexels.com/api/ and add PEXELS_API_KEY=... to "
                "JARVIS_Core/.env, then restart JARVIS.")
    params = {"query": text, "per_page": str(count)}
    if orient != "any":
        params["orientation"] = orient
    url = "https://api.pexels.com/videos/search?" + urllib.parse.urlencode(params)
    request = urllib.request.Request(url, headers={"Authorization": key,
                                                   "User-Agent": "JARVIS"})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            data = json.loads(response.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as exc:
        hint = " (bad or rate-limited key)" if exc.code in (401, 403, 429) else ""
        return f"Error: Pexels returned HTTP {exc.code}{hint}."
    except (OSError, ValueError) as exc:
        return f"Error: Pexels search failed: {exc}"
    videos = data.get("videos") or []
    if not videos:
        return f"No Pexels clips for {text!r}."
    folder = ""
    if str(download_to or "").strip():
        folder = os.path.abspath(os.path.expanduser(str(download_to).strip().strip('"')))
        try:
            os.makedirs(folder, exist_ok=True)
        except OSError as exc:
            return f"Error: cannot create {folder}: {exc}"
    lines, saved, failed = [], [], []
    for video in videos:
        files = [f for f in video.get("video_files") or [] if f.get("link")]
        if not files:
            continue
        best = max(files, key=lambda f: int(f.get("width") or 0))
        who = (video.get("user") or {}).get("name") or "Pexels"
        lines.append(f"#{video.get('id')} {int(video.get('width') or 0)}x"
                     f"{int(video.get('height') or 0)}, {float(video.get('duration') or 0):.0f}s, "
                     f"by {who}")
        if not folder:
            lines[-1] += f"\n   {best['link']}"
            continue
        name = f"pexels-{video.get('id')}-{int(best.get('width') or 0)}p.mp4"
        dest = os.path.join(folder, name)
        if os.path.exists(dest):
            saved.append(dest)
            continue
        try:
            download = urllib.request.Request(best["link"], headers={"User-Agent": "JARVIS"})
            with urllib.request.urlopen(download, timeout=120) as response, \
                    open(dest + ".part", "wb") as fh:
                shutil.copyfileobj(response, fh)
            os.replace(dest + ".part", dest)
            saved.append(dest)
        except (OSError, ValueError) as exc:
            failed.append(f"{video.get('id')}: {exc}")
    head = f"PEXELS {text!r} ({len(lines)} clip(s)"
    if folder:
        head += f", {len(saved)} saved to {folder}"
    head += ")"
    body = head + "\n" + "\n".join(lines)
    if failed:
        body += "\nFailed: " + "; ".join(failed)
    return body


def subtitle_clean(srt_path, max_chars=42, max_lines=2):
    """Rewrap and de-overlap an SRT for short mobile captions."""
    path = os.path.abspath(os.path.expanduser(str(srt_path or "").strip().strip('"')))
    if not os.path.isfile(path):
        return f"Error: file not found: {path}"
    try:
        max_chars = min(80, max(20, int(max_chars)))
        max_lines = min(3, max(1, int(max_lines)))
    except (TypeError, ValueError):
        return "Error: max_chars must be 20-80 and max_lines 1-3."
    return _skill_output("subtitle_clean", path, f"max_chars={max_chars}",
                         f"max_lines={max_lines}")

# ----------------- 3. Web Eyes (Browser & Search) -----------------
def web_browse(url, extract_summary=True):
    """
    Visits a website using Playwright (with system Chrome) or a lightweight HTTP
    scraper, extracting the main readable article text with trafilatura.
    """
    if not url.startswith("http://") and not url.startswith("https://"):
        url = "https://" + url

    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            try:
                browser = p.chromium.launch(channel="chrome", headless=True)
            except Exception:
                browser = p.chromium.launch(headless=True)

            page = browser.new_page()
            page.set_default_timeout(25000)
            page.goto(url, wait_until="domcontentloaded")
            title = page.title()
            html = page.content()

            text = ""
            try:
                import trafilatura
                text = trafilatura.extract(
                    html, include_comments=False, include_tables=True, favor_recall=True
                ) or ""
            except Exception:
                text = ""
            if not text:
                body_text = page.inner_text("body")
                lines = [line.strip() for line in body_text.splitlines() if line.strip()]
                text = "\n".join(lines[:60])
            browser.close()
            return f"Website Title: {title}\nURL: {url}\n\nExtracted Content:\n{text[:4000]}"
    except Exception as e:
        # Fallback to requests + trafilatura (BeautifulSoup for the title only)
        try:
            import requests
            from bs4 import BeautifulSoup
            r = requests.get(url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}, timeout=15)
            soup = BeautifulSoup(r.text, "html.parser")
            title = soup.title.string.strip() if soup.title and soup.title.string else url
            text = ""
            try:
                import trafilatura
                text = trafilatura.extract(
                    r.text, include_comments=False, include_tables=True, favor_recall=True
                ) or ""
            except Exception:
                text = ""
            if not text:
                for tag in soup(["script", "style", "nav", "footer"]):
                    tag.decompose()
                text = "\n".join([line.strip() for line in soup.get_text().splitlines() if line.strip()])
            return f"Website Title: {title}\nURL: {url} (HTTP Fallback)\n\nExtracted Content:\n{text[:2500]}"
        except Exception as fallback_err:
            return f"Web Browse Error: {e} (Fallback also failed: {fallback_err})"

_DOCUMENT_EXTS = {
    ".pdf", ".docx", ".pptx", ".xlsx", ".xls", ".csv", ".json", ".xml",
    ".html", ".htm", ".txt", ".md", ".markdown", ".epub", ".msg", ".ipynb",
}

def read_document(path, max_chars=8000):
    """Convert a document to Markdown with MarkItDown so the model can read it."""
    try:
        raw = str(path or "").strip().strip('"')
        if not raw:
            return "Document error: no path given."
        p = os.path.abspath(os.path.expanduser(raw))
        if not os.path.isfile(p):
            return f"Document error: file not found: {raw}"
        ext = os.path.splitext(p)[1].lower()
        if ext not in _DOCUMENT_EXTS:
            return (
                f"Document error: unsupported format '{ext or '(none)'}'. "
                "Supported: " + ", ".join(sorted(_DOCUMENT_EXTS))
            )
        size = os.path.getsize(p)
        if size == 0:
            return "Document error: file is empty."
        if size > 30 * 1024 * 1024:
            return "Document error: file is larger than 30 MB."
        from markitdown import MarkItDown
        result = MarkItDown().convert(p)
        text = (getattr(result, "text_content", None) or getattr(result, "markdown", "") or "").strip()
        if not text:
            return f"Document: {os.path.basename(p)} converted but contained no extractable text."
        try:
            limit = max(500, min(int(max_chars), 20000))
        except (TypeError, ValueError):
            limit = 8000
        clipped = len(text) > limit
        note = f"\n...[truncated {len(text) - limit} chars; raise max_chars to read more]" if clipped else ""
        return (
            f"Document: {os.path.basename(p)}\nType: {ext.lstrip('.')}\n"
            f"Size: {max(1, size // 1024)} KB\n\n{text[:limit]}{note}"
        )
    except Exception as e:
        return f"Document conversion error: {e}"

def web_search(query, max_results=5):
    """
    Searches the live web using DuckDuckGo to retrieve real-time links, titles, and snippets.
    """
    try:
        try:
            from ddgs import DDGS
        except ImportError:
            from duckduckgo_search import DDGS

        results = []
        with DDGS() as ddgs:
            for r in ddgs.text(str(query), max_results=int(max_results)):
                title = r.get("title", "")
                link = r.get("href", "")
                snippet = r.get("body", "")
                results.append(f"• {title}\n  URL: {link}\n  Snippet: {snippet}")
        return "\n\n".join(results) if results else "No search results found."
    except Exception as e:
        return f"Web Search Error: {e}"

# ----------------- PowerShell helper -----------------
def _ps(command):
    """Run a PowerShell command and return combined stdout/stderr."""
    res = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", command],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
    )
    out = (res.stdout or "").strip()
    err = (res.stderr or "").strip()
    if res.returncode == 0:
        return out or "Done (no output)."
    return f"Error: {err or out}"

# ----------------- 4. File & Folder Automation -----------------
def organize_folder(folder=None):
    """Sort files in a folder into subfolders by extension (Downloads by default)."""
    try:
        folder = folder or os.path.join(os.path.expanduser("~"), "Downloads")
        folder = os.path.expanduser(str(folder).strip("'\""))
        if not os.path.isdir(folder):
            return f"Error: '{folder}' is not a directory."
        categories = {
            "Images": [".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".svg"],
            "Videos": [".mp4", ".mkv", ".avi", ".mov", ".wmv"],
            "Audio": [".mp3", ".wav", ".flac", ".aac"],
            "Documents": [".pdf", ".doc", ".docx", ".txt", ".xls", ".xlsx", ".ppt", ".pptx", ".csv"],
            "Archives": [".zip", ".rar", ".7z", ".tar", ".gz"],
            "Code": [".py", ".js", ".html", ".css", ".json", ".ipynb"],
        }
        moves = []
        for name in os.listdir(folder):
            src = os.path.join(folder, name)
            if not os.path.isfile(src):
                continue
            ext = os.path.splitext(name)[1].lower()
            target = next((c for c, exts in categories.items() if ext in exts), "Other")
            dest_dir = os.path.join(folder, target)
            dest = os.path.join(dest_dir, name)
            if os.path.lexists(dest) or (os.path.lexists(dest_dir) and not os.path.isdir(dest_dir)):
                return f"Error: destination '{dest}' conflicts with an existing item; nothing moved."
            moves.append((src, dest))
        moved = 0
        for src, dest in moves:
            result = move_files(src, dest)
            if result.startswith("Error:"):
                return f"Error: Organized {moved} file(s), then stopped. {result}"
            moved += 1
        return f"Success: Organized {moved} file(s) in {folder} into category subfolders."
    except Exception as e:
        return f"Error: Organize: {e}"

def find_files(pattern, folder=None, **kwargs):
    """Find files matching a name pattern (supports * wildcards) under a folder."""
    try:
        folder = os.path.expanduser(str(folder or os.path.join(os.path.expanduser("~"))).strip("'\""))
        if not os.path.isdir(folder):
            return f"Error: '{folder}' is not a directory."
        import fnmatch
        matches = []
        for root, _, files in os.walk(folder):
            for f in files:
                if fnmatch.fnmatch(f.lower(), str(pattern).lower()):
                    matches.append(os.path.join(root, f))
                    if len(matches) >= 200:
                        return "\n".join(matches) + "\nResults limited to 200; narrow the folder or pattern."
        return "\n".join(matches) if matches else f"No files matching '{pattern}' under {folder}."
    except Exception as e:
        return f"Error: Find: {e}"

def move_files(source, destination):
    """Move a file or folder to a destination path."""
    try:
        source = os.path.expanduser(str(source).strip("'\""))
        destination = os.path.expanduser(str(destination).strip("'\""))
        if not os.path.exists(source):
            return f"Error: source '{source}' does not exist."
        if os.path.isdir(destination):
            destination = os.path.join(destination, os.path.basename(os.path.normpath(source)))
        if os.path.lexists(destination):
            return f"Error: destination '{destination}' already exists; nothing moved."
        if os.path.isdir(source):
            src, dst = os.path.abspath(source), os.path.abspath(destination)
            if os.path.splitdrive(src)[0].lower() == os.path.splitdrive(dst)[0].lower():
                if os.path.commonpath([os.path.normcase(src), os.path.normcase(dst)]) == os.path.normcase(src):
                    return "Error: cannot move a folder inside itself."
        os.makedirs(os.path.dirname(destination) or ".", exist_ok=True)
        shutil.move(source, destination)
        return f"Success: Moved '{source}' -> '{destination}'."
    except Exception as e:
        return f"Error: Move: {e}"

def rename_item(path, new_name):
    """Rename one file or folder in place. new_name is a name, not a path."""
    try:
        path = os.path.expanduser(str(path).strip("'\""))
        new_name = str(new_name).strip().strip("'\"")
        if not os.path.exists(path):
            return f"Rename Error: '{path}' does not exist."
        if not new_name:
            return "Rename Error: new_name is empty."
        if os.path.basename(new_name) != new_name or new_name in (".", ".."):
            return "Rename Error: new_name must be a plain name, not a path."
        source = os.path.abspath(path)
        target = os.path.join(os.path.dirname(source), new_name)
        if target == source:
            return "Rename Error: source and destination are the same."
        if os.path.normcase(target) == os.path.normcase(source):
            os.rename(source, target)
            return f"Success: Renamed '{source}' -> '{target}' (case change)."
        if os.path.exists(target):
            return f"Rename Error: '{target}' already exists; choose another name."
        os.rename(source, target)
        kind = "folder" if os.path.isdir(target) else "file"
        return f"Success: Renamed {kind} '{source}' -> '{target}'."
    except Exception as e:
        return f"Rename Error: {e}"


def bulk_rename(folder, find, replace_with):
    """Rename all files in a folder, replacing a substring in their names."""
    try:
        folder = os.path.expanduser(str(folder).strip("'\""))
        count = 0
        for name in os.listdir(folder):
            if find in name:
                new_name = name.replace(find, replace_with)
                os.rename(os.path.join(folder, name), os.path.join(folder, new_name))
                count += 1
        return f"Success: Renamed {count} file(s) in {folder}."
    except Exception as e:
        return f"Rename Error: {e}"

def zip_folder(folder, output_zip=None):
    """Compress a folder into a .zip archive."""
    try:
        folder = os.path.expanduser(str(folder).strip("'\""))
        output_zip = output_zip or (folder.rstrip("\\/") + ".zip")
        output_zip = os.path.expanduser(str(output_zip).strip("'\""))
        shutil.make_archive(output_zip.replace(".zip", ""), "zip", folder)
        return f"Success: Zipped '{folder}' -> '{output_zip}'."
    except Exception as e:
        return f"Zip Error: {e}"

def unzip_file(zip_path, destination=None):
    """Extract a .zip archive to a destination folder."""
    try:
        import zipfile
        zip_path = os.path.expanduser(str(zip_path).strip("'\""))
        destination = os.path.expanduser(str(destination or os.path.dirname(zip_path)).strip("'\""))
        with zipfile.ZipFile(zip_path) as z:
            z.extractall(destination)
        return f"Success: Extracted '{zip_path}' -> '{destination}'."
    except Exception as e:
        return f"Unzip Error: {e}"

# ----------------- 5. Apps, Windows & Processes -----------------
_RECENT_LAUNCH = {"hwnd": 0, "title": "", "ts": 0.0}
_LAST_LIVE_TARGET = {"hwnd": 0, "title": "", "ts": 0.0}
_RECENT_LAUNCH_TTL = 60.0


def _visible_window_set():
    try:
        import win32gui
    except Exception:
        return set()
    handles = set()

    def _collect(hwnd, _extra):
        if win32gui.IsWindowVisible(hwnd) and win32gui.GetWindowText(hwnd):
            handles.add(hwnd)

    try:
        win32gui.EnumWindows(_collect, None)
    except Exception:
        return set()
    return handles


def _artcraft_gui(key):
    name = ARTCRAFT_APPS[key][0]
    folder = "Launcher" if key == "artcraft-launcher" else name
    slug = name.lower().replace(" ", "-")
    for root in ARTCRAFT_CLI_ROOTS:
        for exe in (slug + ".exe", slug + "-cli.exe"):
            path = os.path.join(root, folder, exe)
            if os.path.isfile(path):
                return path
    return ""


# ----------------- CLI-Anything harnesses -----------------
_CLI_HARNESS_NAME = re.compile(r"^cli-anything-([a-z0-9][a-z0-9._-]{0,63})$", re.I)
_CLI_HARNESS_EXTS = {".exe", ".cmd", ".bat", ""}
_CLI_OUTPUT_LIMIT = 20000


def _cli_anything_executables():
    """Map harness name -> executable path for files named cli-anything-* on PATH."""
    found = {}
    for folder in os.environ.get("PATH", "").split(os.pathsep):
        if not folder:
            continue
        try:
            names = os.listdir(folder)
        except OSError:
            continue
        for name in names:
            stem, ext = os.path.splitext(name)
            if ext.lower() not in _CLI_HARNESS_EXTS:
                continue
            match = _CLI_HARNESS_NAME.match(stem)
            path = os.path.join(folder, name)
            if match and os.path.isfile(path):
                found.setdefault(match.group(1).lower(), path)
    return found


def cli_anything_list():
    """List CLI-Anything harnesses installed on PATH."""
    found = _cli_anything_executables()
    if not found:
        return ("No CLI-Anything harnesses on PATH. Install one outside JARVIS with "
                "'cli-hub install <name>', then retry.")
    lines = [f"{name}: {path}" for name, path in sorted(found.items())]
    return ("Installed CLI-Anything harnesses:\n" + "\n".join(lines)
            + "\nCall cli_anything with args=['--help'] to read one harness's commands.")


def cli_anything(app, args=None, timeout=300):
    """Run an installed CLI-Anything harness with its global --json flag."""
    name = str(app or "").strip().lower()
    found = _cli_anything_executables()
    if name not in found:
        return (f"Error: no CLI-Anything harness named '{app}'. Run cli_anything_list, "
                "or install it outside JARVIS with 'cli-hub install <name>'.")
    args = [] if args is None else args
    if not isinstance(args, list) or not all(isinstance(a, str) for a in args):
        return "Error: args must be a list of strings."
    if not args:
        args = ["--help"]
    if any("\x00" in a for a in args):
        return "Error: arguments cannot contain NUL bytes."
    try:
        timeout = int(timeout)
    except (TypeError, ValueError):
        return "Error: timeout must be an integer number of seconds."
    if not 5 <= timeout <= 900:
        return "Error: timeout must be between 5 and 900 seconds."
    try:
        result = subprocess.run(
            [found[name], "--json", *args], capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=timeout, shell=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired:
        return f"Error: cli-anything-{name} timed out after {timeout}s."
    except OSError as exc:
        return f"Error: could not run cli-anything-{name}: {exc}"
    out = (result.stdout or "").strip()
    err = (result.stderr or "").strip()
    if result.returncode != 0:
        detail = (err or out)[-2000:]
        return f"Error: cli-anything-{name} exited {result.returncode}: {detail or 'no output'}"
    text = out or err
    if not text:
        return f"Error: cli-anything-{name} returned no output."
    if len(text) > _CLI_OUTPUT_LIMIT:
        text = text[:_CLI_OUTPUT_LIMIT] + "\n... output truncated at 20000 characters."
    return text


def launch_app(app):
    """Launch an application or open a file/URL (e.g. notepad, chrome, a path)."""
    global _RECENT_LAUNCH
    try:
        app = str(app).strip("'\"")
        key = app.lower().replace(" ", "-")
        if key in ARTCRAFT_APPS:
            gui = _artcraft_gui(key)
            if gui:
                app = gui
        before = _visible_window_set()
        if sys.platform.startswith("win"):
            os.startfile(app)  # noqa
        else:
            subprocess.Popen([app], shell=True)
        if sys.platform.startswith("win") and before:
            import time
            deadline = time.time() + 1.5
            while time.time() < deadline:
                for hwnd in _visible_window_set() - before:
                    title = jarvis_macro.window_title(hwnd)
                    if title:
                        _RECENT_LAUNCH = {"hwnd": hwnd, "title": title, "ts": time.time()}
                        return f"Success: Launched '{app}'. New window '{title}'."
                time.sleep(0.15)
        return f"Success: Launched '{app}'."
    except Exception as e:
        return f"Launch Error: {e}"

def list_processes(name_filter=None):
    """List running processes, optionally filtered by name substring."""
    try:
        procs = []
        for p in psutil.process_iter(["pid", "name", "memory_percent"]):
            nm = p.info["name"] or ""
            if name_filter and name_filter.lower() not in nm.lower():
                continue
            procs.append((p.info["pid"], nm, round(p.info["memory_percent"] or 0, 1)))
        procs.sort(key=lambda x: x[2], reverse=True)
        lines = [f"PID {pid}  {nm}  {mem}% mem" for pid, nm, mem in procs[:40]]
        return "\n".join(lines) if lines else "No matching processes."
    except Exception as e:
        return f"Process List Error: {e}"

def kill_process(pid_or_name):
    """Terminate a process by PID or name. Destructive — gated by permission tier."""
    try:
        val = str(pid_or_name).strip()
        if val.isdigit():
            psutil.Process(int(val)).terminate()
            return f"Success: Terminated PID {val}."
        killed = 0
        for p in psutil.process_iter(["name"]):
            if (p.info["name"] or "").lower() == val.lower():
                p.terminate()
                killed += 1
        return f"Success: Terminated {killed} process(es) named '{val}'." if killed else f"No process named '{val}'."
    except Exception as e:
        return f"Kill Error: {e}"

def list_windows():
    """List all open application window titles."""
    try:
        out = _ps("Get-Process | Where-Object {$_.MainWindowTitle -ne ''} | "
                  "Select-Object ProcessName, MainWindowTitle | Format-Table -AutoSize")
        return out
    except Exception as e:
        return f"Window List Error: {e}"

def focus_window(title):
    """Bring the window whose title contains `title` to the foreground."""
    try:
        focused = jarvis_macro.focus_window_by_title(title)
        if not focused:
            return f"No window matching '{title}' could be focused."
        return f"Success: Focused window '{focused}'."
    except Exception as e:
        return f"Focus Error: {e}"

# ----------------- 6. System Controls -----------------
def get_battery():
    """Report battery percentage and whether the machine is charging."""
    try:
        b = psutil.sensors_battery()
        if not b:
            return "No battery detected (desktop machine)."
        state = "charging" if b.power_plugged else "on battery"
        return f"Battery: {round(b.percent)}% ({state}). ~{round(b.secsleft/60)} min left." if b.secsleft > 0 else f"Battery: {round(b.percent)}% ({state})."
    except Exception as e:
        return f"Battery Error: {e}"

def set_volume(action):
    """Adjust system volume: 'up', 'down', or 'mute'."""
    try:
        codes = {"up": 175, "down": 174, "mute": 173}
        key = str(action).strip().lower()
        if key not in codes:
            return "Error: action must be 'up', 'down', or 'mute'."
        _ps(f"(New-Object -ComObject WScript.Shell).SendKeys([char]{codes[key]})")
        return f"Success: Volume {key}."
    except Exception as e:
        return f"Volume Error: {e}"

def set_brightness(level):
    """Set display brightness (0-100) on supported monitors."""
    try:
        level = max(0, min(100, int(level)))
        out = _ps(f"(Get-WmiObject -Namespace root/WMI -Class WmiMonitorBrightnessMethods)"
                  f".WmiSetBrightness(1,{level})")
        return f"Success: Brightness set to {level}%." if "Error" not in out else out
    except Exception as e:
        return f"Brightness Error: {e}"

def lock_screen():
    """Lock the Windows workstation."""
    try:
        subprocess.Popen(["rundll32.exe", "user32.dll,LockWorkStation"])
        return "Success: Workstation locked."
    except Exception as e:
        return f"Lock Error: {e}"

def sleep_pc():
    """Put the computer to sleep."""
    try:
        subprocess.Popen(["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"])
        return "Success: Sleep command sent."
    except Exception as e:
        return f"Sleep Error: {e}"

def shutdown_pc(seconds=10):
    """Shut down the computer after a delay. Destructive — gated."""
    try:
        return _ps(f"shutdown /s /t {int(seconds)}")
    except Exception as e:
        return f"Shutdown Error: {e}"

# ----------------- 7. Scheduler, Clipboard & Notifications -----------------
def create_scheduled_task(task_name, command, time_hhmm):
    """Create a one-time Windows scheduled task that runs `command` at HH:MM."""
    try:
        return _ps(f'schtasks /create /tn "{task_name}" /tr "{command}" /sc once /st {time_hhmm} /f')
    except Exception as e:
        return f"Scheduler Error: {e}"

def list_scheduled_tasks():
    """List Windows scheduled tasks (first 40)."""
    try:
        return _ps("schtasks /query /fo LIST | Select-Object -First 200")
    except Exception as e:
        return f"Scheduler Error: {e}"

def remove_scheduled_task(task_name):
    """Delete a scheduled task by name. Destructive — gated."""
    try:
        return _ps(f'schtasks /delete /tn "{task_name}" /f')
    except Exception as e:
        return f"Scheduler Error: {e}"

def get_clipboard():
    """Read the current system clipboard text."""
    try:
        return _ps("Get-Clipboard")
    except Exception as e:
        return f"Clipboard Error: {e}"

def set_clipboard(text):
    """Write text to the system clipboard."""
    try:
        safe = str(text).replace("'", "''")
        _ps(f"Set-Clipboard -Value '{safe}'")
        return "Success: Clipboard updated."
    except Exception as e:
        return f"Clipboard Error: {e}"

def show_notification(title, message):
    """Show a Windows toast/balloon notification."""
    try:
        t = str(title).replace("'", "''")
        m = str(message).replace("'", "''")
        script = (
            "[reflection.assembly]::loadwithpartialname('System.Windows.Forms')|Out-Null;"
            "$n=New-Object System.Windows.Forms.NotifyIcon;"
            "$n.Icon=[System.Drawing.SystemIcons]::Information;$n.Visible=$true;"
            f"$n.ShowBalloonTip(5000,'{t}','{m}',[System.Windows.Forms.ToolTipIcon]::Info)"
        )
        _ps("Add-Type -AssemblyName System.Drawing; " + script)
        return f"Success: Notification shown ('{title}')."
    except Exception as e:
        return f"Notification Error: {e}"

def create_folder(path):
    """Create a new folder at the specified path. Handles ~/Desktop shortcut."""
    try:
        path = os.path.expanduser(str(path).strip("'\""))
        # Special handle for "Desktop" keyword
        if "Desktop" in path and "Users" not in path:
            desktop = os.path.join(os.path.expanduser("~"), "Desktop")
            path = os.path.join(desktop, os.path.basename(path))

        os.makedirs(path, exist_ok=True)
        return f"Success: Folder created at {path}"
    except Exception as e:
        return f"Folder Error: {e}"

def run_powershell(command):
    """Execute an arbitrary PowerShell command. Gated by the permission tier system."""
    return _ps(command)

# ----------------- 8. Security helpers -----------------
def breach_check(password="", use_clipboard=False):
    """Check a password against HIBP k-anonymity (only a 5-char SHA-1 prefix is sent)."""
    import hashlib
    try:
        import requests
    except ImportError:
        return "Error: the requests package is required for breach_check."

    secret = str(password or "")
    if not secret and use_clipboard:
        secret = str(get_clipboard()).strip()
        if secret.startswith("Clipboard Error:"):
            return "Error: could not read the clipboard."
    if not secret:
        return "Error: provide a password, or copy one and call again with use_clipboard=True."
    if "\n" in secret or "\r" in secret or len(secret) > 128:
        return "Error: that does not look like a single password (contains a newline or is over 128 chars)."

    score = 0
    if len(secret) >= 12:
        score += 2
    elif len(secret) >= 8:
        score += 1
    score += 1 if re.search(r"[a-z]", secret) else 0
    score += 1 if re.search(r"[A-Z]", secret) else 0
    score += 1 if re.search(r"\d", secret) else 0
    score += 1 if re.search(r"[^A-Za-z0-9]", secret) else 0
    strength = {0: "very weak", 1: "very weak", 2: "weak", 3: "fair",
                4: "good", 5: "strong", 6: "very strong"}.get(score, "strong")

    sha1 = hashlib.sha1(secret.encode("utf-8")).hexdigest().upper()
    prefix, suffix = sha1[:5], sha1[5:]
    try:
        r = requests.get(
            "https://api.pwnedpasswords.com/range/" + prefix,
            headers={"Add-Padding": "true", "User-Agent": "JARVIS-breach-check"},
            timeout=10,
        )
        r.raise_for_status()
    except Exception as e:
        return f"Breach check unavailable: {e}. Try again when online."

    count = 0
    for line in r.text.splitlines():
        parts = line.split(":")
        if len(parts) == 2 and parts[0].strip().upper() == suffix:
            try:
                count = int(parts[1].strip() or 0)
            except ValueError:
                count = 0
            break

    header = (f"Breach check (HIBP k-anonymity; only SHA-1 prefix {prefix} was sent, "
              f"source: {'clipboard' if use_clipboard and not password else 'provided'}).")
    if count:
        verdict = f"FOUND in {count:,} known data breaches. Change it everywhere it is reused and enable MFA."
    else:
        verdict = "CLEAN - not found in known breaches. Still use a unique password and MFA."
    return (f"{header}\nStatus: {verdict}\n"
            f"Local strength: {strength} (length {len(secret)}).")

# ----------------- HelpDesk ticket system bridge -----------------
HELPDESK_DIR = os.path.join(os.path.dirname(BASE_DIR), "HelpDesk")
_helpdesk_mod = None

def _load_helpdesk():
    """Lazily import the standalone HelpDesk app and ensure its DB is initialized."""
    global _helpdesk_mod
    if _helpdesk_mod is not None:
        return _helpdesk_mod
    script = os.path.join(HELPDESK_DIR, "helpdesk.py")
    if not os.path.exists(script):
        raise FileNotFoundError(f"HelpDesk app not found at {script}")
    import importlib.util
    spec = importlib.util.spec_from_file_location("helpdesk_app", script)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.init_db()
    _helpdesk_mod = mod
    return mod

def helpdesk_generate(count=20):
    """Top up today's support-ticket queue to `count` (default 20). Idempotent per day."""
    try:
        m = _load_helpdesk()
        n = int(count) if str(count).strip().isdigit() else m.DAILY_TICKET_COUNT
        made = m.generate_daily_tickets(count=n, verbose=False)
        total = m.tickets_generated_today()
        return (f"Generated {made} new ticket(s). Today's queue: {total}/{n}."
                if made else f"Today's queue already at {total}/{n}. Nothing generated.")
    except Exception as e:
        return f"HelpDesk generate error: {e}"

def helpdesk_dashboard():
    """Return the HelpDesk dashboard (totals, today's count, status/priority breakdown)."""
    try:
        m = _load_helpdesk()
        with m.get_conn() as c:
            total = c.execute("SELECT COUNT(*) n FROM tickets").fetchone()["n"]
            mine = c.execute("SELECT COUNT(*) n FROM tickets WHERE assigned_to=? AND status IN ('open','in_progress')",
                             (m.get_user_id(m.AGENT['username']),)).fetchone()["n"]
            by_status = c.execute("SELECT status, COUNT(*) n FROM tickets GROUP BY status ORDER BY n DESC").fetchall()
        today = m.tickets_generated_today()
        lines = [f"HelpDesk — {m._today()}",
                 f"Total tickets: {total} | Generated today: {today}/{m.DAILY_TICKET_COUNT} | Your open+in-progress: {mine}",
                 "By status: " + ", ".join(f"{r['status']}={r['n']}" for r in by_status)]
        return "\n".join(lines)
    except Exception as e:
        return f"HelpDesk dashboard error: {e}"

def helpdesk_my_tickets(limit=15):
    """List your open/in-progress tickets, highest priority first."""
    try:
        m = _load_helpdesk()
        with m.get_conn() as c:
            rows = c.execute(
                """SELECT ticket_key, title, category, priority, status FROM tickets
                   WHERE assigned_to=? AND status IN ('open','in_progress')
                   ORDER BY CASE priority WHEN 'Critical' THEN 0 WHEN 'High' THEN 1
                            WHEN 'Medium' THEN 2 ELSE 3 END, id DESC LIMIT ?""",
                (m.get_user_id(m.AGENT['username']), int(limit)),
            ).fetchall()
        if not rows:
            return "No open tickets assigned to you."
        return "\n".join(f"{r['ticket_key']} [{r['priority']}/{r['category']}] {r['title']} — {r['status']}" for r in rows)
    except Exception as e:
        return f"HelpDesk list error: {e}"

def helpdesk_view_ticket(ticket_key):
    """Show full details for one ticket by its key (e.g. TKT-000001)."""
    try:
        m = _load_helpdesk()
        with m.get_conn() as c:
            r = c.execute("SELECT * FROM tickets WHERE ticket_key=?", (str(ticket_key).strip().upper(),)).fetchone()
        if not r:
            return f"No ticket with key '{ticket_key}'."
        return (f"{r['ticket_key']} — {r['title']}\n"
                f"Category: {r['category']} | Priority: {r['priority']} | Status: {r['status']}\n"
                f"Created: {r['created_at']} (day {r['day_key']}) | Updated: {r['updated_at']}\n"
                f"Details: {r['description']}")
    except Exception as e:
        return f"HelpDesk view error: {e}"

def helpdesk_update_ticket(ticket_key, status):
    """Set a ticket's status: open, in_progress, resolved, or closed."""
    try:
        m = _load_helpdesk()
        s = str(status).strip().lower()
        if s not in m.STATUSES:
            return f"Invalid status '{status}'. Use one of: {', '.join(m.STATUSES)}."
        with m.get_conn() as c:
            cur = c.execute("UPDATE tickets SET status=?, updated_at=? WHERE ticket_key=?",
                            (s, m._now(), str(ticket_key).strip().upper()))
            if cur.rowcount == 0:
                return f"No ticket with key '{ticket_key}'."
        return f"{str(ticket_key).upper()} -> {s}"
    except Exception as e:
        return f"HelpDesk update error: {e}"

def helpdesk_create_ticket(title, category="Software", priority="Medium"):
    """Manually create a new support ticket assigned to you."""
    try:
        m = _load_helpdesk()
        before = m.get_conn().execute("SELECT COALESCE(MAX(id),0) n FROM tickets").fetchone()["n"]
        m.create_manual_ticket(str(title), str(category), str(priority))
        return f"Created TKT-{before + 1:06d}: {title} [{priority}/{category}]"
    except Exception as e:
        return f"HelpDesk create error: {e}"

# Tool Map for JARVIS
import jarvis_github
import jarvis_hf
import jarvis_sfx
import jarvis_tutor
import jarvis_study
import jarvis_mcp
import jarvis_cli_mcp
import jarvis_tasks
import jarvis_classroom
import jarvis_academic
import jarvis_web_task
import jarvis_macro
import jarvis_humanize

# ----------------- Live pointer & keyboard control -----------------
_LIVE_INPUT_BLOCKED = (
    "Blocked: the active window looks like a password/login/banking window. "
    "JARVIS will not send live keyboard input to it."
)
_KEY_ALIASES = {
    "return": "enter", "escape": "esc", "control": "ctrl", "del": "delete",
    "ins": "insert", "pgup": "page_up", "pgdn": "page_down",
    "win": "cmd", "windows": "cmd", "super": "cmd", "meta": "cmd",
    "spacebar": "space",
}
_MODIFIERS = {"ctrl", "shift", "alt", "cmd"}


def _live_keyboard():
    try:
        from pynput import keyboard
        return keyboard
    except Exception:
        return None


def _live_key(name, keyboard_module):
    name = _KEY_ALIASES.get(str(name).strip().lower(), str(name).strip().lower())
    if len(name) == 1:
        return keyboard_module.KeyCode.from_char(name)
    key = getattr(keyboard_module.Key, name, None)
    if key is None:
        raise ValueError(f"unknown key '{name}'")
    return key


def _uia_sensitive_block(window):
    try:
        title = window.window_text()
    except Exception:
        title = ""
    return _LIVE_INPUT_BLOCKED if jarvis_macro.is_sensitive_title(title) else None


def _live_point_ok(px, py):
    try:
        left, top, width, height = jarvis_macro._screen_bounds()
    except Exception:
        left, top, width, height = 0, 0, 1920, 1080
    return left <= px < left + width and top <= py < top + height


def _remember_live_target(hwnd):
    try:
        import win32gui
        if hwnd and win32gui.IsWindow(hwnd):
            title = jarvis_macro.window_title(hwnd)
            if title:
                import time
                _LAST_LIVE_TARGET.update({"hwnd": hwnd, "title": title, "ts": time.time()})
    except Exception:
        pass


def _focus_recent_launch(needle):
    import time
    rec = _RECENT_LAUNCH
    if not rec.get("hwnd") or time.time() - rec.get("ts", 0) > _RECENT_LAUNCH_TTL:
        return None
    if needle.lower() not in str(rec.get("title", "")).lower():
        return None
    title = jarvis_macro.window_title(rec["hwnd"])
    if not title or needle.lower() not in title.lower():
        return None
    if jarvis_macro.activate_window(rec["hwnd"]):
        _remember_live_target(rec["hwnd"])
        return title
    return None


def _safe_window_list(matches, limit=3):
    names = [
        "'<sensitive window>'" if jarvis_macro.is_sensitive_title(title) else f"'{title}'"
        for _, title in matches[:limit]
    ]
    return ", ".join(names)


def _wait_for_window(needle, seconds=1.5):
    matches = jarvis_macro.windows_matching(needle)
    if matches:
        return matches
    import time
    deadline = time.time() + seconds
    while time.time() < deadline:
        time.sleep(0.2)
        matches = jarvis_macro.windows_matching(needle)
        if matches:
            break
    return matches


def _focus_for_live_input(needle):
    """Return (title, None) when safely focused, else (None, reason)."""
    fresh = _focus_recent_launch(needle)
    if fresh:
        return fresh, None
    matches = _wait_for_window(needle)
    if not matches:
        return None, (
            f"Blocked: no open window matches '{needle}'. "
            f"Call launch_app with app='{needle}', then retry."
        )

    # Reuse the window JARVIS last typed into so "same page" works even when
    # several windows share the same generic title.
    last = _LAST_LIVE_TARGET
    if last.get("hwnd"):
        try:
            import win32gui
            if win32gui.IsWindow(last["hwnd"]):
                title = jarvis_macro.window_title(last["hwnd"])
                if title and needle.lower() in title.lower():
                    if jarvis_macro.activate_window(last["hwnd"]):
                        _remember_live_target(last["hwnd"])
                        return title, None
        except Exception:
            pass

    if len(matches) == 1:
        hwnd, title = matches[0]
        if jarvis_macro.activate_window(hwnd):
            _remember_live_target(hwnd)
            return title, None
        return None, (
            f"Blocked: a window matching '{needle}' exists but could not be focused. "
            f"Try focus_window with title='{needle}', then retry."
        )
    return None, (
        f"Blocked: {len(matches)} windows match '{needle}': {_safe_window_list(matches)}. "
        "Ask the user which window, or focus the intended one by its exact title, then retry."
    )


def _live_block_reason(expect_window=None):
    try:
        sensitive, title = jarvis_macro.sensitive_window_active()
    except Exception:
        sensitive, title = False, ""
    if sensitive:
        return _LIVE_INPUT_BLOCKED
    if expect_window:
        needle = str(expect_window).strip()
        if needle.lower() in str(title).lower():
            try:
                import win32gui
                _remember_live_target(win32gui.GetForegroundWindow())
            except Exception:
                pass
        else:
            focused, reason = _focus_for_live_input(needle)
            if reason:
                return reason
            try:
                sensitive, title = jarvis_macro.sensitive_window_active()
            except Exception:
                sensitive, title = False, focused
            if sensitive:
                return _LIVE_INPUT_BLOCKED
            if needle.lower() not in str(title).lower():
                return (
                    f"Blocked: a window matching '{needle}' exists but could not be focused. "
                    f"Try focus_window with title='{needle}', then retry."
                )
    return None


def pointer_position():
    """Return the current pointer position and virtual desktop bounds."""
    try:
        import pyautogui
        x, y = pyautogui.position()
        left, top, width, height = jarvis_macro._screen_bounds()
        return (
            f"Pointer at ({x}, {y}). Virtual desktop spans "
            f"x={left}..{left + width - 1}, y={top}..{top + height - 1} ({width}x{height})."
        )
    except Exception as e:
        return f"Pointer Error: {e}"


def mouse_click(button="left", clicks=1, x=None, y=None):
    """Click the mouse at the pointer or at absolute screen coordinates."""
    try:
        button = str(button or "left").strip().lower()
        if button not in ("left", "right", "middle"):
            return "Click Error: button must be left, right, or middle."
        try:
            count = max(1, min(int(clicks if clicks is not None else 1), 3))
        except (TypeError, ValueError):
            count = 1
        if (x is None) != (y is None):
            return "Click Error: pass both x and y, or neither."
        import pyautogui
        if x is None:
            pyautogui.click(clicks=count, interval=0.08, button=button)
            pos = pyautogui.position()
            return f"Clicked {button} {count} time(s) at the pointer ({pos.x}, {pos.y})."
        px, py = int(x), int(y)
        if not _live_point_ok(px, py):
            return f"Click Error: ({px}, {py}) is outside the desktop."
        pyautogui.click(px, py, clicks=count, interval=0.08, button=button)
        return f"Clicked {button} {count} time(s) at ({px}, {py})."
    except Exception as e:
        return f"Click Error: {e}"


def mouse_scroll(clicks, x=None, y=None, expect_window=None):
    """Scroll the wheel at the pointer, optionally moving to x,y first."""
    try:
        try:
            amount = int(clicks)
        except (TypeError, ValueError):
            return "Scroll Error: clicks must be an integer."
        if amount == 0:
            return "Scroll Error: clicks cannot be 0."
        amount = max(-20, min(amount, 20))
        if (x is None) != (y is None):
            return "Scroll Error: pass both x and y, or neither."
        blocked = _live_block_reason(expect_window)
        if blocked:
            return blocked
        try:
            from pynput.mouse import Controller
        except Exception:
            return "Scroll Error: pynput is not installed. Run: pip install pynput==1.8.2"
        import time as _time
        controller = Controller()
        if x is not None:
            px, py = int(x), int(y)
            if not _live_point_ok(px, py):
                return f"Scroll Error: ({px}, {py}) is outside the desktop."
            controller.position = (px, py)
            _time.sleep(0.15)
        controller.scroll(0, amount)
        direction = "up" if amount > 0 else "down"
        return f"Scrolled {direction} {abs(amount)} notch(es)."
    except Exception as e:
        return f"Scroll Error: {e}"


_ANSI_ESCAPE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
_EM_REPLACESEL = 0x00C2
_WM_GETTEXTLENGTH = 0x000E

if sys.platform.startswith("win"):
    from ctypes import wintypes as _wt

    class _KEYBDINPUT(ctypes.Structure):
        _fields_ = [
            ("wVk", _wt.WORD), ("wScan", _wt.WORD), ("dwFlags", _wt.DWORD),
            ("time", _wt.DWORD), ("dwExtraInfo", ctypes.c_size_t),
        ]

    class _MOUSEINPUT(ctypes.Structure):
        _fields_ = [
            ("dx", _wt.LONG), ("dy", _wt.LONG), ("mouseData", _wt.DWORD),
            ("dwFlags", _wt.DWORD), ("time", _wt.DWORD),
            ("dwExtraInfo", ctypes.c_size_t),
        ]

    class _HARDWAREINPUT(ctypes.Structure):
        _fields_ = [("uMsg", _wt.DWORD), ("wParamL", _wt.WORD), ("wParamH", _wt.WORD)]

    class _INPUTUNION(ctypes.Union):
        _fields_ = [("ki", _KEYBDINPUT), ("mi", _MOUSEINPUT), ("hi", _HARDWAREINPUT)]

    class _INPUT(ctypes.Structure):
        _fields_ = [("type", _wt.DWORD), ("union", _INPUTUNION)]

    _USER32 = ctypes.windll.user32
    _USER32.SendInput.argtypes = [_wt.UINT, ctypes.POINTER(_INPUT), _wt.INT]
    _USER32.SendInput.restype = _wt.UINT
    _USER32.SendMessageW.argtypes = [_wt.HWND, _wt.UINT, _wt.WPARAM, _wt.LPARAM]
    _USER32.SendMessageW.restype = _wt.LPARAM
else:
    _USER32 = None

_KEYEVENTF_KEYUP = 0x0002
_KEYEVENTF_UNICODE = 0x0004
_INPUT_KEYBOARD = 1


def _send_unicode_text(text):
    """Inject layout-independent Unicode characters; returns (sent, total)."""
    events = []
    for char in text:
        if char == "\n":
            events.extend((
                _INPUT(type=_INPUT_KEYBOARD, union=_INPUTUNION(ki=_KEYBDINPUT(0x0D, 0x1C, 0, 0, 0))),
                _INPUT(type=_INPUT_KEYBOARD, union=_INPUTUNION(ki=_KEYBDINPUT(0x0D, 0x1C, _KEYEVENTF_KEYUP, 0, 0))),
            ))
            continue
        if char == "\t":
            events.extend((
                _INPUT(type=_INPUT_KEYBOARD, union=_INPUTUNION(ki=_KEYBDINPUT(0x09, 0x0F, 0, 0, 0))),
                _INPUT(type=_INPUT_KEYBOARD, union=_INPUTUNION(ki=_KEYBDINPUT(0x09, 0x0F, _KEYEVENTF_KEYUP, 0, 0))),
            ))
            continue
        data = char.encode("utf-16-le")
        for offset in range(0, len(data), 2):
            unit = int.from_bytes(data[offset:offset + 2], "little")
            events.extend((
                _INPUT(type=_INPUT_KEYBOARD, union=_INPUTUNION(ki=_KEYBDINPUT(0, unit, _KEYEVENTF_UNICODE, 0, 0))),
                _INPUT(type=_INPUT_KEYBOARD, union=_INPUTUNION(ki=_KEYBDINPUT(0, unit, _KEYEVENTF_UNICODE | _KEYEVENTF_KEYUP, 0, 0))),
            ))
    if not events:
        return 0, 0
    try:
        buffer = (_INPUT * len(events))(*events)
        sent = _USER32.SendInput(len(events), buffer, ctypes.sizeof(_INPUT))
        return int(sent), len(events)
    except Exception:
        return 0, len(events)


def _notepad_insert_text(text):
    """Insert into Notepad's active tab; return None when Notepad is not active."""
    if _USER32 is None:
        return None
    try:
        import win32gui
    except Exception:
        return None
    try:
        hwnd = win32gui.GetForegroundWindow()
        if win32gui.GetClassName(hwnd) != "Notepad":
            return None

        editors = []

        def _collect(child, _):
            if win32gui.IsWindowVisible(child):
                child_class = win32gui.GetClassName(child)
                if child_class in ("RichEditD2DPT", "RichEdit20W", "RichEdit50W", "Edit"):
                    editors.append(child)
            return True

        win32gui.EnumChildWindows(hwnd, _collect, None)
        if not editors:
            return "Type Error: could not find Notepad's active editor; nothing was typed."
        rich = [e for e in editors if "richedit" in win32gui.GetClassName(e).lower()]
        editor = (rich or editors)[0]
        before = int(win32gui.SendMessage(editor, _WM_GETTEXTLENGTH, 0, 0) or 0)
        buffer = ctypes.create_unicode_buffer(text)
        result = _USER32.SendMessageW(
            editor, _EM_REPLACESEL, 1, ctypes.cast(buffer, ctypes.c_void_p).value
        )
        import time
        time.sleep(0.05)
        after = int(win32gui.SendMessage(editor, _WM_GETTEXTLENGTH, 0, 0) or 0)
        if after == before and not (result and int(result) > 0):
            return "Type Error: Notepad did not accept the text; nothing was typed."
        return f"Typed {len(text)} character(s) into the active Notepad page."
    except Exception as e:
        return f"Type Error: Notepad insert failed ({e.__class__.__name__})."


def type_text(text, expect_window=None):
    """Type text into the focused window without echoing it."""
    if text is None or str(text) == "":
        return "Type Error: text is empty."
    # Models sometimes emit terminal color codes; they are meaningless in a GUI.
    text = _ANSI_ESCAPE.sub("", str(text)).replace("\r\n", "\n").replace("\r", "\n")
    if not text.strip():
        return "Type Error: text is empty."
    if len(text) > 2000:
        return "Type Error: text is longer than 2000 characters."
    blocked = _live_block_reason(expect_window)
    if blocked:
        return blocked
    if _USER32 is not None:
        # Notepad 11 mangles fast synthetic keystrokes; edit its active tab directly.
        notepad_result = _notepad_insert_text(text)
        if notepad_result is not None:
            return notepad_result
        sent, total = _send_unicode_text(text)
        if total and sent == total:
            return f"Typed {len(text)} character(s) into the focused window."
        if sent:
            return f"Type Error: only {sent}/{total} input events were accepted."
    keyboard = _live_keyboard()
    if keyboard is None:
        return "Type Error: pynput is not installed. Run: pip install pynput==1.8.2"
    try:
        keyboard.Controller().type(text)
        return f"Typed {len(text)} character(s) into the focused window."
    except Exception as e:
        return f"Type Error: {e.__class__.__name__}"


def press_key(key, presses=1, expect_window=None):
    """Press and release one key in the focused window."""
    key_name = str(key or "").strip().lower()
    if not key_name:
        return "Key Error: key is empty."
    try:
        count = max(1, min(int(presses if presses is not None else 1), 10))
    except (TypeError, ValueError):
        count = 1
    blocked = _live_block_reason(expect_window)
    if blocked:
        return blocked
    keyboard = _live_keyboard()
    if keyboard is None:
        return "Key Error: pynput is not installed. Run: pip install pynput==1.8.2"
    try:
        controller = keyboard.Controller()
        key_obj = _live_key(key_name, keyboard)
        for _ in range(count):
            try:
                controller.press(key_obj)
            finally:
                controller.release(key_obj)
        return f"Pressed '{key_name}' {count} time(s) in the focused window."
    except Exception as e:
        return f"Key Error: {e}"


def press_hotkey(keys, expect_window=None):
    """Send a modifier shortcut such as ctrl+s to the focused window."""
    if isinstance(keys, (list, tuple)):
        parts = [str(k).strip() for k in keys]
    else:
        parts = str(keys or "").split("+")
    parts = [p for p in (str(p).strip() for p in parts) if p]
    if len(parts) < 2:
        return "Hotkey Error: use modifiers plus a key, e.g. 'ctrl+s'."
    if len(parts) > 4:
        return "Hotkey Error: at most 3 modifiers plus one key."
    normalized = [_KEY_ALIASES.get(p.lower(), p.lower()) for p in parts]
    modifiers, main = normalized[:-1], normalized[-1]
    if any(m not in _MODIFIERS for m in modifiers):
        return "Hotkey Error: modifiers must be ctrl, shift, alt, or win."
    blocked = _live_block_reason(expect_window)
    if blocked:
        return blocked
    keyboard = _live_keyboard()
    if keyboard is None:
        return "Hotkey Error: pynput is not installed. Run: pip install pynput==1.8.2"
    held = []
    controller = None
    try:
        controller = keyboard.Controller()
        mod_keys = [_live_key(m, keyboard) for m in modifiers]
        main_key = _live_key(main, keyboard)
        for mod in mod_keys:
            controller.press(mod)
            held.append(mod)
        try:
            controller.press(main_key)
        finally:
            controller.release(main_key)
    except Exception as e:
        return f"Hotkey Error: {e}"
    finally:
        if controller is not None:
            for mod in reversed(held):
                try:
                    controller.release(mod)
                except Exception:
                    pass
    return f"Sent hotkey {'+'.join(normalized)} to the focused window."


TOOL_MAP = {
    "video_edit": video_edit,
    "voice_over": voice_over,
    "resolve_edit": resolve_edit,
    "handwriting_title": handwriting_title,
    "motion_video": motion_video,
    "video_see": video_see,
    "edit_plan": edit_plan,
    "video_shots": video_shots,
    "video_thumbs": video_thumbs,
    "video_transcript": video_transcript,
    "transcript_cut": transcript_cut,
    "video_qa": video_qa,
    "beat_map": beat_map,
    "beat_cut": beat_cut,
    "video_project": video_project,
    "broll_search": broll_search,
    "subtitle_clean": subtitle_clean,
    "video_trim": video_trim,
    "auto_reframe": auto_reframe,
    "youtube_download": youtube_download,
    "youtube_upload": youtube_upload,
    "image_resize": image_resize,
    "artcraft": artcraft,
    "artcraft_run": artcraft_run,
    "remotion_render": remotion_render,
    "image_generate": image_generate,
    "merge_pdfs": merge_pdfs,
    "network_scan": network_scan,
    "mouse_move": mouse_move,
    "auto_video": auto_video_creator,
    "get_system_stats": get_system_stats,
    "learn_skill": learn_skill,
    "run_skill": run_skill,
    "list_skills": list_skills,
    "see_screen": see_screen,
    "web_browse": web_browse,
    "web_search": web_search,
    "web_task": jarvis_web_task.web_task,
    "read_document": read_document,
    # MCP client (on-demand external tools)
    "mcp_servers": jarvis_mcp.mcp_servers,
    "mcp_list_tools": jarvis_mcp.mcp_list_tools,
    "mcp_call": jarvis_mcp.mcp_call,
    # Task tracking
    "task_create": jarvis_tasks.task_create,
    "task_list": jarvis_tasks.task_list,
    "task_update": jarvis_tasks.task_update,
    "task_cancel": jarvis_tasks.task_cancel,
    # Terminal classroom
    "classroom_create": jarvis_classroom.classroom_create,
    "classroom_list": jarvis_classroom.classroom_list,
    "classroom_play": jarvis_classroom.classroom_play,
    "classroom_answer": jarvis_classroom.classroom_answer,
    # Academic paper workflow
    "academic_create": jarvis_academic.academic_create,
    "academic_list": jarvis_academic.academic_list,
    "academic_write": jarvis_academic.academic_write,
    "academic_review": jarvis_academic.academic_review,
    "academic_revise": jarvis_academic.academic_revise,
    "academic_export": jarvis_academic.academic_export,
    # Writing
    "humanize_text": jarvis_humanize.humanize_text,
    # System automation
    "run_powershell": run_powershell,
    "run_macro": run_macro,
    "macro_record": jarvis_macro.macro_record,
    "macro_play": jarvis_macro.macro_play,
    "macro_list": jarvis_macro.macro_list,
    "macro_delete": jarvis_macro.macro_delete,
    "organize_folder": organize_folder,
    "find_files": find_files,
    "move_files": move_files,
    "rename_item": rename_item,
    "bulk_rename": bulk_rename,
    "zip_folder": zip_folder,
    "unzip_file": unzip_file,
    "launch_app": launch_app,
    "cli_anything": cli_anything,
    "cli_anything_list": cli_anything_list,
    "cli_mcp_add": jarvis_cli_mcp.cli_mcp_add,
    "cli_mcp_list": jarvis_cli_mcp.cli_mcp_list,
    "cli_mcp_remove": jarvis_cli_mcp.cli_mcp_remove,
    "list_processes": list_processes,
    "kill_process": kill_process,
    "list_windows": list_windows,
    "focus_window": focus_window,
    "get_battery": get_battery,
    "set_volume": set_volume,
    "set_brightness": set_brightness,
    "lock_screen": lock_screen,
    "sleep_pc": sleep_pc,
    "shutdown_pc": shutdown_pc,
    "create_scheduled_task": create_scheduled_task,
    "list_scheduled_tasks": list_scheduled_tasks,
    "remove_scheduled_task": remove_scheduled_task,
    "get_clipboard": get_clipboard,
    "set_clipboard": set_clipboard,
    "show_notification": show_notification,
    "create_folder": create_folder,
    "win_verify_and_act": win_verify_and_act,
    "win_click_element": win_click_element,
    "win_type_text": win_type_text,
    "win_get_ui_tree": win_get_ui_tree,
    "win_click_coord": win_click_coord,
    "pointer_position": pointer_position,
    "mouse_click": mouse_click,
    "mouse_scroll": mouse_scroll,
    "type_text": type_text,
    "press_key": press_key,
    "press_hotkey": press_hotkey,
    # GitHub automation
    "github_status": jarvis_github.github_status,
    "github_search": jarvis_github.github_search,
    "hf_search": jarvis_hf.hf_search,
    "sfx_search": jarvis_sfx.sfx_search,
    "music_for_video": music_for_video,
    "github_commit_push": jarvis_github.github_commit_push,
    "github_sync_learning": jarvis_github.github_sync_learning,
    "github_list_repos": jarvis_github.github_list_repos,
    "github_repo_info": jarvis_github.github_repo_info,
    "github_create_repo": jarvis_github.github_create_repo,
    "github_create_issue": jarvis_github.github_create_issue,
    "github_init_and_push": jarvis_github.github_init_and_push,
    # Socratic mentor / interactive teaching
    "tutor_lesson": jarvis_tutor.tutor_lesson,
    "tutor_progress": lambda: str(jarvis_tutor.load_progress()),
    # HelpDesk ticket system
    "helpdesk_generate": helpdesk_generate,
    "helpdesk_dashboard": helpdesk_dashboard,
    "helpdesk_my_tickets": helpdesk_my_tickets,
    "helpdesk_view_ticket": helpdesk_view_ticket,
    "helpdesk_update_ticket": helpdesk_update_ticket,
    "helpdesk_create_ticket": helpdesk_create_ticket,
    # Daily briefs, study, security & trace skills
    "morning_brief": jarvis_study.morning_brief,
    "day_plan": jarvis_study.day_plan,
    "daily_study_brief": jarvis_study.daily_study_brief,
    "explain_error": jarvis_study.explain_error,
    "quiz_me": jarvis_study.quiz_me,
    "breach_check": breach_check,
    "skill_from_trace": skill_from_trace,
}
