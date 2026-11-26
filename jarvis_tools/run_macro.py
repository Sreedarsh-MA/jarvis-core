import os
import shutil
import subprocess
import json
from typing import Any, Dict, List

def run_macro(macro_json: str) -> str:
    """Execute a list of OS actions described in a JSON string.

    The JSON must be an object with a key ``"actions"`` containing a list of
    action objects. Each action requires a ``"type"`` field. Supported types
    and their parameters:

    * ``mkdir`` – ``{"path": "C:\\Path\\To\\Folder"}``
    * ``move``  – ``{"src": "source", "dst": "destination"}``
    * ``delete`` – ``{"path": "C:\\Path\\FileOrFolder"}``
    * ``open`` – ``{"path": "C:\\Path\\FileOrURL"}`` (opens with the default app)
    * ``launch`` – ``{"app": "C:\\Program Files\\App\\app.exe", "args": ["arg1", "arg2"]}``

    The function returns a multi‑line string summarising each step and any
    errors encountered.
    """
    try:
        data: Dict[str, Any] = json.loads(macro_json)
    except json.JSONDecodeError as e:
        return f"Macro JSON decode error: {e}"

    actions: List[Dict[str, Any]] = data.get("actions", [])
    if not isinstance(actions, list) or not actions:
        return "Macro error: 'actions' must be a non‑empty list."

    logs: List[str] = []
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
                logs.append(f"#{idx}: Created folder '{path}'.")

            elif typ == "move":
                src = str(act.get("src", "")).strip()
                dst = str(act.get("dst", "")).strip()
                if not src or not dst:
                    raise ValueError("Missing 'src' or 'dst'.")
                shutil.move(src, dst)
                logs.append(f"#{idx}: Moved '{src}' → '{dst}'.")

            elif typ == "delete":
                path = str(act.get("path", "")).strip()
                if not path:
                    raise ValueError("Missing 'path'.")
                if os.path.isdir(path):
                    shutil.rmtree(path)
                    logs.append(f"#{idx}: Deleted folder '{path}'.")
                else:
                    os.remove(path)
                    logs.append(f"#{idx}: Deleted file '{path}'.")

            elif typ == "open":
                path = str(act.get("path", "")).strip()
                if not path:
                    raise ValueError("Missing 'path'.")
                # Using Windows "start" command to open with default handler
                subprocess.Popen(["cmd", "/c", "start", "", path], shell=False)
                logs.append(f"#{idx}: Opened '{path}'.")

            elif typ == "launch":
                app = str(act.get("app", "")).strip()
                args = act.get("args", [])
                if not app:
                    raise ValueError("Missing 'app'.")
                if not isinstance(args, list):
                    args = [str(args)]
                cmd = [app] + [str(a) for a in args]
                subprocess.Popen(cmd, shell=False)
                logs.append(f"#{idx}: Launched '{app}' with args {args}.")

            else:
                logs.append(f"#{idx}: Unknown action type '{typ}'. Skipped.")
        except Exception as e:
            logs.append(f"#{idx}: Error executing {typ}: {e}")

    return "\n".join(logs)
