"""Local FFmpeg video tools exposed to JARVIS over MCP."""
import json
import math
import os
import re
import shutil
import subprocess
import tempfile

from mcp.server.mcpserver import MCPServer

server = MCPServer("jarvis-video")

FFMPEG = shutil.which("ffmpeg") or "ffmpeg"
FFPROBE = shutil.which("ffprobe") or "ffprobe"
TIMEOUT = 280
_TIME_RE = re.compile(r"^\d+(:\d{1,2}){0,2}(\.\d{1,3})?$")
_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def _path(value, must_exist):
    path = os.path.abspath(os.path.expanduser(str(value or "").strip().strip('"')))
    if not path:
        raise ValueError("a file path is required")
    if must_exist and not os.path.isfile(path):
        raise ValueError(f"file not found: {path}")
    if not must_exist and os.path.exists(path):
        raise ValueError(f"refusing to overwrite: {path}")
    if not os.path.isdir(os.path.dirname(path)):
        raise ValueError(f"folder not found: {os.path.dirname(path)}")
    return path


def _seconds(value, label):
    text = str(value or "").strip()
    if not _TIME_RE.match(text):
        raise ValueError(f"{label} must be seconds or HH:MM:SS (got {text!r})")
    parts = [float(p) for p in text.split(":")]
    if len(parts) == 3:
        return parts[0] * 3600 + parts[1] * 60 + parts[2]
    if len(parts) == 2:
        return parts[0] * 60 + parts[1]
    return parts[0]


def _run(args, stderr=False, cwd=None):
    try:
        proc = subprocess.run(args, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=TIMEOUT, creationflags=_NO_WINDOW,
                              cwd=cwd)
    except subprocess.TimeoutExpired:
        return None, f"ffmpeg timed out after {TIMEOUT}s"
    except FileNotFoundError:
        return None, "ffmpeg not found on PATH"
    if proc.returncode != 0:
        tail = " | ".join((proc.stderr or "").strip().splitlines()[-3:])
        return None, f"ffmpeg failed: {tail}"
    return proc.stdout, (proc.stderr or "") if stderr else None


def _done(src, dst):
    mb = os.path.getsize(dst) / 1e6
    return f"Saved {os.path.basename(dst)} ({mb:.1f} MB) from {os.path.basename(src)}."


def _probe(src):
    out, err = _run([FFPROBE, "-v", "error", "-print_format", "json",
                     "-show_format", "-show_streams", src])
    if err:
        raise ValueError(err)
    return json.loads(out or "{}")


def _video_size(src):
    for stream in _probe(src).get("streams", []):
        if stream.get("codec_type") == "video":
            return int(stream.get("width") or 0), int(stream.get("height") or 0)
    raise ValueError("no video stream found")


def _duration(src):
    try:
        return float(_probe(src).get("format", {}).get("duration") or 0)
    except (TypeError, ValueError):
        return 0.0


def _detect_bars(src, threshold=24):
    """Union picture rectangles across the entire clip; None means no safe crop.
    Explicit autocrop only: dark content can still be mistaken for padding."""
    width, height = _video_size(src)
    out, log = _run([FFMPEG, "-hide_banner", "-nostats", "-loglevel", "info",
                     "-xerror", "-i", src, "-map", "0:v:0", "-an", "-sn", "-dn",
                     "-vf", f"cropdetect={int(threshold)}:2:1:skip=0",
                     "-f", "null", "-"], stderr=True)
    if out is None:
        raise ValueError(f"black-bar analysis failed: {log}")
    rectangles = [tuple(map(int, match)) for match in
                  re.findall(r"crop=(\d+):(\d+):(\d+):(\d+)", log or "")]
    rectangles = [(w, h, x, y) for w, h, x, y in rectangles if w > 0 and h > 0]
    if not rectangles:
        raise ValueError("black-bar analysis produced no usable picture rectangles")
    if any(x + w > width or y + h > height for w, h, x, y in rectangles):
        raise ValueError("black-bar analysis produced an out-of-bounds rectangle")
    x = min(r[2] for r in rectangles)
    y = min(r[3] for r in rectangles)
    w = max(r[2] + r[0] for r in rectangles) - x
    h = max(r[3] + r[1] for r in rectangles) - y
    if w < 32 or h < 32 or w * h >= width * height * 0.995:
        return None
    return w, h, x, y


def _has_audio(src):
    return any(s.get("codec_type") == "audio" for s in _probe(src).get("streams", []))


def _fps(src):
    for stream in _probe(src).get("streams", []):
        if stream.get("codec_type") == "video":
            rate = str(stream.get("avg_frame_rate") or "30/1")
            try:
                num, den = rate.split("/")
                value = float(num) / float(den or 1)
                if value > 0:
                    return min(60.0, max(1.0, value))
            except (TypeError, ValueError, ZeroDivisionError):
                pass
    return 30.0


def _video_sig(src):
    streams = _probe(src).get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    if not video:
        return None
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    return (
        video.get("codec_name"), int(video.get("width") or 0),
        int(video.get("height") or 0), str(video.get("avg_frame_rate") or ""),
        video.get("pix_fmt"), str(video.get("sample_aspect_ratio") or "1:1"),
        (audio or {}).get("codec_name"), int((audio or {}).get("sample_rate") or 0),
        int((audio or {}).get("channels") or 0),
    )


def _filter_path(path):
    # Inside a filtergraph a drive colon must be escaped, and quotes make the
    # rest of the Windows path safe to pass as one option value.
    return path.replace("\\", "/").replace(":", "\\:")


def _font():
    root = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
    for name in ("arialbd.ttf", "arial.ttf", "segoeui.ttf", "calibrib.ttf"):
        path = os.path.join(root, name)
        if os.path.isfile(path):
            return path
    raise ValueError(f"no usable font found in {root}")


_GRADE_PRESETS = {
    "warm": (0.03, 1.05, 1.15, 1.0),
    "cool": (0.0, 1.05, 1.05, 1.0),
    "cinematic": (-0.02, 1.18, 0.88, 0.95),
    "vivid": (0.0, 1.10, 1.45, 1.0),
    "soft": (0.04, 0.92, 0.95, 1.0),
    "bw": (0.0, 1.05, 0.0, 1.0),
}

_TEXT_POSITIONS = {
    "center": ("(w-text_w)/2", "(h-text_h)/2"),
    "top": ("(w-text_w)/2", "h*0.07"),
    "bottom": ("(w-text_w)/2", "h-text_h-h*0.07"),
    "top-left": ("w*0.05", "h*0.07"),
    "top-right": ("w-text_w-w*0.05", "h*0.07"),
    "bottom-left": ("w*0.05", "h-text_h-h*0.07"),
    "bottom-right": ("w-text_w-w*0.05", "h-text_h-h*0.07"),
}

_OVERLAY_POSITIONS = {
    "center": ("(W-w)/2", "(H-h)/2"),
    "top-left": ("{m}", "{m}"),
    "top-right": ("W-w-{m}", "{m}"),
    "bottom-left": ("{m}", "H-h-{m}"),
    "bottom-right": ("W-w-{m}", "H-h-{m}"),
}

_COLOR_RE = re.compile(r"^(#[0-9a-fA-F]{6}|[a-zA-Z]{3,20})$")


@server.tool()
def video_info(path: str) -> str:
    """Read duration, size, and stream details for a video or audio file."""
    try:
        src = _path(path, True)
        out, err = _run([FFPROBE, "-v", "error", "-print_format", "json",
                         "-show_format", "-show_streams", src])
        if err:
            return f"Error: {err}"
        data = json.loads(out or "{}")
        fmt = data.get("format", {})
        lines = [os.path.basename(src),
                 f"duration: {float(fmt.get('duration') or 0):.1f}s",
                 f"size: {float(fmt.get('size') or 0) / 1e6:.1f} MB"]
        for stream in data.get("streams", []):
            if stream.get("codec_type") == "video":
                lines.append(f"video: {stream.get('codec_name')} "
                             f"{stream.get('width')}x{stream.get('height')} "
                             f"{_fps(src):.2f} fps")
            elif stream.get("codec_type") == "audio":
                lines.append(f"audio: {stream.get('codec_name')} "
                             f"{stream.get('channels')}ch {stream.get('sample_rate')} Hz")
        return "\n".join(lines)
    except Exception as exc:
        return f"Error: {exc}"


@server.tool()
def trim_video(input_path: str, start: str, end: str, output_path: str,
               accurate: bool = False) -> str:
    """Cut a clip from start to end (seconds or HH:MM:SS). Fast copy by default;
    accurate=True re-encodes so the cut lands on the exact frame."""
    try:
        src = _path(input_path, True)
        dst = _path(output_path, False)
        begin = _seconds(start, "start")
        stop = _seconds(end, "end")
        if stop <= begin:
            raise ValueError("end must be after start")
        args = [FFMPEG, "-hide_banner", "-loglevel", "error", "-n",
                "-ss", f"{begin:.3f}", "-i", src, "-t", f"{stop - begin:.3f}"]
        if accurate:
            args += ["-c:v", "libx264", "-preset", "medium", "-crf", "20",
                     "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart"]
        else:
            args += ["-c", "copy"]
        out, err = _run(args + [dst])
        return f"Error: {err}" if err else _done(src, dst)
    except Exception as exc:
        return f"Error: {exc}"


@server.tool()
def convert_video(input_path: str, output_path: str, width: int = 0, crf: int = 23) -> str:
    """Re-encode to MP4 (H.264 + AAC); width 0 keeps the size, crf 0-51 (lower = better)."""
    try:
        src = _path(input_path, True)
        dst = _path(output_path, False)
        crf = int(crf)
        width = int(width)
        if not 0 <= crf <= 51:
            raise ValueError("crf must be between 0 and 51")
        if width and not (16 <= width <= 7680 and width % 2 == 0):
            raise ValueError("width must be 0 or an even number from 16 to 7680")
        args = [FFMPEG, "-hide_banner", "-loglevel", "error", "-n", "-i", src,
                "-c:v", "libx264", "-preset", "medium", "-crf", str(crf),
                "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart"]
        if width:
            args += ["-vf", f"scale={width}:-2"]
        args.append(dst)
        out, err = _run(args)
        return f"Error: {err}" if err else _done(src, dst)
    except Exception as exc:
        return f"Error: {exc}"


@server.tool()
def extract_audio(input_path: str, output_path: str) -> str:
    """Extract the soundtrack to MP3 (192 kbps)."""
    try:
        src = _path(input_path, True)
        dst = _path(output_path, False)
        out, err = _run([FFMPEG, "-hide_banner", "-loglevel", "error", "-n",
                         "-i", src, "-vn", "-c:a", "libmp3lame", "-b:a", "192k", dst])
        return f"Error: {err}" if err else _done(src, dst)
    except Exception as exc:
        return f"Error: {exc}"


@server.tool()
def extract_frame(input_path: str, timestamp: str, output_path: str) -> str:
    """Save one frame at the given timestamp as PNG or JPG."""
    try:
        src = _path(input_path, True)
        dst = _path(output_path, False)
        if not dst.lower().endswith((".png", ".jpg", ".jpeg")):
            raise ValueError("output must be .png, .jpg, or .jpeg")
        _seconds(timestamp, "timestamp")
        out, err = _run([FFMPEG, "-hide_banner", "-loglevel", "error", "-n",
                         "-ss", str(timestamp).strip(), "-i", src,
                         "-frames:v", "1", "-q:v", "2", dst])
        return f"Error: {err}" if err else _done(src, dst)
    except Exception as exc:
        return f"Error: {exc}"


@server.tool()
def add_audio(input_path: str, audio_path: str, output_path: str,
              mode: str = "replace", volume: float = 1.0, offset: str = "0",
              loop_music: bool = False, normalize: bool = False,
              fade_out: float = 0.0) -> str:
    """Put music or voice under a video: replace, mix, or duck the music under speech.
    volume 0-4; offset (seconds) delays the new audio; loop_music repeats it;
    normalize targets -14 LUFS; fade_out is the ending fade in seconds."""
    try:
        src = _path(input_path, True)
        sound = _path(audio_path, True)
        dst = _path(output_path, False)
        mode = str(mode or "replace").strip().lower()
        if mode not in ("replace", "mix", "duck"):
            raise ValueError("mode must be replace, mix, or duck")
        volume = float(volume)
        if not 0 <= volume <= 4:
            raise ValueError("volume must be between 0 and 4")
        fade_out = float(fade_out)
        if not 0 <= fade_out <= 60:
            raise ValueError("fade_out must be between 0 and 60 seconds")
        delay = _seconds(offset, "offset")
        has_voice = _has_audio(src)
        if mode in ("mix", "duck") and not has_voice:
            mode = "replace"
        total = _duration(src)
        if fade_out and total:
            fade = f",afade=t=out:st={max(0.0, total - fade_out):.3f}:d={fade_out:.3f}"
        else:
            fade = ""
        loud = ",loudnorm=I=-14:TP=-1.5:LRA=11" if normalize else ""

        args = [FFMPEG, "-hide_banner", "-loglevel", "error", "-n", "-i", src]
        if loop_music:
            args += ["-stream_loop", "-1"]
        if delay:
            args += ["-ss", f"{delay:.3f}"]
        args += ["-i", sound, "-map", "0:v:0"]
        if mode == "replace":
            args += ["-map", "1:a:0", "-af", f"volume={volume:.3f}{loud}{fade}"]
        elif mode == "mix":
            args += ["-filter_complex",
                     f"[1:a]volume={volume:.3f}[a1];"
                     f"[0:a][a1]amix=inputs=2:duration=first:dropout_transition=2:normalize=0"
                     f"{loud}{fade}[aout]",
                     "-map", "[aout]"]
        else:
            args += ["-filter_complex",
                     f"[1:a]volume={volume:.3f}[music];"
                     f"[music][0:a]sidechaincompress=threshold=0.05:ratio=8:"
                     f"attack=20:release=300[ducked];"
                     f"[0:a][ducked]amix=inputs=2:duration=first:dropout_transition=2:normalize=0"
                     f"{loud}{fade}[aout]",
                     "-map", "[aout]"]
        args += ["-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
                 "-movflags", "+faststart"]
        if loop_music and total:
            args += ["-t", f"{total:.3f}"]
        args.append(dst)
        out, err = _run(args)
        return f"Error: {err}" if err else _done(src, dst)
    except Exception as exc:
        return f"Error: {exc}"


@server.tool()
def add_sfx(input_path: str, effects_json: str, output_path: str,
            keep_original: bool = True) -> str:
    """Place sound effects at exact times over a video. effects_json is a list like
    [{"path":"C:/sfx/whoosh.mp3","time":"3.2","volume":0.8}, ...] (max 12).
    keep_original=True mixes them with the existing audio; False replaces it."""
    try:
        src = _path(input_path, True)
        dst = _path(output_path, False)
        effects = json.loads(effects_json) if isinstance(effects_json, str) else effects_json
        if not isinstance(effects, list) or not effects:
            raise ValueError("effects_json must be a non-empty JSON list")
        if len(effects) > 12:
            raise ValueError("at most 12 sound effects per call")

        total = _duration(src)
        base_audio = bool(keep_original) and _has_audio(src)
        args = [FFMPEG, "-hide_banner", "-loglevel", "error", "-n", "-i", src]
        chains, labels = [], []
        for index, effect in enumerate(effects):
            if not isinstance(effect, dict):
                raise ValueError(f"effect {index + 1} must be a JSON object")
            sound = _path(effect.get("path", ""), True)
            start = _seconds(effect.get("time", effect.get("start", "0")), f"effect {index + 1} time")
            if total and start >= total:
                raise ValueError(f"effect {index + 1} starts at {start:.2f}s, past the end ({total:.2f}s)")
            volume = float(effect.get("volume", 1.0))
            if not 0 <= volume <= 4:
                raise ValueError(f"effect {index + 1} volume must be between 0 and 4")
            args += ["-i", sound]
            delay = f",adelay={int(round(start * 1000))}:all=1" if start else ""
            chains.append(f"[{index + 1}:a]aformat=sample_fmts=fltp:sample_rates=48000:"
                          f"channel_layouts=stereo,volume={volume:.3f}{delay}[fx{index}]")
            labels.append(f"[fx{index}]")

        if base_audio:
            chains.insert(0, "[0:a]aformat=sample_fmts=fltp:sample_rates=48000:"
                             "channel_layouts=stereo[base]")
            labels.insert(0, "[base]")
        if len(labels) == 1:
            chains.append(f"{labels[0]}anull[aout]")
        else:
            duration = "first" if base_audio else "longest"
            chains.append(f"{''.join(labels)}amix=inputs={len(labels)}:duration={duration}:"
                          f"dropout_transition=0:normalize=0[aout]")
        args += ["-filter_complex", ";".join(chains), "-map", "0:v:0", "-map", "[aout]",
                 "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
                 "-movflags", "+faststart"]
        if total:
            args += ["-t", f"{total:.3f}"]
        args.append(dst)
        out, err = _run(args)
        return f"Error: {err}" if err else _done(src, dst)
    except Exception as exc:
        return f"Error: {exc}"


@server.tool()
def color_grade(input_path: str, output_path: str, preset: str = "",
                brightness: float = 0.0, contrast: float = 1.0,
                saturation: float = 1.0, gamma: float = 1.0) -> str:
    """Grade a clip: preset warm/cool/cinematic/vivid/soft/bw, then optional
    brightness -1..1, contrast 0..2, saturation 0..3, gamma 0.1..10 overrides."""
    try:
        src = _path(input_path, True)
        dst = _path(output_path, False)
        preset = str(preset or "").strip().lower()
        if preset:
            if preset not in _GRADE_PRESETS:
                raise ValueError("preset must be one of: " + ", ".join(_GRADE_PRESETS))
            brightness, contrast, saturation, gamma = _GRADE_PRESETS[preset]
        brightness, contrast = float(brightness), float(contrast)
        saturation, gamma = float(saturation), float(gamma)
        if not -1 <= brightness <= 1:
            raise ValueError("brightness must be between -1 and 1")
        if not 0 <= contrast <= 2:
            raise ValueError("contrast must be between 0 and 2")
        if not 0 <= saturation <= 3:
            raise ValueError("saturation must be between 0 and 3")
        if not 0.1 <= gamma <= 10:
            raise ValueError("gamma must be between 0.1 and 10")
        vf = (f"eq=brightness={brightness:.3f}:contrast={contrast:.3f}:"
              f"saturation={saturation:.3f}:gamma={gamma:.3f}")
        out, err = _run([FFMPEG, "-hide_banner", "-loglevel", "error", "-n",
                         "-i", src, "-vf", vf, "-c:v", "libx264", "-preset", "medium",
                         "-crf", "20", "-c:a", "copy", "-movflags", "+faststart", dst])
        return f"Error: {err}" if err else _done(src, dst)
    except Exception as exc:
        return f"Error: {exc}"


@server.tool()
def add_text(input_path: str, output_path: str, text: str, start: str = "0",
             end: str = "", duration: str = "", font_size: int = 0,
             color: str = "white", position: str = "bottom",
             animation: str = "fade") -> str:
    """Burn a title into the video with a fade, slide-in or typewriter reveal.
    start/end/duration are seconds or HH:MM:SS; duration can replace end;
    font_size 0 picks one from height."""
    try:
        src = _path(input_path, True)
        dst = _path(output_path, False)
        text = str(text or "").strip()
        if not text:
            raise ValueError("text is required")
        if len(text) > 200:
            raise ValueError("text must be 200 characters or fewer")
        begin = _seconds(start, "start")
        total = _duration(src)
        if str(end or "").strip():
            stop = _seconds(end, "end")
        elif str(duration or "").strip():
            stop = begin + _seconds(duration, "duration")
        else:
            stop = total
        if stop <= begin:
            raise ValueError("end must be after start")
        if total and begin >= total:
            raise ValueError(f"start is past the end of the clip ({total:.1f}s)")
        color = str(color or "white").strip()
        if not _COLOR_RE.match(color):
            raise ValueError("color must be a name or #RRGGBB")
        position = str(position or "bottom").strip().lower()
        if position not in _TEXT_POSITIONS:
            raise ValueError("position must be one of: " + ", ".join(_TEXT_POSITIONS))
        animation = str(animation or "fade").strip().lower()
        animation = {"fade_in": "fade", "fadein": "fade",
                     "slide_in": "slide", "slidein": "slide",
                     "type": "typewriter", "typing": "typewriter",
                     "write": "typewriter", "kinetic": "typewriter"}.get(animation, animation)
        if animation not in ("none", "fade", "slide", "typewriter"):
            raise ValueError("animation must be none, fade, slide or typewriter")
        font_size = int(font_size)
        width, height = _video_size(src)
        if font_size:
            if not 8 <= font_size <= 400:
                raise ValueError("font_size must be 0 or between 8 and 400")
        else:
            font_size = max(16, int(height * 0.075))
        x_expr, y_expr = _TEXT_POSITIONS[position]
        if animation == "slide":
            shift = 140 if ("right" in position or position == "center") else -140
            x_expr = (f"({x_expr})+(1-min(1,max(0,(t-{begin:.3f})/0.7)))*{shift}")
        font = _filter_path(_font())
        tmp = None
        work = None
        try:
            if animation == "typewriter":
                if len(text) > 120:
                    raise ValueError("typewriter text must be 120 characters or fewer")
                speed = min(max(0.5, 0.055 * len(text)), 3.0,
                            max(0.2, (stop - begin) * 0.6)) / len(text)
                work = tempfile.mkdtemp(prefix="jtxt_")
                graph = []
                for index in range(len(text)):
                    fd, part = tempfile.mkstemp(suffix=".txt", dir=work, text=True)
                    with os.fdopen(fd, "w", encoding="utf-8") as fh:
                        fh.write(text[:index + 1])
                    opens = begin + speed * index
                    closes = stop if index == len(text) - 1 else begin + speed * (index + 1)
                    graph.append(
                        f"drawtext=fontfile='{font}':textfile='{_filter_path(part)}':"
                        f"fontsize={font_size}:fontcolor={color}:expansion=none:box=1:"
                        f"boxcolor=black@0.35:boxborderw=14:x='{x_expr}':y='{y_expr}':"
                        f"enable='between(t,{opens:.3f},{closes:.3f})'")
                vf = ",".join(graph)
            else:
                fd, tmp = tempfile.mkstemp(suffix=".txt", text=True)
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(text)
                parts = [f"fontfile='{font}'",
                         f"textfile='{_filter_path(tmp)}'",
                         f"fontsize={font_size}",
                         f"fontcolor={color}",
                         "expansion=none",
                         "box=1", "boxcolor=black@0.35", "boxborderw=14",
                         f"x='{x_expr}'", f"y='{y_expr}'",
                         f"enable='between(t,{begin:.3f},{stop:.3f})'"]
                if animation == "fade":
                    fade = min(0.5, max(0.1, (stop - begin) / 4))
                    parts.append(f"alpha='min(1,max(0,min((t-{begin:.3f})/{fade:.2f},"
                                 f"({stop:.3f}-t)/{fade:.2f})))'")
                vf = "drawtext=" + ":".join(parts)
            out, err = _run([FFMPEG, "-hide_banner", "-loglevel", "error", "-n",
                             "-i", src, "-vf", vf,
                             "-c:v", "libx264", "-preset", "medium", "-crf", "20",
                             "-c:a", "copy", "-movflags", "+faststart", dst])
        finally:
            if tmp:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
            if work:
                shutil.rmtree(work, ignore_errors=True)
        return f"Error: {err}" if err else _done(src, dst)
    except Exception as exc:
        return f"Error: {exc}"


def _atempo_chain(speed):
    parts = []
    remaining = speed
    while remaining < 0.5:
        parts.append("atempo=0.5")
        remaining /= 0.5
    while remaining > 2.0:
        parts.append("atempo=2.0")
        remaining /= 2.0
    parts.append(f"atempo={remaining:.4f}")
    return ",".join(parts)


@server.tool()
def change_speed(input_path: str, output_path: str, speed: float = 1.0,
                 keep_pitch: bool = True) -> str:
    """Speed up or slow down a clip (0.25-4x). keep_pitch preserves the voice;
    False gives the chipmunk/slow-monster pitch shift."""
    try:
        src = _path(input_path, True)
        dst = _path(output_path, False)
        speed = float(speed)
        if not 0.25 <= speed <= 4:
            raise ValueError("speed must be between 0.25 and 4")
        args = [FFMPEG, "-hide_banner", "-loglevel", "error", "-n", "-i", src]
        if _has_audio(src):
            if keep_pitch:
                audio = _atempo_chain(speed)
            else:
                audio = f"asetrate=48000*{speed:.4f},aresample=48000"
            args += ["-filter_complex",
                     f"[0:v]setpts=PTS/{speed:.4f}[v];[0:a]{audio}[a]",
                     "-map", "[v]", "-map", "[a]"]
        else:
            args += ["-vf", f"setpts=PTS/{speed:.4f}"]
        args += ["-c:v", "libx264", "-preset", "medium", "-crf", "20",
                 "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", dst]
        out, err = _run(args)
        return f"Error: {err}" if err else _done(src, dst)
    except Exception as exc:
        return f"Error: {exc}"


@server.tool()
def burn_subtitles(input_path: str, srt_path: str, output_path: str,
                   font_size: int = 0) -> str:
    """Burn an .srt/.ass subtitle file into the picture. font_size 0 keeps the file style."""
    try:
        src = _path(input_path, True)
        subs = _path(srt_path, True)
        dst = _path(output_path, False)
        font_size = int(font_size)
        if font_size and not 8 <= font_size <= 200:
            raise ValueError("font_size must be 0 or between 8 and 200")
        out, err = _burn_srt(src, subs, dst, font_size)
        return f"Error: {err}" if err else _done(src, dst)
    except Exception as exc:
        return f"Error: {exc}"


def _srt_time(seconds):
    ms = int(round(max(0.0, float(seconds)) * 1000))
    hours, rem = divmod(ms, 3600000)
    minutes, rem = divmod(rem, 60000)
    secs, ms = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{ms:03d}"


def _caption_chunks(segments, max_words=7):
    chunks = []
    for seg in segments:
        words = " ".join(str(seg.text or "").split()).split()
        if not words:
            continue
        groups = [" ".join(words[i:i + max_words]) for i in range(0, len(words), max_words)]
        begin, end = float(seg.start), float(seg.end)
        span = max(0.4, end - begin)
        weights = [max(1, len(g)) for g in groups]
        total = sum(weights)
        cursor = begin
        for group, weight in zip(groups, weights):
            duration = span * weight / total
            chunks.append((cursor, min(end, cursor + duration), group))
            cursor += duration
    return chunks


def _burn_srt(src, subs, dst, font_size):
    path = subs.replace("\\", "/").replace(":", "\\:").replace("'", "\\'")
    vf = f"subtitles=filename='{path}'"
    if font_size:
        vf += f":force_style='Fontsize={font_size}'"
    return _run([FFMPEG, "-hide_banner", "-loglevel", "error", "-n",
                 "-i", src, "-vf", vf, "-c:v", "libx264", "-preset", "medium",
                 "-crf", "20", "-c:a", "copy", "-movflags", "+faststart", dst])


@server.tool()
def auto_captions(input_path: str, output_path: str, language: str = "",
                  model: str = "tiny.en", font_size: int = 0) -> str:
    """Transcribe the speech locally with faster-whisper and burn timed captions.
    model: tiny.en (default), tiny, base.en, base, or small. language: en, ml, etc."""
    wav = srt = ""
    try:
        src = _path(input_path, True)
        dst = _path(output_path, False)
        model = str(model or "tiny.en").strip()
        if model not in ("tiny.en", "tiny", "base.en", "base", "small"):
            raise ValueError("model must be tiny.en, tiny, base.en, base, or small")
        language = str(language or "").strip().lower()
        if language and language not in ("en", "ml", "hi", "ta", "te", "kn") and model.endswith(".en"):
            raise ValueError(f"{model} is English-only; use model tiny or base for {language}")
        font_size = int(font_size)
        if font_size and not 8 <= font_size <= 200:
            raise ValueError("font_size must be 0 or between 8 and 200")

        fd, wav = tempfile.mkstemp(suffix=".wav")
        os.close(fd)
        out, err = _run([FFMPEG, "-hide_banner", "-loglevel", "error", "-y",
                         "-i", src, "-vn", "-ac", "1", "-ar", "16000", wav])
        if err:
            raise ValueError(err)

        from faster_whisper import WhisperModel
        try:
            whisper = WhisperModel(model, device="cpu", compute_type="int8",
                                   local_files_only=True)
        except Exception:
            whisper = WhisperModel(model, device="cpu", compute_type="int8")
        segments, info = whisper.transcribe(wav, beam_size=1, vad_filter=True,
                                            language=language or None)
        chunks = _caption_chunks(segments)
        if not chunks:
            return "No speech detected; nothing was captioned."
        fd, srt = tempfile.mkstemp(suffix=".srt", text=True)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            for i, (begin, end, text) in enumerate(chunks, 1):
                fh.write(f"{i}\n{_srt_time(begin)} --> {_srt_time(end)}\n{text}\n\n")
        out, err = _burn_srt(src, srt, dst, font_size)
        if err:
            return f"Error: {err}"
        lang = getattr(info, "language", language or "auto")
        return (f"Saved {os.path.basename(dst)} with {len(chunks)} burned captions "
                f"(language {lang}). " + _done(src, dst))
    except Exception as exc:
        return f"Error: {exc}"
    finally:
        for path in (wav, srt):
            if path:
                try:
                    os.unlink(path)
                except OSError:
                    pass


@server.tool()
def vertical_video(input_path: str, output_path: str, mode: str = "blur",
                   width: int = 1080, height: int = 1920, crf: int = 20) -> str:
    """Reframe to a vertical canvas for Shorts/Reels/TikTok. mode blur puts the
    fitted clip on a blurred background; mode crop fills the frame and trims sides."""
    try:
        src = _path(input_path, True)
        dst = _path(output_path, False)
        width, height, crf = int(width), int(height), int(crf)
        if not (240 <= width <= 4320 and 240 <= height <= 4320):
            raise ValueError("width and height must be between 240 and 4320")
        if width % 2 or height % 2:
            raise ValueError("width and height must be even")
        if not 0 <= crf <= 51:
            raise ValueError("crf must be between 0 and 51")
        mode = str(mode or "blur").strip().lower()
        if mode == "blur":
            # Only the background may be cropped; keep every foreground edge.
            graph = (f"[0:v]split=2[bg_in][fg_in];"
                     f"[bg_in]scale={width}:{height}:force_original_aspect_ratio=increase,"
                     f"crop={width}:{height},boxblur=40:2[bg];"
                     f"[fg_in]scale={width}:{height}:force_original_aspect_ratio=decrease[fg];"
                     f"[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1[v]")
        elif mode == "crop":
            graph = (f"[0:v]scale={width}:{height}:force_original_aspect_ratio=increase,"
                     f"crop={width}:{height},setsar=1[v]")
        else:
            raise ValueError("mode must be blur or crop")
        out, err = _run([FFMPEG, "-hide_banner", "-loglevel", "error", "-n", "-i", src,
                         "-filter_complex", graph, "-map", "[v]", "-map", "0:a?",
                         "-c:v", "libx264", "-preset", "medium", "-crf", str(crf),
                         "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", dst])
        if err:
            return f"Error: {err}"
        return _done(src, dst)
    except Exception as exc:
        return f"Error: {exc}"


@server.tool()
def autocrop_video(input_path: str, output_path: str, threshold: int = 24) -> str:
    """Strip black bars (letterbox or pillarbox padding) around the picture.
    threshold 0-128 is how dark a pixel must be to count as a bar (24 is safe
    for most footage). Use this before vertical/export when the source was
    exported onto a larger black canvas."""
    try:
        src = _path(input_path, True)
        dst = _path(output_path, False)
        threshold = int(threshold)
        if not 0 <= threshold <= 128:
            raise ValueError("threshold must be between 0 and 128")
        bars = _detect_bars(src, threshold)
        if not bars:
            with open(src, "rb") as source, open(dst, "xb") as target:
                shutil.copyfileobj(source, target)
            return f"No safe black-bar crop detected; copied unchanged to {dst}."
        w, h, x, y = bars
        out, err = _run([FFMPEG, "-hide_banner", "-loglevel", "error", "-n", "-i", src,
                         "-vf", f"crop={w}:{h}:{x}:{y},setsar=1", "-map", "0:v:0",
                         "-map", "0:a?", "-c:v", "libx264", "-preset", "medium",
                         "-crf", "20", "-pix_fmt", "yuv420p", "-c:a", "aac",
                         "-b:a", "160k", "-movflags", "+faststart", dst])
        if err:
            return f"Error: {err}"
        sw, sh = _video_size(src)
        return f"Cropped {sw}x{sh} -> {w}x{h} at ({x},{y}). " + _done(src, dst)
    except Exception as exc:
        return f"Error: {exc}"


@server.tool()
def concat_videos(input_paths: list[str], output_path: str) -> str:
    """Join clips in order: stream copy when identical, otherwise re-encode and normalise."""
    try:
        if not isinstance(input_paths, list) or not 2 <= len(input_paths) <= 50:
            raise ValueError("input_paths must be a list of 2 to 50 files")
        clips = [_path(p, True) for p in input_paths]
        bad = [p for p in clips if "'" in p]
        if bad:
            raise ValueError(f"paths cannot contain a single quote: {bad[0]}")
        dst = _path(output_path, False)
        copy_err = "clips differ in codec, size, fps, or audio format"
        signatures = {_video_sig(clip) for clip in clips}
        if len(signatures) == 1 and None not in signatures:
            fd, listing = tempfile.mkstemp(suffix=".txt", text=True)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    for clip in clips:
                        fh.write(f"file '{clip.replace(os.sep, '/')}'\n")
                out, err = _run([FFMPEG, "-hide_banner", "-loglevel", "error", "-n",
                                 "-f", "concat", "-safe", "0", "-i", listing,
                                 "-c", "copy", "-movflags", "+faststart", dst])
                copy_err = err
            finally:
                try:
                    os.unlink(listing)
                except OSError:
                    pass
            if not copy_err:
                return f"Joined {len(clips)} clips. " + _done(clips[0], dst)
        if not all(_has_audio(clip) for clip in clips):
            return f"Error: {copy_err} (re-encode fallback needs audio on every clip)"

        # Different phone clips rarely share codec/size/fps; normalise then concat.
        if os.path.exists(dst):
            try:
                os.unlink(dst)
            except OSError:
                pass
        width, height = _video_size(clips[0])
        width, height = width - width % 2, height - height % 2
        fps = _fps(clips[0])
        chains, labels = [], []
        for i, clip in enumerate(clips):
            chains.append(
                f"[{i}:v]scale={width}:{height}:force_original_aspect_ratio=decrease,"
                f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,"
                f"fps={fps:.3f},format=yuv420p[v{i}];"
                f"[{i}:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,"
                f"asetpts=PTS-STARTPTS[a{i}]")
            labels.append(f"[v{i}][a{i}]")
        graph = (";".join(chains) + ";" + "".join(labels)
                 + f"concat=n={len(clips)}:v=1:a=1[outv][outa]")
        args = [FFMPEG, "-hide_banner", "-loglevel", "error", "-n"]
        for clip in clips:
            args += ["-i", clip]
        args += ["-filter_complex", graph, "-map", "[outv]", "-map", "[outa]",
                 "-c:v", "libx264", "-preset", "medium", "-crf", "20",
                 "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", dst]
        out, err = _run(args)
        if err:
            return f"Error: {err}"
        return f"Re-encoded and joined {len(clips)} clips. " + _done(clips[0], dst)
    except Exception as exc:
        return f"Error: {exc}"


@server.tool()
def delogo(input_path: str, output_path: str, x: int, y: int, w: int, h: int,
           start: str = "0", end: str = "") -> str:
    """Hide a static logo or watermark by interpolating the pixels inside a fixed
    box (x, y, w, h). start/end limit it to part of the clip. The source file is
    untouched; the box must sit fully inside the frame, away from the edges."""
    try:
        src = _path(input_path, True)
        dst = _path(output_path, False)
        x, y, w, h = int(x), int(y), int(w), int(h)
        width, height = _video_size(src)
        if w < 2 or h < 2:
            raise ValueError("w and h must be at least 2 pixels")
        if x < 1 or y < 1 or x + w > width - 1 or y + h > height - 1:
            raise ValueError(f"box must sit inside the frame away from the edges "
                             f"({width}x{height}, so 1 <= x and x+w <= {width - 1}, "
                             f"1 <= y and y+h <= {height - 1})")
        begin = _seconds(start, "start")
        total = _duration(src)
        stop = _seconds(end, "end") if str(end or "").strip() else total
        if stop <= begin:
            raise ValueError("end must be after start")
        if total and begin >= total:
            raise ValueError(f"start is past the end of the clip ({total:.1f}s)")
        graph = f"delogo=x={x}:y={y}:w={w}:h={h}:show=0"
        if begin > 0 or str(end or "").strip():
            graph += f":enable='between(t,{begin:.3f},{min(stop, total or stop):.3f})'"
        out, err = _run([FFMPEG, "-hide_banner", "-loglevel", "error", "-n",
                         "-i", src, "-vf", graph,
                         "-c:v", "libx264", "-preset", "medium", "-crf", "20",
                         "-c:a", "copy", "-movflags", "+faststart", dst])
        return f"Error: {err}" if err else _done(src, dst)
    except Exception as exc:
        return f"Error: {exc}"


@server.tool()
def overlay_image(input_path: str, image_path: str, output_path: str,
                  scale: float = 0.15, position: str = "bottom-right",
                  opacity: float = 1.0, margin: int = 20,
                  start: str = "0", end: str = "") -> str:
    """Put a PNG/JPG logo or watermark over the video (scale is width fraction).

    A .mp4/.mov/.webm clip is also accepted and looped under the footage, so a
    transparent motion graphic from motion_video can be composited here.
    start/end limit it to a time window.
    """
    try:
        src = _path(input_path, True)
        logo = _path(image_path, True)
        dst = _path(output_path, False)
        start_sec = _seconds(start, "start") if str(start or "").strip() not in ("", "0") else 0.0
        end_sec = _seconds(end, "end") if str(end or "").strip() else 0.0
        if end_sec and end_sec <= start_sec:
            raise ValueError("end must be later than start")
        window = ""
        if end_sec:
            window = f":enable='between(t,{start_sec:g},{end_sec:g})'"
        elif start_sec:
            window = f":enable='gte(t,{start_sec:g})'"
        motion = logo.lower().endswith((".mp4", ".mov", ".webm", ".mkv"))
        if not motion and not logo.lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
            raise ValueError("overlay must be .png, .jpg, .jpeg, .webp, .mp4, .mov or .webm")
        scale = float(scale)
        opacity = float(opacity)
        margin = int(margin)
        if not 0.02 <= scale <= (1.0 if motion else 0.9):
            raise ValueError("scale must be between 0.02 and %s" % ("1.0" if motion else "0.9"))
        if not 0 <= opacity <= 1:
            raise ValueError("opacity must be between 0 and 1")
        if not 0 <= margin <= 500:
            raise ValueError("margin must be between 0 and 500")
        position = str(position or "bottom-right").strip().lower()
        if position not in _OVERLAY_POSITIONS:
            raise ValueError("position must be one of: " + ", ".join(_OVERLAY_POSITIONS))
        width, _ = _video_size(src)
        logo_w = max(2, int(width * scale))
        logo_w -= logo_w % 2
        x_expr, y_expr = _OVERLAY_POSITIONS[position]
        x_expr, y_expr = x_expr.format(m=margin), y_expr.format(m=margin)
        stop = ":shortest=1" if motion else ""
        graph = (f"[1:v]scale={logo_w}:-1,format=rgba,"
                 f"colorchannelmixer=aa={opacity:.2f}[logo];"
                 f"[0:v][logo]overlay={x_expr}:{y_expr}:eof_action=repeat{stop}{window}[out]")
        loop = ["-stream_loop", "-1"] if motion else []
        out, err = _run([FFMPEG, "-hide_banner", "-loglevel", "error", "-n",
                         "-i", src] + loop + ["-i", logo, "-filter_complex", graph,
                         "-map", "[out]", "-map", "0:a?",
                         "-c:v", "libx264", "-preset", "medium", "-crf", "20",
                         "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", dst])
        return f"Error: {err}" if err else _done(src, dst)
    except Exception as exc:
        return f"Error: {exc}"


_SILENCE_RE = re.compile(r"silence_(start|end):\s*(-?\d+(?:\.\d+)?)")
_THRESHOLD_RE = re.compile(r"^-?\d+(?:\.\d+)?(?:dB)?$")


def _silence_keeps(src, threshold, min_silence, padding):
    """Speech ranges left after dropping silences, with `padding` seconds of
    silence kept on each side of every cut so words are not clipped."""
    _, log = _run([FFMPEG, "-hide_banner", "-nostats", "-i", src,
                   "-af", f"silencedetect=noise={threshold}:d={min_silence}",
                   "-f", "null", "-"], stderr=True)
    if log is None:
        raise ValueError("could not analyse the audio for silence")
    marks = [(m.group(1), float(m.group(2))) for m in _SILENCE_RE.finditer(log)]
    silences = []
    start = None
    for kind, value in marks:
        if kind == "start":
            start = value
        elif start is not None:
            silences.append((start, max(start, value)))
            start = None
    duration = _duration(src)
    keeps = []
    cursor = 0.0
    for begin, finish in silences:
        speech_end = min(duration, begin + padding) if duration else begin + padding
        next_start = max(cursor, finish - padding)
        if speech_end > cursor + 0.05:
            keeps.append((cursor, speech_end))
        cursor = max(cursor, next_start)
    if duration and duration > cursor + 0.05:
        keeps.append((cursor, duration))
    return keeps, len(silences)


@server.tool()
def silence_cut(input_path: str, output_path: str, threshold: str = "-35dB",
                min_silence: float = 0.8, padding: float = 0.25) -> str:
    """Remove dead air: drop silent stretches longer than min_silence seconds
    (lower threshold = only louder sound counts as speech) and join the
    remaining speech. padding keeps that many seconds around each cut."""
    try:
        src = _path(input_path, True)
        dst = _path(output_path, False)
        threshold = str(threshold or "-35dB").strip()
        if not _THRESHOLD_RE.match(threshold):
            raise ValueError("threshold must look like -35dB or -0.05")
        min_silence = float(min_silence)
        padding = float(padding)
        if not 0.1 <= min_silence <= 30:
            raise ValueError("min_silence must be between 0.1 and 30 seconds")
        if not 0 <= padding <= 3:
            raise ValueError("padding must be between 0 and 3 seconds")
        if not _has_audio(src):
            raise ValueError("this file has no audio track to analyse")
        keeps, found = _silence_keeps(src, threshold, min_silence, padding)
        if len(keeps) > 200:
            raise ValueError(f"{len(keeps)} cuts is too many; raise min_silence")
        if not found or len(keeps) == 1 and keeps[0][1] - keeps[0][0] >= _duration(src) - 0.05:
            shutil.copyfile(src, dst)
            return f"No silence longer than {min_silence}s found; copied unchanged. {_done(src, dst)}"
        parts, feeds = [], []
        for index, (begin, finish) in enumerate(keeps):
            parts.append(f"[0:v]trim=start={begin:.3f}:end={finish:.3f},"
                         f"setpts=PTS-STARTPTS[v{index}]")
            parts.append(f"[0:a]atrim=start={begin:.3f}:end={finish:.3f},"
                         f"asetpts=PTS-STARTPTS[a{index}]")
            feeds.append(f"[v{index}][a{index}]")
        parts.append(f"{''.join(feeds)}concat=n={len(keeps)}:v=1:a=1[v][a]")
        out, err = _run([FFMPEG, "-hide_banner", "-loglevel", "error", "-n", "-i", src,
                         "-filter_complex", ";".join(parts), "-map", "[v]", "-map", "[a]",
                         "-c:v", "libx264", "-preset", "medium", "-crf", "20",
                         "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", dst])
        if err:
            return f"Error: {err}"
        removed = _duration(src) - _duration(dst)
        gap = "gap" if found == 1 else "gaps"
        return (f"Removed {removed:.1f}s of silence in {found} {gap} "
                f"({len(keeps)} keep ranges). {_done(src, dst)}")
    except Exception as exc:
        return f"Error: {exc}"


def _loudnorm_measure(src, lufs=-14.0, true_peak=-1.5):
    """Measure decoded audio, including oversampled true peak, without video."""
    out, log = _run([FFMPEG, "-hide_banner", "-nostats", "-loglevel", "info",
                     "-xerror", "-i", src, "-map", "0:a:0", "-vn", "-sn", "-dn",
                     "-af", f"loudnorm=I={lufs:g}:TP={true_peak:g}:LRA=11:print_format=json",
                     "-f", "null", "-"], stderr=True)
    if out is None:
        raise ValueError(f"loudness analysis failed: {log}")
    match = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", log or "", re.S)
    if not match:
        raise ValueError("loudness analysis returned no measurements")
    return json.loads(match.group(0))


def _loudnorm_filter(src, lufs, true_peak=-1.5):
    """Measured second pass with target-relative AAC headroom; silence stays silent."""
    base = f"loudnorm=I={lufs:g}:TP={true_peak:g}:LRA=11"
    data = _loudnorm_measure(src, lufs, true_peak)
    peak = float(data["input_tp"])
    if peak == -math.inf:
        return "anull"  # Digital silence has no finite normalisation gain.
    if not math.isfinite(peak):
        raise ValueError("input true-peak measurement is not finite")
    fields = ("input_i", "input_tp", "input_lra", "input_thresh", "target_offset")
    if all(math.isfinite(float(data[key])) for key in fields):
        base += ((":measured_I={input_i}:measured_TP={input_tp}"
                  ":measured_LRA={input_lra}:measured_thresh={input_thresh}"
                  ":offset={target_offset}").format(**data) + ":linear=true")
    else:
        base = "anull"  # Ungated/very short audio: limit peaks, never apply infinite gain.
    limit = 10 ** ((true_peak - 1.0) / 20.0)
    return base + f",alimiter=limit={limit:.9f}:level=false"


def _verify_output_peak(dst, true_peak):
    """Only call after this invocation's successful -n encode to a new dst.
    Verify decoded AAC; at most two audio-only corrections, video copied."""
    original = os.stat(dst)
    if not original.st_size:
        raise ValueError("cannot measure an empty output")
    current = dst
    # Same filesystem for replacement; never re-encode directly over dst or src.
    with tempfile.TemporaryDirectory(prefix="jarvis_peak_", dir=os.path.dirname(dst)) as work:
        for attempt in range(3):
            peak = float(_loudnorm_measure(current)["input_tp"])
            if not math.isfinite(peak) and peak != -math.inf:
                raise ValueError("decoded true-peak measurement is not finite")
            if peak <= true_peak:  # -inf is valid for digital silence.
                if current != dst:
                    now = os.stat(dst)
                    if (not os.path.samestat(original, now) or
                            (original.st_size, original.st_mtime_ns) !=
                            (now.st_size, now.st_mtime_ns)):
                        raise ValueError("output changed during verification; refusing to replace")
                    os.replace(current, dst)
                return peak
            if attempt == 2:
                raise ValueError(f"decoded true peak {peak:.2f} dBTP still exceeds "
                                 f"{true_peak:g} dBTP after two corrections")
            corrected = os.path.join(work, f"corrected{attempt}{os.path.splitext(dst)[1]}")
            out, err = _run([FFMPEG, "-hide_banner", "-loglevel", "error", "-n",
                             "-i", current, "-map", "0", "-c", "copy", "-c:a", "aac",
                             "-af", f"volume={true_peak - peak - 0.5:.6f}dB", "-ar", "48000",
                             "-b:a", "192k", "-movflags", "+faststart", corrected])
            if out is None:
                raise ValueError(f"true-peak correction failed: {err}")
            current = corrected


@server.tool()
def normalize_loudness(input_path: str, output_path: str, lufs: float = -14.0,
                       true_peak: float = -1.5) -> str:
    """Two-pass EBU R128 loudness normalisation with the video stream copied.
    lufs -14 suits YouTube and most platforms, -23 suits broadcast."""
    try:
        src = _path(input_path, True)
        dst = _path(output_path, False)
        lufs = float(lufs)
        true_peak = float(true_peak)
        if not math.isfinite(lufs) or not -40 <= lufs <= -5:
            raise ValueError("lufs must be finite and between -40 and -5")
        if not math.isfinite(true_peak) or not -9 <= true_peak <= 0:
            raise ValueError("true_peak must be finite and between -9 and 0")
        if not _has_audio(src):
            raise ValueError("this file has no audio track to normalise")
        audio_filter = _loudnorm_filter(src, lufs, true_peak)
        out, err = _run([FFMPEG, "-hide_banner", "-loglevel", "error", "-n", "-i", src,
                         "-map", "0:v?", "-map", "0:a:0", "-c:v", "copy",
                         "-af", audio_filter, "-ar", "48000",
                         "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", dst])
        if err:
            return f"Error: {err}"
        peak = _verify_output_peak(dst, true_peak)
        mode = "two-pass" if "linear=true" in audio_filter else "peak-limit only"
        note = ("Silent audio preserved" if peak == -math.inf else
                f"Loudness target {lufs:g} LUFS ({mode}); decoded true peak {peak:.2f} dBTP")
        return f"{note}. {_done(src, dst)}"
    except Exception as exc:
        return f"Error: {exc}"


_EXPORT_PRESETS = {
    "youtube1080": (1920, 1080, "pad", "12M", -14.0),
    "youtube4k": (3840, 2160, "pad", "45M", -14.0),
    "shorts": (1080, 1920, "crop", "10M", -14.0),
    "reel": (1080, 1920, "crop", "10M", -14.0),
    "square": (1080, 1080, "crop", "8M", -14.0),
    "whatsapp": (1280, 720, "pad", "3M", -16.0),
    "archive": (0, 0, "pad", "18M", -14.0),
}

_XFADE_TYPES = {"fade", "fadeblack", "fadewhite", "dissolve", "pixelize",
                "wipeleft", "wiperight", "wipeup", "wipedown",
                "slideleft", "slideright", "slideup", "slidedown",
                "circleopen", "circleclose", "radial", "smoothleft", "smoothright"}


def _double_bitrate(value):
    number, unit = value[:-1], value[-1]
    return f"{float(number) * 2:g}{unit}"


@server.tool()
def preview_video(input_path: str, output_path: str, width: int = 960) -> str:
    """Fast, low-resolution draft of an edit to check cuts, captions and timing
    before paying for a full render. Half-size and crf 30."""
    try:
        src = _path(input_path, True)
        dst = _path(output_path, False)
        width = max(320, min(int(width), 1920))
        out, err = _run([FFMPEG, "-hide_banner", "-loglevel", "error", "-n", "-i", src,
                         "-vf", f"scale={width}:-2,setsar=1",
                         "-c:v", "libx264", "-preset", "veryfast", "-crf", "30",
                         "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart", dst])
        return f"Error: {err}" if err else "Draft (fast, low quality). " + _done(src, dst)
    except Exception as exc:
        return f"Error: {exc}"


@server.tool()
def export_video(input_path: str, output_path: str, platform: str = "youtube1080",
                 fit: str = "", crf: int = 0) -> str:
    """Encode a finished edit for one platform: youtube1080, youtube4k, shorts,
    reel, square, whatsapp or archive. fit pad letterboxes, crop fills the frame.
    crf above 0 switches from a bitrate target to constant quality."""
    try:
        src = _path(input_path, True)
        dst = _path(output_path, False)
        aliases = {"youtube": "youtube1080", "yt": "youtube1080", "1080p": "youtube1080",
                   "4k": "youtube4k", "tiktok": "shorts", "instagram": "reel",
                   "insta": "reel", "vertical": "shorts"}
        key = str(platform or "youtube1080").strip().lower()
        key = aliases.get(key, key)
        if key not in _EXPORT_PRESETS:
            raise ValueError("platform must be one of: " + ", ".join(_EXPORT_PRESETS))
        width, height, preset_fit, bitrate, lufs = _EXPORT_PRESETS[key]
        fit = str(fit or preset_fit).strip().lower()
        if fit not in ("pad", "crop"):
            raise ValueError("fit must be pad or crop")
        crf = max(0, min(int(crf or 0), 51))
        filters = []
        if width:
            grow = "increase" if fit == "crop" else "decrease"
            filters.append(f"scale={width}:{height}:force_original_aspect_ratio={grow}")
            filters.append(f"crop={width}:{height}" if fit == "crop"
                           else f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2")
            filters.append("setsar=1")
        args = [FFMPEG, "-hide_banner", "-loglevel", "error", "-n", "-i", src]
        if filters:
            args += ["-vf", ",".join(filters)]
        args += ["-c:v", "libx264", "-preset", "medium", "-pix_fmt", "yuv420p"]
        if crf:
            args += ["-crf", str(crf)]
        else:
            args += ["-b:v", bitrate, "-maxrate", bitrate,
                     "-bufsize", _double_bitrate(bitrate)]
        has_audio = _has_audio(src)
        if has_audio:
            args += ["-af", _loudnorm_filter(src, lufs),
                     "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2"]
        args += ["-movflags", "+faststart", dst]
        out, err = _run(args)
        if err:
            return f"Error: {err}"
        peak_note = ""
        if has_audio:
            peak = _verify_output_peak(dst, -1.5)
            peak_note = (" Silent audio preserved." if peak == -math.inf else
                         f" Decoded true peak {peak:.2f} dBTP.")
        quality = f"crf {crf}" if crf else bitrate
        size = f"{os.path.getsize(dst) / 1e6:.1f} MB"
        return (f"Exported {key} ({width}x{height}, {quality}, {size}) from "
                f"{os.path.basename(src)}.{peak_note}")
    except Exception as exc:
        return f"Error: {exc}"


@server.tool()
def transition_videos(input_paths: list[str], output_path: str,
                      transition: str = "fade", duration: float = 0.6) -> str:
    """Join 2-10 clips with a real cross-fade instead of a hard cut
    (xfade + acrossfade). Every clip must have audio and be longer than duration."""
    try:
        if not isinstance(input_paths, list) or not 2 <= len(input_paths) <= 10:
            raise ValueError("input_paths must be a list of 2 to 10 clips")
        clips = [_path(p, True) for p in input_paths]
        dst = _path(output_path, False)
        transition = str(transition or "fade").strip().lower()
        if transition not in _XFADE_TYPES:
            raise ValueError("transition must be one of: " + ", ".join(sorted(_XFADE_TYPES)))
        duration = float(duration)
        if not 0.1 <= duration <= 3:
            raise ValueError("duration must be between 0.1 and 3 seconds")
        durations = [_duration(clip) for clip in clips]
        short = [os.path.basename(c) for c, d in zip(clips, durations) if d <= duration + 0.05]
        if short:
            raise ValueError(f"these clips are shorter than the transition: {short}")
        if not all(_has_audio(clip) for clip in clips):
            raise ValueError("every clip needs an audio track for a cross-fade")
        width, height = _video_size(clips[0])
        width, height = width - width % 2, height - height % 2
        fps = _fps(clips[0])
        chains, chain_v, chain_a = [], "[v0]", "[a0]"
        for i, clip in enumerate(clips):
            chains.append(
                f"[{i}:v]scale={width}:{height}:force_original_aspect_ratio=decrease,"
                f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps={fps:.3f},"
                f"format=yuv420p[v{i}];"
                f"[{i}:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,"
                f"asetpts=PTS-STARTPTS[a{i}]")
        for i in range(1, len(clips)):
            offset = sum(durations[:i]) - i * duration
            chains.append(f"{chain_v}[v{i}]xfade=transition={transition}:"
                          f"duration={duration:g}:offset={max(offset, 0):.3f}[xv{i}]")
            chains.append(f"{chain_a}[a{i}]acrossfade=d={duration:g}:c1=tri:c2=tri[xa{i}]")
            chain_v, chain_a = f"[xv{i}]", f"[xa{i}]"
        graph = ";".join(chains)
        args = [FFMPEG, "-hide_banner", "-loglevel", "error", "-n"]
        for clip in clips:
            args += ["-i", clip]
        args += ["-filter_complex", graph, "-map", chain_v, "-map", chain_a,
                 "-c:v", "libx264", "-preset", "medium", "-crf", "20",
                 "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", dst]
        out, err = _run(args)
        if err:
            return f"Error: {err}"
        return f"Faded {len(clips)} clips ({transition}, {duration:g}s). " + _done(clips[0], dst)
    except Exception as exc:
        return f"Error: {exc}"


@server.tool()
def stabilize_video(input_path: str, output_path: str, shakiness: int = 5,
                    smoothing: int = 10) -> str:
    """Smooth handheld shake with a two-pass vidstab analysis (slower, but keeps
    the whole frame). shakiness 1-10, smoothing 1-30 frames."""
    try:
        src = _path(input_path, True)
        dst = _path(output_path, False)
        shakiness = max(1, min(int(shakiness), 10))
        smoothing = max(1, min(int(smoothing), 30))
        work = tempfile.mkdtemp(prefix="jarvis_stab_")
        try:
            # vidstab writes the analysis file through a plain path option, so a
            # relative name with cwd=work avoids the drive-colon escaping problem.
            _, err = _run([FFMPEG, "-hide_banner", "-loglevel", "error", "-i", src,
                           "-vf", f"vidstabdetect=shakiness={shakiness}:accuracy=15:"
                                  f"result=transform.trf", "-f", "null", "-"], cwd=work)
            if err:
                if "No such filter" in err or "libvidstab" in err:
                    return ("Error: this ffmpeg build has no vidstab; install a build "
                            "with --enable-libvidstab.")
                return f"Error: {err}"
            out, err = _run([FFMPEG, "-hide_banner", "-loglevel", "error", "-n", "-i", src,
                             "-vf", f"vidstabtransform=input=transform.trf:"
                                    f"smoothing={smoothing}:zoom=0:optzoom=1,"
                                    f"unsharp=5:5:0.6:3:3:0.0",
                             "-c:v", "libx264", "-preset", "medium", "-crf", "20",
                             "-c:a", "copy", "-movflags", "+faststart", dst], cwd=work)
            return f"Error: {err}" if err else "Stabilised. " + _done(src, dst)
        finally:
            shutil.rmtree(work, ignore_errors=True)
    except Exception as exc:
        return f"Error: {exc}"


@server.tool()
def apply_lut(input_path: str, output_path: str, lut_path: str,
              strength: float = 1.0) -> str:
    """Apply a .cube 3D LUT (the standard colour-look file) at 0-1 strength."""
    try:
        src = _path(input_path, True)
        dst = _path(output_path, False)
        lut = _path(lut_path, True)
        if not lut.lower().endswith(".cube"):
            raise ValueError("lut_path must be a .cube file")
        strength = float(strength)
        if not 0 < strength <= 1:
            raise ValueError("strength must be between 0 and 1")
        grade = f"lut3d=file='{_filter_path(lut)}':interp=tetrahedral"
        if strength < 1:
            graph = (f"[0:v]split[orig][pre];[pre]{grade}[graded];"
                     f"[orig][graded]blend=all_mode=normal:all_opacity={strength:.2f}[out]")
            args = [FFMPEG, "-hide_banner", "-loglevel", "error", "-n", "-i", src,
                    "-filter_complex", graph, "-map", "[out]", "-map", "0:a?"]
        else:
            args = [FFMPEG, "-hide_banner", "-loglevel", "error", "-n", "-i", src,
                    "-vf", grade]
        args += ["-c:v", "libx264", "-preset", "medium", "-crf", "20",
                 "-c:a", "copy", "-movflags", "+faststart", dst]
        out, err = _run(args)
        return f"Error: {err}" if err else f"LUT at {strength:g}. " + _done(src, dst)
    except Exception as exc:
        return f"Error: {exc}"


@server.tool()
def freeze_frame(input_path: str, output_path: str, at: str = "",
                 duration: float = 2.0) -> str:
    """Hold the frame at 'at' seconds for 'duration' seconds, then continue.
    The clip gets that much longer; audio keeps playing after the pause."""
    try:
        src = _path(input_path, True)
        dst = _path(output_path, False)
        total = _duration(src)
        moment = _seconds(at, "at")
        duration = float(duration)
        if not 0.5 <= duration <= 10:
            raise ValueError("duration must be between 0.5 and 10 seconds")
        if not 0 < moment < total - 0.1:
            raise ValueError(f"at must be between 0 and {total:.2f}s")
        graph = (f"[0:v]trim=start=0:end={moment:.3f},setpts=PTS-STARTPTS,"
                 f"tpad=stop_mode=clone:stop_duration={duration:g}[v0]")
        labels = "[v0]"
        if _has_audio(src):
            graph += (f";[0:a]atrim=start=0:end={moment:.3f},asetpts=PTS-STARTPTS,"
                      f"apad=pad_dur={duration:g}[a0];"
                      f"[0:v]trim=start={moment:.3f},setpts=PTS-STARTPTS[v1];"
                      f"[0:a]atrim=start={moment:.3f},asetpts=PTS-STARTPTS[a1]")
            labels = "[v0][a0][v1][a1]"
            graph += f";{labels}concat=n=2:v=1:a=1[outv][outa]"
            maps = ["-map", "[outv]", "-map", "[outa]"]
        else:
            graph += (f";[0:v]trim=start={moment:.3f},setpts=PTS-STARTPTS[v1];"
                      f"[v0][v1]concat=n=2:v=1:a=0[outv]")
            maps = ["-map", "[outv]"]
        args = ([FFMPEG, "-hide_banner", "-loglevel", "error", "-n", "-i", src,
                 "-filter_complex", graph] + maps +
                ["-c:v", "libx264", "-preset", "medium", "-crf", "20",
                 "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", dst])
        out, err = _run(args)
        return f"Error: {err}" if err else f"Froze at {moment:g}s for {duration:g}s. " + _done(src, dst)
    except Exception as exc:
        return f"Error: {exc}"


@server.tool()
def speed_ramp(input_path: str, output_path: str, sections_json: str) -> str:
    """Change speed in parts of one clip: sections_json is a list like
    [{"start":0,"end":2,"speed":2.0},{"start":2,"end":4,"speed":0.5}].
    Untouched spans stay at 1x; speed 0.25-4; audio pitch is preserved."""
    try:
        src = _path(input_path, True)
        dst = _path(output_path, False)
        total = _duration(src)
        sections = json.loads(sections_json) if isinstance(sections_json, str) else sections_json
        if not isinstance(sections, list) or not 1 <= len(sections) <= 12:
            raise ValueError("sections_json must be a list of 1 to 12 sections")
        marks = []
        for item in sections:
            if not isinstance(item, dict):
                raise ValueError("each section must be an object")
            start = float(item.get("start", 0))
            end = float(item.get("end", 0))
            speed = float(item.get("speed", 1))
            if not 0 <= start < end <= total + 0.01:
                raise ValueError(f"bad section range {start}-{end} for a {total:.2f}s clip")
            if not 0.25 <= speed <= 4:
                raise ValueError("speed must be between 0.25 and 4")
            marks.append((start, end, speed))
        marks.sort()
        for (a_start, a_end, _), (b_start, _, _) in zip(marks, marks[1:]):
            if b_start < a_end - 0.001:
                raise ValueError(f"sections overlap at {b_start:.2f}s")
        spans, cursor = [], 0.0
        for start, end, speed in marks:
            if start > cursor + 0.001:
                spans.append((cursor, start, 1.0))
            spans.append((start, end, speed))
            cursor = end
        if cursor < total - 0.001:
            spans.append((cursor, total, 1.0))
        has_audio = _has_audio(src)
        chains, labels = [], []
        for i, (start, end, speed) in enumerate(spans):
            chains.append(f"[0:v]trim=start={start:.3f}:end={end:.3f},"
                          f"setpts=(PTS-STARTPTS)/{speed:.4f}[v{i}]")
            labels.append(f"[v{i}]")
            if has_audio:
                chains.append(f"[0:a]atrim=start={start:.3f}:end={end:.3f},"
                              f"asetpts=PTS-STARTPTS,{_atempo_chain(speed)}[a{i}]")
                labels.append(f"[a{i}]")
        count = len(spans)
        graph = ";".join(chains) + ";" + "".join(labels) + \
            f"concat=n={count}:v=1:a={1 if has_audio else 0}[outv]" + ("[outa]" if has_audio else "")
        maps = ["-map", "[outv]"] + (["-map", "[outa]"] if has_audio else [])
        args = ([FFMPEG, "-hide_banner", "-loglevel", "error", "-n", "-i", src,
                 "-filter_complex", graph] + maps +
                ["-c:v", "libx264", "-preset", "medium", "-crf", "20",
                 "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", dst])
        out, err = _run(args)
        return f"Error: {err}" if err else f"Ramped {len(spans)} spans. " + _done(src, dst)
    except Exception as exc:
        return f"Error: {exc}"


@server.tool()
def stack_videos(input_paths: list[str], output_path: str, layout: str = "hstack") -> str:
    """Put 2-4 clips side by side in one frame: hstack, vstack or grid (four
    cells). The audio of the first clip is kept; the rest are muted."""
    try:
        if not isinstance(input_paths, list) or not 2 <= len(input_paths) <= 4:
            raise ValueError("input_paths must be a list of 2 to 4 clips")
        clips = [_path(p, True) for p in input_paths]
        dst = _path(output_path, False)
        layout = str(layout or "hstack").strip().lower()
        if layout not in ("hstack", "vstack", "grid"):
            raise ValueError("layout must be hstack, vstack or grid")
        if layout == "grid" and len(clips) != 4:
            raise ValueError("grid needs exactly 4 clips")
        width, height = _video_size(clips[0])
        width, height = width - width % 2, height - height % 2
        fps = _fps(clips[0])
        if layout == "hstack":
            cell = (width // len(clips), height)
            positions = None
        elif layout == "vstack":
            cell = (width, height // len(clips))
            positions = None
        else:
            cell = (width // 2, height // 2)
            positions = [(0, 0), (1, 0), (0, 1), (1, 1)]
        cw, ch = cell[0] - cell[0] % 2, cell[1] - cell[1] % 2
        chains, labels = [], []
        for i, clip in enumerate(clips):
            chains.append(f"[{i}:v]scale={cw}:{ch}:force_original_aspect_ratio=decrease,"
                          f"pad={cw}:{ch}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps={fps:.3f},"
                          f"format=yuv420p[v{i}]")
            labels.append(f"[v{i}]")
        if layout == "grid":
            graph = (";".join(chains) + ";" + "".join(labels)
                     + f"xstack=inputs=4:layout=0_0|{cw}_0|0_{ch}|{cw}_{ch}[outv]")
        else:
            graph = (";".join(chains) + ";" + "".join(labels)
                     + f"{layout}=inputs={len(clips)}[outv]")
        args = [FFMPEG, "-hide_banner", "-loglevel", "error", "-n"]
        for clip in clips:
            args += ["-i", clip]
        args += ["-filter_complex", graph, "-map", "[outv]", "-map", "0:a?"]
        if _has_audio(clips[0]):
            args += ["-c:a", "aac", "-b:a", "160k"]
        args += ["-c:v", "libx264", "-preset", "medium", "-crf", "20",
                 "-movflags", "+faststart", dst]
        out, err = _run(args)
        return f"Error: {err}" if err else f"Stacked {len(clips)} clips ({layout}). " + _done(clips[0], dst)
    except Exception as exc:
        return f"Error: {exc}"


_PIPELINE_STEPS = {
    "trim": trim_video,
    "convert": convert_video,
    "color_grade": color_grade,
    "add_text": add_text,
    "text_anim": add_text,
    "speed": change_speed,
    "subtitles": burn_subtitles,
    "auto_captions": auto_captions,
    "vertical": vertical_video,
    "autocrop": autocrop_video,
    "delogo": delogo,
    "overlay": overlay_image,
    "add_audio": add_audio,
    "add_sfx": add_sfx,
    "silence_cut": silence_cut,
    "loudnorm": normalize_loudness,
    "stabilize": stabilize_video,
    "lut": apply_lut,
    "freeze": freeze_frame,
    "ramp": speed_ramp,
    "preview": preview_video,
    "export": export_video,
    "extract_audio": extract_audio,
    "extract_frame": extract_frame,
}

_TERMINAL_STEPS = {"extract_audio", "extract_frame"}


@server.tool()
def pipeline(input_path: str, output_path: str, steps_json: str) -> str:
    """Run several edits in one call, each step feeding the next.
    steps_json is a list such as
    [{"op":"trim","start":"3","end":"9"}, {"op":"vertical","mode":"crop"},
     {"op":"auto_captions","language":"ml"}].
    Allowed ops: trim, convert, color_grade, add_text, speed, subtitles,
    auto_captions, vertical, delogo, overlay, add_audio, add_sfx, plus
    extract_audio/extract_frame as the last step only. Intermediates stay in a
    temp folder and are deleted; only output_path is kept."""
    try:
        src = _path(input_path, True)
        dst = _path(output_path, False)
        steps = json.loads(steps_json) if isinstance(steps_json, str) else steps_json
        if not isinstance(steps, list) or not 1 <= len(steps) <= 12:
            raise ValueError("steps_json must be a list of 1 to 12 steps")
        work = tempfile.mkdtemp(prefix="jarvis_pipeline_")
        try:
            current = src
            for index, step in enumerate(steps, 1):
                if not isinstance(step, dict):
                    raise ValueError(f"step {index} must be an object")
                spec = dict(step)
                op = str(spec.pop("op", "")).strip().lower()
                fn = _PIPELINE_STEPS.get(op)
                if fn is None:
                    raise ValueError(f"step {index}: unknown op '{op}', allowed: "
                                     + ", ".join(_PIPELINE_STEPS))
                if op in _TERMINAL_STEPS and index != len(steps):
                    raise ValueError(f"step {index}: {op} must be the last step")
                spec.pop("input_path", None)
                spec.pop("output_path", None)
                target = dst if index == len(steps) else os.path.join(
                    work, f"step{index}.{'mp3' if op == 'extract_audio' else 'mp4'}")
                result = fn(input_path=current, output_path=target, **spec)
                if not isinstance(result, str) or result.startswith("Error"):
                    return f"Error: step {index} ({op}) failed: {result}"
                if not os.path.isfile(target) or os.path.getsize(target) == 0:
                    return f"Error: step {index} ({op}) produced no nonempty output: {target}"
                current = target
            return f"Pipeline finished: {len(steps)} steps. {_done(src, dst)}"
        finally:
            shutil.rmtree(work, ignore_errors=True)
    except Exception as exc:
        return f"Error: {exc}"


if __name__ == "__main__":
    server.run()
