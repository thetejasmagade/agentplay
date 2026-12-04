# SPDX-License-Identifier: MIT
"""A tiny sign-up site for the browser world's example (SPEC-031): it keeps accounts in
/work/accounts.json, which a hidden `run` check reads after the work ends."""

import html
import json
import re
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

HERE = Path(__file__).resolve().parent
ACCOUNTS = HERE / "accounts.json"


def page(title: str, body: str) -> bytes:
    return (
        f'<!doctype html><html lang="en"><head><meta charset="utf-8"><title>{title}</title>'
        f"</head><body><h1>{title}</h1>{body}</body></html>"
    ).encode()


def form(error: str = "") -> bytes:
    note = f'<p id="error" role="alert">{html.escape(error)}</p>' if error else ""
    return page(
        "Sign up",
        note + '<form method="post" action="/signup">'
        '<label>Username <input name="username"></label><br>'
        '<label>Email <input name="email" type="email"></label><br>'
        '<label>Password <input name="password" type="password"></label><br>'
        '<label><input name="terms" type="checkbox"> I accept the terms</label><br>'
        "<button>Create account</button></form>",
    )


class Handler(BaseHTTPRequestHandler):
    def send(self, status: int, body: bytes, location: str = "") -> None:
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        if location:
            self.send_header("Location", location)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802 - the http.server name
        url = urlsplit(self.path)
        if url.path in ("/", "/signup"):
            self.send(200, form())
        elif url.path == "/welcome":
            name = parse_qs(url.query).get("name", [""])[0]
            self.send(200, page("Welcome", f'<p id="hello">Welcome, {html.escape(name)}!</p>'))
        else:
            self.send(404, page("Not found", "<p>No such page.</p>"))

    def do_POST(self) -> None:  # noqa: N802
        size = int(self.headers.get("Content-Length") or 0)
        data = {k: v[0] for k, v in parse_qs(self.rfile.read(size).decode("utf-8")).items()}
        name = data.get("username", "").strip()
        if not re.fullmatch(r"[a-z0-9_]{3,20}", name):
            self.send(200, form("The username needs 3 to 20 lowercase letters or digits."))
            return
        if "@" not in data.get("email", ""):
            self.send(200, form("The email address is not valid."))
            return
        if len(data.get("password", "")) < 8:
            self.send(200, form("The password needs at least 8 characters."))
            return
        if data.get("terms") != "on":
            self.send(200, form("Please accept the terms."))
            return
        accounts = json.loads(ACCOUNTS.read_text()) if ACCOUNTS.exists() else []
        accounts.append({"username": name, "email": data["email"]})
        ACCOUNTS.write_text(json.dumps(accounts))
        self.send(303, b"", location=f"/welcome?name={name}")

    def log_message(self, *args: object) -> None:
        pass


HTTPServer(("127.0.0.1", 8000), Handler).serve_forever()
