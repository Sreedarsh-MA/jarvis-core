"""
JARVIS Self-Modification & Style-Learning Core.

Gives JARVIS authorized ability to change itself:
  - Learn response patterns (styles) and always reply in them.
  - Edit its own source files (with automatic backup + audit trail).
  - Update its own profile.
Also centralizes the audit log and permission tiers used by the agent loop.
"""
import os
import re
import json
import time
import shutil
import ast
import jarvis_memory_v2 as vmem

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
MEMORY_DIR = os.path.join(BASE_DIR, "JARVIS_MEMORY")
BACKUPS_DIR = os.path.join(BASE_DIR, "JARVIS_BACKUPS")
AUDIT_LOG = os.path.join(MEMORY_DIR, "audit.log")
STYLE_FILE = os.path.join(MEMORY_DIR, "response_patterns.json")
PROFILE_FILE = os.path.join(BASE_DIR, "jarvis_profile.json")

os.makedirs(MEMORY_DIR, exist_ok=True)
os.makedirs(BACKUPS_DIR, exist_ok=True)

# Files JARVIS is allowed to modify about itself.
SELF_EDITABLE_FILES = {
    "jarvis.py",
    "jarvis_tools.py",
    "jarvis_self.py",
    "jarvis_schemas.py",
    "jarvis_github.py",
    "jarvis_tutor.py",
    "jarvis_profile.json",
}

# Knowledge Base Files
KNOWLEDGE_BASE = {
    "user": os.path.join(MEMORY_DIR, "user_facts.json"),
    "project": os.path.join(MEMORY_DIR, "project_knowledge.json"),
    "preference": os.path.join(MEMORY_DIR, "preference_map.json"),
}

# Permission tiers
# SAFE: run automatically, no confirmation.
SAFE_TOOLS = {
    "get_system_stats", "list_processes", "list_windows", "get_battery",
    "find_files", "get_clipboard", "list_skills", "web_search", "web_browse",
    "see_screen", "video_see", "list_response_patterns", "remember", "show_notification",
    "recall_memory", "save_fact", "recall_fact",
    "list_scheduled_tasks", "image_resize", "merge_pdfs", "video_trim",
    "auto_video", "video_shots", "video_thumbs", "subtitle_clean",
    "github_status", "github_list_repos", "github_repo_info",
    "github_search", "tutor_lesson", "tutor_progress", "hf_search", "sfx_search",
    "morning_brief", "day_plan", "daily_study_brief", "explain_error", "quiz_me", "breach_check",
    "read_document", "mcp_servers", "mcp_list_tools",
    "cli_anything_list", "cli_mcp_list",
    "helpdesk_generate", "helpdesk_dashboard", "helpdesk_my_tickets",
    "helpdesk_view_ticket", "helpdesk_update_ticket", "helpdesk_create_ticket",
    "win_get_ui_tree", "create_folder",
    "task_create", "task_list", "task_update", "task_cancel",
    "classroom_create", "classroom_list", "classroom_play", "classroom_answer",
    "academic_create", "academic_list", "academic_write", "academic_review",
    "academic_revise", "academic_export", "humanize_text",
    "macro_list", "pointer_position",
}
# REVIEW: require confirmation for changes.
REVIEW_TOOLS = {
    "move_files", "bulk_rename", "rename_item", "zip_folder", "unzip_file", "organize_folder",
    "set_clipboard", "update_profile", "learn_skill", "run_skill",
    "learn_response_pattern", "forget_response_pattern", "win_type_text",
    "skill_from_trace", "mcp_call", "web_task",
    "github_commit_push", "github_sync_learning", "github_create_repo",
    "github_create_issue", "github_init_and_push", "macro_record",
    "mouse_click", "mouse_scroll", "type_text", "press_key", "press_hotkey",
    "cli_anything",
    "cli_mcp_add", "cli_mcp_remove",
    "artcraft", "artcraft_run", "remotion_render", "video_project", "broll_search",
}
# CRITICAL: Hard destructive, always ask + audit.
CRITICAL_TOOLS = {
    "run_powershell", "run_macro", "kill_process", "shutdown_pc", "sleep_pc", "lock_screen",
    "create_scheduled_task", "remove_scheduled_task", "self_edit", "test_code",
    "win_verify_and_act", "win_click_element", "macro_play", "macro_delete",
}

DESTRUCTIVE_PATTERNS = [
    r"\bRemove-Item\b", r"\bdel\b", r"\brmdir\b", r"\brm\s+-[rRfF]",
    r"\bStop-Process\b", r"\bkill\b", r"\bFormat-Volume\b", r"\bClear-Disk\b",
    r"\bSet-ExecutionPolicy\b", r"\breg\s+delete\b", r"\bRemove-Partition\b",
    r"\bDrop-Database\b", r"\bshutdown\b", r"\brestart-computer\b",
    r"\bDisable-NetAdapter\b", r"\bschtasks\s+/delete\b", r"\btaskkill\b",
]


def is_destructive_command(command):
    return any(re.search(p, command, re.IGNORECASE) for p in DESTRUCTIVE_PATTERNS)


def audit_log(action, details="", status="ok"):
    """Append a JSON-lines entry recording every consequential action."""
    try:
        entry = {
            "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
            "action": action,
            "status": status,
            "details": str(details)[:500],
        }
        with open(AUDIT_LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")
    except Exception:
        pass


# ---- Response-pattern (style) learning -------------------------------------
def _load_patterns():
    if os.path.exists(STYLE_FILE):
        try:
            with open(STYLE_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}
    return {}


def _save_patterns(patterns):
    with open(STYLE_FILE, "w", encoding="utf-8") as f:
        json.dump(patterns, f, indent=2, ensure_ascii=False)


def learn_response_pattern(name, instruction):
    """Teach JARVIS a response style. It will follow this on every reply."""
    try:
        name = re.sub(r'[^a-zA-Z0-9_]', '', str(name).strip().lower()) or "default"
        instruction = str(instruction).strip()
        if not instruction:
            return "Error: Pattern instruction is empty."
        patterns = _load_patterns()
        patterns[name] = instruction
        _save_patterns(patterns)
        audit_log("learn_response_pattern", f"{name}: {instruction[:120]}")
        return f"Success: Response pattern '{name}' learned. I will now respond in this style."
    except Exception as e:
        return f"Error learning response pattern: {e}"


def list_response_patterns():
    patterns = _load_patterns()
    if not patterns:
        return "No response patterns learned yet."
    return "\n".join(f"• {k}: {v}" for k, v in patterns.items())


def forget_response_pattern(name):
    patterns = _load_patterns()
    key = str(name).strip().lower()
    if key in patterns:
        del patterns[key]
        _save_patterns(patterns)
        audit_log("forget_response_pattern", key)
        return f"Success: Response pattern '{key}' forgotten."
    return f"Error: No pattern named '{key}'."


# ---- Long-term Memory (Fact-based) -----------------------------------------

def _load_kb(category):
    path = KNOWLEDGE_BASE.get(category)
    if not path or not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}

def _save_kb(category, data):
    path = KNOWLEDGE_BASE.get(category)
    if not path:
        return False
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
        return True
    except Exception:
        return False

def save_fact(category, key, value):
    """Save a specific fact into the knowledge base."""
    category = category.strip().lower()
    if category not in KNOWLEDGE_BASE:
        return f"Error: Invalid category '{category}'. Use user, project, or preference."

    data = _load_kb(category)
    data[key] = value
    if _save_kb(category, data):
        vmem.store_memory(f"{category} fact: {key} = {value}",
                          {"type": "fact", "category": category, "key": str(key)})
        audit_log("save_fact", f"{category} | {key} = {str(value)[:50]}")
        return f"Success: Fact stored in {category} memory."
    return "Error: Failed to save fact."

def recall_fact(category, keyword):
    """Search a category by exact/partial key, then semantic memory."""
    category = category.strip().lower()
    if category not in KNOWLEDGE_BASE:
        return f"Error: Invalid category '{category}'."

    data = _load_kb(category)
    if not data:
        return "No knowledge found in this category."

    keyword = keyword.strip().lower()
    for k, v in data.items():
        if k.lower() == keyword:
            return f"Fact found: {k} -> {v}"

    matches = [f"{k}: {v}" for k, v in data.items() if keyword in k.lower() or keyword in str(v).lower()]
    if matches:
        return "Related facts found:\n" + "\n".join(matches)

    vector_hits = vmem.recall_memory(f"{category} {keyword}")
    if not vector_hits.startswith(("No memories", "No relevant")):
        return f"No exact fact. Semantically related memories:\n{vector_hits}"
    return f"No facts found matching '{keyword}'."

def update_kb_fact(category, key, value):
    """Update an existing fact."""
    return save_fact(category, key, value)

def get_knowledge_base_text():
    """Formatted block of all memories for system prompt."""
    all_kb = ""
    for cat, path in KNOWLEDGE_BASE.items():
        data = _load_kb(cat)
        if data:
            all_kb += f"\n{cat.upper()} MEMORY:\n"
            for k, v in data.items():
                all_kb += f"- {k}: {v}\n"
    return all_kb


def get_response_patterns_text():
    """Formatted block injected into the system prompt."""
    patterns = _load_patterns()
    if not patterns:
        return ""
    lines = "\n".join(f"- {k}: {v}" for k, v in patterns.items())
    return (
        "\nRESPONSE PATTERNS (STYLE CONTRACT):\n"
        "The user taught you these response styles. You MUST format every reply "
        "to follow ALL applicable patterns below:\n" + lines + "\n"
    )


# ---- Profile self-update ----------------------------------------------------
def update_profile(field, value):
    """Update a field in jarvis_profile.json (backs up first)."""
    try:
        with open(PROFILE_FILE, "r", encoding="utf-8") as f:
            profile = json.load(f)
        backup_file(PROFILE_FILE)
        # Attempt to preserve list type for known list fields
        if field in ("goals", "installed_tools") and not isinstance(value, list):
            value = [v.strip() for v in str(value).split(",") if v.strip()]
        profile[field] = value
        with open(PROFILE_FILE, "w", encoding="utf-8") as f:
            json.dump(profile, f, indent=2, ensure_ascii=False)
        audit_log("update_profile", f"{field}={value}")
        return f"Success: Profile field '{field}' updated to {value}."
    except Exception as e:
        return f"Error updating profile: {e}"


# ---- Self source-code editing ----------------------------------------------
def backup_file(path):
    """Copy a file into JARVIS_BACKUPS with a timestamp. Returns backup path."""
    try:
        if not os.path.exists(path):
            return None
        stamp = time.strftime("%Y%m%d_%H%M%S")
        name = os.path.basename(path)
        dest = os.path.join(BACKUPS_DIR, f"{name}.{stamp}.bak")
        shutil.copy2(path, dest)
        return dest
    except Exception:
        return None


def self_edit(file_name, search, replace):
    """
    Authorized self-modification: replace the first occurrence of `search`
    with `replace` inside one of JARVIS's own source files. Always backs up
    first and writes an audit entry. Restricted to SELF_EDITABLE_FILES.
    """
    try:
        file_name = os.path.basename(str(file_name).strip())
        if file_name not in SELF_EDITABLE_FILES:
            return f"Error: '{file_name}' is not a self-editable file. Allowed: {', '.join(sorted(SELF_EDITABLE_FILES))}"
        path = os.path.join(BASE_DIR, file_name)
        if not os.path.exists(path):
            return f"Error: File '{file_name}' not found."
        with open(path, "r", encoding="utf-8") as f:
            content = f.read()
        if search not in content:
            return f"Error: search text not found in {file_name}. No changes made."
        if content.count(search) > 1:
            return f"Error: search text is ambiguous ({content.count(search)} matches). Provide more context."

        backup = backup_file(path)
        new_content = content.replace(search, replace, 1)

        # Validate syntax before writing to prevent breaking JARVIS
        if file_name.endswith(".py"):
            try:
                ast.parse(new_content)
            except SyntaxError as se:
                return f"Error: Self-edit aborted. The change introduces a Python SyntaxError: {se}."
        elif file_name.endswith(".json"):
            try:
                json.loads(new_content)
            except Exception as je:
                return f"Error: Self-edit aborted. The change introduces invalid JSON: {je}."

        with open(path, "w", encoding="utf-8") as f:
            f.write(new_content)
        audit_log("self_edit", f"{file_name} (backup: {os.path.basename(backup) if backup else 'none'})")
        return (f"Success: Edited {file_name}. Backup saved to JARVIS_BACKUPS. "
                f"Restart JARVIS for code changes to take effect.")
    except Exception as e:
        return f"Error during self-edit: {e}"


def read_audit(limit=20):
    """Return the last `limit` audit entries formatted nicely."""
    if not os.path.exists(AUDIT_LOG):
        return "Audit log is empty."
    with open(AUDIT_LOG, "r", encoding="utf-8") as f:
        lines = f.readlines()[-limit:]
    if not lines:
        return "Audit log is empty."
    
    formatted = []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
            ts = item.get("ts", "")
            act = item.get("action", "")
            stat = (item.get("status", "") or "ok").upper()
            detail = item.get("details", "")
            color = "[green]" if stat == "OK" else ("[red]" if stat in ("ERROR", "DENIED") else "[yellow]")
            formatted.append(f"{ts} | {color}{stat:<6}[/] | [bold cyan]{act:<22}[/] {detail[:70]}")
        except Exception:
            formatted.append(line)
    return "\n".join(formatted)
