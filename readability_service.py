#!/usr/bin/env python3
import json
import logging
import os
import gzip
import socket
import zlib
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlparse, parse_qs, unquote
from urllib.request import HTTPRedirectHandler, Request, build_opener
from urllib.error import HTTPError, URLError
from readability import Document

PORT = int(os.environ.get("PORT", 5000))
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"

# nytimes.com links are fetched the way kiosque (github.com/madeddie/kiosque)
# does: the same desktop Chrome headers, plus the subscriber's own NYT-S
# session cookie. Copy it from a logged-in browser (DevTools > Application >
# Cookies > NYT-S) into the NYT_S_COOKIE environment variable. Without it,
# NYT links get only the headers. The cookie is never logged.
NYT_S_COOKIE = os.environ.get("NYT_S_COOKIE", "").strip()
NYT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": (
        "text/html,application/xhtml+xml,application/xml;q=0.9,"
        "image/avif,image/webp,image/apng,*/*;q=0.8,"
        "application/signed-exchange;v=b3;q=0.7"
    ),
    "Accept-Language": "en-US,en;q=0.9",
    # kiosque also offers br; urllib has no Brotli decoder, so only gzip/deflate.
    "Accept-Encoding": "gzip, deflate",
    "DNT": "1",
    "Upgrade-Insecure-Requests": "1",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Sec-Fetch-User": "?1",
}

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


def is_nyt(url):
    host = (urlparse(url).hostname or "").lower()
    return host == "nytimes.com" or host.endswith(".nytimes.com")


class NytCookieRedirectHandler(HTTPRedirectHandler):
    # urllib carries request headers across redirects; drop the NYT cookie if a
    # redirect leaves nytimes.com so it never reaches another site.
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None and not is_nyt(new.full_url):
            new.remove_header("Cookie")
        return new


opener = build_opener(NytCookieRedirectHandler)


def request_headers(url):
    if not is_nyt(url):
        return {"User-Agent": UA}
    headers = dict(NYT_HEADERS)
    if NYT_S_COOKIE:
        headers["Cookie"] = "NYT-S=" + NYT_S_COOKIE
    return headers


def decode_body(resp):
    data = resp.read()
    encoding = (resp.headers.get("Content-Encoding") or "").lower()
    if encoding == "gzip":
        data = gzip.decompress(data)
    elif encoding == "deflate":
        try:
            data = zlib.decompress(data)
        except zlib.error:
            data = zlib.decompress(data, -zlib.MAX_WBITS)
    return data.decode("utf-8", errors="replace")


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
            req = Request(url, headers=request_headers(url))
            with opener.open(req, timeout=15) as resp:
                html = decode_body(resp)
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
    print(f"Readability service listening on :{PORT}", flush=True)
    log.info("NYT-S cookie for nytimes.com: %s", "set" if NYT_S_COOKIE else "not set")
    server.serve_forever()
