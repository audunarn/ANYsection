"""Local receiver for the Dlubal browser extraction.

Dlubal's cross-section API only answers requests made from its own web page,
so the crawl runs inside a browser page (see dlubal_browser_extract.js) and
posts what it fetches here. Everything is written as raw JSON under --out so
the Python importer can parse it offline.

    python tools/dlubal_receiver.py --out .dlubal-raw --port 8765
"""

from __future__ import annotations

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re


def make_handler(out: Path):
    series_dir = out / "series"
    series_dir.mkdir(parents=True, exist_ok=True)

    class Handler(BaseHTTPRequestHandler):
        def _cors(self) -> None:
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Access-Control-Allow-Private-Network", "true")

        def _reply(self, status: int, payload: object) -> None:
            body = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self._cors()
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_OPTIONS(self) -> None:  # noqa: N802
            self.send_response(204)
            self._cors()
            self.end_headers()

        def do_GET(self) -> None:  # noqa: N802
            if self.path == "/have":
                ids = sorted(int(p.stem) for p in series_dir.glob("*.json"))
                self._reply(200, ids)
            else:
                self._reply(404, {"error": "not found"})

        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", 0))
            raw = self.rfile.read(length)
            try:
                json.loads(raw)
            except ValueError:
                self._reply(400, {"error": "invalid json"})
                return

            match = re.fullmatch(r"/series/(\d+)", self.path)
            if match:
                (series_dir / f"{match.group(1)}.json").write_bytes(raw)
            elif self.path in {"/manifest", "/errors"}:
                (out / f"{self.path[1:]}.json").write_bytes(raw)
            else:
                self._reply(404, {"error": "not found"})
                return
            self._reply(200, {"ok": True, "bytes": len(raw)})

        def log_message(self, fmt: str, *args) -> None:
            pass

    return Handler


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=Path(".dlubal-raw"))
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    server = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(args.out))
    print(f"receiving on 127.0.0.1:{args.port} -> {args.out}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
