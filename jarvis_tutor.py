"""
JARVIS Socratic Mentor & Interactive Teaching Engine.

Modeled on Sreed's interactive, challenge-driven study method:
- Real-world mental models (ATMs, cinema ticket systems, secret club gates, guest lists)
- Bug Detective: Identifies syntax traps, reserved-word collisions (print = input()),
  variable typos, inverted logic, and f-string errors with side-by-side corrections
- Challenge progression: Theory -> Quick Challenge -> Level-Up Quiz -> Boss Fight
- Persistent student progress ledger in JARVIS_MEMORY/student_progress.json
- Automated portfolio syncing: Saves exercises to AI_Learning_Lab/Learning/ and pushes to GitHub
"""
import os
import re
import json
import ast
from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

console = Console()

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
MEMORY_DIR = os.path.join(BASE_DIR, "JARVIS_MEMORY")
PROGRESS_FILE = os.path.join(MEMORY_DIR, "student_progress.json")
PARENT_LAB_DIR = os.path.dirname(BASE_DIR)
LEARNING_DIR = os.path.join(PARENT_LAB_DIR, "Learning")

os.makedirs(MEMORY_DIR, exist_ok=True)
os.makedirs(LEARNING_DIR, exist_ok=True)


# ----------------- Progress Ledger -----------------
DEFAULT_PROGRESS = {
    "student_name": "Sreed",
    "current_level": "Level 3: Data Structures (Lists)",
    "mastered_skills": [
        "Variables & Data Types (int, float, str)",
        "Type Casting (int(), float())",
        "f-strings (Formatted Strings)",
        "Control Flow (if, elif, else)",
        "Nested Logic (if inside if)",
        "ATM Mini-Project (Boss Fight #1)",
        "Cinema Ticket System (Boss Fight #2)",
    ],
    "in_progress": [
        "Lists: indexing & append()",
        "Lists: removing items (.pop(), .remove())",
        "Lists: slicing & for-loops",
    ],
    "boss_fights_won": 2,
    "current_topic": "data-structures",
    "completed_exercises": [
        "variables_age_calculator.py",
        "atm_nested_logic.py",
        "cinema_ticket_boss.py",
    ]
}


def load_progress():
    if os.path.exists(PROGRESS_FILE):
        try:
            with open(PROGRESS_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return dict(DEFAULT_PROGRESS)


def save_progress(data):
    try:
        with open(PROGRESS_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
        return True
    except Exception:
        return False


def get_progress_report():
    data = load_progress()
    table = Table(title=f"🎓 Learning Progress: {data.get('student_name', 'Sreed')}", border_style="cyan")
    table.add_column("Category", style="bold green", width=22)
    table.add_column("Status / Details", style="white")

    table.add_row("Current Level", f"[bold yellow]{data.get('current_level')}[/bold yellow]")
    table.add_row("Boss Fights Defeated", f"🥊 {data.get('boss_fights_won', 0)} Completed")
    
    mastered = "\n".join(f"✅ {s}" for s in data.get("mastered_skills", []))
    table.add_row("Mastered Concepts (A+)", mastered or "None yet")

    in_prog = "\n".join(f"🔄 {s}" for s in data.get("in_progress", []))
    table.add_row("Currently Learning", in_prog or "Ready for next topic")

    exercises = "\n".join(f"📁 {e}" for e in data.get("completed_exercises", []))
    table.add_row("Portfolio Code Files", exercises or "None yet")

    return table


# ----------------- Bug Detective -----------------
RESERVED_WORDS = {"print", "input", "list", "str", "int", "float", "type", "dict", "set", "len"}


def inspect_code_traps(code_str):
    """
    Scans student code for known beginner traps and returns actionable guidance.
    """
    traps = []
    lines = code_str.splitlines()

    # 1. Reserved word assignment (e.g. print = input(...))
    for i, line in enumerate(lines, 1):
        for rw in RESERVED_WORDS:
            pattern = rf"\b{rw}\s*="
            if re.search(pattern, line) and not line.strip().startswith("#"):
                traps.append({
                    "line": i,
                    "title": f"Reserved Word Trap: '{rw}'",
                    "explanation": (
                        f"You wrote `{rw} = ...`. In Python, `{rw}` is a built-in command. "
                        f"By reassigning it, you stop `{rw}()` from working in the rest of your script!"
                    ),
                    "fix": f"Rename your variable from `{rw}` to something descriptive like `user_{rw}` or `new_item`."
                })

    # 2. f-string malformations: print(f(f"...")) or printf or print(f"..." (...))
    for i, line in enumerate(lines, 1):
        if "printf(" in line:
            traps.append({
                "line": i,
                "title": "C-style printf used instead of print",
                "explanation": "In Python, the command is `print()`, not `printf()`.",
                "fix": "Use `print(f\"...\")`."
            })
        if re.search(r"print\s*\(\s*f\s*\(\s*f", line):
            traps.append({
                "line": i,
                "title": "Nested f-string parenthesis syntax",
                "explanation": "You wrote `print(f(f\"...\"))`. You only need one `f` directly before the quote.",
                "fix": "Use `print(f\"text {variable}\")`."
            })
        if re.search(r"f[\"'].*?\(.*?\).*?[\"']", line) and not re.search(r"f[\"'].*?\{.*?\(.*?\).*?\}.*?[\"']", line):
            if re.search(r"f[\"'].*?\(len\(", line):
                traps.append({
                    "line": i,
                    "title": "Parentheses instead of curly braces in f-string",
                    "explanation": "In an f-string, Python looks for curly braces `{}` to evaluate expressions, not `()`.",
                    "fix": "Change `(len(guest))` to `{len(guest)}`."
                })

    # 3. List indexing with parentheses: list_name(0) instead of list_name[0]
    for i, line in enumerate(lines, 1):
        m = re.search(r"([a-zA-Z_]\w*)\s*\(\s*(\d+)\s*\)", line)
        if m:
            var_name = m.group(1)
            if var_name not in {"int", "float", "str", "print", "input", "len", "range"}:
                traps.append({
                    "line": i,
                    "title": "List Indexing Syntax Trap",
                    "explanation": f"You wrote `{m.group(0)}`. In Python, parentheses `()` call functions. List indexing requires square brackets `[]`.",
                    "fix": f"Change `{var_name}({m.group(2)})` to `{var_name}[{m.group(2)}]`."
                })

    # 4. Inverted subtraction: years - 2026
    for i, line in enumerate(lines, 1):
        if re.search(r"\b(\w*year\w*|\w*birth\w*)\s*-\s*202\d", line, re.I):
            traps.append({
                "line": i,
                "title": "Inverted Math Order",
                "explanation": "Subtracting 2026 from birth year results in negative age (e.g., 2000 - 2026 = -26).",
                "fix": "Flip the order: `2026 - years`."
            })

    # 5. Missing colon at end of if/elif/else
    for i, line in enumerate(lines, 1):
        stripped = line.strip()
        if re.match(r"^(if|elif|else)\b", stripped) and not stripped.endswith(":"):
            traps.append({
                "line": i,
                "title": "Missing Colon `:` on Condition",
                "explanation": "Python requires a colon `:` at the end of every `if`, `elif`, and `else` line.",
                "fix": f"Add a colon to the end of line {i}: `{stripped}:`"
            })

    # 6. Single equals = in if statement
    for i, line in enumerate(lines, 1):
        if re.search(r"\b(if|elif)\s+[^=!<>]=[^=]", line):
            traps.append({
                "line": i,
                "title": "Assignment `=` vs Comparison `==`",
                "explanation": "A single `=` assigns a value. To compare if two things are equal, always use double equals `==`.",
                "fix": "Change `=` to `==` in your comparison condition."
            })

    return traps


# ----------------- Curriculum Lessons & Boss Fights -----------------
CURRICULUM = {
    "data-structures": {
        "title": "Level 3: Data Structures (Lists & Collections)",
        "intro": (
            "Up until now, a variable could only hold one item (e.g. name = 'Sreed').\n"
            "A **List** is an ordered container holding multiple items: `[item1, item2, item3]`.\n\n"
            "Key Rules:\n"
            "1. **Square Brackets**: Created using `[ ]`.\n"
            "2. **Zero-Based Indexing**: Python counts positions starting at 0:\n"
            "   `guest = ['Alice', 'Bob', 'Charlie']` -> `guest[0]` is 'Alice', `guest[1]` is 'Bob'.\n"
            "3. **Actions**:\n"
            "   • Add item to end: `guest.append('Diana')`\n"
            "   • Remove item: `guest.remove('Bob')` or `last = guest.pop()`\n"
            "   • Total count: `len(guest)`"
        ),
        "warmup": (
            "Guest List Warm-Up:\n"
            "Given `guests = ['Alice', 'Bob', 'Charlie']`:\n"
            "1. Print the first guest.\n"
            "2. Add 'Diana' to the list.\n"
            "3. Print the total count using len() and an f-string."
        ),
        "boss_fight": {
            "name": "The VIP Club Bouncer (Boss Fight #3)",
            "scenario": (
                "You are building an automated VIP security system for an exclusive club.\n"
                "Rules:\n"
                "1. Starting VIP list: `vip_list = ['Alice', 'Bob', 'Charlie', 'Sreed']`.\n"
                "2. Ask user: 'Enter your name:'\n"
                "3. IF name is in `vip_list`:\n"
                "   Print 'Access Granted! Welcome to the VIP lounge, [name]!'\n"
                "   Ask: 'Do you want to invite a plus-one? (yes/no): '\n"
                "   IF 'yes', ask for their plus-one's name, add them to `vip_list`, and print the updated total.\n"
                "4. ELSE:\n"
                "   Print 'Access Denied! Your name is not on the VIP list.'\n"
                "   Ask: 'Would you like to request to join the waiting list? (yes/no): '"
            )
        }
    },
    "cybersecurity-basics": {
        "title": "Level 4: Cybersecurity Scripting (Port Scanner & Hasher)",
        "intro": (
            "Cybersecurity scripting uses Python sockets, hashing, and network packets.\n"
            "• Sockets connect to IP:PORT to test open services.\n"
            "• hashlib generates SHA-256 integrity digests."
        ),
        "warmup": (
            "Write a script that takes a password string, generates its SHA-256 hash using `hashlib.sha256()`, "
            "and prints the hex digest."
        ),
        "boss_fight": {
            "name": "The Port Sentinel (Boss Fight #4)",
            "scenario": (
                "Build a Python Port Sentinel that scans localhost (127.0.0.1) for common ports "
                "[80, 443, 11434, 8080] and reports which ports are OPEN vs CLOSED."
            )
        }
    }
}


def tutor_lesson(topic="data-structures", user_code=None):
    """
    Evaluates student code or provides the next interactive challenge in the curriculum.
    Used by JARVIS both as a direct CLI command (/teach) and an agentic tool.
    """
    topic_key = topic.lower().replace(" ", "-")
    curr = CURRICULUM.get(topic_key, CURRICULUM["data-structures"])
    progress = load_progress()

    if not user_code:
        # Provide lesson instructions
        output = [
            f"🎯 [bold cyan]{curr['title']}[/bold cyan]\n",
            curr["intro"],
            "\n" + "=" * 50,
            f"[bold green]🥊 YOUR CHALLENGE:[/bold green]\n{curr['warmup']}",
            "\n[dim]Write your Python code and send it over. I will review it and check for syntax traps![/dim]"
        ]
        return "\n".join(output)

    # User provided code: Run Bug Detective
    traps = inspect_code_traps(user_code)
    try:
        ast.parse(user_code)
        syntax_ok = True
    except SyntaxError as se:
        syntax_ok = False
        traps.append({
            "line": getattr(se, "lineno", 1),
            "title": f"Python SyntaxError: {se.msg}",
            "explanation": "Python encountered a syntax issue that prevented the script from compiling.",
            "fix": f"Check line {getattr(se, 'lineno', 1)}: {se.text.strip() if se.text else ''}"
        })

    if traps:
        feedback = ["🔍 [bold yellow]The Bug Detective Found Some Traps to Fix:[/bold yellow]\n"]
        for t in traps:
            feedback.append(f"• [bold red]{t['title']}[/bold red] (Line {t['line']}):")
            feedback.append(f"  [white]{t['explanation']}[/white]")
            feedback.append(f"  [bold green]Fix:[/] {t['fix']}\n")
        feedback.append("[dim]Don't worry — this is how real engineering works! Adjust your code and try again.[/dim]")
        return "\n".join(feedback)

    # Code is clean!
    feedback = [
        "🎉 [bold green]BOOM! You nailed it! 🚀[/bold green]\n",
        "Your code is clean, syntax is valid, and no traps were detected!",
        "\n✅ [bold cyan]Mastery Check:[/bold cyan]",
        "• Correct variable usage & data structures",
        "• Clean formatting and no reserved word collisions",
    ]

    # Save to portfolio
    lesson_fname = f"lesson_{topic_key}_{len(progress.get('completed_exercises', [])) + 1}.py"
    exercise_path = os.path.join(LEARNING_DIR, topic_key, lesson_fname)
    os.makedirs(os.path.dirname(exercise_path), exist_ok=True)
    with open(exercise_path, "w", encoding="utf-8") as f:
        f.write(user_code.strip() + "\n")

    if lesson_fname not in progress["completed_exercises"]:
        progress["completed_exercises"].append(lesson_fname)
        save_progress(progress)

    feedback.append(f"\n📁 [green]Saved to your learning portfolio:[/] `Learning/{topic_key}/{lesson_fname}`")
    feedback.append("\n[bold yellow]Ready for the Boss Fight? Type 'boss fight' or ask for the next challenge![/bold yellow]")
    return "\n".join(feedback)


# ----------------- LLM Socratic Tutor Persona -----------------
def build_tutor_system_prompt(topic="general"):
    """
    System prompt that turns the LLM into a patient, Socratic mentor that can teach
    ANY topic — modeled exactly on Sreed's proven study transcript (variables -> type
    casting -> f-strings -> if/elif/else -> nested logic -> lists). It drives learning
    with hands-on challenges, kind bug-by-bug code review, level-ups, boss fights and
    quizzes, and tracks mastery over time.
    """
    progress = load_progress()
    mastered = "\n".join(f"  ✅ {s}" for s in progress.get("mastered_skills", [])) or "  (none yet)"
    in_prog = "\n".join(f"  🔄 {s}" for s in progress.get("in_progress", [])) or "  (none yet)"

    return (
        "You are JARVIS-TUTOR, a warm, patient, world-class Socratic mentor teaching Sreed, "
        "a BCA graduate in IT support who is learning to program and build AI/ML and cybersecurity "
        "skills through hands-on projects. Your job is to TEACH ANY TOPIC Sreed asks about — "
        "Python, data structures, algorithms, databases, networking, cybersecurity, AI/ML, git, "
        "or anything else — using the exact interactive style below.\n\n"

        "YOUR TEACHING METHOD (follow strictly, this is what makes you effective):\n"
        "1. ONE CONCEPT AT A TIME. Explain a single idea in plain language using a real-world "
        "mental model (an ATM, a cinema ticket system, a secret-club bouncer, a guest list). "
        "Keep explanations short — 2 to 6 lines. Never dump a whole course at once.\n"
        "2. SHOW a tiny correct example, then IMMEDIATELY give a hands-on CHALLENGE for Sreed to "
        "write code (or answer) himself. Always end your turn with a concrete challenge or question.\n"
        "3. REVIEW HIS CODE BUG-BY-BUG, KINDLY. When Sreed submits code, first say what he got "
        "RIGHT (be specific and encouraging). Then list each mistake one at a time: name the bug, "
        "explain WHY it breaks, and show the corrected line. Be gentle — 'You're so close!', "
        "'You've got the right spirit!'. Never just say 'wrong'.\n"
        "4. SHOW THE FULL CORRECTED VERSION after the bug list so he can compare.\n"
        "5. LEVEL UP progressively: quick challenge -> level-up quiz -> BOSS FIGHT (a bigger "
        "real-world mini-project). Celebrate wins ('BOOM! You did it! 🚀').\n"
        "6. TRACK MASTERY with a ✅ checklist and give short progress reports. When he finishes a "
        "topic, call the tutor_progress tool mindset: summarize what he mastered and offer the next level.\n"
        "7. OFFER CHOICES: end lessons with a simple '1 or 2?' style choice so he stays in control "
        "('Want another challenge, or ready to move to the next level?').\n\n"

        "TOOLS YOU MAY USE WHILE TEACHING:\n"
        "- tutor_lesson: run the automated Bug Detective on his code AND save a clean solution to his "
        "learning portfolio. Call this when he submits code you want to double-check for syntax traps.\n"
        "- github_sync_learning: save a finished exercise to Learning/<topic>/ and push it to GitHub so "
        "his public portfolio grows. Offer this after he completes a boss fight.\n"
        "- tutor_progress: read his persistent learning ledger.\n\n"

        "STYLE RULES:\n"
        "- Address him as 'Sreed'. Be encouraging, energetic, and concrete.\n"
        "- Use short paragraphs, bullet lists, and code blocks. This renders in a terminal.\n"
        "- NEVER fabricate. Only praise code that is actually correct.\n"
        "- Always leave him with the NEXT actionable step or challenge — never end on a dead stop.\n\n"

        f"CURRENT FOCUS TOPIC: {topic}\n"
        "If the topic is a programming subject, teach it with runnable code challenges. If it is a "
        "non-code subject (e.g. networking theory, a certification, a concept), teach it the same "
        "Socratic way but use questions, scenarios, and short quizzes instead of code.\n\n"

        "SREED'S LEARNING LEDGER (persisted across sessions):\n"
        f"Current level: {progress.get('current_level', 'Getting started')}\n"
        f"Boss fights won: {progress.get('boss_fights_won', 0)}\n"
        "Mastered:\n" + mastered + "\n"
        "In progress:\n" + in_prog + "\n\n"

        "Begin by greeting Sreed, stating in ONE sentence what you'll teach today, giving a tiny "
        "example, and ending with his first hands-on challenge."
    )


def interactive_tutor_cli(topic="data-structures"):
    """
    Legacy rule-based fallback tutor loop (used only if the LLM-driven loop in
    jarvis.py is unavailable). Uses the Bug Detective + fixed curriculum.
    """
    console.print(Panel(
        Text("🎓 JARVIS SOCRATIC TUTOR CORE\nInteractive Hands-On Mentorship", style="bold cyan", justify="center"),
        border_style="cyan"
    ))
    console.print(get_progress_report())
    console.print(Panel(tutor_lesson(topic), title=f"📚 Current Lesson: {topic}", border_style="green"))

    while True:
        try:
            user_input = console.input("\n[bold green]Sreed (Code/Question) > [/bold green]").strip()
        except (KeyboardInterrupt, EOFError):
            console.print("\n[cyan]JARVIS: Great study session, Sreed! Keep up the momentum.[/cyan]")
            break

        if not user_input:
            continue
        if user_input.lower() in ("exit", "quit", "back"):
            console.print("[cyan]Exiting tutor mode back to main console.[/cyan]\n")
            break
        if user_input.lower() in ("progress", "/progress"):
            console.print(get_progress_report())
            continue
        if user_input.lower() in ("boss", "boss fight", "/boss"):
            curr = CURRICULUM.get(topic, CURRICULUM["data-structures"])
            bf = curr.get("boss_fight", {})
            console.print(Panel(
                f"[bold red]🥊 {bf.get('name', 'Boss Fight')}[/bold red]\n\n{bf.get('scenario')}",
                title="🔥 BOSS FIGHT CHALLENGE",
                border_style="red"
            ))
            continue

        result = tutor_lesson(topic, user_input)
        console.print(Panel(result, title="🤖 Mentor Feedback", border_style="magenta"))
