"""Long-term memory for JARVIS.

JSONL is the source of truth (instant writes, no heavy imports). Chroma with
its lightweight ONNX MiniLM embedder loads lazily on the first semantic
recall, so importing this module — and starting JARVIS — stays fast.
"""
import hashlib
import json
import os
import re
import threading
import time

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
VECTOR_DB_DIR = os.path.join(BASE_DIR, "JARVIS_VECTOR_DB")
NOTES_FILE = os.path.join(VECTOR_DB_DIR, "memories.jsonl")
COLLECTION_NAME = "jarvis_memory"

os.makedirs(VECTOR_DB_DIR, exist_ok=True)

_lock = threading.Lock()
_client = None


def _enabled():
    return os.getenv("JARVIS_VECTOR_MEMORY", "1").strip().lower() not in ("0", "false", "off", "no")


def _get_client():
    global _client
    if _client is None:
        import chromadb
        from chromadb.config import Settings
        _client = chromadb.PersistentClient(
            path=VECTOR_DB_DIR,
            settings=Settings(anonymized_telemetry=False),
        )
    return _client


def _note_id(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:32]


def _clean_metadata(metadata):
    clean = {str(k): v for k, v in (metadata or {}).items() if isinstance(v, (str, int, float, bool))}
    return clean or {"type": "note"}


def _read_notes():
    if not os.path.exists(NOTES_FILE):
        return []
    notes = []
    with open(NOTES_FILE, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            if entry.get("id") and entry.get("text"):
                notes.append(entry)
    return notes


def count_memories():
    """Number of stored notes (no model load)."""
    return len(_read_notes())


def store_memory(text, metadata=None):
    """Persist a memory immediately. Vector indexing happens on first recall."""
    text = str(text or "").strip()
    if not text:
        return "Memory Store Error: empty note."
    entry = {
        "id": _note_id(text),
        "text": text,
        "metadata": _clean_metadata(metadata),
        "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    try:
        with _lock:
            if any(n.get("id") == entry["id"] for n in _read_notes()):
                return "Memory already stored (duplicate skipped)."
            with open(NOTES_FILE, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        return f"Success: memory stored ({count_memories()} total)."
    except Exception as e:
        return f"Memory Store Error: {e}"


def _keyword_recall(query, notes, n_results):
    terms = {t for t in re.split(r"[^a-z0-9]+", query.lower()) if len(t) > 2}
    scored = []
    for note in notes:
        text = note["text"].lower()
        score = sum(1 for t in terms if t in text)
        if score:
            scored.append((score, note["text"]))
    scored.sort(key=lambda pair: pair[0], reverse=True)
    return [text for _, text in scored[:n_results]]


def _sync_index():
    """Embed any notes not yet in Chroma. Loads the model only here."""
    client = _get_client()
    collection = client.get_or_create_collection(COLLECTION_NAME)
    notes = _read_notes()
    if not notes:
        return collection, notes
    indexed = set(collection.get()["ids"]) if collection.count() else set()
    missing = [n for n in notes if n["id"] not in indexed]
    if missing:
        # No explicit embeddings: Chroma's default ONNX MiniLM embedder does it.
        collection.add(
            ids=[n["id"] for n in missing],
            documents=[n["text"] for n in missing],
            metadatas=[_clean_metadata(n.get("metadata")) for n in missing],
        )
    return collection, notes


def recall_memory(query, n_results=3):
    """Semantic recall over stored memories, with keyword fallback."""
    notes = _read_notes()
    if not notes:
        return "No memories stored yet."
    try:
        if not _enabled():
            raise RuntimeError("vector memory disabled")
        collection, notes = _sync_index()
        if not notes:
            return "No memories stored yet."
        res = collection.query(
            query_texts=[query],
            n_results=min(max(1, n_results), collection.count()),
        )
        docs = (res.get("documents") or [[]])[0]
        if not docs:
            raise RuntimeError("empty result")
        return "\n".join(f"- {doc}" for doc in docs)
    except Exception:
        hits = _keyword_recall(query, notes, n_results)
        return "\n".join(f"- {h}" for h in hits) if hits else "No relevant memories found."


def clear_vector_memory():
    """Wipe both the JSONL notes and the Chroma index."""
    try:
        with _lock:
            if os.path.exists(NOTES_FILE):
                os.remove(NOTES_FILE)
        try:
            _get_client().delete_collection(COLLECTION_NAME)
        except Exception:
            pass
        return "Success: vector memory cleared."
    except Exception as e:
        return f"Clear Error: {e}"
