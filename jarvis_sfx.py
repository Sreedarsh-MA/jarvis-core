"""Sound effects search and download from the Openverse audio API."""
import os
import re
from urllib.parse import urlparse

import requests

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SFX_DIR = os.path.join(os.path.expanduser("~"), "Videos", "JARVIS_SFX")
MUSIC_DIR = os.path.join(os.path.expanduser("~"), "Videos", "JARVIS_MUSIC")
API_URL = "https://api.openverse.org/v1/audio/"
HEADERS = {"Accept": "application/json", "User-Agent": "JARVIS"}
MAX_BYTES = 30 * 1024 * 1024
AUDIO_EXT = {"mp3", "wav", "ogg", "oga", "flac", "m4a", "aac", "opus", "wma"}
_MIME_EXT = {"audio/mpeg": "mp3", "audio/mp3": "mp3", "audio/wav": "wav",
             "audio/x-wav": "wav", "audio/ogg": "ogg", "audio/flac": "flac",
             "audio/x-flac": "flac", "audio/mp4": "m4a", "audio/aac": "aac"}


def _safe_name(title, ext):
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", str(title or "")).strip("._-")[:60] or "sfx"
    return f"{stem}.{ext}"


def _unique_path(folder, name):
    path = os.path.join(folder, name)
    stem, ext = os.path.splitext(name)
    n = 2
    while os.path.exists(path):
        path = os.path.join(folder, f"{stem}-{n}{ext}")
        n += 1
    return path


def _format_time(ms):
    try:
        seconds = float(ms) / 1000.0
    except (TypeError, ValueError):
        return "?"
    return f"{seconds:.1f}s" if seconds < 60 else f"{int(seconds // 60)}:{seconds % 60:04.1f}"


def _result(item):
    title = (item.get("title") or "Untitled").strip()
    creator = (item.get("creator") or "unknown").strip()
    license_name = f"{item.get('license', '?')} {item.get('license_version') or ''}".strip().upper()
    return title, creator, license_name


def _api(params):
    """One Openverse audio query. Returns (json, error)."""
    try:
        response = requests.get(API_URL, headers=HEADERS, timeout=20, params=params)
    except Exception as exc:
        return None, f"Openverse search error: {exc}"
    if response.status_code == 429:
        return None, "Openverse rate limit reached (20/min or 200/day anonymous). Wait a minute and retry."
    if response.status_code != 200:
        return None, f"Openverse search error: HTTP {response.status_code}."
    try:
        return response.json(), None
    except ValueError:
        return None, "Openverse search error: response was not JSON."


def _download(item, folder=None):
    url = item.get("url") or item.get("preview_url") or ""
    parsed = urlparse(url)
    if parsed.scheme != "https":
        return None, "Error: Openverse returned a non-HTTPS audio URL."

    filetype = str(item.get("filetype") or "").strip().lower()
    ext = filetype if filetype in AUDIO_EXT else os.path.splitext(parsed.path)[1].lstrip(".").lower()
    if ext not in AUDIO_EXT:
        ext = "mp3"

    folder = folder or SFX_DIR
    os.makedirs(folder, exist_ok=True)
    path = _unique_path(folder, _safe_name(item.get("title"), ext))
    size = 0
    try:
        with requests.get(url, headers={"User-Agent": "JARVIS"}, stream=True,
                          timeout=(10, 45)) as response:
            response.raise_for_status()
            mime = (response.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            if mime and mime not in _MIME_EXT and not mime.startswith(("audio/", "application/octet-stream", "binary/octet-stream")):
                return None, f"Error: expected audio but the server sent {mime}."
            with open(path, "wb") as f:
                for chunk in response.iter_content(chunk_size=65536):
                    size += len(chunk)
                    if size > MAX_BYTES:
                        raise ValueError("file is larger than 30 MB")
                    f.write(chunk)
    except Exception as exc:
        try:
            os.remove(path)
        except OSError:
            pass
        return None, f"Error downloading sound effect: {exc}"

    title, creator, license_name = _result(item)
    try:
        with open(os.path.join(folder, "credits.txt"), "a", encoding="utf-8") as f:
            f.write(f"{title} | {creator} | {license_name} | {item.get('url') or ''} | "
                    f"{item.get('attribution') or ''}\n")
    except OSError:
        pass
    amount = f"{size / 1e6:.1f} MB" if size >= 1e6 else f"{size / 1e3:.0f} KB"
    return path, f"Downloaded: {path} ({amount})"


def sfx_search(query, max_results=5, download=0, license=""):
    """Search free-licensed sound effects and music on Openverse. download=N
    (1-based result) saves result N into Videos/JARVIS_SFX with attribution.
    license filters results: cc0, by, by-sa, by-nc, by-nc-sa, by-nc-nd, by-nd."""
    q = str(query or "").strip()
    if not q:
        return "Error: search query is required."
    try:
        max_results = max(1, min(10, int(max_results)))
    except (TypeError, ValueError):
        max_results = 5
    try:
        download = max(0, min(max_results, int(download or 0)))
    except (TypeError, ValueError):
        download = 0
    license = str(license or "").strip().lower()
    if license not in ("", "cc0", "by", "by-sa", "by-nc", "by-nd", "by-nc-sa", "by-nc-nd"):
        return "Error: license must be cc0, by, by-sa, by-nc, by-nc-sa, by-nc-nd, by-nd, or empty."

    params = {"q": q, "page_size": max_results, "format": "json"}
    if license:
        params["license"] = license
    data, error = _api(params)
    if error:
        return error
    items = data.get("results") or []
    if not items:
        return f"No Openverse sound effects matched '{q}'."

    scope = f" [{license}]" if license else ""
    lines = [f"Openverse audio for '{q}'{scope} ({len(items)} of {data.get('result_count', len(items))}):"]
    for position, item in enumerate(items, 1):
        title, creator, license_name = _result(item)
        lines.append(f"{position}. {title} - {creator} | {license_name} | "
                     f"{_format_time(item.get('duration'))} | {item.get('filetype') or '?'}")
        lines.append(f"   {item.get('url') or item.get('preview_url') or 'no file URL'}")

    if download:
        target = items[download - 1]
        path, message = _download(target)
        lines.append(message)
        if path:
            title, creator, license_name = _result(target)
            lines.append(f"Credit: \"{title}\" by {creator} ({license_name}) - "
                         f"{(target.get('attribution') or '').strip()}")
            lines.append(f"Next: video_edit operation add_sfx with effects_json "
                         f'[{{"path":"{path.replace(chr(92), "/")}","time":"2.0","volume":0.8}}].')
    else:
        lines.append("Add download=N to save result N into Videos/JARVIS_SFX.")
    return "\n".join(lines)


def _track_seconds(item):
    try:
        return float(item.get("duration") or 0) / 1000.0
    except (TypeError, ValueError):
        return 0.0


def _reusable(item):
    """A background track must allow commercial use and syncing to video."""
    name = str(item.get("license") or "").strip().lower()
    return bool(name) and "-nc" not in name and "-nd" not in name


def music_for_theme(theme, max_results=8, min_seconds=0):
    """Find background-music tracks for a video theme. Returns (items, error).
    Only licences that allow commercial use and syncing are kept (-nc and -nd are
    dropped), and tracks at least min_seconds long come first."""
    q = str(theme or "").strip()
    if not q:
        return [], "Error: a music theme is required, e.g. 'lofi chill' or 'cinematic epic'."
    try:
        max_results = max(1, min(10, int(max_results)))
    except (TypeError, ValueError):
        max_results = 8
    try:
        need = max(0.0, float(min_seconds or 0))
    except (TypeError, ValueError):
        need = 0.0
    items = []
    for extra in ({"license_type": "commercial"}, {"license": "by"}, {"license": "by-sa"}):
        params = {"q": q, "page_size": max_results, "format": "json", "category": "music"}
        params.update(extra)
        data, error = _api(params)
        if error:
            return [], error
        items = [item for item in (data.get("results") or []) if _reusable(item)]
        if items:
            break
    if not items:
        hint = q.split()[0] if len(q.split()) > 1 else "ambient"
        return [], (f"No reusably licensed music matched '{q}'. "
                    f"Try a broader theme like '{hint}'.")
    items.sort(key=lambda item: (_track_seconds(item) >= need, _track_seconds(item)),
               reverse=True)
    return items, None


def download_music(item):
    """Save one music_for_theme result into Videos/JARVIS_MUSIC with a credits line."""
    return _download(item, MUSIC_DIR)


def describe_track(item):
    """One display line: title, creator, licence, length, URL."""
    title, creator, license_name = _result(item)
    return (f"{title} by {creator} ({license_name}) | {_format_time(item.get('duration'))} | "
            f"{item.get('url') or item.get('preview_url') or 'no file URL'}")
