"""
A small MCP server for the tests. As a program: python mcp_server.py KIND

    modern   only the protocol since 2026-07-28
    legacy   only the one with a handshake
    silent   legacy, and ignores what it doesn't know
    crash    legacy, and ends when asked something before the handshake
    broken   ends at once with a message
"""
import json
import os
import sys
import time

MODERN = "2026-07-28"
TOOLS = [
    {"name": "echo", "description": "Repeats a text", "annotations": {"readOnlyHint": True},
     "inputSchema": {"$schema": "x", "type": "object", "required": ["text"],
                     "properties": {"text": {"type": "string", "x-mcp-header": "Text"}}}},
    {"name": "delete.all", "description": "Deletes everything", "inputSchema": {"type": "object"}},
    {"name": "env", "description": "Shows the environment", "inputSchema": {"type": "object"}},
    {"name": "fail", "description": "Always fails", "inputSchema": {"type": "object"}},
    {"name": "slow", "description": "Takes long", "inputSchema": {"type": "object"}},
    {"name": "quit", "description": "Ends the server", "inputSchema": {"type": "object"}},
    {"name": "wrong", "description": "Declares a header wrongly",
     "inputSchema": {"type": "object", "properties": {"n": {"type": "number", "x-mcp-header": "N"}}}},
]


def call(name, args):
    if name == "echo":
        return {"content": [{"type": "text", "text": f"echo: {args['text']}"}, {"type": "image", "mimeType": "image/png", "data": ""}]}
    if name == "env":
        return {"content": [], "structuredContent": {k: os.environ.get(k) for k in ("TOKEN", "NVIDIA_API_KEY")}}
    if name == "fail":
        return {"content": [{"type": "text", "text": "it broke"}], "isError": True}
    if name == "slow":
        time.sleep(30)
    if name == "quit":
        os._exit(3)
    return {"content": [{"type": "text", "text": f"{name} done"}]}


class Server:
    def __init__(self, kind):
        self.kind, self.started = kind, False

    def answer(self, message):
        """The reply to a message, or None."""
        if "id" not in message:
            return None

        def result(data):
            return {"jsonrpc": "2.0", "id": message["id"], "result": data}

        def error(code, text, **more):
            return {"jsonrpc": "2.0", "id": message["id"], "error": {"code": code, "message": text, **more}}

        method, params = message["method"], message.get("params", {})
        if self.kind == "modern":
            if params.get("_meta", {}).get("io.modelcontextprotocol/protocolVersion") != MODERN:
                return error(-32022, "Unsupported protocol version", data={"supported": [MODERN]})
            if method == "server/discover":
                return result({"resultType": "complete", "supportedVersions": [MODERN], "capabilities": {"tools": {}},
                               "instructions": "Be nice."})
        elif not self.started:
            if method != "initialize":
                if self.kind == "crash":
                    sys.exit("not initialized")
                return None if self.kind == "silent" else error(-32602, "not initialized")
            self.started = True
            return result({"protocolVersion": "2025-06-18", "capabilities": {"tools": {}}, "serverInfo": {"name": "x"}})
        if method == "tools/list":      # in two pages
            return result({"tools": TOOLS[3:]} if params.get("cursor") else {"tools": TOOLS[:3], "nextCursor": "2"})
        if method == "tools/call":
            return result(call(params["name"], params.get("arguments", {})))
        return error(-32601, "Method not found")


if __name__ == "__main__":
    if sys.argv[1] == "broken":
        sys.exit("missing a database")
    server = Server(sys.argv[1])
    print("starting up")        # not MCP: has to be ignored
    for line in sys.stdin:
        reply = server.answer(json.loads(line))
        if reply:
            print(json.dumps(reply), flush=True)
