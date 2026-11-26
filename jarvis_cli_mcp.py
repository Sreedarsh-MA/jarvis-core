"""Register CLI-Anything harnesses as on-demand MCP servers in JARVIS.

The MCP client (jarvis_mcp.py) reads JARVIS_MEMORY/mcp_servers.json and spawns
servers when a tool is called. These helpers only add or remove bridge entries
that point at jarvis_tools/cli_mcp_server.py; they never install software.
"""
import json
import os
import re
import shutil
import sys
from importlib.metadata import distribution

import jarvis_mcp

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
BRIDGE_FILE = os.path.join(BASE_DIR, "jarvis_tools", "cli_mcp_server.py")
MARKER = "cli-anything"
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")

MEMORY_DIR = jarvis_mcp.MEMORY_DIR
CONFIG_FILE = jarvis_mcp.CONFIG_FILE


def _read():
    if not os.path.exists(CONFIG_FILE):
        return {"servers": {}}
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    if not isinstance(data.get("servers"), dict):
        data["servers"] = {}
    return data


def _write(data):
    os.makedirs(MEMORY_DIR, exist_ok=True)
    tmp = CONFIG_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2, ensure_ascii=False)
        handle.write("\n")
    os.replace(tmp, CONFIG_FILE)


def _harness_path(app):
    return shutil.which("cli-anything-" + app) or ""


def _description(app):
    try:
        meta = distribution("cli-anything-" + app).metadata
        summary = " ".join(str(meta.get("Summary") or "").split())
        if summary:
            return summary[:180]
    except Exception:
        pass
    return f"{app} controlled through its CLI-Anything harness."


def _bridge_entries(servers):
    return {name: cfg for name, cfg in servers.items()
            if isinstance(cfg, dict) and cfg.get("bridge") == MARKER}


def cli_mcp_list():
    """List CLI-Anything harnesses registered as MCP servers."""
    data = _read()
    if data is None:
        return f"Error: {CONFIG_FILE} is not valid JSON; fix it before using MCP."
    servers = data.get("servers", {})
    entries = _bridge_entries(servers)
    installed = {name: _harness_path(name) for name in entries}
    lines = [f"Bridge config: {CONFIG_FILE}"]
    if not entries:
        lines.append("No CLI-Anything MCP bridges registered.")
    else:
        lines.append("CLI-Anything MCP bridges:")
        for name, cfg in sorted(entries.items()):
            state = "enabled" if cfg.get("enabled") else "disabled"
            path = installed[name] or "harness missing from PATH"
            lines.append(f"- {name} [{state}] {path}")
    lines.append("Add one with cli_mcp_add(app); use mcp_list_tools(server) then mcp_call.")
    return "\n".join(lines)


def cli_mcp_add(app):
    """Register an installed CLI-Anything harness as an MCP server."""
    name = str(app or "").strip().lower()
    if name.startswith("cli-anything-"):
        name = name[len("cli-anything-"):]
    if not NAME_RE.match(name):
        return "Error: app must be a harness name like gimp, drawio, or libreoffice."
    data = _read()
    if data is None:
        return f"Error: {CONFIG_FILE} is not valid JSON; refusing to modify it."
    servers = data.setdefault("servers", {})
    existing = servers.get(name)
    if isinstance(existing, dict) and existing.get("bridge") != MARKER:
        return (f"Error: an MCP server named '{name}' already exists and was not "
                "created by cli_mcp_add; refusing to overwrite it.")
    exe = _harness_path(name)
    if not exe:
        return (f"Error: cli-anything-{name} is not installed on PATH. Install it "
                f"outside JARVIS with 'cli-hub install {name}', then retry.")
    if not os.path.isfile(BRIDGE_FILE):
        return f"Error: MCP bridge missing at {BRIDGE_FILE}."

    description = _description(name)
    if isinstance(existing, dict) and existing.get("description"):
        description = existing["description"]
    servers[name] = {
        "enabled": True,
        "command": "python",
        "args": [BRIDGE_FILE, "--app", name],
        "description": description,
        "bridge": MARKER,
    }
    _write(data)

    try:
        import jarvis_self
        jarvis_self.audit_log("cli_mcp_add", name)
    except Exception:
        pass
    return (f"Registered MCP server '{name}' for {exe}. "
            f"Use mcp_list_tools('{name}'), then mcp_call('{name}', tool, arguments_json). "
            "No restart is needed.")


def cli_mcp_remove(app):
    """Remove a CLI-Anything MCP bridge added by cli_mcp_add."""
    name = str(app or "").strip().lower()
    if name.startswith("cli-anything-"):
        name = name[len("cli-anything-"):]
    if not NAME_RE.match(name):
        return "Error: app must be a harness name like gimp or drawio."
    data = _read()
    if data is None:
        return f"Error: {CONFIG_FILE} is not valid JSON; refusing to modify it."
    servers = data.setdefault("servers", {})
    existing = servers.get(name)
    if not isinstance(existing, dict) or existing.get("bridge") != MARKER:
        return f"Error: no CLI-Anything MCP bridge named '{name}'."
    del servers[name]
    _write(data)
    try:
        import jarvis_self
        jarvis_self.audit_log("cli_mcp_remove", name)
    except Exception:
        pass
    return f"Removed MCP server '{name}'. The harness itself is still installed."


if __name__ == "__main__":
    action = sys.argv[1] if len(sys.argv) > 1 else "list"
    if action == "add" and len(sys.argv) > 2:
        print(cli_mcp_add(sys.argv[2]))
    elif action == "remove" and len(sys.argv) > 2:
        print(cli_mcp_remove(sys.argv[2]))
    else:
        print(cli_mcp_list())
