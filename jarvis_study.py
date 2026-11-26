"""
JARVIS daily briefs, quiz bank, and Socratic error explanations.

Everything here is deterministic and local: no extra model calls and no
embeddings. The agent model reads the returned text and presents it.
"""
import json
import os
import random
import re
from datetime import datetime, timedelta

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
MEMORY_DIR = os.path.join(BASE_DIR, "JARVIS_MEMORY")
QUIZ_HISTORY = os.path.join(MEMORY_DIR, "quiz_history.json")

os.makedirs(MEMORY_DIR, exist_ok=True)


# ----------------- Quiz bank -----------------
_LEVEL = {"easy": 1, "medium": 2, "hard": 3}

QUESTION_BANK = {
    "python-basics": {
        "keywords": ("variables", "data types", "casting", "operators", "f-string", "basics"),
        "questions": [
            ("easy", "What is the difference between `=` and `==`?",
             "`=` assigns a value to a name; `==` compares two values and returns a bool."),
            ("easy", "What does `int(\"7\") + 3` evaluate to?",
             "10 (int 7 + int 3)."),
            ("easy", "Which type is the result of `3 / 2` in Python 3?",
             "float: 1.5. Use `//` for floor division."),
            ("medium", "What is the difference between `list` and `tuple`?",
             "A list is mutable; a tuple is immutable and hashable when its items are."),
            ("medium", "What does `f\"{2 + 2}\"` produce?",
             "The string \"4\"."),
            ("hard", "What is the result of `bool(\"False\")` and why?",
             "True: any non-empty string is truthy, including the text \"False\"."),
        ],
    },
    "data-structures": {
        "keywords": ("list", "lists", "dict", "dictionary", "set", "tuple", "stack", "queue"),
        "questions": [
            ("easy", "What does `lst.append(x)` return?",
             "None. It mutates the list in place."),
            ("easy", "How do you check whether a key exists in a dict `d`?",
             "`key in d` (or `d.get(key)` to get a default)."),
            ("medium", "What does `lst[1:4]` return?",
             "A new list containing items at indexes 1, 2 and 3 (index 4 excluded)."),
            ("medium", "What is the difference between `lst.pop()` and `lst.remove(v)`?",
             "`pop()` removes by index and returns the item; `remove(v)` deletes the first matching value and returns None."),
            ("hard", "Why is set membership usually faster than list membership?",
             "Sets use a hash table, so lookup is O(1) on average; lists scan in O(n)."),
            ("hard", "What does `sorted(d.items())` sort by?",
             "Tuple ordering: first by key, then by value when keys are equal."),
        ],
    },
    "functions": {
        "keywords": ("function", "functions", "args", "kwargs", "lambda", "scope", "return"),
        "questions": [
            ("easy", "What does a Python function return when it has no return statement?",
             "None."),
            ("easy", "What do `*args` and `**kwargs` collect?",
             "`*args` collects extra positional arguments as a tuple; `**kwargs` collects extra keyword arguments as a dict."),
            ("medium", "Why is `def f(items=[])` considered dangerous?",
             "The default list is created once and shared across calls, so mutations leak between calls."),
            ("medium", "What is LEGB?",
             "Python's name lookup order: Local, Enclosing, Global, Built-in."),
            ("hard", "What is a lambda, and what can it not contain?",
             "An anonymous single-expression function; it cannot contain statements such as assignment or multiple lines."),
            ("hard", "What is the difference between `return f` and `return f()`?",
             "The first returns the function object; the second calls it and returns its result."),
        ],
    },
    "oop": {
        "keywords": ("oop", "class", "classes", "object", "inheritance", "self", "constructor"),
        "questions": [
            ("easy", "What is `self` in a method?",
             "A reference to the instance the method was called on."),
            ("easy", "What is the purpose of `__init__`?",
             "It initializes a new instance's attributes when the class is called."),
            ("medium", "Class attribute vs instance attribute?",
             "A class attribute is shared by all instances; an instance attribute is stored per object."),
            ("medium", "What does `super().__init__()` do?",
             "Calls the parent class initializer, usually from a subclass."),
            ("hard", "What does the `@property` decorator change?",
             "It makes a method readable like an attribute while still running code on access."),
            ("hard", "When is `__str__` used instead of `__repr__`?",
             "`__str__` for human-readable output (print/format); `__repr__` for unambiguous debugging output."),
        ],
    },
    "exceptions": {
        "keywords": ("exception", "exceptions", "try", "except", "error handling", "finally"),
        "questions": [
            ("easy", "Which block runs only when no exception was raised?",
             "`else`."),
            ("easy", "Which block always runs, with or without an exception?",
             "`finally`."),
            ("medium", "Why should you avoid a bare `except:`?",
             "It catches everything, including KeyboardInterrupt and SystemExit, and hides real bugs."),
            ("medium", "What is the difference between `raise` and `raise e`?",
             "A bare `raise` re-raises the current exception with its original traceback; `raise e` can reset or duplicate it."),
            ("hard", "Does `finally` run when the try block returns?",
             "Yes. It runs before the function actually returns."),
            ("hard", "What exception does a missing dict key raise?",
             "KeyError."),
        ],
    },
    "git": {
        "keywords": ("git", "commit", "branch", "push", "merge", "repo"),
        "questions": [
            ("easy", "What does `git status` show?",
             "The state of the working tree and index: changed, staged and untracked files."),
            ("easy", "Commit vs push?",
             "Commit records a local snapshot; push uploads commits to a remote."),
            ("medium", "What does `git add` actually do?",
             "Stages changes for the next commit."),
            ("medium", "What is a branch?",
             "A movable pointer to a commit; it isolates lines of work."),
            ("hard", "What does `git reset --hard` do to uncommitted work?",
             "Discards working-tree changes and resets the branch to the target commit. It is destructive."),
            ("hard", "What is the purpose of `.gitignore`?",
             "It tells git which untracked paths to ignore."),
        ],
    },
    "networking": {
        "keywords": ("network", "networking", "dns", "tcp", "udp", "ip", "subnet", "ping", "dhcp"),
        "questions": [
            ("easy", "What does DNS do?",
             "Translates human names (example.com) into IP addresses."),
            ("easy", "Which port does HTTPS use by default?",
             "443."),
            ("medium", "TCP vs UDP?",
             "TCP is connection-oriented and reliable/ordered; UDP is connectionless with no delivery guarantee."),
            ("medium", "Which protocol does `ping` use?",
             "ICMP echo request/reply."),
            ("hard", "What does a subnet mask separate?",
             "The network portion of an address from the host portion."),
            ("hard", "What does DHCP provide?",
             "Automatic IP configuration: address, subnet mask, gateway and DNS servers."),
        ],
    },
    "security": {
        "keywords": ("security", "password", "phishing", "hashing", "mfa", "encryption", "malware"),
        "questions": [
            ("easy", "What is phishing?",
             "A deceptive message or site that tricks a user into revealing credentials or running malware."),
            ("easy", "Why is reusing passwords dangerous?",
             "One breach enables credential stuffing against every other account."),
            ("medium", "Hashing vs encryption?",
             "Hashing is one-way; encryption is reversible with the right key."),
            ("medium", "What is multi-factor authentication (MFA)?",
             "Requiring two or more independent factors: know, have, or are."),
            ("hard", "What is a salt in password storage?",
             "Random data added before hashing so identical passwords produce different hashes and rainbow tables fail."),
            ("hard", "What is the principle of least privilege?",
             "Grant only the minimum permissions needed to perform the task."),
        ],
    },
    "ai-ml": {
        "keywords": ("ml", "machine learning", "ai", "model", "neural", "llm", "training", "overfitting"),
        "questions": [
            ("easy", "Supervised vs unsupervised learning?",
             "Supervised uses labeled targets; unsupervised finds structure in unlabeled data."),
            ("easy", "What is a token in an LLM?",
             "A subword unit of text produced by the tokenizer; models predict the next token."),
            ("medium", "What is overfitting?",
             "The model memorizes training data and generalizes poorly to new data."),
            ("medium", "Why split data into train/validation/test?",
             "Train to fit, validation to tune, test for an unbiased final estimate."),
            ("hard", "What is a confusion matrix?",
             "A table of true/false positives and negatives summarizing classifier errors."),
            ("hard", "What does inference mean?",
             "Running a trained model to produce predictions, with no weight updates."),
        ],
    },
}


def _load_quiz_history():
    if not os.path.exists(QUIZ_HISTORY):
        return []
    try:
        with open(QUIZ_HISTORY, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _match_topic(topic):
    t = topic.strip().lower()
    if not t:
        return None
    for key in QUESTION_BANK:
        if key in t:
            return key
    for key, data in QUESTION_BANK.items():
        if any(k in t for k in data["keywords"]):
            return key
    return None


def _record_quiz_result(topic, score, total):
    try:
        s = int(str(score).strip())
        t = int(str(total).strip())
    except (TypeError, ValueError):
        return "Error: score and total must be integers (e.g. score=4, total=5)."
    if t <= 0 or s < 0 or s > t:
        return "Error: total must be > 0 and score must be between 0 and total."

    entry = {
        "topic": topic,
        "score": s,
        "total": t,
        "percent": round(s / t * 100),
        "ts": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }
    hist = _load_quiz_history()
    hist.append(entry)
    try:
        with open(QUIZ_HISTORY, "w", encoding="utf-8") as f:
            json.dump(hist[-200:], f, indent=2, ensure_ascii=False)
    except Exception as e:
        return f"Error saving quiz result: {e}"

    same = [h for h in hist if str(h.get("topic", "")).lower() == topic.lower() and h.get("total")]
    avg = round(sum(h["score"] / h["total"] * 100 for h in same) / len(same))
    return (f"Logged quiz result: {topic} {s}/{t} ({entry['percent']}%). "
            f"Topic average: {avg}% over {len(same)} quiz(zes).")


def quiz_me(topic, num_questions=5, difficulty="medium", score=None, total=None):
    """Serve questions from the local bank, or log a completed score."""
    topic = str(topic or "").strip()

    def _as_int(value):
        try:
            return int(str(value).strip())
        except (TypeError, ValueError):
            return None

    score_n = _as_int(score)
    total_n = _as_int(total)
    # Models often fill optional ints with 0 when starting a quiz; that must
    # mean "new quiz", not "grade a 0/0 result".
    if total_n is not None and total_n > 0:
        return _record_quiz_result(topic or "general", 0 if score_n is None else score_n, total_n)
    if score_n is not None and score_n > 0:
        return "Error: include total with score (e.g. score=4, total=5) to record a quiz."
    if not topic:
        return ("Error: provide a topic (" + ", ".join(QUESTION_BANK) +
                ") or 'general', e.g. quiz_me(topic='data-structures').")

    try:
        n = int(num_questions)
    except (TypeError, ValueError):
        n = 5
    n = max(1, min(10, n))
    difficulty = str(difficulty or "medium").strip().lower()
    level = _LEVEL.get(difficulty, 2)

    key = _match_topic(topic)
    if key is None and topic.lower() not in ("general", "mixed", "any"):
        return (f"No local question bank for '{topic}'. Generate {n} {difficulty} questions yourself, "
                f"numbered 1-{n}, and keep the answer key hidden until the user replies.")

    if key:
        all_q = list(QUESTION_BANK[key]["questions"])
        label = key
    else:
        all_q = [q for data in QUESTION_BANK.values() for q in data["questions"]]
        label = "general"

    rng = random.SystemRandom()
    pool = [q for q in all_q if _LEVEL[q[0]] <= level]
    if not pool:
        pool = list(all_q)
    if len(pool) < n:
        leftovers = [q for q in all_q if q not in pool]
        rng.shuffle(leftovers)
        pool += leftovers[:n - len(pool)]

    picked = pool if len(pool) <= n else rng.sample(pool, n)

    lines = [f"Quiz: {label} | {difficulty} | {len(picked)} question(s)", ""]
    for i, (_, q, _) in enumerate(picked, 1):
        lines.append(f"{i}. {q}")
    lines += ["", "Answer key (do NOT reveal until the user has answered):"]
    for i, (_, _, a) in enumerate(picked, 1):
        lines.append(f"{i}. {a}")
    return "\n".join(lines)


# ----------------- Error knowledge base -----------------
ERROR_KB = {
    "NameError": (
        "A variable or function was used before it was defined or imported.",
        "typo or wrong case in the name; using a variable only assigned inside a branch; missing import.",
        "Check the exact spelling at the definition and at the use; Python is case-sensitive.",
        "Define the name before the line that reads it, or fix the spelling/import.",
    ),
    "UnboundLocalError": (
        "A name is treated as local (assigned somewhere in the function) but read before that assignment runs.",
        "assigning to a variable after reading it in the same function; using += on a parameter.",
        "Look for an assignment to that name later in the same function.",
        "Move the assignment above the read, or declare `global`/`nonlocal` if that is truly intended.",
    ),
    "ModuleNotFoundError": (
        "Python cannot find the module you tried to import.",
        "package not installed; running with a different interpreter or venv; wrong module name.",
        "Confirm the interpreter with `python -c \"import sys; print(sys.executable)\"` and check the venv is active.",
        "Install it with `python -m pip install <name>` using the same interpreter that runs the script.",
    ),
    "ImportError": (
        "The module exists but a name inside it could not be imported.",
        "wrong symbol name; circular import; installed version lacks the symbol.",
        "Check the module's actual attributes/version before changing the import.",
        "Fix the symbol name, break the circular import, or upgrade/downgrade the package.",
    ),
    "IndentationError": (
        "Indentation is not consistent with Python's block structure.",
        "mixed tabs and spaces; a block body not indented; unexpected indent.",
        "Show whitespace (in VS Code: View > Render Whitespace) around the reported line.",
        "Use 4 spaces consistently for each block level.",
    ),
    "TabError": (
        "Tabs and spaces are mixed in a way Python cannot reconcile.",
        "copy-pasted code; editor tab settings.",
        "Check the file for literal tab characters.",
        "Convert indentation to spaces.",
    ),
    "SyntaxError": (
        "The code violates Python's grammar and cannot be parsed.",
        "missing colon/comma/bracket; unclosed string; `=` used instead of `==` in a condition; invalid keyword placement.",
        "Read the caret position: Python reports where parsing failed, which is often just after the real mistake.",
        "Fix the punctuation the caret points near, then re-run.",
    ),
    "TypeError": (
        "An operation was applied to a value of the wrong type, or with the wrong number of arguments.",
        "string + int; calling a non-callable; wrong argument count; None where a value was expected.",
        "Print `type(value)` for each operand right before the failing line.",
        "Convert explicitly (int(), str()) or fix the function signature/call.",
    ),
    "KeyError": (
        "A dictionary lookup used a key that does not exist.",
        "typo in the key; key added conditionally; reading before writing.",
        "Print `list(d.keys())` just before the lookup.",
        "Use `d.get(key, default)` or guard with `if key in d`.",
    ),
    "IndexError": (
        "A sequence index is outside the valid range.",
        "off-by-one; empty list; assuming a non-empty result.",
        "Print `len(seq)` and the index right before the access.",
        "Guard the length or iterate directly instead of indexing.",
    ),
    "AttributeError": (
        "The object does not have the attribute or method you used.",
        "None returned where an object was expected; wrong type; typo in the method name.",
        "Print `type(obj)` and `dir(obj)` to see what is actually available.",
        "Fix the upstream value (often a function returning None) or use the correct attribute.",
    ),
    "ValueError": (
        "The type is right but the value is not acceptable for the operation.",
        "int(\"abc\"); unpacking the wrong number of values; invalid literal for a parser.",
        "Print the exact value and where it came from.",
        "Validate/convert the value before passing it.",
    ),
    "ZeroDivisionError": (
        "Division or modulo by zero.",
        "empty collection used as a denominator; missing guard.",
        "Check the denominator's value and origin.",
        "Guard with `if denominator:` or define a fallback.",
    ),
    "FileNotFoundError": (
        "The path does not exist from the current working directory.",
        "relative path resolved against the wrong cwd; typo; missing file; wrong extension.",
        "Print `os.getcwd()` and `os.path.abspath(path)`.",
        "Use an absolute path or build it with `os.path.join(os.path.dirname(__file__), ...)`.",
    ),
    "PermissionError": (
        "The OS denied access to the file or resource.",
        "file open in another program; protected system path; missing admin rights.",
        "Check whether the file is read-only or open elsewhere.",
        "Close the other handle, choose a user-writable path, or run with the required rights.",
    ),
    "RecursionError": (
        "The recursion limit was exceeded.",
        "missing base case; base case never reached; recursive call with unchanged input.",
        "Trace one call: what changes between calls, and when should it stop?",
        "Add or fix the base case and ensure each call moves toward it.",
    ),
    "JSONDecodeError": (
        "The text is not valid JSON.",
        "empty response; HTML error page parsed as JSON; trailing commas; single quotes.",
        "Print the first 200 characters of the raw payload.",
        "Validate the payload before parsing and handle non-200 responses separately.",
    ),
    "UnicodeDecodeError": (
        "Bytes could not be decoded with the chosen encoding.",
        "reading a non-UTF-8 file (often cp1252 on Windows) as UTF-8.",
        "Check the file's actual encoding before decoding.",
        "Pass `encoding=\"utf-8\"` with `errors=\"replace\"`, or use the correct encoding.",
    ),
    "OSError": (
        "A general operating-system level failure.",
        "invalid path, disk full, device unavailable, network share dropped.",
        "Read the errno/message carefully; it usually names the failing path.",
        "Fix the path/permissions/space, then retry.",
    ),
    "ConnectionError": (
        "A network connection could not be established or was dropped.",
        "no internet; wrong host/port; firewall; service down.",
        "Test the host with ping/curl before changing code.",
        "Add a timeout and retry/backoff, or fix the endpoint.",
    ),
    "TimeoutError": (
        "An operation exceeded its time limit.",
        "slow server; no timeout set; blocking call.",
        "Measure how long the call actually takes.",
        "Set an explicit timeout and handle the timeout path.",
    ),
    "MemoryError": (
        "Python ran out of memory.",
        "loading a huge file at once; unbounded cache/list growth.",
        "Check the data size before loading it.",
        "Stream the data (chunks/iterators) or reduce the working set.",
    ),
    "AssertionError": (
        "An `assert` condition evaluated to false.",
        "assumption violated; stale test expectation.",
        "Look at the failing condition and what actually holds.",
        "Fix the code or the expectation; do not delete the assert to silence it.",
    ),
    "StopIteration": (
        "An iterator has no more items.",
        "calling next() past the end; mixing iterator protocols incorrectly.",
        "Check whether the loop actually has elements.",
        "Use `next(it, default)` or a `for` loop.",
    ),
    "KeyboardInterrupt": (
        "The user pressed Ctrl+C.",
        "manual interrupt, not a code bug.",
        "Nothing to fix unless it happens without input.",
        "Ignore it, or catch it only around cleanup code.",
    ),
    "RuntimeError": (
        "A generic error raised when no more specific exception applies.",
        "event-loop misuse; thread/generator protocol violations; library-specific conditions.",
        "Read the message: libraries usually explain the violated condition.",
        "Fix the protocol usage described in the message.",
    ),
}

_ERR_TYPE_RE = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*(?:Error|Exception|Warning|Interrupt|Exit))\b")
_FRAME_RE = re.compile(r'File "([^"]+)", line (\d+)(?:, in (.+))?')


def explain_error(error_text, context=""):
    """Explain a pasted traceback with a local, Socratic knowledge base."""
    text = str(error_text or "").strip()
    if not text:
        return "Error: paste the traceback or the final error line (e.g. NameError: name 'x' is not defined)."

    matches = _ERR_TYPE_RE.findall(text)
    err = matches[-1] if matches else ""
    msg = ""
    if err:
        found = [m.strip() for m in re.findall(re.escape(err) + r"\s*:\s*(.*)", text) if m.strip()]
        msg = found[-1][:200] if found else ""

    lines = [f"[ERROR EXPLAIN] {err}" + (f": {msg}" if msg else "") if err else "[ERROR EXPLAIN]"]
    if not err:
        lines.append("No exception type was found in that text.")
        lines.append("Hint: include the last line of the traceback (it ends with NamesLikeThisError: message).")
        return "\n".join(lines)

    entry = ERROR_KB.get(err)
    if entry:
        meaning, causes, hint, fix = entry
        lines += [
            f"What it means: {meaning}",
            f"Likely causes: {causes}",
            f"Hint (do not hand over the answer yet): {hint}",
            f"Fix pattern: {fix}",
        ]
    else:
        lines.append("What it means: no local entry for this exception type.")
        lines.append("Hint: read the final two traceback lines; the innermost frame and message usually name the failing operation.")

    frames = _FRAME_RE.findall(text)
    if frames:
        path, lineno, func = frames[-1]
        lines.append(f"Last frame: {path}, line {lineno}" + (f", in {func.strip()}" if func.strip() else ""))
        tb_lines = text.splitlines()
        for i, line in enumerate(tb_lines):
            if "line " + lineno in line and path in line:
                if i + 1 < len(tb_lines):
                    src = tb_lines[i + 1].strip()
                    if src and len(src) <= 160:
                        lines.append(f"Code: {src}")
                break

    if context and str(context).strip():
        lines.append(f"User context: {str(context).strip()[:300]}")
    lines.append("Teaching mode: give the meaning and the hint first; ask the user to predict the fix before showing the pattern.")
    return "\n".join(lines)


# ----------------- Daily briefs -----------------
_WIND_ARROWS = {
    "←": "W", "→": "E", "↑": "N", "↓": "S",
    "↖": "NW", "↗": "NE", "↘": "SE", "↙": "SW", "↔": "variable",
}


def _weather_line(city="", timeout=6):
    try:
        import requests
        from urllib.parse import quote
        where = quote(str(city).strip()) if str(city).strip() else ""
        url = f"https://wttr.in/{where}?format=%l:+%C+%t+(feels+like+%f),+humidity+%h,+wind+%w"
        r = requests.get(url, timeout=timeout, headers={"User-Agent": "curl/8.0"})
        if r.status_code == 200 and r.text.strip():
            text = " ".join(r.text.split())
            for arrow, compass in _WIND_ARROWS.items():
                text = text.replace(arrow, compass)
            # wttr.in uses glyphs Windows consoles cannot always encode.
            text = text.encode("cp1252", "ignore").decode("cp1252")
            if len(text) <= 180:
                return "Weather: " + text
        return "Weather: unavailable right now"
    except Exception:
        return "Weather: unavailable (offline or wttr.in timeout)"


def morning_brief(city=""):
    """Start-of-day briefing: weather, PC health, tickets, and study status."""
    now = datetime.now()
    lines = [f"Morning brief - {now:%A, %d %B %Y, %H:%M}", _weather_line(city)]

    try:
        from jarvis_tools import get_battery, get_system_stats
        lines.append("PC: " + get_system_stats())
        lines.append(get_battery())
    except Exception as e:
        lines.append(f"PC: unavailable ({e})")

    try:
        from jarvis_tools import helpdesk_dashboard, helpdesk_my_tickets
        lines.append(helpdesk_dashboard())
        top = helpdesk_my_tickets(3)
        if top and "No open tickets" not in top:
            lines.append("Top tickets:\n" + top)
    except Exception as e:
        lines.append(f"HelpDesk: unavailable ({e})")

    try:
        import jarvis_tutor
        p = jarvis_tutor.load_progress()
        in_prog = p.get("in_progress") or []
        lines.append(
            f"Learning: {p.get('current_level', '-')} | "
            f"mastered {len(p.get('mastered_skills', []))} | "
            f"boss fights won {p.get('boss_fights_won', 0)}"
        )
        if in_prog:
            lines.append("Next study block: " + in_prog[0])
    except Exception:
        pass

    return "\n".join(lines)


def day_plan(city=""):
    """Time-blocked plan for today from tracked tasks, helpdesk tickets, and study queue."""
    now = datetime.now()
    lines = [f"Day plan - {now:%A, %d %B %Y, %H:%M}", _weather_line(city)]

    tasks = []
    try:
        import jarvis_tasks
        data = jarvis_tasks._load_tasks()
        tasks = [t for t in data.get("tasks", [])
                 if t.get("status") in ("pending", "in_progress")][:5]
    except Exception:
        pass

    study = ""
    try:
        import jarvis_tutor
        in_prog = jarvis_tutor.load_progress().get("in_progress") or []
        study = in_prog[0] if in_prog else ""
    except Exception:
        pass

    tickets = ""
    try:
        from jarvis_tools import helpdesk_my_tickets
        tickets = helpdesk_my_tickets(3)
        if "No open tickets" in tickets:
            tickets = ""
    except Exception:
        pass

    priorities = [t.get("title", "") for t in tasks if t.get("title")]
    if study:
        priorities.append(f"Study: {study}")
    if tickets:
        priorities.append("Clear HelpDesk queue")
    lines.append("TOP 3:")
    if priorities:
        lines.extend(f"{i}. {p}" for i, p in enumerate(priorities[:3], 1))
    else:
        lines.append("1. Nothing queued. Pick one thing that actually moves the AI/ML goal.")

    blocks = []
    if tasks:
        blocks.append((tasks[0].get("title", "Deep work"), 90))
    if study:
        blocks.append((f"Study block: {study}", 45))
    if tickets:
        blocks.append(("HelpDesk tickets", 45))
    if len(tasks) > 1:
        blocks.append((tasks[1].get("title", "Next task"), 45))

    if blocks:
        start = (now + timedelta(minutes=10)).replace(second=0, microsecond=0)
        start += timedelta(minutes=(-start.minute) % 15)
        lines.append("TIME BLOCKS:")
        cursor = start
        for label, mins in blocks[:4]:
            end = cursor + timedelta(minutes=mins)
            lines.append(f"- {cursor:%H:%M}-{end:%H:%M} {label}")
            cursor = end + timedelta(minutes=10)
        lines.append("Rule: finish block 1 before touching anything else.")

    return "\n".join(lines)


def daily_study_brief():
    """Compact study status plus the next suggested step."""
    try:
        import jarvis_tutor
        p = jarvis_tutor.load_progress()
    except Exception as e:
        return f"Study brief error: cannot read the learning ledger ({e})."

    mastered = p.get("mastered_skills") or []
    in_prog = p.get("in_progress") or []
    exercises = p.get("completed_exercises") or []

    lines = [
        f"Daily study brief - {datetime.now():%a %d %b}",
        f"Level: {p.get('current_level', 'not set')}",
        f"Mastered: {len(mastered)} concepts | Boss fights won: {p.get('boss_fights_won', 0)} | Portfolio files: {len(exercises)}",
        "In progress: " + (", ".join(in_prog[:3]) if in_prog else "nothing queued"),
    ]
    if in_prog:
        lines.append(f"Suggested 25-minute block: {in_prog[0]}")
        lines.append("Then paste what you write and I will run the Bug Detective on it.")
    else:
        lines.append("Suggested next step: pick a topic with /teach, or ask me for a quiz.")

    hist = _load_quiz_history()
    if hist:
        recent = [h for h in hist[-3:] if h.get("total")]
        if recent:
            avg = round(sum(h["score"] / h["total"] * 100 for h in recent) / len(recent))
            lines.append(f"Recent quiz average: {avg}% over {len(recent)} attempt(s)")

    try:
        from jarvis_tools import _load_helpdesk
        m = _load_helpdesk()
        with m.get_conn() as c:
            open_n = c.execute(
                "SELECT COUNT(*) n FROM tickets WHERE assigned_to=? AND status IN ('open','in_progress')",
                (m.get_user_id(m.AGENT["username"]),),
            ).fetchone()["n"]
        lines.append(f"Open helpdesk tickets: {open_n}")
    except Exception:
        pass

    return "\n".join(lines)
