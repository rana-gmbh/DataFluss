"""The MCP server of DataFluss (docs/AI-PLAN.md §5): JSON-RPC 2.0 messages of the Model Context Protocol,
answered with the tools of ai/tools.py. No dependency: the same code serves the HTTP endpoint (ai/views.py
mcp_endpoint), `manage.py mcp` and the desktop sidecar's stdio mode (client/sidecar/sidecar.py).

Only what a tool server needs: initialize, ping, tools/list, tools/call, and empty lists for resources and
prompts. Notifications (no "id") get no answer.
"""
import json
import os
import sys

from django.conf import settings

from core.context_user import set_current_user

from . import tools

VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
INSTRUCTIONS = """DataFluss is a database of the person's own tables (like Airtable or Ninox), on a server or in the desktop app.
Read before you change: describe_database first, then get_table. Changing tools take dry_run to try a change.
To set up several linked tables at once, write a template (guide topic "templates") and call
create_tables_from_template, first without apply, then with apply=true. Every change can be undone with
undo_change. Use the language of the database for names of tables and fields (often German)."""

PARSE_ERROR, INVALID_REQUEST, METHOD_NOT_FOUND, INVALID_PARAMS, INTERNAL_ERROR = -32700, -32600, -32601, -32602, -32603


def _error(msg_id, code, message):
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}


def _result(msg_id, result):
    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


def _text(data):
    return json.dumps(data, ensure_ascii=False, default=str)


class Server:
    """One MCP session: the person (and token) it acts for."""

    def __init__(self, ctx):
        self.ctx = ctx

    def handle(self, message):
        """The answer to one JSON-RPC message (a dict or a batch list), or None for notifications."""
        if isinstance(message, list):
            answers = [a for a in (self.handle(m) for m in message) if a is not None]
            return answers or None
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0" or not isinstance(message.get("method"), str):
            return _error(message.get("id") if isinstance(message, dict) else None, INVALID_REQUEST, "Invalid request")
        msg_id, method, params = message.get("id"), message["method"], message.get("params") or {}
        if "id" not in message:
            return None  # notifications/initialized, notifications/cancelled, …
        try:
            if method == "initialize":
                return _result(msg_id, self.initialize(params))
            if method == "ping":
                return _result(msg_id, {})
            if method == "tools/list":
                return _result(msg_id, {"tools": self.list_tools()})
            if method == "tools/call":
                if not isinstance(params, dict) or not isinstance(params.get("name"), str):
                    return _error(msg_id, INVALID_PARAMS, "tools/call needs a name")
                return _result(msg_id, self.call_tool(params["name"], params.get("arguments") or {}))
            if method in ("resources/list", "resources/templates/list", "prompts/list"):
                return _result(msg_id, {method.split("/")[0] if method != "resources/templates/list" else "resourceTemplates": []})
            return _error(msg_id, METHOD_NOT_FOUND, f"Unknown method: {method}")
        except Exception as exc:  # noqa: BLE001 - the client gets an error, never a dropped connection
            if settings.DEBUG or os.environ.get("TESTING"):
                raise
            return _error(msg_id, INTERNAL_ERROR, f"Internal error: {type(exc).__name__}")

    def initialize(self, params):
        asked = params.get("protocolVersion") if isinstance(params, dict) else None
        return {
            "protocolVersion": asked if asked in VERSIONS else VERSIONS[0],
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "datafluss", "title": "DataFluss", "version": settings.DATAFLUSS_VERSION},
            "instructions": INSTRUCTIONS,
        }

    def list_tools(self):
        out = []
        for item in tools.available(self.ctx):
            entry = {"name": item.name, "description": item.description, "inputSchema": item.schema()}
            entry["annotations"] = {"readOnlyHint": not item.changing, "destructiveHint": item.name in ("delete_records", "update_records", "undo_change"),
                                    "openWorldHint": False}
            out.append(entry)
        return out

    def call_tool(self, name, arguments):
        if not isinstance(arguments, dict):
            return {"content": [{"type": "text", "text": "arguments must be an object"}], "isError": True}
        token = set_current_user(self.ctx.user)  # the history names the person, as for a change in the browser
        try:
            result = tools.call(self.ctx, name, arguments)
        except tools.ToolError as exc:
            return {"content": [{"type": "text", "text": str(exc)}], "isError": True}
        finally:
            from core.context_user import _user

            _user.reset(token)
        return {"content": [{"type": "text", "text": _text(result)}], "structuredContent": result, "isError": False}


def serve_stdio(ctx, stdin=None, stdout=None):
    """Newline-delimited JSON-RPC on stdin/stdout until stdin closes (the stdio transport of MCP)."""
    stdin, stdout = stdin or sys.stdin, stdout or sys.stdout
    server = Server(ctx)
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except ValueError:
            answer = _error(None, PARSE_ERROR, "Parse error")
        else:
            answer = server.handle(message)
        if answer is not None:
            stdout.write(json.dumps(answer, ensure_ascii=False, default=str) + "\n")
            stdout.flush()
