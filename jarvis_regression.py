"""Run offline regression contracts with python jarvis_regression.py."""
import copy
import ctypes
import inspect
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import ExitStack
from types import ModuleType, SimpleNamespace
from unittest.mock import MagicMock, Mock, patch


def offline_imports():
    modules = {}
    for name in ("requests", "psutil", "dotenv", "rich", "rich.console",
                 "rich.live", "rich.markdown", "rich.panel", "rich.table", "rich.text"):
        modules[name] = ModuleType(name)
    request = modules["requests"]
    request.exceptions = SimpleNamespace(RequestException=OSError,
                                         ConnectionError=ConnectionError, Timeout=TimeoutError)
    request.get = Mock(return_value=SimpleNamespace(status_code=200, json=lambda: {"models": []}))
    request.post = Mock(side_effect=AssertionError("Unexpected HTTP request"))
    modules["dotenv"].load_dotenv = Mock(return_value=False)
    for name in ("Console", "Live", "Markdown", "Panel", "Table", "Text"):
        setattr(modules["rich." + name.lower()], name, MagicMock())
    with ExitStack() as stack:
        stack.enter_context(patch.dict(sys.modules, modules))
        stack.enter_context(patch.object(sys, "dont_write_bytecode", True))
        for stream in ("stdin", "stdout", "stderr"):
            stack.enter_context(patch.object(sys, stream, MagicMock()))
        stack.enter_context(patch.object(ctypes, "windll", MagicMock(), create=True))
        stack.enter_context(patch("os.makedirs"))
        stack.enter_context(patch("builtins.open", side_effect=AssertionError("Import read user data")))
        stack.enter_context(patch("socket.socket.connect", side_effect=AssertionError("Network disabled")))
        stack.enter_context(patch("subprocess.Popen", side_effect=AssertionError("Processes disabled")))
        import jarvis
        import jarvis_tools
        import jarvis_schemas
        import jarvis_mcp
    return jarvis, jarvis_tools, jarvis_schemas, jarvis_mcp, request


jarvis, tools, schemas, mcp, http = offline_imports()


def call(name="reg_first", ident="call-1", **args):
    return {"id": ident, "name": name, "args": args}


class Regression(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.temp = Path(self.stack.enter_context(tempfile.TemporaryDirectory(prefix="jarvis_regression_")))
        self.messages = [{"role": "system", "content": "Offline test"},
                         {"role": "user", "content": "Edit the supplied file; preserve other files."}]
        self.saved = []
        self.console = self.p(jarvis, "console", MagicMock())
        self.speak = self.p(jarvis, "speak")
        self.save = self.p(jarvis, "save_session_history",
                           side_effect=lambda messages: self.saved.append(copy.deepcopy(messages)))
        self.audit = self.p(jarvis.jself, "audit_log")
        self.stack.enter_context(patch.dict(sys.modules, {"jarvis_self": jarvis.jself}))
        self.p(jarvis, "save_dynamic_memory")
        self.p(jarvis, "confirm_action", return_value=False)
        self.p(jarvis, "CANCEL_EVENT", threading.Event())
        self.p(jarvis, "LAST_CALL_STREAMED", False)
        self.p(jarvis, "TURN_IS_CODE", False)
        self.p(jarvis, "OUTPUT_TOKEN_LIMIT", 700)
        self.p(jarvis, "VIDEO_MODE", False)
        self.p(jarvis, "_step_budget", return_value=4)
        self.model = self.p(jarvis, "call_model", side_effect=AssertionError("Unscripted model call"))
        self.stack.enter_context(patch.dict(os.environ, {"JARVIS_FULL_TOOLS": "0"}))
        for target in ("socket.socket.connect", "socket.create_connection", "subprocess.Popen"):
            self.stack.enter_context(patch(target, side_effect=AssertionError("External IO disabled")))

    def p(self, obj, name, *args, **kwargs):
        return self.stack.enter_context(patch.object(obj, name, *args, **kwargs))

    def scripted(self, replies, callbacks):
        self.p(jarvis, "_turn_tools", return_value=[])
        self.p(jarvis, "TOOL_MAP", callbacks)
        self.model.side_effect = replies

    def complete(self, messages):
        pending = set()
        for msg in messages:
            if msg["role"] == "tool":
                self.assertIn(msg["tool_call_id"], pending, "Orphan/duplicate tool result")
                pending.remove(msg["tool_call_id"])
            else:
                self.assertFalse(pending, "Incomplete assistant/tool block")
                pending = {tc["id"] for tc in msg.get("tool_calls", [])}
        self.assertFalse(pending)

    def persisted(self, result):
        self.assertIsInstance(result, str)
        self.assertTrue(result.strip())
        self.save.assert_called_once()
        self.assertEqual(self.saved[-1][-1]["role"], "assistant")
        self.assertEqual(self.saved[-1][-1]["content"], result)
        self.complete(self.saved[-1])

    def test_history_pins_substantive_request_and_complete_blocks(self):
        request = {"role": "user", "content": "Edit C:/clips/car.mp4; retain Malayalam audio; never overwrite."}
        messages = self.messages[:1] + [{"role": "tool", "tool_call_id": "orphan", "content": "bad"},
                    {"role": "assistant", "tool_calls": [call(ident="unfinished")]} , request]
        for i in range(8):
            calls = [call(ident=f"{i}-{j}") for j in range(2)]
            messages += [{"role": "assistant", "content": "Plan", "tool_calls": calls}]
            messages += [{"role": "tool", "tool_call_id": tc["id"], "name": tc["name"],
                          "content": "result " * 100} for tc in calls]
            if i % 2:
                messages.append({"role": "user", "content": "continue"})
            original = copy.deepcopy(messages)
            trimmed = jarvis.trim_conversation_history(messages, max_turns=7, max_chars=900)
            self.assertEqual(messages, original)
            self.assertIn(request, trimmed)
            self.assertEqual(trimmed[0], messages[0])
            self.assertTrue(any(m.get("tool_call_id") == calls[-1]["id"] for m in trimmed))
            if i % 2:
                self.assertEqual(trimmed[-1]["content"], "continue")
            self.complete(trimmed)
            messages = trimmed

    def test_dependent_batch_is_sequential_and_skips_after_failure(self):
        for failure in (None, "Error: first edit failed", RuntimeError("edit crashed")):
            with self.subTest(failure=failure):
                events = []
                def first():
                    events.append(("first", threading.get_ident()))
                    if isinstance(failure, Exception):
                        raise failure
                    return failure or "Ready"
                def second():
                    self.assertEqual(events, [("first", threading.get_ident())])
                    events.append(("second", threading.get_ident()))
                    return "Updated dependent edit"
                later = Mock(side_effect=second)
                self.scripted([("", [call(), call("reg_second", "call-2")]), ("Finished", [])],
                              {"reg_first": first, "reg_second": later})
                messages = copy.deepcopy(self.messages)
                jarvis.run_agent_turn(messages, persist=False)
                self.assertEqual(later.call_count, 0 if failure else 1)
                results = [m["content"] for m in messages if m["role"] == "tool"]
                self.assertEqual(len(results), 2)
                if failure:
                    self.assertTrue(all(jarvis._tool_failed(r) for r in results))
                    self.assertTrue(any(c.kwargs.get("status") == "error" for c in self.audit.call_args_list))
                self.complete(messages)

    def test_blocked_stops_without_another_model_or_edit(self):
        later = Mock(return_value="Must not run")
        self.scripted([("", [call(), call("reg_second", "call-2")])],
                      {"reg_first": Mock(return_value="[BLOCKED]: denied"), "reg_second": later})
        result = jarvis.run_agent_turn(self.messages)
        self.assertTrue(result.startswith("[BLOCKED]"))
        later.assert_not_called()
        self.model.assert_called_once()
        self.persisted(result)

    def test_identical_failed_call_runs_at_most_twice(self):
        action = Mock(return_value="Error: missing input")
        replies = [("", [call(ident=str(i), path="same")]) for i in range(6)]
        self.scripted(replies, {"reg_first": action})
        result = jarvis.run_agent_turn(self.messages)
        self.assertEqual(action.call_count, 2)
        self.assertLess(self.model.call_count, 4)
        self.persisted(result)

    def test_model_errors_and_empty_reply_are_returned_and_persisted(self):
        for reply in (ConnectionError("offline"), RuntimeError("broken response"), ("", [])):
            with self.subTest(reply=reply):
                self.save.reset_mock()
                self.scripted([reply], {})
                result = jarvis.run_agent_turn(copy.deepcopy(self.messages))
                self.assertTrue(jarvis._tool_failed(result))
                self.persisted(result)

    def test_budget_exhaustion_stores_resumable_note(self):
        self.scripted([("Work plan", [call(ident=str(i), step=i)]) for i in range(4)],
                      {"reg_first": Mock(return_value="Step completed")})
        result = jarvis.run_agent_turn(self.messages)
        self.assertNotEqual(result, "Work plan")
        self.assertRegex(result.lower(), r"continue|resume")
        self.assertRegex(result.lower(), r"not (?:finished|complete)|unfinished|budget|limit")
        self.persisted(result)

    def test_cancellation_suppresses_tools_and_pending_response(self):
        for when in ("before", "model", "tool"):
            with self.subTest(when=when):
                jarvis.CANCEL_EVENT.clear()
                self.save.reset_mock()
                self.speak.reset_mock()
                self.console.reset_mock()
                def first():
                    jarvis.CANCEL_EVENT.set()
                    return "First finished"
                action, later = Mock(side_effect=first), Mock(return_value="Forbidden")
                self.scripted([], {"reg_first": action, "reg_second": later})
                def response(*args, **kwargs):
                    if when == "model":
                        jarvis.CANCEL_EVENT.set()
                    return "PENDING_SENTINEL", [call(), call("reg_second", "call-2")]
                self.model.reset_mock()
                self.model.side_effect = response
                if when == "before":
                    jarvis.CANCEL_EVENT.set()
                    self.assertTrue(jarvis.execute_tool_call("reg_first", {}).startswith("[BLOCKED]"))
                result = jarvis.run_agent_turn(copy.deepcopy(self.messages))
                later.assert_not_called()
                self.speak.assert_not_called()
                self.assertEqual(action.call_count, int(when == "tool"))
                if when == "before":
                    self.model.assert_not_called()
                if when != "tool":
                    self.assertNotIn("PENDING_SENTINEL", repr(self.console.mock_calls) + repr(self.saved[-1]))
                self.persisted(result)

    def test_ollama_stream_requires_done_and_rejects_errors(self):
        self.p(jarvis, "_live_display_active", return_value=False)
        self.p(jarvis, "_StreamRenderer")
        delta = {"message": {"content": "partial"}}
        cases = [([delta], True), ([delta, {"error": "bad stream", "done": True}], True),
                 ([delta, {"message": {"content": " answer"}, "done": True}], False)]
        for chunks, fails in cases:
            with self.subTest(chunks=chunks):
                response = MagicMock(status_code=200)
                response.__enter__.return_value = response
                response.iter_lines.return_value = [json.dumps(c).encode() for c in chunks]
                with patch.object(http, "post", return_value=response) as post:
                    if fails:
                        with self.assertRaises(jarvis.ModelAPIError):
                            jarvis._call_ollama(self.messages, None)
                    else:
                        self.assertEqual(jarvis._call_ollama(self.messages, None), ("partial answer", []))
                    self.assertTrue(post.call_args.kwargs["stream"])

    def test_malformed_model_args_never_execute_no_arg_tools(self):
        action = Mock(return_value="Must not run")
        self.p(jarvis, "TOOL_MAP", {"reg_first": action})
        for raw in ("{", "[", "[]", "null", '"{}"', '""', "false", "0", "", "  ",
                    [], ["value"], False, 0):
            with self.subTest(raw=raw):
                result = jarvis.execute_tool_call("reg_first", jarvis._norm_args(raw))
                self.assertTrue(result.startswith("Error:"), result)
        action.assert_not_called()
        self.audit.assert_not_called()
        jarvis.confirm_action.assert_not_called()

    def test_normal_args_accept_only_exact_cloudflare_placeholder(self):
        action = Mock(return_value="Ran")
        self.p(jarvis, "TOOL_MAP", {"reg_first": action})
        for raw in (None, {}, "{}", {"": {}}, '{"": {}}'):
            with self.subTest(raw=raw):
                self.assertEqual(jarvis._norm_args(raw), {})
                self.assertEqual(jarvis.execute_tool_call("reg_first", jarvis._norm_args(raw)), "Ran")
        for raw in ({"path": "fixture"}, {"": "invalid"}, {"": {}, "path": "fixture"}, {0: {}}):
            with self.subTest(raw=raw):
                self.assertEqual(jarvis._norm_args(raw), raw)
                if all(isinstance(k, str) for k in raw):
                    self.assertEqual(jarvis._norm_args(json.dumps(raw)), raw)

    def test_legacy_error_prefixes_remain_tool_failures(self):
        action = Mock()
        self.p(jarvis, "TOOL_MAP", {"reg_first": action})
        for output in ("Error: failed", "Error opening file: denied", "ERROR unavailable",
                       "  Error: failed", "Video Error: render failed", "[TOOL ERROR]: failed"):
            with self.subTest(output=output):
                action.return_value = output
                self.assertEqual(jarvis.execute_tool_call("reg_first", {}), output)
                self.assertTrue(jarvis._tool_failed(output))
                self.assertEqual(self.audit.call_args.kwargs["status"], "error")
        self.assertFalse(jarvis._tool_failed("Completed without error"))

    def sse(self, content=None, finish=None, **delta):
        if content is not None:
            delta["content"] = content
        return "data: " + json.dumps({"choices": [{"delta": delta, "finish_reason": finish}]})

    def stream_response(self, lines, status=200):
        response = MagicMock(status_code=status, text="fixture error")
        response.__enter__.return_value = response
        response.iter_lines.return_value = lines
        return response

    def stream_call(self):
        return jarvis._stream_openai_compatible(self.messages, "https://offline.invalid",
                                                "fixture-key", "fixture-model", "Fixture")

    def test_openai_stream_accepts_completion_and_closes_response(self):
        renderer = self.p(jarvis, "_StreamRenderer").return_value
        for ending in ([self.sse(finish="stop")], ["data: [DONE]"],
                       [self.sse(finish="stop"), 'data: {"choices": [], "usage": {}}', "data: [DONE]"]):
            for as_bytes in (False, True):
                with self.subTest(ending=ending, as_bytes=as_bytes):
                    lines = [": keepalive", "event: message", "id: fixture", "retry: 1000", "",
                             self.sse(role="assistant"), self.sse("An"), self.sse(" answer")] + ending
                    response = self.stream_response([s.encode() for s in lines] if as_bytes else lines)
                    renderer.reset_mock()
                    with patch.object(http, "post", return_value=response) as post:
                        self.assertEqual(self.stream_call(), ("An answer", []))
                        self.assertTrue(post.call_args.kwargs["stream"])
                        self.assertEqual(post.call_args.kwargs["timeout"], 180)
                    self.assertEqual([c.args[0] for c in renderer.add.call_args_list], ["An", " answer"])
                    renderer.finish.assert_called_once_with()
                    response.__exit__.assert_called_once()

    def test_openai_stream_rejects_missing_empty_failed_and_malformed_completion(self):
        renderer = self.p(jarvis, "_StreamRenderer").return_value
        partial = self.sse("partial")
        cases = [([partial], "before completion"), ([], "before completion"),
                 (["data: [DONE]"], "empty"), ([self.sse(finish="stop")], "empty"),
                 ([self.sse(" "), "data: [DONE]"], "empty"),
                 ([self.sse(reasoning_content="unfinished"), "data: [DONE]"], "empty"),
                 ([partial, self.sse(finish="length"), "data: [DONE]"], "length"),
                 ([partial, self.sse(finish="content_filter")], "content_filter"),
                 ([partial, self.sse(finish="tool_calls")], "tool_calls"),
                 ([partial, self.sse(finish="unexpected")], "unexpected"),
                 ([partial, 'data: {"error": {"message": "server failed"}}'], "server failed"),
                 ([partial, self.sse(finish="stop"), 'data: {"error": "late error"}'], "late error"),
                 ([partial, "event: error", "data: [DONE]"], "error"),
                 ([partial, "data: {broken", "data: [DONE]"], "Malformed"),
                 ([partial, b"data: \xff", "data: [DONE]"], "Malformed"),
                 ([partial, "not SSE", "data: [DONE]"], "Malformed"),
                 ([partial, self.sse(tool_calls=[{}]), "data: [DONE]"], "tool"),
                 ([partial, self.sse(finish="stop"), self.sse("more")], "completion")]
        cases += [([partial, "data: " + json.dumps(chunk), "data: [DONE]"], "Malformed")
                  for chunk in (None, [], {}, {"choices": None}, {"choices": {}},
                                {"choices": [None]}, {"choices": [{"delta": []}]},
                                {"choices": [{"delta": {"content": 123}}]})]
        for lines, error in cases:
            with self.subTest(lines=lines):
                response = self.stream_response(lines)
                renderer.reset_mock()
                with patch.object(http, "post", return_value=response):
                    with self.assertRaisesRegex(jarvis.ModelAPIError, error):
                        self.stream_call()
                renderer.finish.assert_called_once_with()
                response.__exit__.assert_called_once()

    def test_openai_stream_http_and_transport_errors_finish_renderer(self):
        renderer = self.p(jarvis, "_StreamRenderer").return_value
        response = self.stream_response([], status=503)
        with patch.object(http, "post", return_value=response):
            with self.assertRaises(jarvis.ModelAPIError) as caught:
                self.stream_call()
        self.assertEqual(caught.exception.status, 503)
        renderer.finish.assert_called_once_with()
        response.__exit__.assert_called_once()
        for error in (ConnectionError("offline"), TimeoutError("stalled"), OSError("broken chunk")):
            with self.subTest(error=error):
                def interrupted():
                    yield self.sse("partial")
                    raise error
                response = self.stream_response(interrupted())
                renderer.reset_mock()
                with patch.object(http, "post", return_value=response):
                    with self.assertRaisesRegex(jarvis.ModelAPIError, "incomplete"):
                        self.stream_call()
                renderer.finish.assert_called_once_with()
                response.__exit__.assert_called_once()
        renderer.reset_mock()
        with patch.object(http, "post", side_effect=TimeoutError("stalled")):
            with self.assertRaises(jarvis.ModelAPIError):
                self.stream_call()
        renderer.finish.assert_called_once_with()

    def test_openai_stream_cancellation_before_during_and_at_eof(self):
        renderer = self.p(jarvis, "_StreamRenderer").return_value
        for when in ("before", "during", "eof"):
            with self.subTest(when=when):
                jarvis.CANCEL_EVENT.clear()
                renderer.reset_mock()
                def lines():
                    yield self.sse("partial")
                    jarvis.CANCEL_EVENT.set()
                    if when == "during":
                        yield "data: [DONE]"
                response = self.stream_response(lines())
                if when == "before":
                    jarvis.CANCEL_EVENT.set()
                with patch.object(http, "post", return_value=response) as post:
                    with self.assertRaisesRegex(RuntimeError, "cancelled"):
                        self.stream_call()
                    if when == "before":
                        post.assert_not_called()
                    else:
                        response.__exit__.assert_called_once()
                renderer.finish.assert_called_once_with()

    def test_openai_retries_are_bounded_and_cancel_aware(self):
        success = SimpleNamespace(status_code=200, json=lambda: {"choices": [{"message": {"content": "Ready"}}]})
        transient = SimpleNamespace(status_code=503, text="fixture failure")
        self.p(jarvis.time, "sleep", side_effect=AssertionError("Retry used sleep"))
        def invoke():
            return jarvis._call_openai_compatible(self.messages, [{}], "https://offline.invalid",
                                                   "fixture-key", "fixture-model", "Fixture")
        for failure in (transient, TimeoutError("stalled")):
            with self.subTest(failure=failure):
                with patch.object(http, "post", side_effect=[failure, success]) as post, patch.object(
                        jarvis.CANCEL_EVENT, "wait", return_value=False) as wait:
                    self.assertEqual(invoke(), ("Ready", []))
                    self.assertEqual(post.call_count, 2)
                    self.assertEqual(post.call_args.kwargs["timeout"], 120)
                    wait.assert_called_once_with(2)
                with patch.object(http, "post", side_effect=[failure] * jarvis.MAX_API_RETRIES) as post, patch.object(
                        jarvis.CANCEL_EVENT, "wait", return_value=False) as wait:
                    with self.assertRaises(jarvis.ModelAPIError):
                        invoke()
                    self.assertEqual(post.call_count, jarvis.MAX_API_RETRIES)
                    self.assertEqual(wait.call_count, jarvis.MAX_API_RETRIES - 1)
                def cancel_wait(seconds):
                    jarvis.CANCEL_EVENT.set()
                    return True
                with patch.object(http, "post", side_effect=[failure, success]) as post, patch.object(
                        jarvis.CANCEL_EVENT, "wait", side_effect=cancel_wait):
                    with self.assertRaisesRegex(RuntimeError, "cancelled"):
                        invoke()
                    post.assert_called_once()
                jarvis.CANCEL_EVENT.clear()
        jarvis.CANCEL_EVENT.set()
        with patch.object(http, "post") as post:
            with self.assertRaisesRegex(RuntimeError, "cancelled"):
                invoke()
            post.assert_not_called()
        self.p(jarvis, "_live_display_active", return_value=False)
        with patch.object(jarvis, "_stream_openai_compatible") as stream:
            with self.assertRaisesRegex(RuntimeError, "cancelled"):
                jarvis._call_openai_compatible(self.messages, [], "https://offline.invalid",
                                               "fixture-key", "fixture-model", "Fixture")
            stream.assert_not_called()

    def test_mcp_validation_uses_error_contract_without_connecting(self):
        self.p(mcp, "_read_config", return_value={"servers": {"demo": {"enabled": True, "command": "python"}}})
        session = self.p(mcp, "_session_call")
        for server, tool, args in (("absent", "echo", "{}"), ("../bad", "echo", "{}"),
                                   ("demo", "bad/name", "{}"), ("demo", "echo", "{"),
                                   ("demo", "echo", "[]")):
            with self.subTest(server=server, tool=tool, args=args):
                result = jarvis.TOOL_MAP["mcp_call"](server, tool, args)
                self.assertTrue(result.startswith("Error:"), result)
        session.assert_not_called()

    def test_mcp_iserror_and_transport_failures_are_errors(self):
        self.p(mcp, "_server_config", return_value={"enabled": True, "command": "python"})
        self.p(mcp, "_session_call", Mock(return_value=object()))
        for flag in ("isError", "is_error"):
            result = SimpleNamespace(content=[SimpleNamespace(type="text", text="denied")], **{flag: True})
            with patch.object(mcp, "_run", return_value=result):
                output = jarvis.TOOL_MAP["mcp_call"]("demo", "echo")
                self.assertTrue(output.startswith("Error:"), output)
                self.assertEqual(self.audit.call_args.args[-1], "error")
        with patch.object(mcp, "_run", side_effect=TimeoutError()):
            self.assertTrue(mcp.mcp_call("demo", "echo").startswith("Error:"))
            self.assertTrue(mcp.mcp_list_tools("demo").startswith("Error:"))

    def test_registered_schemas_match_signatures_and_groups_offline(self):
        grouped = schemas.CORE_TOOLS | set().union(*schemas.TOOL_GROUPS.values())
        seen = set()
        for schema in jarvis.TOOL_SCHEMAS:
            fn = schema["function"]
            name, params = fn["name"], fn["parameters"]
            with self.subTest(tool=name):
                self.assertNotIn(name, seen)
                seen.add(name)
                self.assertIn(name, grouped)
                self.assertIn(name, jarvis.TOOL_MAP)
                signature = inspect.signature(jarvis.TOOL_MAP[name])
                self.assertTrue(set(params["required"]) <= set(params["properties"]))
                if name == "run_skill":  # Dispatcher expands the schema's args string into *args.
                    signature.bind("fixture", "argument")
                    self.assertEqual(set(params["properties"]), {"skill_name", "args"})
                else:
                    signature.bind(**dict.fromkeys(params["required"], "fixture"))
                    signature.bind(**dict.fromkeys(params["properties"], "fixture"))
        self.assertIn("test_code", seen)
        self.assertIn("remember", seen)
        http.post.assert_not_called()
        self.assertTrue(all(c.args[0].startswith("http://localhost:") for c in http.get.call_args_list))

    def test_file_routing_is_narrow_and_video_music_remain_available(self):
        def names(text):
            return {s["function"]["name"] for s in jarvis._turn_tools(text)}
        self.assertFalse(schemas.TOOL_GROUPS["video"] <= names("Find a file called notes.txt"))
        self.assertIn("find_files", names("Find a file called notes.txt"))
        self.assertTrue({"video_edit", "video_project", "video_qa", "music_for_video"} <=
                        names("Export this video with background music"))
        self.p(jarvis, "VIDEO_MODE", True)
        self.assertTrue({"video_edit", "music_for_video"} <= names("continue"))

    def project(self):
        self.p(tools, "_VIDEO_PROJECT_DIR", str(self.temp))
        self.source = self.temp / "source.mp4"
        self.source.write_bytes(b"fixture")
        self.project_call = jarvis.TOOL_MAP["video_project"]
        for action, params in (("new", {"source": str(self.source)}), ("add", {"steps": [
                {"op": "trim", "params": {"start": 1}}, {"op": "loudnorm", "params": {}},
                {"op": "scale", "params": {"width": 1280}}]})):
            self.assertFalse(self.project_call(action, "fixture", json.dumps(params)).startswith("Error:"))
        return self.temp / "fixture.json"

    def test_project_step_replace_remove_and_invalid_set_are_atomic(self):
        path = self.project()
        original = json.loads(path.read_text())["steps"]
        replacement = {"op": "loudnorm", "params": {"lufs": -16}}
        self.project_call("set", "fixture", json.dumps({"index": 2, "step": replacement}))
        self.assertEqual(json.loads(path.read_text())["steps"], [original[0], replacement, original[2]])
        invalid = [{"index": i, "remove": True} for i in (0, -1, 4, True, "2", 1.5)]
        invalid += [{"step": replacement}, {"index": 2, "step": {}},
                    {"index": 2, "step": {"op": "trim", "params": []}},
                    {"index": 2, "step": replacement, "remove": True}, {"output": ""}]
        for params in invalid:
            with self.subTest(params=params):
                before = path.read_bytes()
                self.assertTrue(self.project_call("set", "fixture", json.dumps(params)).startswith("Error:"))
                self.assertEqual(path.read_bytes(), before)
        self.project_call("set", "fixture", '{"index":2,"remove":true}')
        self.assertEqual(json.loads(path.read_text())["steps"], [original[0], original[2]])
        self.assertEqual(self.source.read_bytes(), b"fixture")

    def test_project_render_rejects_success_without_output(self):
        path = self.project()
        before = path.read_bytes()
        edit = self.p(tools, "video_edit", return_value="Reported success but wrote nothing")
        result = self.project_call("render", "fixture")
        self.assertTrue(result.startswith("Error:"), result)
        edit.assert_called_once()
        self.assertEqual(path.read_bytes(), before)
        self.assertFalse((self.temp / "source-edit.mp4").exists())

    def test_video_qa_never_passes_unverified_audio_and_honors_peak(self):
        source = self.temp / "render.mp4"
        source.write_bytes(b"fixture")
        probe = {"format": {"duration": "10", "bit_rate": "8000000"}, "streams": [
            {"codec_type": "video", "width": 1920, "height": 1080, "avg_frame_rate": "30/1"},
            {"codec_type": "audio", "codec_name": "aac", "sample_rate": "48000", "channels": 2}]}
        self.p(tools, "_ffprobe_json", return_value=(probe, ""))
        measured = "I: -14.0 LUFS\nPeak: -2.0 dBFS\n"
        for binary, code, log, ceiling, passes in ((None, 0, measured, -1.5, False),
                ("ffmpeg", 1, measured, -1.5, False), ("ffmpeg", 0, "", -1.5, False),
                ("ffmpeg", 0, "I: -14.0 LUFS", -1.5, False),
                ("ffmpeg", 0, measured, -3, False), ("ffmpeg", 0, measured, -1.5, True)):
            with self.subTest(binary=binary, code=code, log=log, ceiling=ceiling):
                with patch.object(tools.shutil, "which", return_value=binary), patch.object(
                        tools.subprocess, "run", return_value=SimpleNamespace(returncode=code, stderr=log)) as run:
                    result = jarvis.TOOL_MAP["video_qa"](str(source), true_peak=ceiling)
                    self.assertEqual("PASS" in result, passes, result)
                    if not binary:
                        run.assert_not_called()
                    if ceiling == -3:
                        self.assertIn("true peak", result.lower())


    def test_cli_anything_discovery_and_routing(self):
        (self.temp / "cli-anything-fake.cmd").write_text("@echo off\n", encoding="utf-8")
        (self.temp / "cli-anything-ignore.txt").write_text("x", encoding="utf-8")
        (self.temp / "other.exe").write_text("", encoding="utf-8")
        with patch.dict(os.environ, {"PATH": str(self.temp)}):
            listing = jarvis.TOOL_MAP["cli_anything_list"]()
        self.assertIn("fake:", listing)
        self.assertNotIn("ignore", listing)
        self.assertNotIn("other", listing)
        names = {s["function"]["name"] for s in jarvis._turn_tools("run cli-anything gimp --help")}
        self.assertTrue({"cli_anything", "cli_anything_list"} <= names)

    def test_cli_anything_validates_and_reports_truthfully(self):
        exe = str(self.temp / "cli-anything-fake.cmd")
        self.p(tools, "_cli_anything_executables", return_value={"fake": exe})
        run = self.p(tools.subprocess, "run")
        tool = jarvis.TOOL_MAP["cli_anything"]

        self.assertTrue(tool("missing").startswith("Error:"))
        self.assertTrue(tool("fake", args="--help").startswith("Error:"))
        self.assertTrue(tool("fake", args=[1]).startswith("Error:"))
        self.assertTrue(tool("fake", timeout=1).startswith("Error:"))
        run.assert_not_called()

        run.return_value = SimpleNamespace(returncode=0, stdout='{"ok": true}', stderr="")
        self.assertEqual(tool("fake", args=["layer", "add"]), '{"ok": true}')
        self.assertEqual(run.call_args.args[0], [exe, "--json", "layer", "add"])
        self.assertFalse(run.call_args.kwargs["shell"])
        self.assertEqual(run.call_args.kwargs["timeout"], 300)

        run.return_value = SimpleNamespace(returncode=0, stdout="{}", stderr="")
        self.assertEqual(tool("fake"), "{}")
        self.assertEqual(run.call_args.args[0], [exe, "--json", "--help"])

        run.return_value = SimpleNamespace(returncode=2, stdout="", stderr="unknown command")
        self.assertIn("unknown command", tool("fake", args=["nope"]))
        run.return_value = SimpleNamespace(returncode=0, stdout="", stderr="")
        self.assertTrue(tool("fake").startswith("Error:"))
        run.side_effect = subprocess.TimeoutExpired(cmd=exe, timeout=300)
        self.assertIn("timed out", tool("fake"))
        run.side_effect = None
        run.return_value = SimpleNamespace(returncode=0, stdout="x" * 25000, stderr="")
        self.assertIn("truncated", tool("fake"))

    def test_cli_mcp_bridge_builds_typed_click_tools(self):
        import click
        import importlib.util
        from pathlib import Path

        path = Path(tools.__file__).parent / "jarvis_tools" / "cli_mcp_server.py"
        spec = importlib.util.spec_from_file_location("cli_mcp_server_test", path)
        bridge = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(bridge)

        @click.command()
        @click.option("--name", required=True, help="Layer name")
        @click.option("--visible", is_flag=True)
        @click.argument("target")
        def layer_add(name, visible, target):
            """Add a layer."""

        spec = bridge._specs_for_command("fake", ["layer", "add"], layer_add)
        self.assertEqual(spec["name"], "fake_layer_add")
        self.assertIn("Add a layer", spec["description"])
        params = {p["name"]: p for p in spec["params"]}
        self.assertTrue(params["name"]["required"])
        self.assertTrue(params["visible"]["is_flag"])
        self.assertEqual(params["target"]["kind"], "argument")
        self.assertEqual(
            bridge._build_argv(spec["params"], {"name": "bg", "visible": True, "target": "x"}),
            ["--name", "bg", "--visible", "x"],
        )
        self.assertEqual(bridge._sanitize("cli-anything:bad name"), "cli_anything_bad_name")

    def test_cli_mcp_registration_roundtrip(self):
        reg = tools.jarvis_cli_mcp
        config = self.temp / "mcp_servers.json"
        config.write_text('{"servers": {}}', encoding="utf-8")
        self.p(reg, "CONFIG_FILE", str(config))
        self.p(reg, "MEMORY_DIR", str(self.temp))
        exe = self.temp / "cli-anything-fake.cmd"
        exe.write_text("@echo off\n", encoding="utf-8")
        self.p(reg, "_harness_path",
               side_effect=lambda name: str(exe) if name == "fake" else "")
        self.p(reg, "_description", return_value="Fake harness")

        self.assertTrue(reg.cli_mcp_add("nope").startswith("Error:"))
        self.assertIn("Registered MCP server 'fake'", reg.cli_mcp_add("fake"))
        entry = json.loads(config.read_text(encoding="utf-8"))["servers"]["fake"]
        self.assertTrue(entry["enabled"])
        self.assertEqual(entry["bridge"], "cli-anything")
        self.assertEqual(entry["args"][1:], ["--app", "fake"])
        self.assertIn("fake [enabled]", reg.cli_mcp_list())

        data = json.loads(config.read_text(encoding="utf-8"))
        data["servers"]["other"] = {"enabled": True, "command": "x"}
        config.write_text(json.dumps(data), encoding="utf-8")
        self.assertIn("refusing to overwrite", reg.cli_mcp_add("other"))

        self.assertIn("Removed MCP server 'fake'", reg.cli_mcp_remove("fake"))
        self.assertTrue(reg.cli_mcp_remove("fake").startswith("Error:"))
        remaining = json.loads(config.read_text(encoding="utf-8"))["servers"]
        self.assertEqual(set(remaining), {"other"})


if __name__ == "__main__":
    unittest.main(verbosity=2)
