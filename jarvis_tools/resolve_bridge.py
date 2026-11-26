"""JARVIS bridge for DaVinci Resolve.

resolve_edit("install") copies this file into Resolve's Fusion Scripts/Utility
folder and writes jarvis_bridge.json next to it. Launch it once per Resolve
session from Workspace > Scripts > Utility > jarvis_bridge; it then serves
token-checked, allowlisted operations on 127.0.0.1 so JARVIS can drive the
project that is already open in Resolve.
"""

import hmac
import json
import os
import traceback
from http.server import BaseHTTPRequestHandler, HTTPServer

try:
    CONFIG_PATH
except NameError:  # running from the repo instead of the installed copy
    CONFIG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "jarvis_bridge.json")

TOKEN = ""
LOG_PATH = os.path.join(os.path.dirname(CONFIG_PATH), "jarvis_bridge.log")


def _log(message):
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as handle:
            handle.write(message + "\n")
    except Exception:
        pass


def _resolve():
    app = globals().get("resolve")
    if app is None:
        raise RuntimeError("Resolve scripting object is not available; launch this from Workspace > Scripts")
    return app


def _project():
    project = _resolve().GetProjectManager().GetCurrentProject()
    if project is None:
        raise RuntimeError("no project is open in Resolve")
    return project


def op_status(args):
    app = _resolve()
    project = app.GetProjectManager().GetCurrentProject()
    status = {
        "product": app.GetProductName(),
        "version": app.GetVersionString(),
        "page": app.GetCurrentPage(),
        "project": None,
        "timelines": 0,
        "current_timeline": None,
        "media_pool_clips": 0,
    }
    if project is not None:
        timeline = project.GetCurrentTimeline()
        status.update({
            "project": project.GetName(),
            "timelines": project.GetTimelineCount(),
            "current_timeline": timeline.GetName() if timeline else None,
            "media_pool_clips": len(project.GetMediaPool().GetRootFolder().GetClipList()),
        })
    return status


def op_import(args):
    paths = [os.path.abspath(os.path.expanduser(str(p)))
             for p in args.get("paths", []) if str(p).strip()]
    if not paths:
        raise ValueError("paths must list at least one media file")
    missing = [p for p in paths if not os.path.isfile(p)]
    if missing:
        raise ValueError("file not found: " + ", ".join(missing))
    items = None
    errors = []
    pool = _project().GetMediaPool()
    if pool is None:
        raise RuntimeError("Resolve returned no media pool for the current project")
    for method in ("ImportMedia", "AddItemListToMediaPool"):
        importer = getattr(pool, method, None)
        if importer is None:
            errors.append(method + " missing")
            continue
        try:
            items = importer(paths)
            break
        except Exception as exc:
            errors.append("%s: %s" % (method, exc))
    if not items:
        raise RuntimeError("Resolve refused to import %s (%s)"
                           % (", ".join(paths), "; ".join(errors) or "no items"))
    return {"imported": [item.GetName() for item in items], "count": len(items)}


def op_timeline(args):
    name = str(args.get("name") or "JARVIS Timeline").strip() or "JARVIS Timeline"
    wanted = [str(n).strip() for n in args.get("clips", []) if str(n).strip()]
    pool = _project().GetMediaPool()
    clips = pool.GetRootFolder().GetClipList()
    if wanted:
        clips = [c for c in clips if c.GetName() in wanted]
        if not clips:
            raise ValueError("no media pool clip matches: " + ", ".join(wanted))
    if not clips:
        raise ValueError("the media pool is empty; import a clip first")
    timeline = pool.CreateEmptyTimeline(name)
    if timeline is None:
        raise ValueError("Resolve refused to create timeline '%s' (name already used?)" % name)
    added = pool.AppendToTimeline(clips)
    if not added:
        raise ValueError("Resolve refused to append the clips to '%s'" % name)
    track = timeline.GetItemListInTrack("video", 1) or []
    project = _project()
    return {
        "timeline": timeline.GetName(),
        "clips": [clip.GetName() for clip in clips],
        "frames": sum(int(item.GetDuration()) for item in track),
        "fps": project.GetSetting("timelineFrameRate"),
    }


def op_render(args):
    target = str(args.get("target_dir") or "").strip()
    if not target:
        raise ValueError("target_dir is required")
    target = os.path.abspath(os.path.expanduser(target))
    os.makedirs(target, exist_ok=True)
    project = _project()
    name = str(args.get("name") or "").strip()
    settings = {"TargetDir": target}
    if name:
        settings["CustomName"] = name
    for key in ("Preset", "Format", "Codec", "Resolution", "FrameRate", "VideoQuality"):
        if args.get(key):
            settings[key] = args[key]
    if not project.SetRenderSettings(settings):
        raise ValueError("Resolve rejected the render settings: " + json.dumps(settings))
    if not project.AddRenderJob():
        raise ValueError("Resolve refused to queue a render job")
    if not project.StartRendering():
        raise ValueError("Resolve refused to start rendering")
    try:
        rendering = bool(project.IsRendering())
    except Exception:
        rendering = None
    return {
        "queued": True,
        "rendering": rendering,
        "target_dir": target,
        "name": name or None,
    }


OPS = {
    "status": op_status,
    "import": op_import,
    "timeline": op_timeline,
    "render": op_render,
}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _reply(self, code, payload):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        token = self.headers.get("X-Jarvis-Token", "")
        if not TOKEN or not hmac.compare_digest(token, TOKEN):
            self._reply(403, {"ok": False, "error": "bad token"})
            return
        name = self.path.strip("/").split("?")[0]
        operation = OPS.get(name)
        if operation is None:
            self._reply(404, {"ok": False, "error": "unknown operation: " + name})
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
            args = json.loads(self.rfile.read(length) or b"{}")
            if not isinstance(args, dict):
                raise ValueError("params must be a JSON object")
            self._reply(200, {"ok": True, "result": operation(args)})
            _log("%s ok" % name)
        except Exception as exc:
            _log("%s failed\n%s" % (name, traceback.format_exc()))
            self._reply(400, {"ok": False, "error": "%s: %s" % (type(exc).__name__, exc)})


def main():
    global TOKEN
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as handle:
            config = json.load(handle)
        TOKEN = str(config["token"])
        port = int(config.get("port", 8731))
        server = HTTPServer(("127.0.0.1", port), Handler)
    except OSError as exc:
        _log("cannot start: %s" % exc)
        print("JARVIS bridge already running on that port: %s" % exc)
        return
    _log("listening on 127.0.0.1:%d" % port)
    print("JARVIS bridge listening on 127.0.0.1:%d" % port)
    server.serve_forever()


main()
