# SPDX-License-Identifier: MIT
"""A fake model server for SPEC-033 tests: the OpenAI-compatible chat API, standard library only.

It answers /health, /v1/models and /v1/chat/completions, always choosing the first legal move it
finds in the prompt (the JSON list after "legal_actions"). Run inside a container as
`python3 -c "<this file's text>" <port> <model name>`, so no host folder is mounted.
"""

import json
import re
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 9000
NAME = sys.argv[2] if len(sys.argv) > 2 else "fake"


def first_move(text):
    for match in re.finditer(r"legal_actions\W*(\[[^\[\]]*\])", text):
        try:
            items = json.loads(match.group(1))
        except ValueError:
            continue
        if items and not isinstance(items[0], (list, dict)):
            return items[0]
    return 0


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, body, status=200):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/health":
            return self.send({"ok": True})
        if self.path == "/v1/models":
            return self.send({"data": [{"id": NAME}]})
        return self.send({"error": "not found"}, 404)

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        request = json.loads(self.rfile.read(length) or b"{}")
        text = " ".join(str(m.get("content", "")) for m in request.get("messages", []))
        reply = json.dumps({"action": first_move(text)})
        self.send(
            {
                "choices": [{"message": {"role": "assistant", "content": reply}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5},
            }
        )


HTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
