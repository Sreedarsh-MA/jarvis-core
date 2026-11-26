"""
Bounded Playwright browser automation for JARVIS.

A web_task call opens one public http(s) page and runs at most five actions from
a fixed allowlist: click, fill, press, wait, extract, screenshot. Local and
private hosts are blocked unless explicitly listed in
JARVIS_MEMORY/web_task_allowlist.json ({"domains": ["example.com"]}). Chromium
follows redirect hops before route handlers see them, so the page URL is
re-validated after load and after every action; a page that leaves the public
web is never read or interacted with further. Literal-IP subresources pointing
at private hosts are aborted at request time.

Fill values are never echoed in action summaries, URLs, audit details, or
session history. Password fields are refused. Returned page text is not
rewritten, so a page that echoes a field value will show it.
"""
import ipaddress
import json
import os
import re
import socket
import threading
import time
from datetime import datetime
from urllib.parse import quote, quote_plus, urlparse

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
MEMORY_DIR = os.path.join(BASE_DIR, "JARVIS_MEMORY")
ALLOWLIST_FILE = os.path.join(MEMORY_DIR, "web_task_allowlist.json")
SCREENSHOT_DIR = os.path.join(os.path.expanduser("~"), "Documents", "JARVIS_WebTasks")

MAX_STEPS = 5
MAX_EXTRACT = 4000
MAX_OUTPUT = 5500
MAX_TOTAL_S = 120
NAV_TIMEOUT_MS = 30000
STEP_TIMEOUT_MS = 15000
MAX_WAIT_MS = 5000

ALLOWED_ACTIONS = {"click", "fill", "press", "wait", "extract", "screenshot"}
_KEY_RE = re.compile(r"^[A-Za-z0-9+\-]{1,30}$")

_LOCK = threading.Lock()


class WebTaskError(RuntimeError):
    pass


def _short(value, limit):
    return str(value if value is not None else "").strip()[:limit]


def _coerce_bool(value):
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in ("1", "true", "yes", "on", "visible")


def _load_allowlist():
    if not os.path.exists(ALLOWLIST_FILE):
        return None
    try:
        with open(ALLOWLIST_FILE, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, json.JSONDecodeError) as exc:
        raise WebTaskError(f"web_task allowlist is unreadable: {exc}")
    if not isinstance(data, dict):
        raise WebTaskError("web_task allowlist must be a JSON object.")
    domains = data.get("domains")
    if domains is None:
        return None
    if not isinstance(domains, list):
        raise WebTaskError("web_task allowlist 'domains' must be a list.")
    clean = [str(d).strip().lower().lstrip(".") for d in domains if str(d).strip()]
    return clean or None


def _validate_url(url):
    raw = str(url or "").strip()
    if not raw:
        raise WebTaskError("url is required.")
    if len(raw) > 2000:
        raise WebTaskError("url is too long.")
    parsed = urlparse(raw)
    if parsed.scheme.lower() not in ("http", "https"):
        raise WebTaskError("only public http:// and https:// URLs are allowed.")
    if parsed.username or parsed.password:
        raise WebTaskError("URLs containing credentials are blocked.")
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host:
        raise WebTaskError("URL has no hostname.")

    allowlist = _load_allowlist()
    if allowlist:
        if not any(host == domain or host.endswith("." + domain) for domain in allowlist):
            raise WebTaskError(f"host '{host}' is not in the web_task allowlist.")
        return raw

    if host == "localhost" or host.endswith(".localhost"):
        raise WebTaskError("local addresses are blocked.")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        try:
            infos = socket.getaddrinfo(host, None)
        except OSError as exc:
            raise WebTaskError(f"could not resolve '{host}': {exc}")
        for info in infos:
            candidate = str(info[4][0]).split("%")[0]
            try:
                if not ipaddress.ip_address(candidate).is_global:
                    raise WebTaskError(f"host '{host}' resolves to a non-public address.")
            except ValueError:
                continue
    else:
        if not address.is_global:
            raise WebTaskError("local or private addresses are blocked.")
    return raw


def _parse_steps(raw):
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return [{"action": "extract"}]
    if isinstance(raw, str):
        if len(raw) > 8000:
            raise WebTaskError("steps_json is too long.")
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise WebTaskError(f"steps_json is not valid JSON: {exc.msg}")
    if isinstance(raw, dict):
        raw = raw.get("steps")
    if raw is None:
        return [{"action": "extract"}]
    if not isinstance(raw, list):
        raise WebTaskError("steps must be a JSON list.")
    if len(raw) > MAX_STEPS:
        raise WebTaskError(f"at most {MAX_STEPS} steps are allowed.")
    if not raw:
        return [{"action": "extract"}]

    steps = []
    for position, item in enumerate(raw, 1):
        if not isinstance(item, dict):
            raise WebTaskError(f"step {position} must be an object.")
        action = _short(item.get("action") or item.get("type"), 20).lower()
        selector = _short(item.get("selector") or item.get("css") or item.get("target"), 300)
        name = _short(item.get("name"), 120)
        if action not in ALLOWED_ACTIONS:
            raise WebTaskError(
                f"step {position}: action must be one of {', '.join(sorted(ALLOWED_ACTIONS))}."
            )
        if action == "click":
            text = _short(item.get("text") or (name if not selector else ""), 200)
            if not selector and not text:
                raise WebTaskError(f"step {position}: click needs a selector or text.")
            steps.append({"action": "click", "selector": selector, "text": text})
        elif action == "fill":
            if not selector and name:
                selector = '[name="' + name.replace('"', "") + '"]'
            if not selector:
                raise WebTaskError(f"step {position}: fill needs a selector.")
            if "value" not in item:
                raise WebTaskError(f"step {position}: fill needs a value (use \"\" to clear).")
            value = item.get("value", "")
            value = "" if value is None else str(value)
            if len(value) > 2000:
                raise WebTaskError(f"step {position}: fill value is too long.")
            steps.append({"action": "fill", "selector": selector, "value": value})
        elif action == "press":
            key = _short(item.get("key") or item.get("value"), 30)
            if not key or not _KEY_RE.match(key):
                raise WebTaskError(f"step {position}: press needs a valid key, e.g. Enter.")
            steps.append({"action": "press", "key": key, "selector": selector})
        elif action == "wait":
            try:
                ms = int(item.get("ms") or 0)
            except (TypeError, ValueError):
                ms = 0
            ms = max(0, min(MAX_WAIT_MS, ms))
            if not selector and not ms:
                raise WebTaskError(f"step {position}: wait needs a selector or ms.")
            steps.append({"action": "wait", "selector": selector, "ms": ms})
        elif action == "extract":
            try:
                max_chars = int(item.get("max_chars") or 2000)
            except (TypeError, ValueError):
                max_chars = 2000
            max_chars = max(100, min(MAX_EXTRACT, max_chars))
            steps.append({"action": "extract", "selector": selector, "max_chars": max_chars})
        else:
            steps.append({"action": "screenshot", "name": name})
    return steps


def _redact_steps(steps):
    safe_steps = []
    for step in steps:
        safe = {k: v for k, v in step.items() if v not in ("", None)}
        if safe.get("action") == "fill":
            safe["value"] = "***"
        safe_steps.append(safe)
    return safe_steps


def redact_arguments(arguments):
    """Return a display/audit copy with fill values masked."""
    if not isinstance(arguments, dict):
        return arguments
    safe = dict(arguments)
    for key in ("steps_json", "steps"):
        if not safe.get(key):
            continue
        try:
            steps = _parse_steps(safe[key])
        except Exception:
            safe[key] = "[invalid steps]"
            continue
        safe[key] = json.dumps(_redact_steps(steps), ensure_ascii=False)
    return safe


def _scrub(text, steps):
    result = str(text or "")
    for step in steps:
        if step.get("action") == "fill" and step.get("value"):
            value = step["value"]
            for variant in {value, quote(value, safe=""), quote_plus(value)}:
                if variant:
                    result = result.replace(variant, "***")
    return result


def _safe_name(name):
    base = re.sub(r"[^A-Za-z0-9_-]+", "-", str(name or "")).strip("-_.")
    return base[:40] or datetime.now().strftime("webtask-%Y%m%d-%H%M%S")


def _launch(pw, visible):
    try:
        return pw.chromium.launch(channel="chrome", headless=not visible)
    except Exception:
        return pw.chromium.launch(headless=not visible)


def _private_subresource(host, allowlisted):
    """Cheap literal-IP/localhost check for subresources; no DNS lookups."""
    if allowlisted or not host:
        return False
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        return not ipaddress.ip_address(host).is_global
    except ValueError:
        return False


def _fill_field(page, step):
    locator = page.locator(step["selector"]).first
    try:
        field_type = (locator.get_attribute("type", timeout=2000) or "").lower()
    except Exception:
        field_type = ""
    if field_type == "password":
        raise WebTaskError("refusing to fill a password field.")
    locator.fill(step["value"], timeout=STEP_TIMEOUT_MS)


def web_task(url, steps_json="", visible=False):
    if not _LOCK.acquire(blocking=False):
        return "web_task Error: another browser task is already running."
    started = time.monotonic()
    steps = []
    try:
        target = _validate_url(url)
        steps = _parse_steps(steps_json)
        visible = _coerce_bool(visible)
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            return "web_task Error: playwright is not installed. Run: pip install playwright && playwright install"

        summaries = []
        extracts = []
        screenshots = []
        dialog_types = []
        blocked = []
        title = ""
        final_url = target
        error = None

        allowlisted = bool(_load_allowlist())
        private_nav = False

        def ensure_public_page():
            nonlocal private_nav
            try:
                _validate_url(page.url)
            except WebTaskError as exc:
                private_nav = True
                raise WebTaskError(f"navigation left the public web: {exc}")

        def on_dialog(dialog):
            dialog_types.append(dialog.type)
            dialog.dismiss()

        def on_route(route):
            request = route.request
            if request.is_navigation_request():
                try:
                    _validate_url(request.url)
                except WebTaskError as exc:
                    blocked.append(f"{_scrub(request.url, steps)[:200]} [{exc}]")
                    route.abort()
                    return
            elif request.url.lower().startswith(("http://", "https://")):
                host = (urlparse(request.url).hostname or "").lower().rstrip(".")
                if _private_subresource(host, allowlisted):
                    blocked.append(_scrub(request.url, steps)[:200])
                    route.abort()
                    return
            route.continue_()

        with sync_playwright() as pw:
            browser = None
            page = None
            try:
                browser = _launch(pw, visible)
                context = browser.new_context(
                    viewport={"width": 1280, "height": 900},
                    locale="en-US",
                    accept_downloads=False,
                )
                context.route("**/*", on_route)
                page = context.new_page()
                page.on("dialog", on_dialog)
                page.goto(target, wait_until="domcontentloaded", timeout=NAV_TIMEOUT_MS)
                page.wait_for_timeout(400)
                ensure_public_page()

                for number, step in enumerate(steps, 1):
                    if time.monotonic() - started > MAX_TOTAL_S:
                        raise WebTaskError("time budget exceeded.")
                    action = step["action"]
                    if action == "click":
                        if step["selector"]:
                            page.locator(step["selector"]).first.click(timeout=STEP_TIMEOUT_MS)
                            label = step["selector"]
                        else:
                            page.get_by_text(step["text"], exact=False).first.click(timeout=STEP_TIMEOUT_MS)
                            label = repr(step["text"])
                        summaries.append(f"{number}. click: {label}")
                    elif action == "fill":
                        _fill_field(page, step)
                        summaries.append(f"{number}. fill: {step['selector']} (value hidden)")
                    elif action == "press":
                        if step["selector"]:
                            page.locator(step["selector"]).first.press(step["key"], timeout=STEP_TIMEOUT_MS)
                        else:
                            page.keyboard.press(step["key"])
                        summaries.append(f"{number}. press: {step['key']}")
                    elif action == "wait":
                        if step["selector"]:
                            page.wait_for_selector(step["selector"], timeout=STEP_TIMEOUT_MS)
                            summaries.append(f"{number}. wait: {step['selector']}")
                        else:
                            page.wait_for_timeout(step["ms"])
                            summaries.append(f"{number}. wait: {step['ms']}ms")
                    elif action == "extract":
                        locator = page.locator(step["selector"]).first if step["selector"] else page.locator("body")
                        text = locator.inner_text(timeout=STEP_TIMEOUT_MS)
                        text = re.sub(r"[ \t]+\n", "\n", text)
                        text = re.sub(r"\n{3,}", "\n\n", text).strip()
                        remaining = MAX_EXTRACT - sum(len(piece) for _, piece in extracts)
                        if remaining <= 0:
                            summaries.append(f"{number}. extract: skipped (output cap)")
                        else:
                            piece = text[:min(step["max_chars"], remaining)]
                            extracts.append((step["selector"] or "body", piece))
                            summaries.append(
                                f"{number}. extract: {step['selector'] or 'body'} ({len(piece)} chars)"
                            )
                    else:
                        os.makedirs(SCREENSHOT_DIR, exist_ok=True)
                        name = _safe_name(step["name"])
                        path = os.path.join(SCREENSHOT_DIR, name + ".png")
                        if os.path.exists(path):
                            path = os.path.join(SCREENSHOT_DIR, f"{name}-{int(time.time())}.png")
                        page.screenshot(path=path, full_page=True)
                        screenshots.append(path)
                        summaries.append(f"{number}. screenshot: {path}")
                    ensure_public_page()
                title = _scrub(page.title()[:200], steps)
                final_url = _scrub(page.url, steps)
            except Exception as exc:
                error = _scrub(exc, steps)
                try:
                    title = "" if private_nav else (_scrub(page.title()[:200], steps) if page else "")
                    final_url = _scrub(page.url, steps) if page else target
                except Exception:
                    pass
            finally:
                if browser:
                    try:
                        browser.close()
                    except Exception:
                        pass

        lines = [f"web_task: {title or '(no title)'}", f"URL: {final_url}"]
        headline = f"Completed {len(summaries)} of {len(steps)} action(s)"
        if error:
            headline += f" - stopped: {error}"
        lines.append(headline)
        lines.extend(summaries)
        if dialog_types:
            lines.append("Dialogs dismissed: " + ", ".join(dialog_types[:5]))
        if blocked:
            lines.append(f"Blocked {len(blocked)} request(s): " + " | ".join(blocked[:3]))
        if extracts:
            lines.append("")
            for label, text in extracts:
                lines.append(f"TEXT ({label}):")
                lines.append(text)
        if screenshots:
            lines.append("")
            lines.append("Screenshots: " + " | ".join(screenshots))
        return "\n".join(lines).strip()[:MAX_OUTPUT]
    except WebTaskError as exc:
        return f"web_task Error: {_scrub(exc, steps)}"
    except Exception as exc:
        return f"web_task Error: {_scrub(exc, steps)}"
    finally:
        _LOCK.release()
