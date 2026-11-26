"""Expose a CLI-Anything harness as an MCP server.

Usage:
    python jarvis_tools/cli_mcp_server.py --app gimp
    python jarvis_tools/cli_mcp_server.py --app drawio --command C:\\path\\cli-anything-drawio.exe

The harness's Click command tree is introspected through its installed console
entry point, so every subcommand becomes its own MCP tool with typed arguments.
Commands run as `<harness> --json <args>` in a subprocess; nothing is imported
into this process. If introspection is unavailable, two tools remain:
`<app>_help` and `<app>_run` (raw argv escape hatch).
"""
import argparse
import importlib
import inspect
import os
import re
import shutil
import subprocess
import sys
from typing import Optional

MAX_TOOLS = 150
COMMAND_TIMEOUT = 900
MAX_OUTPUT = 12000
SKIP_COMMANDS = {"repl", "shell", "interactive"}
_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
_TOOL_BAD = re.compile(r"[^A-Za-z0-9_]+")


def _sanitize(name, limit=120):
    clean = _TOOL_BAD.sub("_", str(name or "")).strip("_") or "tool"
    if clean[0].isdigit():
        clean = "t_" + clean
    if len(clean) > limit:
        clean = clean[:limit].rstrip("_")
    return clean


def _resolve(app, command=None):
    if command:
        path = shutil.which(command) if not os.path.isabs(command) else command
        return path if path and os.path.isfile(path) else ""
    return shutil.which("cli-anything-" + app) or ""


def _load_click_group(app):
    """Return the installed Click group, or None if it cannot be introspected."""
    try:
        import click
        from importlib.metadata import distribution

        dist = distribution("cli-anything-" + app)
        for entry in dist.entry_points:
            if entry.group != "console_scripts":
                continue
            module_name, _, attr = entry.value.partition(":")
            if not module_name:
                continue
            obj = importlib.import_module(module_name)
            for part in attr.split("."):
                if part:
                    obj = getattr(obj, part)
            if isinstance(obj, click.Group):
                return obj
    except Exception:
        return None
    return None


def _py_type(param):
    import click

    kind = param.type
    multiple = bool(getattr(param, "multiple", False)) or int(getattr(param, "nargs", 1) or 1) != 1
    if multiple:
        return list[str]
    if isinstance(kind, click.types.IntParamType):
        return int
    if isinstance(kind, click.types.FloatParamType):
        return float
    if isinstance(kind, click.types.BoolParamType):
        return bool
    return str


def _default(param):
    if param.required or getattr(param, "is_flag", False):
        return None
    value = getattr(param, "default", None)
    if callable(value) or value is inspect.Parameter.empty:
        return None
    if isinstance(value, (str, int, float, bool)):
        return value
    return None


def _param_spec(param, kind):
    import click

    nargs = int(getattr(param, "nargs", 1) or 1)
    multiple = bool(getattr(param, "multiple", False)) or nargs != 1
    help_text = " ".join(str(getattr(param, "help", "") or "").split())
    if isinstance(param.type, click.Choice):
        choices = ", ".join(str(c) for c in param.type.choices)
        help_text = (help_text + f" (choices: {choices})").strip()
    return {
        "name": _sanitize(param.name or "arg", 60),
        "kind": kind,
        "opt": (param.opts[0] if kind == "option" and param.opts else ""),
        "is_flag": bool(getattr(param, "is_flag", False)),
        "multiple": multiple,
        "repeat": bool(getattr(param, "multiple", False)),
        "nargs": nargs,
        "required": bool(param.required),
        "py_type": _py_type(param),
        "default": _default(param),
        "help": help_text,
    }


def _commands_from_click(group):
    """Flatten a Click tree into (path, command) pairs."""
    import click

    out = []

    def walk(node, prefix, depth):
        if len(out) >= MAX_TOOLS or depth > 4:
            return
        ctx = click.Context(node, info_name=prefix[-1] if prefix else "cli")
        try:
            names = node.list_commands(ctx)
        except Exception:
            return
        for name in names:
            if name in SKIP_COMMANDS or name.startswith("_"):
                continue
            try:
                cmd = node.get_command(ctx, name)
            except Exception:
                cmd = None
            if cmd is None or getattr(cmd, "hidden", False):
                continue
            path = prefix + [name]
            if isinstance(cmd, click.Group):
                walk(cmd, path, depth + 1)
            else:
                out.append((path, cmd))
            if len(out) >= MAX_TOOLS:
                return

    walk(group, [], 0)
    return out


def _specs_for_command(app, path, cmd):
    import click

    params = []
    try:
        ctx = click.Context(cmd)
        raw = cmd.get_params(ctx)
    except Exception:
        raw = []
    seen = set()
    for param in raw:
        if isinstance(param, click.Option) and any("--help" in opt for opt in param.opts):
            continue
        spec = _param_spec(param, "option" if isinstance(param, click.Option) else "argument")
        if spec["name"] in seen:
            continue
        seen.add(spec["name"])
        params.append(spec)

    help_text = ""
    try:
        help_text = cmd.get_short_help_str(limit=220)
    except Exception:
        help_text = " ".join(str(cmd.help or "").split())[:220]
    command_line = " ".join(["cli-anything-" + app, *path])
    description = (f"{help_text.rstrip('.')}. "
                   f"Runs `cli-anything-{app} --json {' '.join(path)}`.")
    tool_name = _sanitize(app + "_" + "_".join(path))
    return {"name": tool_name, "description": description, "params": params, "path": path}


def _fmt(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _build_argv(params, values):
    argv, positionals = [], []
    for spec in params:
        value = values.get(spec["name"])
        if spec["kind"] == "option":
            if spec["is_flag"]:
                if value:
                    argv.append(spec["opt"])
                continue
            if value is None or value == "" or value == []:
                continue
            if spec["repeat"]:
                for item in value:
                    argv.extend([spec["opt"], _fmt(item)])
            elif spec["nargs"] > 1:
                argv.append(spec["opt"])
                argv.extend(_fmt(item) for item in value)
            else:
                argv.extend([spec["opt"], _fmt(value)])
        else:
            positionals.append((spec, value))
    for spec, value in positionals:
        if value is None or value == "" or value == []:
            continue
        if spec["multiple"]:
            argv.extend(_fmt(item) for item in value)
        else:
            argv.append(_fmt(value))
    return argv


def _run(exe, argv, timeout=COMMAND_TIMEOUT):
    try:
        result = subprocess.run(
            [exe, "--json", *argv], capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=timeout, shell=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired:
        return f"Error: {os.path.basename(exe)} timed out after {timeout}s."
    except OSError as exc:
        return f"Error: could not run {exe}: {exc}"
    out = (result.stdout or "").strip()
    err = (result.stderr or "").strip()
    if result.returncode != 0:
        detail = (err or out)[-4000:]
        return f"Error: {os.path.basename(exe)} exited {result.returncode}: {detail or 'no output'}"
    text = out or err or f"{os.path.basename(exe)} returned no output."
    if len(text) > MAX_OUTPUT:
        text = text[:MAX_OUTPUT] + f"\n... output truncated at {MAX_OUTPUT} characters."
    return text


def _tool_function(tool_name, description, params, exe, path):
    signature, annotations = [], {}

    ordered = sorted(params, key=lambda p: (not p["required"], p["kind"] == "argument"))
    for spec in ordered:
        base = spec["py_type"]
        if spec["required"]:
            default = inspect.Parameter.empty
            annotation = base
        else:
            default = spec["default"]
            annotation = Optional[base]
        signature.append(inspect.Parameter(
            spec["name"], inspect.Parameter.KEYWORD_ONLY, default=default, annotation=annotation,
        ))
        annotations[spec["name"]] = annotation
    annotations["return"] = str

    def invoke(**kwargs):
        return _run(exe, [*path, *_build_argv(params, kwargs)])

    invoke.__name__ = tool_name
    invoke.__doc__ = description
    invoke.__signature__ = inspect.Signature(signature)
    invoke.__annotations__ = annotations
    return invoke


def _raw_tool(app, exe, mode):
    if mode == "help":
        def help_tool(args: Optional[list[str]] = None) -> str:
            """Show help for the harness or one of its command paths."""
            return _run(exe, ["--help", *(args or [])])
        help_tool.__name__ = f"{_sanitize(app)}_help"
        return help_tool.__name__, help_tool, f"Show `cli-anything-{app} --help`."
    def run_tool(args: list[str]) -> str:
        """Run a raw argument list against the harness (JSON output enabled)."""
        return _run(exe, list(args or []))
    run_tool.__name__ = f"{_sanitize(app)}_run"
    return run_tool.__name__, run_tool, f"Run raw arguments against cli-anything-{app}."


def build_server(app, command=None):
    from mcp.server.mcpserver import MCPServer

    app = str(app or "").strip().lower()
    if not _NAME_RE.match(app):
        raise SystemExit(f"Error: invalid app name '{app}'.")
    exe = _resolve(app, command)
    if not exe:
        raise SystemExit(
            f"Error: cli-anything-{app} is not installed on PATH. "
            f"Install it first (cli-hub install {app})."
        )

    try:
        import contextlib

        with contextlib.redirect_stdout(sys.stderr):
            group = _load_click_group(app)
            specs = []
            if group is not None:
                specs = [_specs_for_command(app, path, cmd)
                         for path, cmd in _commands_from_click(group)]
    except Exception:
        specs = []

    server = MCPServer(
        name=f"cli-anything-{app}",
        log_level="ERROR",
        instructions=(
            f"Tools generated from the cli-anything-{app} harness. "
            "Each tool runs the matching CLI command with --json and returns its output. "
            "Use the *_help tool if a command is unclear."
        ),
    )
    used = set()

    for spec in specs:
        name = spec["name"]
        if name in used:
            continue
        used.add(name)
        fn = _tool_function(name, spec["description"], spec["params"], exe, spec["path"])
        server.add_tool(fn, name=name, description=spec["description"])

    # Always keep an escape hatch, plus help when introspection produced nothing.
    raw_name, raw_fn, raw_desc = _raw_tool(app, exe, "help")
    if raw_name not in used:
        server.add_tool(raw_fn, name=raw_name, description=raw_desc)
    run_name, run_fn, run_desc = _raw_tool(app, exe, "run")
    if run_name not in used:
        server.add_tool(run_fn, name=run_name, description=run_desc)
    return server


def main(argv=None):
    parser = argparse.ArgumentParser(description="Serve a CLI-Anything harness over MCP.")
    parser.add_argument("--app", required=True, help="Harness name, e.g. gimp or drawio.")
    parser.add_argument("--command", default="", help="Optional explicit harness executable.")
    args = parser.parse_args(argv)
    build_server(args.app, args.command or None).run()


if __name__ == "__main__":
    main()
