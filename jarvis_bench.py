"""Tool-call bake-off for JARVIS local models.

Sends each prompt to Ollama /api/chat with JARVIS's real gated schemas and
parses the returned tool calls. Tools are NEVER executed.
"""
import argparse
import json
import os
import re
import statistics
import sys
import time
from datetime import datetime

import psutil
import requests

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)

from jarvis_schemas import (  # noqa: E402
    CODING_DISCIPLINE,
    is_casual_chat_message, is_general_knowledge_question, select_tool_schemas,
)

OLLAMA = "http://localhost:11434"
CHAT_URL = f"{OLLAMA}/api/chat"
CODE_TASK_RE = re.compile(
    r"\b(code|python|script|function|debug|fix|refactor|implement|build|test|"
    r"class|api|error|traceback|bug|compile|syntax|regex|algorithm)\b", re.I)

SYSTEM_PROMPT = (
    "You are J.A.R.V.I.S., Sreed's unfiltered personal assistant on Windows 11.\n"
    "RULES:\n"
    "1. Casual chat, greetings, and general knowledge questions: reply conversationally; do not call tools.\n"
    "2. Real tasks: call the relevant tool, observe the result, then answer concisely.\n"
    "3. Be direct and high-signal; no filler or moralizing.\n"
    "4. If a tool fails, read the error, adjust, and retry once.\n"
    "5. Use absolute paths; 'create_folder' for new directories; 'run_powershell' for system changes.\n"
    "6. Memory: only use 'remember' or 'save_fact' when the user explicitly asks; never store explanations, answers, or chat.\n"
    "7. When a task is done, offer the next logical step."
)

# tool = expected tool name; None = no tool call expected (casual chat).
# args maps required-or-entity fields to a lowercase substring that must appear
# in the value; None means "key present with a non-empty value".
CASES = [
    {"id": "chat_hello", "prompt": "hey jarvis, how's it going?", "tool": None, "args": {}},
    {"id": "chat_concept", "prompt": "what is the difference between a list and a tuple in python?",
     "tool": None, "args": {}},

    {"id": "sys_stats", "prompt": "how much RAM and CPU is being used right now?",
     "tool": "get_system_stats", "args": {}},
    {"id": "sys_battery", "prompt": "what's my battery level?",
     "tool": "get_battery", "args": {}},
    {"id": "sys_volume", "prompt": "turn up the volume",
     "tool": "set_volume", "args": {"action": "up"}},
    {"id": "sys_lock", "prompt": "lock my screen",
     "tool": "lock_screen", "args": {}},
    {"id": "sys_launch", "prompt": "open notepad",
     "tool": "launch_app", "args": {"app": "notepad"}},
    {"id": "sys_kill", "prompt": "kill chrome",
     "tool": "kill_process", "args": {"pid_or_name": "chrome"}},
    {"id": "sys_screen", "prompt": "look at my screen and tell me if there's an error dialog",
     "tool": "see_screen", "args": {"question": None}},
    {"id": "sys_clipboard", "prompt": "copy this to my clipboard: meeting moved to 4pm",
     "tool": "set_clipboard", "args": {"text": "meeting"}},

    {"id": "file_folder", "prompt": "create a folder called Project Backups on my Desktop",
     "tool": "create_folder", "args": {"path": "project backups"}},
    {"id": "file_find", "prompt": "find all PDF files in my Downloads folder",
     "tool": "find_files", "args": {"pattern": "pdf"}},
    {"id": "file_zip", "prompt": r"zip the folder C:\Users\sreed\Documents\reports",
     "tool": "zip_folder", "args": {"folder": "reports"}},
    {"id": "file_move", "prompt": "move report.docx from my Downloads folder to Documents",
     "tool": "move_files", "args": {"source": "report.docx", "destination": "documents"}},
    {"id": "file_rename", "prompt": r"rename all the files in C:\Photos replacing IMG_ with Vacation_",
     "tool": "bulk_rename", "args": {"folder": "photos", "find": "img", "replace_with": "vacation"}},
    {"id": "file_unzip", "prompt": r"extract C:\Users\sreed\Downloads\archive.zip to the same folder",
     "tool": "unzip_file", "args": {"zip_path": "archive.zip"}},

    {"id": "web_search", "prompt": "search the web for the latest Windows 11 update issues",
     "tool": "web_search", "args": {"query": "windows 11"}},
    {"id": "web_browse", "prompt": "summarize the page at https://example.com/news",
     "tool": "web_browse", "args": {"url": "example.com"}},

    {"id": "doc_pdf", "prompt": r"read this PDF and summarize it: C:\Users\sreed\Documents\notes.pdf",
     "tool": "read_document", "args": {"path": "notes.pdf"}},
    {"id": "doc_xlsx", "prompt": r"summarize this spreadsheet: C:\Users\sreed\Documents\budget.xlsx",
     "tool": "read_document", "args": {"path": "budget.xlsx"}},

    {"id": "code_traceback", "prompt": "explain this traceback: ZeroDivisionError: division by zero",
     "tool": "explain_error", "args": {"error_text": "zerodivisionerror"}},

    {"id": "sec_breach", "prompt": "check if my password 'correct-horse-battery' has been breached",
     "tool": "breach_check", "args": {}},
    {"id": "tutor_quiz", "prompt": "make me a quiz on subnetting",
     "tool": "quiz_me", "args": {"topic": "subnet"}},
    {"id": "brief_morning", "prompt": "give me my morning brief",
     "tool": "morning_brief", "args": {}},

    {"id": "mcp_list", "prompt": "list the tools on the demo MCP server",
     "tool": "mcp_list_tools", "args": {"server": "demo"}},
    {"id": "github_status", "prompt": "check my GitHub status",
     "tool": "github_status", "args": {}},
    {"id": "helpdesk_gen", "prompt": "generate today's helpdesk tickets",
     "tool": "helpdesk_generate", "args": {}},
    {"id": "sched_create", "prompt": r"create a scheduled task called Backup at 22:30 that runs C:\backup.bat",
     "tool": "create_scheduled_task",
     "args": {"task_name": "backup", "command": "backup.bat", "time_hhmm": "22:30"}},
]


def post(path, payload, timeout=300):
    res = requests.post(f"{OLLAMA}{path}", json=payload, timeout=timeout)
    if res.status_code != 200:
        raise RuntimeError(f"HTTP {res.status_code}: {res.text[:300]}")
    return res.json()


def installed_models():
    try:
        res = requests.get(f"{OLLAMA}/api/tags", timeout=5)
        return [m.get("name", "") for m in res.json().get("models", [])]
    except Exception:
        return []


def loaded_models():
    try:
        res = requests.get(f"{OLLAMA}/api/ps", timeout=5)
        return res.json().get("models", [])
    except Exception:
        return []


def unload(model):
    try:
        requests.post(f"{OLLAMA}/api/generate",
                      json={"model": model, "keep_alive": 0}, timeout=30)
    except Exception:
        pass
    for _ in range(10):
        if not any(m.get("name") == model or m.get("model") == model for m in loaded_models()):
            return
        time.sleep(0.5)


def parse_calls(message):
    calls = []
    for tc in message.get("tool_calls") or []:
        fn = tc.get("function") or {}
        raw = fn.get("arguments")
        if isinstance(raw, str):
            try:
                raw = json.loads(raw) if raw.strip() else {}
            except json.JSONDecodeError:
                raw = {"_raw": raw}
        calls.append({"name": fn.get("name", ""), "args": raw if isinstance(raw, dict) else {}})
    return calls


def check_args(calls, spec):
    if not spec:
        return True, []
    if not calls:
        return False, ["no tool call"]
    args = calls[0].get("args") or {}
    problems = []
    for key, want in spec.items():
        if key not in args:
            problems.append(f"missing {key}")
            continue
        value = args[key]
        if value is None or (isinstance(value, str) and not value.strip()):
            problems.append(f"empty {key}")
            continue
        if want is not None and want not in str(value).lower():
            problems.append(f"{key}={str(value)[:60]!r} lacks {want!r}")
    return not problems, problems


def run_case(model, case, think=None):
    text = case["prompt"]
    no_tools = is_casual_chat_message(text) or is_general_knowledge_question(text)
    tools = [] if no_tools else select_tool_schemas(text)
    names = [t["function"]["name"] for t in tools]
    expected = case["tool"]
    gated = expected is None or expected in names
    is_code = bool(CODE_TASK_RE.search(text))
    system_prompt = SYSTEM_PROMPT
    if is_code and not no_tools:
        system_prompt += CODING_DISCIPLINE
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": text},
        ],
        "stream": False,
        "keep_alive": "5m",
        "options": {
            "temperature": 0.15,
            "top_p": 0.9,
            "seed": 42,
            "num_ctx": 8192 if is_code else 4096,
            "num_predict": 1600 if is_code else 700,
        },
    }
    if tools:
        payload["tools"] = tools
    if think is not None:
        payload["think"] = think
    ram_before = psutil.virtual_memory().used
    t0 = time.perf_counter()
    error = None
    data = {}
    try:
        data = post("/api/chat", payload)
    except Exception as exc:
        error = str(exc)
    wall = time.perf_counter() - t0
    ram_after = psutil.virtual_memory().used
    msg = data.get("message") or {}
    calls = parse_calls(msg)
    if expected is None:
        tool_ok = not calls
        args_ok = tool_ok
    else:
        tool_ok = bool(calls) and calls[0]["name"] == expected
        args_ok, arg_problems = check_args(calls, case["args"])
    count_ok = len(calls) == (0 if expected is None else 1)
    strict = tool_ok and args_ok and count_ok and gated and not error
    eval_count = data.get("eval_count") or 0
    eval_ns = data.get("eval_duration") or 0
    return {
        "id": case["id"],
        "prompt": text,
        "expected": expected,
        "gated": gated,
        "schema_count": len(tools),
        "calls": calls,
        "content": (msg.get("content") or "")[:300],
        "error": error,
        "tool_ok": tool_ok,
        "args_ok": args_ok,
        "count_ok": count_ok,
        "strict": strict,
        "wall_s": round(wall, 3),
        "tok_per_s": round(eval_count / (eval_ns / 1e9), 1) if eval_ns else 0,
        "eval_tokens": eval_count,
        "prompt_tokens": data.get("prompt_eval_count") or 0,
        "ram_delta_mb": round((ram_after - ram_before) / 1048576, 1),
    }


def run_model(label, model, think=None):
    print(f"\n=== {label} ===")
    ram_pct_before = psutil.virtual_memory().percent
    before = next((m for m in loaded_models() if m.get("name") == model), None)
    print(f"warmup... (already loaded: {bool(before)})")
    warm_payload = {
        "model": model,
        "messages": [{"role": "user", "content": "Reply with OK."}],
        "stream": False,
        "keep_alive": "5m",
        "options": {"num_ctx": 2048, "num_predict": 8, "temperature": 0},
    }
    if think is not None:
        warm_payload["think"] = think
    t0 = time.perf_counter()
    warm = post("/api/chat", warm_payload, timeout=600)
    warm_s = time.perf_counter() - t0
    load_s = (warm.get("load_duration") or 0) / 1e9
    ps = next((m for m in loaded_models() if m.get("name") == model), {})
    size_gb = round((ps.get("size") or 0) / 1073741824, 2)
    vram_gb = round((ps.get("size_vram") or 0) / 1073741824, 2)
    results = []
    for case in CASES:
        r = run_case(model, case, think)
        results.append(r)
        mark = "PASS" if r["strict"] else "FAIL"
        calls = ",".join(c["name"] for c in r["calls"]) or "-"
        print(f"  {mark} {r['id']:<15} got={calls:<24} {r['wall_s']:>6.2f}s "
              f"{r['tok_per_s']:>5.1f}t/s")
        if not r["gated"]:
            print(f"       WARNING: {r['expected']} not in gated subset ({r['schema_count']} schemas)")
        if not r["strict"]:
            print(f"       expected={r['expected']} calls={json.dumps(r['calls'], ensure_ascii=False)[:220]}")
    passed = sum(1 for r in results if r["strict"])
    tool_acc = sum(1 for r in results if r["tool_ok"]) / len(results)
    tool_cases = [r for r in results if r["expected"]]
    args_acc = sum(1 for r in tool_cases if r["args_ok"]) / len(tool_cases)
    walls = [r["wall_s"] for r in results if not r["error"]]
    tps = [r["tok_per_s"] for r in results if r["tok_per_s"]]
    summary = {
        "model": label,
        "base_model": model,
        "think": think,
        "passed": passed,
        "total": len(results),
        "pass_pct": round(100 * passed / len(results), 1),
        "tool_acc_pct": round(100 * tool_acc, 1),
        "args_acc_pct": round(100 * args_acc, 1),
        "overtrigger": sum(1 for r in results if r["expected"] is None and r["calls"]),
        "extra_calls": sum(1 for r in results if len(r["calls"]) > 1),
        "warmup_s": round(warm_s, 2),
        "load_s": round(load_s, 2),
        "size_gb": size_gb,
        "vram_gb": vram_gb,
        "ram_pct_before": ram_pct_before,
        "ram_after_mb": round(psutil.virtual_memory().used / 1048576, 0),
        "avg_wall_s": round(statistics.mean(walls), 2) if walls else 0,
        "p95_wall_s": round(sorted(walls)[max(0, int(0.95 * len(walls)) - 1)], 2) if walls else 0,
        "avg_tok_s": round(statistics.mean(tps), 1) if tps else 0,
        "avg_schemas": round(statistics.mean(r["schema_count"] for r in results), 1),
        "errors": sum(1 for r in results if r["error"]),
    }
    unload(model)
    return summary, results


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--models", nargs="+", default=None)
    parser.add_argument("--out", default=os.path.join(BASE, "jarvis_bench_results.json"))
    args = parser.parse_args()
    available = installed_models()
    specs = args.models or ["llama3.2:latest", "qwen3.5:2b", "qwen3.5:2b@nothink",
                            "granite4.1:3b"]
    parsed, missing = [], []
    for spec in specs:
        label, base, think = spec, spec, None
        if spec.endswith("@nothink"):
            label, base, think = spec, spec[:-8], False
        elif spec.endswith("@think"):
            label, base, think = spec, spec[:-6], True
        if base not in available:
            missing.append(base)
            continue
        parsed.append((label, base, think))
    if missing:
        print(f"Not installed, skipping: {', '.join(missing)}")
    if not parsed:
        print("No models to test.")
        return
    print(f"Cases: {len(CASES)} | Models: {', '.join(p[0] for p in parsed)}")
    summaries, all_results = [], {}
    for label, base, think in parsed:
        try:
            summary, results = run_model(label, base, think)
        except Exception as exc:
            print(f"  ERROR running {label}: {exc}")
            summaries.append({"model": label, "base_model": base, "error": str(exc)})
            unload(base)
            continue
        summaries.append(summary)
        all_results[label] = results
    print("\n=== SUMMARY ===")
    header = (f"{'model':<20} {'pass':>7} {'tool':>6} {'args':>6} {'over':>5} "
              f"{'avg_s':>7} {'t/s':>6} {'RAM_GB':>7} {'load_s':>7}")
    print(header)
    print("-" * len(header))
    for s in summaries:
        if "error" in s:
            print(f"{s['model']:<20} ERROR: {s['error'][:60]}")
            continue
        print(f"{s['model']:<20} {s['passed']:>3}/{s['total']:<3} "
              f"{s['tool_acc_pct']:>5.0f}% {s['args_acc_pct']:>5.0f}% "
              f"{s['overtrigger']:>5} {s['avg_wall_s']:>7.2f} {s['avg_tok_s']:>6.1f} "
              f"{s['size_gb']:>7.2f} {s['load_s']:>7.2f}")
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump({
                "when": datetime.now().isoformat(timespec="seconds"),
                "cases": len(CASES),
                "summaries": summaries,
                "results": all_results,
            }, fh, indent=2, ensure_ascii=False)
        print(f"\nSaved: {args.out}")


if __name__ == "__main__":
    main()
