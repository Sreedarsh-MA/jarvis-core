"""
Terminal multi-persona classroom.

A lesson is generated in two stages: an outline of 3-6 scenes, then each
scene's content on first play. Lecture and example scenes run a short
teacher/curious-student exchange; quiz scenes generate and grade questions;
project scenes create tracked milestone tasks. All state lives in
JARVIS_MEMORY/classrooms.json.
"""
import json
import os
import re
import threading
from datetime import datetime

import jarvis_tasks

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
MEMORY_DIR = os.path.join(BASE_DIR, "JARVIS_MEMORY")
CLASSROOM_FILE = os.path.join(MEMORY_DIR, "classrooms.json")
EXPORT_DIR = os.path.join(os.path.expanduser("~"), "Documents", "JARVIS_Classrooms")

SCENE_TYPES = ("lecture", "example", "quiz", "project")
MAX_SCENES = 6
MAX_TURNS = 5

_LOCK = threading.RLock()
_LLM = None

_OUTLINE_RE = re.compile(
    r"^\s*(?:[-*]\s*)?(?:\d+[.)]\s*)?(lecture|example|quiz|project)\s*[|:\-]\s*(.+?)\s*$",
    re.I,
)
_Q_RE = re.compile(r"^\s*Q\s*(\d+)\s*[:.)\-]\s*(.+)$", re.I)
_A_RE = re.compile(r"^\s*A\s*(\d+)\s*[:.)\-]\s*(.+)$", re.I)


def set_llm(fn):
    """Inject jarvis.call_model so this module works across all backends."""
    global _LLM
    _LLM = fn


def _ask(system, user):
    if _LLM is None:
        raise RuntimeError("classroom model is not configured")
    content, _ = _LLM([
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ], None, quiet=True)
    return (content or "").strip()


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


def _load():
    data = _read_json(CLASSROOM_FILE, {})
    if not isinstance(data, dict):
        data = {}
    rooms = data.get("classrooms")
    if not isinstance(rooms, list):
        rooms = []
    rooms = [r for r in rooms if isinstance(r, dict) and isinstance(r.get("scenes"), list)]
    try:
        next_id = max(1, int(data.get("next_id", 1)))
    except (TypeError, ValueError):
        next_id = 1
    return {"next_id": next_id, "classrooms": rooms, "active_id": data.get("active_id")}


def _save(data):
    _write_json(CLASSROOM_FILE, data)


def _resolve(data, ref):
    raw = str(ref if ref is not None else "").strip().lower().lstrip("#")
    if not raw:
        return None
    for room in data["classrooms"]:
        if str(room.get("id")) == raw:
            return room
    for room in data["classrooms"]:
        if raw in str(room.get("topic", "")).lower():
            return room
    return None


def _active(data):
    room = _resolve(data, data.get("active_id"))
    if room:
        return room
    rooms = data["classrooms"]
    return rooms[-1] if len(rooms) == 1 else None


def _slug(text):
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", str(text or "")).strip("-").lower()
    return slug[:60] or "classroom"


def _default_outline(topic):
    return [
        {"type": "lecture", "title": f"Core ideas of {topic}"},
        {"type": "example", "title": "A worked example"},
        {"type": "quiz", "title": "Check your understanding"},
        {"type": "project", "title": f"Apply {topic} yourself"},
    ]


def _parse_outline(text, count, topic):
    scenes = []
    seen_special = set()
    for line in (text or "").splitlines():
        match = _OUTLINE_RE.match(line.strip())
        if not match:
            continue
        kind = match.group(1).lower()
        title = match.group(2).strip(" .")[:80]
        if not title:
            continue
        if kind in ("quiz", "project"):
            if kind in seen_special:
                continue
            seen_special.add(kind)
        scenes.append({"type": kind, "title": title})
    fallback = _default_outline(topic)
    if len(scenes) < 2:
        scenes = fallback
    else:
        for item in fallback:
            if len(scenes) >= count:
                break
            if item["type"] in ("quiz", "project") and item["type"] in seen_special:
                continue
            if all(s["title"].lower() != item["title"].lower() for s in scenes):
                scenes.append(item)
    return scenes[:count]


def _ensure_content(room, scene):
    if scene.get("content"):
        return scene["content"]
    if scene["type"] == "lecture":
        instruction = (
            "Explain this scene in 140-180 words for a beginner. Use one concrete analogy. "
            "End with a one-sentence key takeaway. Plain text, no markdown headings."
        )
    else:
        instruction = (
            "Teach through one concrete worked example. Show the steps in order, then state "
            "the result. 140-200 words, plain text, no markdown headings."
        )
    scene["content"] = _ask(
        "You are the teacher in a small, friendly classroom. Be concrete and concise.",
        f"Topic: {room['topic']}\nLevel: {room.get('level', 'beginner')}\n"
        f"Scene: {scene['title']}\n{instruction}",
    )
    return scene["content"]


def _ensure_quiz(room, scene):
    if scene.get("questions"):
        return
    text = _ask(
        "You write short classroom quizzes. Reply only with numbered Q/A pairs.",
        f"Topic: {room['topic']}\nLevel: {room.get('level', 'beginner')}\n"
        f"Scene: {scene['title']}\nWrite 3 short-answer questions. Use exactly this format:\n"
        "Q1: question\nA1: expected answer\nQ2: question\nA2: expected answer\n"
        "Questions must be answerable in one or two sentences.",
    )
    questions, answers = {}, {}
    for line in text.splitlines():
        q_match = _Q_RE.match(line)
        a_match = _A_RE.match(line)
        if q_match:
            questions[int(q_match.group(1))] = q_match.group(2).strip()
        elif a_match:
            answers[int(a_match.group(1))] = a_match.group(2).strip()
    pairs = [(questions[n], answers[n]) for n in sorted(set(questions) & set(answers))]
    if len(pairs) < 2:
        content = (scene.get("content") or "")[:600]
        pairs = [
            (f"Explain the main idea of {scene['title']} in 2-3 sentences.",
             f"A correct answer should cover: {content}" if content else "A correct general explanation."),
            (f"Give one concrete example related to {scene['title']}.",
             "Any relevant, correct example."),
        ]
    scene["questions"] = [{"q": q, "a": a} for q, a in pairs[:4]]


def _ensure_project(room, scene):
    if scene.get("steps"):
        return
    text = _ask(
        "You plan small hands-on classroom projects for beginners.",
        f"Topic: {room['topic']}\nLevel: {room.get('level', 'beginner')}\n"
        f"Scene: {scene['title']}\nList 3 concrete milestone steps that fit in one sitting. "
        "One per line, start each with a verb, no numbering or bullets.",
    )
    steps = []
    for line in text.splitlines():
        step = re.sub(r"^\s*(?:\d+[.)]|[-*\u2022])\s*", "", line).strip()
        if len(step) > 3:
            steps.append(step[:160])
    if len(steps) < 2:
        steps = [
            f"Review the key idea of {scene['title']}",
            "Build one small working example",
            "Write down what you learned",
        ]
    scene["steps"] = steps[:5]
    result = jarvis_tasks.task_create(
        f"Project: {room['topic']} - {scene['title']}",
        notes="Created by JARVIS classroom mode.",
        steps="\n".join(scene["steps"]),
    )
    match = re.search(r"#(\d+)", result)
    scene["project_task"] = int(match.group(1)) if match else None


def _ensure_dialogue(room, scene, turns):
    dialogue = scene.setdefault("dialogue", [])
    content = (scene.get("content") or "")[:1500]
    turns = max(0, min(MAX_TURNS, int(turns or 0)))
    while len(dialogue) < turns:
        question = _ask(
            "You are the curious student in a small classroom. Ask one short, genuine beginner "
            "question. Return only the question.",
            f"Topic: {room['topic']}\nThe teacher just explained:\n{content}",
        ).strip().strip('"')[:300]
        if not question:
            break
        answer = _ask(
            "You are the patient teacher in a small classroom. Answer in 2-3 sentences.",
            f"Topic: {room['topic']}\nLesson context:\n{content}\n\n"
            f"Student question: {question}",
        ).strip()[:600]
        dialogue.append({"q": question, "a": answer})
    return dialogue


def _render_scene(room, scene, turns):
    header = (
        f"Classroom #{room['id']} | Scene {scene['index']}/{len(room['scenes'])} | "
        f"{scene['type'].upper()}: {scene['title']}\n"
        f"Topic: {room['topic']} ({room.get('level', 'beginner')})"
    )
    if scene["type"] in ("lecture", "example"):
        content = _ensure_content(room, scene)
        body = header + "\n\nTEACHER:\n" + content
        for pair in _ensure_dialogue(room, scene, turns):
            body += f"\n\nCURIOUS: {pair['q']}\nTEACHER: {pair['a']}"
        return body + "\n\nNext: /classroom next"

    if scene["type"] == "quiz":
        _ensure_quiz(room, scene)
        questions = scene["questions"]
        room["active_quiz"] = {"scene_index": scene["index"] - 1}
        body = header + "\n\nEXAMINER: Answer these in your own words.\n"
        for number, item in enumerate(questions, 1):
            body += f"Q{number}: {item['q']}\n"
        slots = " ".join(f"{n}) ..." for n in range(1, len(questions) + 1))
        return body + f"\nSubmit with: /classroom answer {slots}"

    _ensure_project(room, scene)
    body = header + "\n\nTEACHER: Build this in small steps.\n"
    for number, step in enumerate(scene["steps"], 1):
        body += f"{number}. {step}\n"
    if scene.get("project_task"):
        body += f"\nTracked as task #{scene['project_task']} (see /tasks)."
    return body + "\nWhen done: /classroom next"


def classroom_create(topic, level="beginner", scenes=4):
    topic = str(topic or "").strip()
    if not topic:
        return "Classroom error: topic is required."
    try:
        count = max(3, min(MAX_SCENES, int(scenes or 4)))
    except (TypeError, ValueError):
        count = 4
    level = str(level or "beginner").strip() or "beginner"
    try:
        outline_text = _ask(
            "You design short terminal classroom lessons. Reply with only the requested outline lines.",
            f"Topic: {topic}\nLevel: {level}\nCreate exactly {count} scenes.\n"
            "One scene per line in the format: type | Title\n"
            "Allowed types: lecture, example, quiz, project. "
            "Use at most one quiz and one project.",
        )
        outline = _parse_outline(outline_text, count, topic)
        with _LOCK:
            data = _load()
            room_id = data["next_id"]
            room = {
                "id": room_id,
                "topic": topic,
                "level": level,
                "status": "ready",
                "current_scene": 0,
                "active_quiz": None,
                "created_at": _now(),
                "updated_at": _now(),
                "scenes": [
                    {
                        "index": i + 1,
                        "type": item["type"],
                        "title": item["title"],
                        "content": "",
                        "dialogue": [],
                        "done": False,
                    }
                    for i, item in enumerate(outline)
                ],
            }
            data["classrooms"].append(room)
            data["next_id"] = room_id + 1
            data["active_id"] = room_id
            _save(data)
    except Exception as exc:
        return f"Classroom error: {exc}"
    lines = [f"Classroom #{room_id} created: {topic} ({len(room['scenes'])} scenes)"]
    for scene in room["scenes"]:
        lines.append(f"{scene['index']}. ({scene['type']}) {scene['title']}")
    lines.append(f"Start: /classroom play {room_id}")
    return "\n".join(lines)


def classroom_list():
    data = _load()
    rooms = data["classrooms"]
    if not rooms:
        return "No classrooms yet. Create one with /classroom new <topic>"
    lines = []
    for room in rooms:
        scenes = room["scenes"]
        total = len(scenes)
        current = min(int(room.get("current_scene", 0)) + 1, total)
        marker = " *" if str(room.get("id")) == str(data.get("active_id")) else ""
        graded = [s for s in scenes if s.get("score") is not None and s.get("score_total")]
        score_text = ""
        if graded:
            score_text = (f" | quiz {sum(s['score'] for s in graded)}"
                          f"/{sum(s['score_total'] for s in graded)}")
        lines.append(f"#{room['id']}{marker} ({room.get('status', 'ready')}) "
                     f"{room['topic']} - scene {current}/{total}{score_text}")
    return "\n".join(lines)


def classroom_play(classroom_id=None, scene=0, turns=1):
    try:
        with _LOCK:
            data = _load()
            room = _resolve(data, classroom_id) if classroom_id else _active(data)
            if not room:
                return "Classroom error: classroom not found. Use /classroom list or /classroom new <topic>."
            scenes = room["scenes"]
            try:
                turns = max(0, min(MAX_TURNS, int(turns or 1)))
            except (TypeError, ValueError):
                turns = 1
            try:
                requested = int(scene or 0)
            except (TypeError, ValueError):
                requested = 0
            if requested:
                index = requested - 1
                if index < 0 or index >= len(scenes):
                    return f"Classroom error: scene must be between 1 and {len(scenes)}."
                if room.get("active_quiz") and room["active_quiz"].get("scene_index") != index:
                    room["active_quiz"] = None
                room["current_scene"] = index
            index = int(room.get("current_scene", 0))
            if index >= len(scenes):
                return f"Classroom #{room['id']} is complete. /classroom export {room['id']} for notes."
            current = scenes[index]
            room["status"] = "in_progress"
            room["active_id"] = room["id"]
            data["active_id"] = room["id"]
            body = _render_scene(room, current, turns)
            room["updated_at"] = _now()
            _save(data)
            return body
    except Exception as exc:
        return f"Classroom error: {exc}"


def classroom_next():
    try:
        with _LOCK:
            data = _load()
            room = _active(data)
            if not room:
                return "Classroom error: no active classroom. /classroom list"
            if room.get("active_quiz"):
                return "Classroom: answer the quiz first with /classroom answer ..."
            scenes = room["scenes"]
            index = int(room.get("current_scene", 0))
            if index < len(scenes):
                scenes[index]["done"] = True
            index += 1
            room["current_scene"] = index
            if index >= len(scenes):
                room["status"] = "done"
                room["updated_at"] = _now()
                _save(data)
                return f"Classroom #{room['id']} complete. /classroom export {room['id']} for notes."
            room["status"] = "in_progress"
            page = _render_scene(room, scenes[index], 1)
            room["updated_at"] = _now()
            data["active_id"] = room["id"]
            _save(data)
            return page
    except Exception as exc:
        return f"Classroom error: {exc}"


def classroom_ask(question):
    question = str(question or "").strip()
    if not question:
        return "Classroom error: ask a question."
    try:
        with _LOCK:
            data = _load()
            room = _active(data)
            if not room:
                return "Classroom error: no active classroom. /classroom list"
            scenes = room["scenes"]
            index = int(room.get("current_scene", 0))
            if index >= len(scenes):
                return f"Classroom #{room['id']} is complete. Start a new one with /classroom new <topic>."
            current = scenes[index]
            if current["type"] in ("lecture", "example"):
                context = _ensure_content(room, current)
            elif current.get("questions"):
                context = "Quiz questions: " + "; ".join(q["q"] for q in current["questions"])
            else:
                context = f"Scene: {current['title']} ({current['type']})"
            answer = _ask(
                "You are the patient teacher in a small classroom. Answer in 2-4 sentences.",
                f"Topic: {room['topic']}\nCurrent scene: {current['title']}\n"
                f"Lesson context:\n{context[:1500]}\n\nStudent question: {question}",
            )
            current.setdefault("qa", []).append({"q": question, "a": answer})
            room["updated_at"] = _now()
            _save(data)
            return f"TEACHER: {answer}"
    except Exception as exc:
        return f"Classroom error: {exc}"


def classroom_answer(answers):
    answers = str(answers or "").strip()
    if not answers:
        return "Classroom error: provide your answers after the command."
    try:
        with _LOCK:
            data = _load()
            room = _active(data)
            if not room:
                return "Classroom error: no active classroom. /classroom list"
            quiz = room.get("active_quiz")
            if not quiz:
                return "Classroom: no active quiz. Use /classroom play <id> to reach a quiz scene."
            scenes = room["scenes"]
            index = int(quiz.get("scene_index", 0))
            if index < 0 or index >= len(scenes):
                room["active_quiz"] = None
                _save(data)
                return "Classroom error: quiz scene is no longer available."
            current = scenes[index]
            questions = current.get("questions") or []
            if not questions:
                return "Classroom error: this scene has no quiz questions."
            qa_text = "\n".join(
                f"Q{n}: {item['q']}\nA{n}: {item['a']}"
                for n, item in enumerate(questions, 1)
            )
            feedback = _ask(
                "You are the examiner in a small classroom. Grade honestly but kindly.",
                f"Topic: {room['topic']}\nScene: {current['title']}\n\n"
                f"Questions and expected answers:\n{qa_text}\n\n"
                f"Student answers:\n{answers}\n\n"
                f"Return exactly two lines:\nScore: X/{len(questions)}\nFeedback: ...\n"
                f"Award partial credit. X must be an integer from 0 to {len(questions)}.",
            )
            match = re.search(r"Score:\s*(\d+)\s*/\s*(\d+)", feedback, re.I)
            score = int(match.group(1)) if match else None
            total = int(match.group(2)) if match else len(questions)
            score = min(score, total) if score is not None else None
            current["score"] = score
            current["score_total"] = total
            current["feedback"] = feedback
            current["done"] = True
            room["active_quiz"] = None
            if index + 1 >= len(scenes):
                room["current_scene"] = len(scenes)
                room["status"] = "done"
            else:
                room["current_scene"] = index
                room["status"] = "in_progress"
            room["updated_at"] = _now()
            _save(data)
            body = f"EXAMINER:\n{feedback}"
            if index + 1 >= len(scenes):
                body += f"\n\nClassroom #{room['id']} complete. /classroom export {room['id']} for notes."
            else:
                body += "\n\nNext: /classroom next"
            return body
    except Exception as exc:
        return f"Classroom error: {exc}"


def classroom_export(classroom_id=None):
    data = _load()
    room = _resolve(data, classroom_id) if classroom_id else _active(data)
    if not room:
        return "Classroom error: no classroom to export. /classroom list"
    lines = [
        f"# {room['topic']}",
        f"Level: {room.get('level', 'beginner')} | Created: {room.get('created_at', '')}",
        "",
    ]
    for scene in room["scenes"]:
        lines.append(f"## {scene['index']}. {scene['title']} ({scene['type']})")
        lines.append("")
        if scene.get("content"):
            lines.append(scene["content"])
            lines.append("")
        if scene.get("questions"):
            for number, item in enumerate(scene["questions"], 1):
                lines.append(f"{number}. {item['q']}")
                lines.append(f"   Answer: {item['a']}")
            if scene.get("score") is not None:
                lines.append(f"Score: {scene['score']}/{scene.get('score_total') or len(scene['questions'])}")
            lines.append("")
        if scene.get("steps"):
            for step in scene["steps"]:
                lines.append(f"- {step}")
            if scene.get("project_task"):
                lines.append(f"Tracked task: #{scene['project_task']}")
            lines.append("")
        if scene.get("qa"):
            for pair in scene["qa"]:
                lines.append(f"Q: {pair['q']}")
                lines.append(f"A: {pair['a']}")
            lines.append("")
        if not scene.get("content") and not scene.get("questions") and not scene.get("steps"):
            lines.append("(not played yet)")
            lines.append("")
    try:
        os.makedirs(EXPORT_DIR, exist_ok=True)
        path = os.path.join(EXPORT_DIR, f"{room['id']}-{_slug(room['topic'])}.md")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines).rstrip() + "\n")
    except OSError as exc:
        return f"Classroom export error: {exc}"
    return f"Exported classroom #{room['id']} to {path}"
