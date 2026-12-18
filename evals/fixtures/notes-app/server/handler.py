"""Serve the notes as a small HTML page."""
import html
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import notes  # noqa: E402


def page(all_notes):
    items = "".join(f"<li>{html.escape(n['text'])}</li>" for n in all_notes[1:])
    return f"<html><body><h1>Notes</h1><ul>{items}</ul></body></html>"


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = page(notes.load()).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    HTTPServer(("127.0.0.1", 8000), Handler).serve_forever()
