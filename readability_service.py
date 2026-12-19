#!/usr/bin/env python3
import json
import logging
import os
import socket
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlparse, parse_qs, unquote
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError
from readability import Document

PORT = int(os.environ.get("PORT", 5000))
VERSION = "1.0"
# Identify the service honestly so site owners can see who is fetching.
# Set READABILITY_USER_AGENT to override it.
DEFAULT_UA = f"ruby-news-readability/{VERSION} (+https://github.com/madeddie/ruby-news)"
UA = os.environ.get("READABILITY_USER_AGENT") or DEFAULT_UA

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)
log = logging.getLogger("readability")


def safe_url(url):
    # Log only scheme, host and path so query strings or credentials stay out of logs.
    p = urlparse(url)
    host = p.hostname or ""
    if p.port:
        host += f":{p.port}"
    return f"{p.scheme}://{host}{p.path}"


def describe_fetch_error(e):
    if isinstance(e, HTTPError):
        return "http_error", f"HTTP {e.code} {e.reason}"
    if isinstance(e, URLError):
        reason = e.reason
        if isinstance(reason, (socket.timeout, TimeoutError)):
            return "timeout", str(reason)
        if isinstance(reason, socket.gaierror):
            return "dns_error", str(reason)
        if isinstance(reason, ConnectionRefusedError):
            return "connection_refused", str(reason)
        return "url_error", str(reason)
    if isinstance(e, (socket.timeout, TimeoutError)):
        return "timeout", str(e) or "read timed out"
    return type(e).__name__, str(e)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def do_GET(self):
        parsed = urlparse(self.path)

        if parsed.path == "/health":
            self._json(200, {"ok": True})
            return

        if parsed.path != "/extract":
            self._json(404, {"error": "not found"})
            return

        params = parse_qs(parsed.query)
        url = unquote(params.get("url", [None])[0] or "")
        if not url:
            self._json(400, {"error": "missing url parameter"})
            return

        try:
            req = Request(url, headers={"User-Agent": UA})
            with urlopen(req, timeout=15) as resp:
                html = resp.read().decode("utf-8", errors="replace")
        except URLError as e:
            kind, reason = describe_fetch_error(e)
            log.error("fetch failed url=%s type=%s reason=%s", safe_url(url), kind, reason)
            self._json(502, {"error": "fetch failed: " + str(e)})
            return
        except Exception as e:
            kind, reason = describe_fetch_error(e)
            log.error("fetch failed url=%s type=%s reason=%s", safe_url(url), kind, reason)
            self._json(502, {"error": str(e)})
            return

        doc = Document(html)
        self._json(200, {"title": doc.title(), "content": doc.summary()})

    def _json(self, status, data):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    server = HTTPServer(("0.0.0.0", PORT), Handler)
    print(f"Readability service listening on :{PORT} (User-Agent: {UA})", flush=True)
    server.serve_forever()
