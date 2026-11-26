"""Hugging Face Hub search for models and datasets (read-only)."""
import os

from dotenv import load_dotenv

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(BASE_DIR, ".env"))
TOKEN = os.getenv("HF_TOKEN", "").strip()


def hf_search(query, kind="models", max_results=5):
    """Search Hugging Face models or datasets by keyword."""
    q = str(query or "").strip()
    if not q:
        return "Error: search query is required."
    kind = str(kind or "models").strip().lower()
    if kind not in ("models", "datasets"):
        kind = "models"
    try:
        max_results = max(1, min(10, int(max_results)))
    except (TypeError, ValueError):
        max_results = 5

    try:
        from huggingface_hub import HfApi
    except Exception as e:
        return f"Error: huggingface_hub is not installed ({e})."

    try:
        api = HfApi(token=TOKEN or None)
        if kind == "models":
            items = api.list_models(search=q, sort="downloads", limit=max_results)
        else:
            items = api.list_datasets(search=q, sort="downloads", limit=max_results)
    except Exception as e:
        return f"Hugging Face search error: {e}"

    items = list(items)
    if not items:
        return f"No Hugging Face {kind} matched '{q}'."

    lines = [f"Hugging Face {kind} for '{q}' ({len(items)}):"]
    for i, item in enumerate(items, 1):
        gated = getattr(item, "gated", False)
        flag = " - gated (accept license)" if gated else ""
        lines.append(f"{i}. {item.id} - {item.downloads:,} downloads - {item.likes:,} likes{flag}")
        task = getattr(item, "pipeline_tag", None)
        tags = [t for t in (getattr(item, "tags", None) or []) if not t.startswith("region:")]
        if task:
            lines.append(f"   task: {task}")
        if tags:
            lines.append(f"   tags: {', '.join(tags[:6])}")
        prefix = "datasets/" if kind == "datasets" else ""
        lines.append(f"   https://huggingface.co/{prefix}{item.id}")
    return "\n".join(lines)
