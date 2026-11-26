"""On-demand MCP client for JARVIS.

Servers live in JARVIS_MEMORY/mcp_servers.json, which is the allowlist. A
server is only spawned when one of its tools is called, so idle cost is zero
and no extra schemas are added to the model prompt. Servers receive a minimal
system environment; add any credentials they need under their "env" block.

Stdio example:
  "serena": {
    "enabled": false,
    "command": "uvx",
    "args": ["--from", "git+https://github.com/oraios/serena", "serena", "start-mcp-server"],
    "description": "Semantic code navigation"
  }

Streamable HTTP example (the server must already be running):
  "voicestudio": {
    "enabled": true,
    "url": "http://127.0.0.1:3900/mcp/",
    "headers": {"X-OmniVoice-Client-Id": "jarvis"},
    "description": "Local text-to-speech"
  }
"""
import asyncio
import concurrent.futures
import importlib.util
import json
import os
import re
import sys
import threading

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
MEMORY_DIR = os.path.join(BASE_DIR, "JARVIS_MEMORY")
CONFIG_FILE = os.path.join(MEMORY_DIR, "mcp_servers.json")

MAX_RESULT_CHARS = 6000
DEFAULT_TIMEOUT = 60
_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
_TOOL_RE = re.compile(r"^[A-Za-z0-9_.-]{1,128}$")

_DEFAULT_CONFIG = {
    "_comment": "Allowlisted MCP servers. This file is the only way to add one; each runs on demand over stdio.",
    "servers": {
        "demo": {
            "enabled": True,
            "command": "python",
            "args": ["jarvis_tools/mcp_demo_server.py"],
            "description": "Built-in demo server (echo, add, get_time).",
        }
    },
}

_loop = None
_loop_lock = threading.Lock()


def _read_config():
    if not os.path.exists(CONFIG_FILE):
        os.makedirs(MEMORY_DIR, exist_ok=True)
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(_DEFAULT_CONFIG, f, indent=2)
        return _DEFAULT_CONFIG
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        servers = data.get("servers")
        return data if isinstance(servers, dict) else {"servers": {}}
    except Exception:
        return {"servers": {}}


def _server_config(name):
    name = str(name or "").strip()
    if not _NAME_RE.match(name):
        return None
    cfg = _read_config().get("servers", {}).get(name)
    if not isinstance(cfg, dict) or not cfg.get("enabled", False):
        return None
    if _url(cfg) is None:
        if not isinstance(cfg.get("command"), str) or not cfg["command"].strip():
            return None
        args = cfg.get("args", [])
        if not isinstance(args, list) or not all(isinstance(a, str) for a in args):
            return None
    return cfg


def _url(cfg):
    raw = str(cfg.get("url") or "").strip()
    return raw if raw.lower().startswith(("http://", "https://")) else None


def _command(cfg):
    cmd = cfg["command"].strip()
    if cmd in ("python", "python3", "{python}"):
        return sys.executable
    return cmd


def _cwd(cfg):
    raw = str(cfg.get("cwd") or "").strip()
    if not raw:
        return BASE_DIR
    path = raw if os.path.isabs(raw) else os.path.join(BASE_DIR, raw)
    return path if os.path.isdir(path) else BASE_DIR


_ENV_KEYS = {
    "PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "COMSPEC", "OS",
    "TEMP", "TMP", "USERPROFILE", "APPDATA", "LOCALAPPDATA",
    "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMDATA", "HOMEDRIVE", "HOMEPATH",
    "HOME", "LANG", "LC_ALL", "TMPDIR", "VIRTUAL_ENV", "CONDA_PREFIX",
    "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE",
}


def _env(cfg):
    # Third-party servers get only system variables; secrets must be opted in
    # through the server's own "env" block so JARVIS's API keys never leak.
    env = {k: v for k, v in os.environ.items() if k.upper() in _ENV_KEYS}
    extra = cfg.get("env") or {}
    if isinstance(extra, dict):
        env.update({str(k): str(v) for k, v in extra.items()})
    env.setdefault("PYTHONUNBUFFERED", "1")
    return env


def _get_loop():
    global _loop
    with _loop_lock:
        if _loop is None or _loop.is_closed():
            _loop = asyncio.new_event_loop()
            threading.Thread(target=_loop.run_forever, name="jarvis-mcp", daemon=True).start()
    return _loop


def _run(coro, timeout):
    try:
        future = asyncio.run_coroutine_threadsafe(coro, _get_loop())
    except RuntimeError as exc:
        coro.close()
        raise RuntimeError(f"MCP event loop unavailable: {exc}") from exc
    try:
        return future.result(timeout=timeout + 10)
    except concurrent.futures.TimeoutError:
        future.cancel()
        raise TimeoutError(f"MCP operation timed out after {timeout}s")


def _describe_error(exc):
    if isinstance(exc, BaseExceptionGroup):
        messages = []
        for item in exc.exceptions:
            text = _describe_error(item)
            if text and text not in messages:
                messages.append(text)
        return "; ".join(messages) or exc.__class__.__name__
    if isinstance(exc, (TimeoutError, RuntimeError, ValueError, FileNotFoundError)):
        return str(exc).strip() or exc.__class__.__name__
    detail = str(exc).strip()
    return f"{exc.__class__.__name__}: {detail}" if detail else exc.__class__.__name__


async def _session_call(cfg, action, timeout):
    from mcp import ClientSession

    async def work():
        url = _url(cfg)
        if url:
            import httpx2
            from mcp.client.streamable_http import streamable_http_client
            headers = cfg.get("headers") if isinstance(cfg.get("headers"), dict) else None
            if headers:
                # ${VAR} pulls credentials from .env so they never sit in the config file.
                resolved = {}
                for key, value in headers.items():
                    value = re.sub(r"\$\{(\w+)\}", lambda m: os.environ.get(m.group(1), ""), str(value))
                    if value.strip() and "${" not in value:
                        resolved[str(key)] = value
                headers = resolved or None
            async with httpx2.AsyncClient(headers=headers, timeout=float(timeout)) as client:
                async with streamable_http_client(url, http_client=client) as (read, write):
                    async with ClientSession(read, write) as session:
                        await session.initialize()
                        return await action(session)
        from mcp import StdioServerParameters
        from mcp.client.stdio import stdio_client
        params = StdioServerParameters(
            command=_command(cfg),
            args=[str(a) for a in cfg.get("args", [])],
            env=_env(cfg),
            cwd=_cwd(cfg),
        )
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                return await action(session)

    return await asyncio.wait_for(work(), timeout=timeout)


def _summarize_tools(result):
    tools = getattr(result, "tools", None) or []
    if not tools:
        return "Server returned no tools."
    lines = [f"Tools ({len(tools)}):"]
    for tool in tools[:40]:
        schema = getattr(tool, "input_schema", None) or getattr(tool, "inputSchema", None) or {}
        props = schema.get("properties") if isinstance(schema, dict) else {}
        required = set(schema.get("required") or []) if isinstance(schema, dict) else set()
        params = []
        for key, spec in (props or {}).items():
            kind = spec.get("type", "any") if isinstance(spec, dict) else "any"
            params.append(f"{key}:{kind}{'*' if key in required else ''}")
        desc = " ".join(str(getattr(tool, "description", "") or "").split())[:140]
        lines.append(f"- {tool.name}({', '.join(params)}) - {desc}" if desc else f"- {tool.name}({', '.join(params)})")
    if len(tools) > 40:
        lines.append(f"...and {len(tools) - 40} more")
    lines.append("(* = required). Call with mcp_call.")
    return "\n".join(lines)


def _format_result(result):
    parts = []
    for item in getattr(result, "content", None) or []:
        kind = getattr(item, "type", "")
        if kind == "text":
            parts.append(getattr(item, "text", "") or "")
        elif kind == "image":
            size = len(getattr(item, "data", "") or "")
            mime = getattr(item, "mime_type", None) or getattr(item, "mimeType", "unknown")
            parts.append(f"[image {mime}, {size} base64 chars]")
        elif kind == "resource":
            resource = getattr(item, "resource", None)
            text = getattr(resource, "text", None)
            uri = getattr(resource, "uri", "")
            parts.append(text if text else f"[resource {uri}]")
        else:
            parts.append(f"[{kind or 'unknown'} content]")
    text = "\n".join(p for p in parts if p).strip()
    structured = getattr(result, "structured_content", None) or getattr(result, "structuredContent", None)
    if not text and structured:
        text = json.dumps(structured, ensure_ascii=False)
    if not text:
        text = "(server returned no content)"
    if getattr(result, "is_error", False) or getattr(result, "isError", False):
        text = "Error: MCP tool: " + text
    if len(text) > MAX_RESULT_CHARS:
        text = text[:MAX_RESULT_CHARS] + f"\n...[truncated {len(text) - MAX_RESULT_CHARS} chars]"
    return text


def enabled_servers():
    """Name + first description clause for each usable server, for the prompt."""
    out = []
    for name in sorted(_read_config().get("servers", {})):
        cfg = _server_config(name)
        if cfg is None:
            continue
        desc = " ".join(str(cfg.get("description", "")).split(". ")[0].split())
        if len(desc) > 70:
            desc = desc[:67].rsplit(" ", 1)[0] + "..."
        out.append((name, desc))
    return out


def mcp_servers():
    """List configured MCP servers without starting any of them."""
    data = _read_config()
    servers = data.get("servers", {})
    installed = importlib.util.find_spec("mcp") is not None
    header = (
        "MCP client ready (mcp SDK installed). Servers start on demand."
        if installed
        else "MCP SDK missing: run 'pip install mcp' before calling a server."
    )
    if not servers:
        return f"{header}\nNo servers configured. Add entries to {CONFIG_FILE}."
    lines = [header, f"Config: {CONFIG_FILE}", "Configured servers:"]
    for name, cfg in sorted(servers.items()):
        if not isinstance(cfg, dict):
            continue
        state = "enabled" if cfg.get("enabled", False) else "disabled"
        desc = str(cfg.get("description", "")).strip()
        cmd = _url(cfg) or " ".join([str(cfg.get("command", "")), *[str(a) for a in cfg.get("args", []) if isinstance(a, str)]])
        lines.append(f"- {name} [{state}] {desc}\n  {cmd}")
    lines.append("Use mcp_list_tools(server), then mcp_call(server, tool, arguments_json).")
    return "\n".join(lines)


def mcp_list_tools(server=""):
    """Connect to one configured server and list its tools."""
    name = str(server or "").strip()
    if not name:
        configured = [n for n, c in _read_config().get("servers", {}).items()
                      if isinstance(c, dict) and c.get("enabled")]
        return "Pick a server: " + (", ".join(configured) if configured else "(none enabled)")
    cfg = _server_config(name)
    if cfg is None:
        return f"Error: MCP: '{name}' is not an enabled server in {CONFIG_FILE}."
    try:
        result = _run(_session_call(cfg, lambda session: session.list_tools(), 30), 30)
        return _summarize_tools(result)
    except Exception as exc:
        return f"Error: MCP list ({name}): {_describe_error(exc)}"


def mcp_call(server, tool, arguments_json="{}", timeout=DEFAULT_TIMEOUT):
    """Call one tool on a configured MCP server with a JSON argument object."""
    name = str(server or "").strip()
    tool_name = str(tool or "").strip()
    cfg = _server_config(name)
    if cfg is None:
        return f"Error: MCP: '{name}' is not an enabled server in {CONFIG_FILE}."
    if not _TOOL_RE.match(tool_name):
        return "Error: MCP: invalid tool name."
    try:
        arguments = json.loads(arguments_json or "{}")
    except json.JSONDecodeError as exc:
        return f"Error: MCP: arguments_json is not valid JSON: {exc}"
    if not isinstance(arguments, dict):
        return "Error: MCP: arguments_json must be a JSON object."
    try:
        seconds = max(5, min(int(timeout), 300))
    except (TypeError, ValueError):
        seconds = DEFAULT_TIMEOUT

    status = "ok"
    try:
        result = _run(
            _session_call(cfg, lambda session: session.call_tool(tool_name, arguments=arguments), seconds),
            seconds,
        )
        if getattr(result, "is_error", False) or getattr(result, "isError", False):
            status = "error"
        output = _format_result(result)
    except Exception as exc:
        status = "error"
        output = f"Error: MCP call ({name}.{tool_name}): {_describe_error(exc)}"
    try:
        import jarvis_self as jself
        jself.audit_log("mcp_call", f"{name}.{tool_name}", status)
    except Exception:
        pass
    return output
