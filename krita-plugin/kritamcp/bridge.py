"""Loopback-only JSON bridge. All Krita calls stay on the GUI thread."""

from concurrent.futures import Future, TimeoutError
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
from queue import Empty, Queue
from urllib.parse import urlparse

from PyQt5.QtCore import QThread

VERSION = "1.0.0"
PORT = int(os.environ.get("KRITA_MCP_PORT", "5678"))
_default_output = (Path(os.environ["LOCALAPPDATA"]) / "krita-mcp" / "canvas"
                   if os.environ.get("LOCALAPPDATA") else Path.home() / "krita-mcp-output")
OUTPUT = Path(os.environ.get("KRITA_MCP_OUTPUT_DIR", _default_output)).expanduser()
TOKEN = os.environ.get("KRITA_MCP_TOKEN", "")
TIMEOUT = 120
MAX_BODY = 4 * 1024 * 1024


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        self.request.settimeout(10)
        super().setup()

    def log_message(self, *args):
        pass

    def reply(self, data, status=200):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def authorized(self):
        port = self.server.server_port
        host = self.headers.get("Host", "").lower()
        if self.headers.get("Origin") is not None or host not in (
                f"127.0.0.1:{port}", f"localhost:{port}"):
            self.reply({"error": "Local clients only"}, 403)
            return False
        if TOKEN and not hmac.compare_digest(
                self.headers.get("Authorization", "").encode(), f"Bearer {TOKEN}".encode()):
            self.reply({"error": "Check KRITA_MCP_TOKEN"}, 401)
            return False
        return True

    def do_GET(self):
        if not self.authorized():
            return
        path = urlparse(self.path).path
        data = {"status": "ok", "plugin": "kritamcp", "version": VERSION}
        if path == "/info":
            data.update(canvas_dir=str(OUTPUT), commands=self.server.commands)
        elif path != "/health":
            return self.reply({"error": "Unknown endpoint"}, 404)
        self.reply(data)

    def do_POST(self):
        if not self.authorized():
            return
        if self.headers.get_content_type() != "application/json":
            return self.reply({"error": "Expected JSON"}, 415)
        try:
            size = int(self.headers.get("Content-Length", 0))
            if not 0 < size <= MAX_BODY:
                return self.reply({"error": "Invalid request size"}, 413)
            command = json.loads(self.rfile.read(size))
            if (not isinstance(command, dict) or not isinstance(command.get("action"), str)
                    or not isinstance(command.get("params", {}), dict)):
                raise ValueError()
        except (ValueError, RecursionError):
            return self.reply({"error": "Expected a JSON action and params object"}, 400)

        future = Future()
        self.server.pending.put((command, future))
        try:
            result = future.result(timeout=TIMEOUT)
        except TimeoutError:
            message = ("Request cancelled before execution" if future.cancel()
                       else "Operation still running. Inspect the document before retrying.")
            return self.reply({"error": message}, 504)
        self.reply(result, 400 if "error" in result else 200)


class Bridge(QThread):
    def __init__(self, commands):
        super().__init__()
        self.http = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
        self.http.commands = sorted(commands)
        self.http.pending = Queue()

    def run(self):
        self.http.serve_forever(poll_interval=0.1)

    def process(self, execute):
        try:
            command, future = self.http.pending.get_nowait()
        except Empty:
            return
        if future.set_running_or_notify_cancel():
            future.set_result(execute(command))

    def stop(self):
        if self.isRunning():
            self.http.shutdown()
            self.wait()
        self.http.server_close()
