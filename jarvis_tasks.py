import json
import os
import threading
from datetime import datetime

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
MEMORY_DIR = os.path.join(BASE_DIR, "JARVIS_MEMORY")
TASKS_FILE = os.path.join(MEMORY_DIR, "tasks.json")
PLAN_FILE = os.path.join(MEMORY_DIR, "current_plan.json")

STATUSES = ("pending", "in_progress", "done", "cancelled")

# Parallel tool dispatch can create/update several tasks in one turn.
_LOCK = threading.RLock()


def _now():
    return datetime.now().isoformat(timespec="seconds")


def _read_json(path, default):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, json.JSONDecodeError):
        return default


def _write_json(path, data):
    os.makedirs(MEMORY_DIR, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, ensure_ascii=False)
    os.replace(tmp, path)


def _load_tasks():
    data = _read_json(TASKS_FILE, {})
    if not isinstance(data, dict):
        data = {}
    tasks = data.get("tasks")
    if not isinstance(tasks, list):
        tasks = []
    tasks = [t for t in tasks if isinstance(t, dict) and "id" in t]
    try:
        next_id = max(1, int(data.get("next_id", 1)))
    except (TypeError, ValueError):
        next_id = 1
    return {"next_id": next_id, "tasks": tasks}


def _find(tasks, task_id):
    raw = str(task_id or "").strip().lower().replace("task", "").strip().lstrip("#").strip()
    for t in tasks:
        if str(t.get("id")) == raw:
            return t
    return None


def _normalize_status(status):
    s = str(status or "").strip().lower().replace("-", "_").replace(" ", "_")
    aliases = {
        "complete": "done", "completed": "done", "finished": "done",
        "inprogress": "in_progress", "doing": "in_progress",
        "todo": "pending", "canceled": "cancelled",
    }
    return aliases.get(s, s)


def task_create(title, notes="", steps=""):
    title = str(title or "").strip()
    if not title:
        return "Task error: title is required."
    if isinstance(steps, (list, tuple)):
        step_list = [str(s).strip() for s in steps if str(s).strip()]
    else:
        raw_steps = str(steps or "")
        if "\n" not in raw_steps and ";" in raw_steps:
            raw_steps = raw_steps.replace(";", "\n")
        step_list = [ln.strip(" -•\t") for ln in raw_steps.splitlines() if ln.strip()]
    with _LOCK:
        data = _load_tasks()
        tid = data["next_id"]
        data["tasks"].append({
            "id": tid, "title": title,
            "notes": str(notes or "").strip(),
            "steps": step_list,
            "status": "pending",
            "created_at": _now(),
            "updated_at": _now(),
        })
        data["next_id"] = tid + 1
        _write_json(TASKS_FILE, data)
    return f"Created task #{tid}: {title} (pending, {len(step_list)} steps)"


def task_list(status="", limit=20):
    data = _load_tasks()
    wanted = _normalize_status(status)
    if wanted in ("", "all", "any"):
        wanted = ""
    elif wanted not in STATUSES:
        return f"Task error: unknown status '{status}'. Use one of: {', '.join(STATUSES)}."
    try:
        limit = max(1, min(100, int(limit)))
    except (TypeError, ValueError):
        limit = 20
    tasks = [t for t in data["tasks"] if not wanted or t.get("status") == wanted]
    if not tasks:
        return "No tasks found." + (f" (status={wanted})" if wanted else "")
    tasks = tasks[-limit:]
    lines = [f"{len(tasks)} task(s):"]
    for t in tasks:
        lines.append(f"#{t['id']} ({t.get('status', 'pending')}) {t.get('title', '')}")
        if t.get("notes"):
            lines.append(f"   note: {t['notes']}")
        for i, step in enumerate(t.get("steps") or [], 1):
            lines.append(f"   {i}. {step}")
    return "\n".join(lines)


def task_update(task_id, status="", notes="", title=""):
    with _LOCK:
        data = _load_tasks()
        task = _find(data["tasks"], task_id)
        if not task:
            return f"Task error: no task '{task_id}'."
        changed = []
        if status:
            new_status = _normalize_status(status)
            if new_status not in STATUSES:
                return f"Task error: unknown status '{status}'. Use one of: {', '.join(STATUSES)}."
            if new_status != task.get("status"):
                task["status"] = new_status
                changed.append(f"status={new_status}")
        if notes:
            task["notes"] = str(notes).strip()
            changed.append("notes")
        if title:
            task["title"] = str(title).strip()
            changed.append("title")
        if not changed:
            return f"Task #{task['id']} unchanged."
        task["updated_at"] = _now()
        _write_json(TASKS_FILE, data)
    return f"Updated task #{task['id']}: {', '.join(changed)}."


def task_cancel(task_id):
    return task_update(task_id, status="cancelled")


def save_plan(task, plan_text):
    task = str(task or "").strip()
    plan_text = str(plan_text or "").strip()
    if not task or not plan_text:
        return False
    _write_json(PLAN_FILE, {
        "task": task, "plan": plan_text,
        "created_at": _now(), "status": "ready",
    })
    return True


def load_plan():
    data = _read_json(PLAN_FILE, None)
    return data if isinstance(data, dict) and data.get("plan") else None


def clear_plan():
    try:
        os.remove(PLAN_FILE)
        return True
    except FileNotFoundError:
        return False


def format_plan(data=None):
    data = data if data is not None else load_plan()
    if not data:
        return "No saved plan. Use /plan <task> to draft one."
    return (f"Task: {data.get('task', '')}\n"
            f"Created: {data.get('created_at', '')}\n"
            f"Status: {data.get('status', 'ready')}\n\n"
            f"{data.get('plan', '')}")


def mark_plan_executed():
    data = load_plan()
    if not data:
        return
    data["status"] = "executed"
    data["executed_at"] = _now()
    _write_json(PLAN_FILE, data)
