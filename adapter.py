#!/usr/bin/env python3
"""CC-Switch Codex Adapter — Responses API -> Chat Completions bridge.

Converts OpenAI Responses API requests (used by Codex CLI) into Chat
Completions API requests understood by CC-Switch routing.  Supports
true streaming SSE, tool calling, and runs with zero external
dependencies (stdlib only).
"""

import http.client
import json
import re
import socket
import ssl
import sys
import time
import traceback
import urllib.parse
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


MAX_BODY_SIZE = 10 * 1024 * 1024  # 10MB


class _ClientDisconnected(Exception):
    pass


# ── text / message helpers ───────────────────────────────────────────────

def extract_text(value):
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        parts = [extract_text(item) for item in value]
        return "\n".join(p for p in parts if p)
    if isinstance(value, dict):
        for key in ("text", "content", "output", "result"):
            if key in value:
                t = extract_text(value[key])
                if t:
                    return t
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def normalize_role(role):
    if role in ("developer", "system"):
        return "system"
    if role in ("assistant", "tool"):
        return role
    return "user"


def responses_to_messages(body):
    system_parts = []
    non_system = []

    instructions = body.get("instructions")
    if instructions:
        system_parts.append(extract_text(instructions))

    inp = body.get("input", "")
    if isinstance(inp, str):
        if inp.strip():
            non_system.append({"role": "user", "content": inp})
    elif isinstance(inp, list):
        # First pass: classify items into structured entries
        classified = []
        for item in inp:
            if not isinstance(item, dict):
                text = extract_text(item)
                if text:
                    classified.append({"_type": "text", "role": "user", "content": text})
                continue

            typ = item.get("type")

            if typ == "function_call_output":
                classified.append({
                    "_type": "fc_output",
                    "tool_call_id": item.get("call_id") or item.get("id") or "call_unknown",
                    "content": extract_text(item.get("output")),
                })
                continue

            if typ == "function_call":
                classified.append({
                    "_type": "fc",
                    "tool_call_id": item.get("call_id") or item.get("id") or "call_unknown",
                    "name": item.get("name") or "unknown",
                    "arguments": item.get("arguments") or "{}",
                })
                continue

            role = normalize_role(
                item.get("role") or ("assistant" if typ == "message" else "user")
            )

            if role == "system":
                text = extract_text(item.get("content"))
                if not text and typ:
                    text = extract_text(item)
                if text:
                    system_parts.append(text)
                continue

            text = extract_text(item.get("content"))
            if not text and typ:
                text = extract_text(item)
            if text:
                classified.append({"_type": "text", "role": role, "content": text})

        # Second pass: merge consecutive function_calls into one assistant message
        i = 0
        while i < len(classified):
            entry = classified[i]
            if entry["_type"] == "fc":
                tool_calls = []
                while i < len(classified) and classified[i]["_type"] == "fc":
                    fc = classified[i]
                    tool_calls.append({
                        "id": fc["tool_call_id"],
                        "type": "function",
                        "function": {
                            "name": fc["name"],
                            "arguments": fc["arguments"],
                        },
                    })
                    i += 1
                non_system.append({
                    "role": "assistant",
                    "content": None,
                    "tool_calls": tool_calls,
                })
            elif entry["_type"] == "fc_output":
                non_system.append({
                    "role": "tool",
                    "tool_call_id": entry["tool_call_id"],
                    "content": entry["content"],
                })
                i += 1
            else:
                non_system.append({
                    "role": entry["role"],
                    "content": entry["content"],
                })
                i += 1

    messages = []
    if system_parts:
        messages.append({"role": "system", "content": "\n\n".join(system_parts)})
    messages.extend(non_system)
    return messages or [{"role": "user", "content": ""}]


def responses_tools_to_chat_tools(tools):
    result = []
    for tool in tools or []:
        if not isinstance(tool, dict) or tool.get("type") != "function":
            continue
        name = tool.get("name") or tool.get("function", {}).get("name")
        if not name:
            continue
        result.append({
            "type": "function",
            "function": {
                "name": name,
                "description": (
                    tool.get("description")
                    or tool.get("function", {}).get("description")
                    or ""
                ),
                "parameters": (
                    tool.get("parameters")
                    or tool.get("function", {}).get("parameters")
                    or {"type": "object", "properties": {}}
                ),
            },
        })
    return result


# ── think-tag filter ─────────────────────────────────────────────────────

_THINK_TAG_RE = re.compile(r"<think\b.*?</think\s*>", re.DOTALL | re.IGNORECASE)


def strip_think_tags(text):
    """Remove <think..>..</think > blocks from complete text."""
    return _THINK_TAG_RE.sub("", text)


class _ThinkFilter:
    """Incrementally strips <think..>..</think > blocks from streaming text."""

    def __init__(self):
        self._in_think = False
        self._buf = ""

    def feed(self, chunk):
        self._buf += chunk
        parts = []
        while True:
            if self._in_think:
                pos = self._buf.find("</think")
                if pos == -1:
                    self._buf = self._buf[-7:] if len(self._buf) > 7 else self._buf
                    break
                gt = self._buf.find(">", pos)
                nl = self._buf.find("\n", pos)
                if gt != -1 and (nl == -1 or gt <= nl):
                    self._in_think = False
                    self._buf = self._buf[gt + 1:]
                elif nl != -1:
                    self._in_think = False
                    self._buf = self._buf[nl + 1:]
                else:
                    self._buf = self._buf[pos:]
                    break
            else:
                pos = self._buf.find("<think")
                if pos == -1:
                    if len(self._buf) > 5:
                        parts.append(self._buf[:-5])
                        self._buf = self._buf[-5:]
                    break
                parts.append(self._buf[:pos])
                self._in_think = True
                self._buf = self._buf[pos + 6:]
        return "".join(parts)

    def flush(self):
        result = "" if self._in_think else self._buf
        self._buf = ""
        return result

# ── SSE / response builders ──────────────────────────────────────────────

def sse_write(handler, event, data):
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    try:
        handler.wfile.write(f"event: {event}\n".encode("utf-8"))
        handler.wfile.write(f"data: {payload}\n\n".encode("utf-8"))
        handler.wfile.flush()
        return True
    except (BrokenPipeError, ConnectionResetError, socket.timeout):
        return False


def response_shell(response_id, model, status, output=None, usage=None):
    body = {
        "id": response_id,
        "object": "response",
        "created_at": int(time.time()),
        "status": status,
        "model": model,
        "output": output or [],
        "parallel_tool_calls": True,
        "tool_choice": "auto",
    }
    if usage:
        body["usage"] = usage
    return body


def build_message_item(text):
    return {
        "id": "msg_" + uuid.uuid4().hex,
        "type": "message",
        "status": "completed",
        "role": "assistant",
        "content": [{"type": "output_text", "text": text, "annotations": []}],
    }


def build_fc_item(call_id, name, arguments):
    return {
        "id": "fc_" + uuid.uuid4().hex,
        "type": "function_call",
        "status": "completed",
        "call_id": call_id,
        "name": name,
        "arguments": arguments,
    }


# ── SSE line reader for upstream ─────────────────────────────────────────

def read_sse_chunks(response):
    """Yield parsed JSON dicts from an SSE response body."""
    buf = b""
    while True:
        chunk = response.read(4096)
        if not chunk:
            break
        buf += chunk
        while b"\n" in buf:
            line_bytes, buf = buf.split(b"\n", 1)
            line = line_bytes.decode("utf-8", errors="replace").strip()
            if not line or line.startswith(":"):
                continue
            if line.startswith("data: "):
                payload = line[6:]
                if payload.strip() == "[DONE]":
                    return
                try:
                    yield json.loads(payload)
                except json.JSONDecodeError:
                    continue
    if buf.strip():
        line = buf.decode("utf-8", errors="replace").strip()
        if line.startswith("data: ") and line[6:].strip() not in ("", "[DONE]"):
            try:
                yield json.loads(line[6:])
            except json.JSONDecodeError:
                pass


# ── HTTP handler ─────────────────────────────────────────────────────────

class Handler(BaseHTTPRequestHandler):
    server_version = "cc-switch-codex-adapter/1.0"

    def log_message(self, fmt, *args):
        ts = time.strftime("%Y-%m-%d %H:%M:%S")
        print(f"[{ts}] {self.address_string()} {fmt % args}", flush=True)

    # ── GET ───────────────────────────────────────────────────────────

    def do_GET(self):
        path = urllib.parse.urlparse(self.path).path

        if path in ("/health", "/v1/health"):
            self._json_ok({"ok": True, "upstream": self.server.upstream_url})
            return

        if path in ("/models", "/v1/models"):
            self._json_ok({
                "object": "list",
                "data": [{
                    "id": "passthrough",
                    "object": "model",
                    "created": int(time.time()),
                    "owned_by": "cc-switch",
                }],
            })
            return

        self.send_error(404)

    # ── POST ──────────────────────────────────────────────────────────

    def do_POST(self):
        self._do_POST()

    def _do_POST(self):
        path = urllib.parse.urlparse(self.path).path
        if not path.startswith(("/v1/responses", "/responses")):
            self.send_error(404)
            return
        try:
            body = self._read_json()
            upstream_body = self._build_upstream(body)
            upstream_url = self._resolve_upstream(body.get("model", ""))
            if not upstream_url:
                self._json(502, {"error": {"message": "No upstream route matched"}})
                return
            auth = self.headers.get("Authorization") or self.headers.get("authorization")
            if body.get("stream", True) is not False:
                self._handle_stream(upstream_body, upstream_url, auth)
            else:
                self._handle_non_stream(upstream_body, upstream_url, auth)
        except (BrokenPipeError, ConnectionResetError, socket.timeout):
            return
        except Exception as exc:
            traceback.print_exc()
            try:
                self._json(500, {"error": {"message": str(exc)}})
            except Exception:
                pass

    # ── upstream request builder ──────────────────────────────────────

    def _build_upstream(self, body):
        messages = responses_to_messages(body)
        incoming_model = body.get("model", "")
        model = self.server.model_map.get(
            incoming_model, self.server.model_override or incoming_model
        )
        upstream_body = {
            "model": model,
            "messages": messages,
            "stream": True,
        }
        max_tokens = body.get("max_output_tokens") or body.get("max_tokens")
        if max_tokens:
            upstream_body["max_tokens"] = max_tokens
        chat_tools = responses_tools_to_chat_tools(body.get("tools"))
        if chat_tools:
            upstream_body["tools"] = chat_tools
        tc = body.get("tool_choice")
        if tc and tc != "auto":
            upstream_body["tool_choice"] = tc
        if "temperature" in body:
            upstream_body["temperature"] = body["temperature"]
        return upstream_body

    def _resolve_upstream(self, model):
        model_lower = model.lower()
        for prefix, url in self.server.routes.items():
            if model_lower.startswith(prefix):
                return url
        return self.server.upstream_url

    # ── non-streaming path ────────────────────────────────────────────

    def _handle_non_stream(self, upstream_body, upstream_url, auth=None):
        body_copy = {**upstream_body, "stream": False}
        response_id = "resp_" + uuid.uuid4().hex
        model = upstream_body.get("model", "unknown")

        try:
            data = self._fetch_upstream_json(body_copy, upstream_url, auth)
        except Exception as exc:
            self._json(502, {"error": {"message": f"Upstream error: {exc}"}})
            return

        message = (data.get("choices") or [{}])[0].get("message") or {}
        output = self._chat_msg_to_output(message)
        self._json(200, response_shell(response_id, model, "completed", output=output))

    # ── streaming path ────────────────────────────────────────────────

    def _handle_stream(self, upstream_body, upstream_url, auth=None):
        response_id = "resp_" + uuid.uuid4().hex
        model = upstream_body.get("model", "unknown")

        # ---- send SSE headers to client ----
        self.send_response(200)
        self.send_header("content-type", "text/event-stream; charset=utf-8")
        self.send_header("cache-control", "no-cache")
        self.send_header("connection", "close")
        self.end_headers()

        if not sse_write(self, "response.created", {
            "type": "response.created",
            "response": response_shell(response_id, model, "in_progress"),
        }):
            return

        # ---- connect to upstream ----
        parsed = urllib.parse.urlparse(upstream_url)
        path = (parsed.path.rstrip("/") if parsed.path else "") + "/chat/completions"
        conn = None
        try:
            conn = self._open_upstream(parsed, path, upstream_body, streaming=True, auth=auth)
            resp = conn.getresponse()

            if resp.status != 200:
                error_body = resp.read().decode("utf-8", errors="replace")
                try:
                    error_data = json.loads(error_body)
                except json.JSONDecodeError:
                    error_data = {"error": error_body}
                self._emit_error_item(response_id, model,
                    f"上游返回错误 HTTP {resp.status}: "
                    f"{json.dumps(error_data, ensure_ascii=False)[:2000]}"
                )
                conn.close()
                return

            self._process_upstream_stream(resp, response_id, model)

        except (ConnectionRefusedError, socket.timeout) as exc:
            self._emit_error_item(response_id, model,
                f"无法连接上游 ({upstream_url}): {exc}"
            )
        except Exception as exc:
            traceback.print_exc()
            self._emit_error_item(response_id, model, f"适配器内部错误: {exc}")
        finally:
            self.close_connection = True
            if conn:
                try:
                    conn.close()
                except Exception:
                    pass

    # ── process upstream SSE chunks ───────────────────────────────────

    def _sw(self, event, data):
        if not sse_write(self, event, data):
            raise _ClientDisconnected()

    def _process_upstream_stream(self, resp, response_id, model):
        content_text = ""
        msg_item_id = "msg_" + uuid.uuid4().hex
        text_started = False
        tool_calls = {}
        think_filter = _ThinkFilter()
        tool_item_ids = {}
        usage = None

        try:
            for chunk in read_sse_chunks(resp):
                if not isinstance(chunk, dict):
                    continue

                chunk_usage = chunk.get("usage")
                if chunk_usage:
                    usage = {
                        "input_tokens": chunk_usage.get("prompt_tokens", 0),
                        "output_tokens": chunk_usage.get("completion_tokens", 0),
                        "total_tokens": chunk_usage.get("total_tokens", 0),
                    }

                choice = (chunk.get("choices") or [{}])[0]
                delta = choice.get("delta", {})

                content_delta = delta.get("content")
                if content_delta is not None:
                    filtered = think_filter.feed(content_delta)
                    if filtered:
                        if not text_started:
                            self._start_text_item(response_id, msg_item_id, 0)
                            text_started = True
                        content_text += filtered
                        self._sw("response.output_text.delta", {
                            "type": "response.output_text.delta",
                            "response_id": response_id,
                            "item_id": msg_item_id,
                            "output_index": 0,
                            "content_index": 0,
                            "delta": filtered,
                        })

                tc_deltas = delta.get("tool_calls")
                if tc_deltas:
                    for tc in tc_deltas:
                        idx = tc.get("index", 0)
                        fn = tc.get("function", {})

                        if idx not in tool_calls:
                            tc_id = tc.get("id") or "call_" + uuid.uuid4().hex
                            tc_name = fn.get("name") or "unknown"
                            tc_item_id = "fc_" + uuid.uuid4().hex
                            tool_calls[idx] = {"id": tc_id, "name": tc_name, "arguments": ""}
                            tool_item_ids[idx] = tc_item_id

                            out_idx = (1 if text_started else 0) + idx
                            self._sw("response.output_item.added", {
                                "type": "response.output_item.added",
                                "response_id": response_id,
                                "output_index": out_idx,
                                "item": {
                                    "id": tc_item_id,
                                    "type": "function_call",
                                    "status": "in_progress",
                                    "call_id": tc_id,
                                    "name": tc_name,
                                    "arguments": "",
                                },
                            })

                        args_delta = fn.get("arguments", "")
                        if args_delta:
                            tool_calls[idx]["arguments"] += args_delta
                            out_idx = (1 if text_started else 0) + idx
                            self._sw("response.function_call_arguments.delta", {
                                "type": "response.function_call_arguments.delta",
                                "response_id": response_id,
                                "item_id": tool_item_ids[idx],
                                "output_index": out_idx,
                                "delta": args_delta,
                            })

        except _ClientDisconnected:
            return
        except Exception as exc:
            traceback.print_exc()
            if not text_started and not tool_calls:
                self._start_text_item(response_id, msg_item_id, 0)
                text_started = True
                content_text = f"Upstream stream error: {exc}"

        remaining = think_filter.flush()
        if remaining:
            if not text_started:
                self._start_text_item(response_id, msg_item_id, 0)
                text_started = True
            content_text += remaining
            sse_write(self, "response.output_text.delta", {
                "type": "response.output_text.delta",
                "response_id": response_id,
                "item_id": msg_item_id,
                "output_index": 0,
                "content_index": 0,
                "delta": remaining,
            })

        output_items = []
        if text_started:
            self._finish_text_item(response_id, msg_item_id, 0, content_text, output_items)
        for idx in sorted(tool_calls.keys()):
            tc = tool_calls[idx]
            out_idx = (1 if text_started else 0) + idx
            self._finish_fc_item(response_id, tool_item_ids[idx], out_idx, tc, output_items)
        sse_write(self, "response.completed", {
            "type": "response.completed",
            "response": response_shell(response_id, model, "completed",
                                       output=output_items, usage=usage),
        })

    # ── text item lifecycle ───────────────────────────────────────────

    def _start_text_item(self, rid, item_id, out_idx):
        sse_write(self, "response.output_item.added", {
            "type": "response.output_item.added",
            "response_id": rid,
            "output_index": out_idx,
            "item": {
                "id": item_id,
                "type": "message",
                "status": "in_progress",
                "role": "assistant",
                "content": [],
            },
        })
        sse_write(self, "response.content_part.added", {
            "type": "response.content_part.added",
            "response_id": rid,
            "item_id": item_id,
            "output_index": out_idx,
            "content_index": 0,
            "part": {"type": "output_text", "text": "", "annotations": []},
        })

    def _finish_text_item(self, rid, item_id, out_idx, text, output_items):
        sse_write(self, "response.output_text.done", {
            "type": "response.output_text.done",
            "response_id": rid, "item_id": item_id,
            "output_index": out_idx, "content_index": 0,
            "text": text,
        })
        sse_write(self, "response.content_part.done", {
            "type": "response.content_part.done",
            "response_id": rid, "item_id": item_id,
            "output_index": out_idx, "content_index": 0,
            "part": {"type": "output_text", "text": text, "annotations": []},
        })
        msg_item = {
            "id": item_id, "type": "message", "status": "completed",
            "role": "assistant",
            "content": [{"type": "output_text", "text": text, "annotations": []}],
        }
        sse_write(self, "response.output_item.done", {
            "type": "response.output_item.done",
            "response_id": rid,
            "output_index": out_idx,
            "item": msg_item,
        })
        output_items.append(msg_item)

    def _finish_fc_item(self, rid, item_id, out_idx, tc, output_items):
        sse_write(self, "response.function_call_arguments.done", {
            "type": "response.function_call_arguments.done",
            "response_id": rid, "item_id": item_id,
            "output_index": out_idx,
            "arguments": tc["arguments"],
        })
        fc_item = {
            "id": item_id, "type": "function_call", "status": "completed",
            "call_id": tc["id"], "name": tc["name"], "arguments": tc["arguments"],
        }
        sse_write(self, "response.output_item.done", {
            "type": "response.output_item.done",
            "response_id": rid,
            "output_index": out_idx,
            "item": fc_item,
        })
        output_items.append(fc_item)

    # ── error helper (emits a single text message inside SSE) ─────────

    def _emit_error_item(self, rid, model, error_text):
        item_id = "msg_" + uuid.uuid4().hex
        self._start_text_item(rid, item_id, 0)
        sse_write(self, "response.output_text.delta", {
            "type": "response.output_text.delta",
            "response_id": rid, "item_id": item_id,
            "output_index": 0, "content_index": 0,
            "delta": error_text,
        })
        output_items = []
        self._finish_text_item(rid, item_id, 0, error_text, output_items)
        sse_write(self, "response.completed", {
            "type": "response.completed",
            "response": response_shell(rid, model, "completed", output=output_items),
        })

    # ── upstream connection ───────────────────────────────────────────

    def _open_upstream(self, parsed, path, upstream_body, streaming=False, auth=None):
        accept = "text/event-stream" if streaming else "application/json"
        headers = {
            "Content-Type": "application/json",
            "Accept": accept,
        }
        if auth:
            headers["Authorization"] = auth
        payload = json.dumps(upstream_body, ensure_ascii=False).encode("utf-8")

        if parsed.scheme == "https":
            conn = http.client.HTTPSConnection(
                parsed.hostname, parsed.port or 443,
                timeout=600, context=self.server.ssl_context,
            )
        else:
            conn = http.client.HTTPConnection(
                parsed.hostname, parsed.port or 80, timeout=600
            )
        conn.request("POST", path, payload, headers)
        return conn

    def _fetch_upstream_json(self, upstream_body, upstream_url, auth=None):
        parsed = urllib.parse.urlparse(upstream_url)
        path = (parsed.path.rstrip("/") if parsed.path else "") + "/chat/completions"
        conn = self._open_upstream(parsed, path, upstream_body, streaming=False, auth=auth)
        try:
            resp = conn.getresponse()
            body = resp.read().decode("utf-8")
            if resp.status != 200:
                raise RuntimeError(f"HTTP {resp.status}: {body[:2000]}")
            return json.loads(body)
        finally:
            conn.close()

    # ── chat message -> responses output ──────────────────────────────

    def _chat_msg_to_output(self, message):
        output = []
        text = strip_think_tags(message.get("content") or "")
        if text:
            output.append(build_message_item(text))
        for call in message.get("tool_calls") or []:
            fn = call.get("function") or {}
            output.append(build_fc_item(
                call.get("id") or "call_" + uuid.uuid4().hex,
                fn.get("name") or "unknown",
                fn.get("arguments") or "{}",
            ))
        return output

    # ── tiny helpers ──────────────────────────────────────────────────

    def _read_json(self):
        try:
            length = int(self.headers.get("content-length", "0"))
        except (ValueError, TypeError):
            length = 0
        if length <= 0:
            return {}
        if length > MAX_BODY_SIZE:
            raise ValueError(f"Request body too large: {length} bytes (max {MAX_BODY_SIZE})")
        raw = self.rfile.read(length).decode("utf-8")
        return json.loads(raw) if raw.strip() else {}

    def _json(self, code, data):
        self.send_response(code)
        self.send_header("content-type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(data, ensure_ascii=False).encode("utf-8"))

    def _json_ok(self, data):
        self._json(200, data)


# ── main ──────────────────────────────────────────────────────────────────

def main():
    import argparse

    parser = argparse.ArgumentParser(
        description="CC-Switch Codex Adapter — Responses API to Chat Completions bridge"
    )
    parser.add_argument("--host", default="127.0.0.1", help="Listen host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=18666, help="Listen port (default: 18666)")
    parser.add_argument(
        "--upstream", default="",
        help="Upstream provider base URL (e.g. https://api.deepseek.com)",
    )
    parser.add_argument(
        "--model", default="",
        help="Override model name in requests (e.g. deepseek-chat)",
    )
    parser.add_argument(
        "--route", action="append", default=[], metavar="PREFIX=URL",
        help="Route model prefix to upstream URL (repeatable). e.g. --route MiniMax=https://api.minimaxi.com/v1",
    )
    parser.add_argument(
        "--model-map", action="append", default=[], metavar="FROM=TO",
        help="Map incoming model name to actual model (repeatable). e.g. --model-map gpt-4o=MiniMax-M2.7",
    )
    parser.add_argument(
        "--log-file", default="", metavar="PATH",
        help="Write logs to file instead of stdout (for background mode)",
    )
    args = parser.parse_args()

    routes = {}
    for r in args.route:
        if "=" not in r:
            print(f"Warning: ignoring bad --route '{r}' (expected PREFIX=URL)")
            continue
        prefix, url = r.split("=", 1)
        prefix = prefix.strip().lower()
        url = url.strip().rstrip("/")
        routes[prefix] = url

    model_map = {}
    for m in args.model_map:
        if "=" not in m:
            print(f"Warning: ignoring bad --model-map '{m}' (expected FROM=TO)")
            continue
        src, dst = m.split("=", 1)
        model_map[src.strip()] = dst.strip()

    if args.log_file:
        import atexit, pathlib
        log_path = pathlib.Path(args.log_file)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_file = open(log_path, "a", encoding="utf-8")
        sys.stdout = log_file
        sys.stderr = log_file
        atexit.register(lambda: (log_file.flush(), log_file.close()))

    try:
        server = ThreadingHTTPServer((args.host, args.port), Handler)
    except OSError as exc:
        print(f"Error: Cannot bind to {args.host}:{args.port} - {exc}", file=sys.__stderr__)
        sys.exit(1)
    server.upstream_url = args.upstream.rstrip("/") if args.upstream else ""
    server.routes = routes
    server.model_override = args.model
    server.model_map = model_map
    server.ssl_context = ssl.create_default_context()

    print(f"cc-switch-codex-adapter v1.3")
    print(f"  listen:   http://{args.host}:{args.port}")
    if server.model_override:
        print(f"  model:    {server.model_override}")
    for src, dst in model_map.items():
        print(f"  map:      {src} -> {dst}")
    for prefix, url in routes.items():
        print(f"  route:    {prefix}* -> {url}")
    if server.upstream_url:
        print(f"  upstream: {server.upstream_url}")
    print(f"  health:   http://{args.host}:{args.port}/health")
    print()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down...")
        server.shutdown()


if __name__ == "__main__":
    main()
