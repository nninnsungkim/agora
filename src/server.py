"""외부 의존성 없는 단일 부모용 로컬 개발 서버. 공용 서비스 배포용이 아니다."""
from __future__ import annotations
from functools import partial
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from secrets import token_urlsafe
from urllib.parse import urlparse
import argparse
import json

from .product import Product
from .http_utils import discard_small_request_body

ROOT = Path(__file__).resolve().parents[1]


class Handler(BaseHTTPRequestHandler):
    def __init__(self, *args, product, token, **kwargs):
        self.product, self.token = product, token
        super().__init__(*args, **kwargs)

    def log_message(self, format, *args):
        # 요청 경로/세션 ID/부모 입력을 로그에 남기지 않는다.
        pass

    def send(self, code, body, content_type="application/json; charset=utf-8"):
        raw = json.dumps(body, ensure_ascii=False).encode() if isinstance(body, (dict, list)) else body
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self'; script-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        self.end_headers()
        self.wfile.write(raw)

    def authorized_host(self):
        return self.headers.get("Host") == f"127.0.0.1:{self.server.server_port}"

    def do_GET(self):
        if not self.authorized_host():
            return self.send(403, {"error": "로컬 주소로 접속해 주세요."})
        path = urlparse(self.path).path
        try:
            if path == "/api/bootstrap":
                return self.send(200, self.product.bootstrap())
            if path == "/api/export":
                return self.send(200, {"saved_inquiries": self.product.saved()})
            if path.startswith("/api/sessions/"):
                parts = path.strip("/").split("/")
                if len(parts) == 4 and parts[3] == "reflection":
                    return self.send(200, self.product.reflection(parts[2]))
                if len(parts) == 3:
                    return self.send(200, self.product.view(parts[2]))
            assets = {"/": ("index.html", "text/html; charset=utf-8"),
                      "/agora-icon.svg": ("agora-icon.svg", "image/svg+xml"),
                      "/favicon.ico": ("favicon.ico", "image/x-icon"),
                      "/app.js": ("app.js", "text/javascript; charset=utf-8"),
                      "/style.css": ("style.css", "text/css; charset=utf-8")}
            if path in assets:
                filename, mime = assets[path]
                raw = (ROOT / "web" / filename).read_bytes()
                if filename == "index.html":
                    raw = raw.replace(b"__CSRF_TOKEN__", self.token.encode())
                return self.send(200, raw, mime)
            return self.send(404, {"error": "경로가 없습니다."})
        except ValueError as error:
            return self.send(400, {"error": str(error)})

    def mutate(self):
        if not self.authorized_host() or self.headers.get("X-Agora-Token") != self.token:
            discard_small_request_body(self)
            return self.send(403, {"error": "이 페이지에서 다시 시도해 주세요."})
        origin = self.headers.get("Origin")
        if origin and origin != f"http://127.0.0.1:{self.server.server_port}":
            discard_small_request_body(self)
            return self.send(403, {"error": "다른 사이트 요청은 허용하지 않습니다."})
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 <= size <= 32000:
                return self.send(413, {"error": "입력이 너무 큽니다."})
            data = json.loads(self.rfile.read(size) or b"{}")
            if not isinstance(data, dict):
                raise ValueError("JSON 객체가 필요합니다.")
            parts = urlparse(self.path).path.strip("/").split("/")
            if parts == ["api", "sessions"] and self.command == "POST":
                return self.send(201, self.product.start(data))
            if parts == ["api", "data"] and self.command == "DELETE":
                self.product.delete_all()
                return self.send(200, {"deleted": True})
            if len(parts) == 3 and parts[:2] == ["api", "saved-inquiries"]:
                if self.command == "DELETE":
                    self.product.delete_saved(parts[2])
                elif self.command == "PATCH":
                    self.product.edit_saved(parts[2], data)
                else:
                    return self.send(405, {"error": "지원하지 않는 요청"})
                return self.send(200, {"ok": True})
            if len(parts) >= 3 and parts[:2] == ["api", "sessions"]:
                sid = parts[2]
                if len(parts) == 3 and self.command == "DELETE":
                    self.product.delete_session(sid)
                    return self.send(200, {"deleted": True})
                actions = {"events": self.product.event, "controls": self.product.control,
                           "reflection": self.product.save, "feedback": self.product.feedback}
                if len(parts) == 4 and self.command == "POST" and parts[3] in actions:
                    return self.send(200, actions[parts[3]](sid, data))
            return self.send(404, {"error": "경로가 없습니다."})
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            message = str(error) if isinstance(error, ValueError) else "입력 형식을 확인해 주세요."
            return self.send(400, {"error": message})

    do_POST = mutate
    do_PATCH = mutate
    do_DELETE = mutate


def create_server(port=8765, db_path=ROOT / ".local" / "agora.sqlite3", reasoner=None):
    product = Product(db_path, reasoner)
    token = token_urlsafe(32)
    server = HTTPServer(("127.0.0.1", port), partial(Handler, product=product, token=token))
    server.product, server.csrf_token = product, token
    return server


def main():
    ap = argparse.ArgumentParser(description="Agora 로컬 텍스트 프로토타입")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--db-path", type=Path, default=ROOT / ".local" / "agora.sqlite3")
    args = ap.parse_args()
    # 실제 API 연결은 합성 평가 CLI에서만 활성화한다. 부모 화면은 외부로 전송하지 않는다.
    server = create_server(args.port, args.db_path)
    print(f"Agora: http://127.0.0.1:{server.server_port} / {server.product.reasoner.mode}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
