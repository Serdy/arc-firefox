#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = []
# ///
"""A local mock of github.com/pulls for folders_test.py. The tests never call the real github.com.

Usage: uv run harness/github_mock.py <port>

- GET /pulls?q=<search>: with the cookie "user_session=ok", an HTML page like the GitHub pull request list.
  The rows are the pull requests of the state whose filter ("author:@me", "review-requested:@me",
  "assignee:@me") is in the search. Without the cookie: a redirect to /login, like github.com.
- GET /login: a login page with an empty "user-login" meta tag.
- POST /__state: replace the state. JSON: {"pulls": {"author:@me": [{"repo", "number", "title"}], ...},
  "status": 200}. "status" other than 200 makes /pulls answer with that status.
- GET /__log: the requests so far: [{"path", "q", "cookie"}].
"""

from __future__ import annotations

import html
import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlparse

STATE: dict = {"pulls": {}, "status": 200}
LOG: list[dict] = []
FILTERS = ("author:@me", "review-requested:@me", "assignee:@me")


def page(user: str, body: str) -> bytes:
    return (
        "<!DOCTYPE html><html><head><meta charset='utf-8'>"
        f"<meta name='user-login' content='{html.escape(user)}'><title>Pull requests</title></head>"
        "<body><nav><a href='/pulls'>Pull requests</a> <a href='/issues'>Issues</a></nav>"
        f"{body}</body></html>"
    ).encode()


def pull_rows(pulls: list[dict]) -> str:
    rows = []
    for pr in pulls:
        repo, number, title = pr["repo"], pr["number"], html.escape(pr["title"])
        rows.append(
            f"<div id='issue_{number}' class='js-issue-row'>"
            f"<a class='Link--muted' href='/{repo}'>{repo}</a> "
            f"<a id='issue_{number}_link' class='Link--primary' data-hovercard-type='pull_request'"
            f" href='/{repo}/pull/{number}'>{title}</a>"
            f"<span class='opened-by'>#{number} opened by <a href='/octo'>octo</a></span>"
            f" <a href='/{repo}/pull/{number}/files'>files</a>"
            f" <a href='/{repo}/pull/{number}#issuecomment-1'>1 comment</a></div>"
        )
    return "<div class='js-navigation-container'>" + "".join(rows) + "</div>"


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args) -> None:
        pass

    def send(self, status: int, body: bytes, headers: dict | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        url = urlparse(self.path)
        query = parse_qs(url.query).get("q", [""])[0]
        cookie = self.headers.get("Cookie", "")
        if not url.path.startswith("/__"):
            LOG.append({"path": url.path, "q": query, "cookie": cookie})
        logged_in = "user_session=ok" in cookie
        if url.path == "/__log":
            body = json.dumps(LOG).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif url.path == "/pulls":
            if not logged_in:
                self.send(302, b"", {"Location": "/login?return_to=" + quote(self.path, safe="")})
                return
            status = int(STATE.get("status", 200))
            if status != 200:
                self.send(status, page("mock-user", "<p>Error</p>"))
                return
            pulls: list[dict] = []
            for key in FILTERS:
                if key in query:
                    pulls += STATE["pulls"].get(key, [])
            self.send(200, page("mock-user", pull_rows(pulls)))
        elif url.path == "/login":
            self.send(200, page("", "<form action='/session'><input name='login'></form>"))
        else:
            self.send(404, page("mock-user" if logged_in else "", "<p>Not found</p>"))

    def do_POST(self) -> None:
        if urlparse(self.path).path != "/__state":
            self.send(404, b"")
            return
        length = int(self.headers.get("Content-Length", "0"))
        STATE.clear()
        STATE.update({"pulls": {}, "status": 200, **json.loads(self.rfile.read(length) or b"{}")})
        self.send(200, b"ok")


def main() -> None:
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8787
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"github mock on http://127.0.0.1:{port}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
