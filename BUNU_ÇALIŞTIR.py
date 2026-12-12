"""Serve index.html with a loopback-only filesystem bridge for browsers."""
from __future__ import annotations

import hmac
import json
import mimetypes
import errno
import secrets
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse


ROOT = Path(__file__).resolve().parent
HOST = "127.0.0.1"
PORT = 8765
TOKEN = secrets.token_urlsafe(32)
MAX_BODY = 50 * 1024 * 1024


class HubHandler(BaseHTTPRequestHandler):
    server_version = "OllamaHubWeb/1.0"

    def _json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _authorized(self) -> bool:
        host = self.headers.get("Host", "").split(":", 1)[0].strip("[]").lower()
        if host not in {"127.0.0.1", "localhost"}:
            self._json(403, {"error": "Yalnızca bu bilgisayardan erişilebilir."})
            return False
        origin = self.headers.get("Origin")
        if origin:
            parsed = urlparse(origin)
            if parsed.scheme != "http" or parsed.hostname not in {
                    "127.0.0.1", "localhost"} or parsed.port != PORT:
                self._json(403, {"error": "İstek kaynağı reddedildi."})
                return False
        supplied = self.headers.get("X-Hub-Token", "")
        if not hmac.compare_digest(supplied, TOKEN):
            self._json(403, {"error": "Yerel oturum anahtarı geçersiz."})
            return False
        return True

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/api/fs/status":
            if self._authorized():
                self._json(200, {"available": True})
            return
        if parsed.path == "/api/fs/list":
            if not self._authorized():
                return
            values = parse_qs(parsed.query)
            raw_path = values.get("path", [str(Path.home())])[0]
            path = Path(raw_path).expanduser()
            try:
                path = path.resolve(strict=True)
                if not path.is_dir():
                    self._json(400, {"error": "Seçilen yol bir klasör değil."})
                    return
                directories = []
                for item in path.iterdir():
                    try:
                        if item.is_dir():
                            directories.append({"name": item.name,
                                                "path": str(item.resolve())})
                    except OSError:
                        continue
                directories.sort(key=lambda entry: entry["name"].casefold())
                self._json(200, {
                    "path": str(path),
                    "parent": str(path.parent) if path.parent != path else None,
                    "directories": directories,
                })
            except (OSError, RuntimeError) as exc:
                self._json(400, {"error": f"Klasör okunamadı: {exc}"})
            return

        requested = parsed.path.lstrip("/") or "index.html"
        target = (ROOT / requested).resolve()
        try:
            target.relative_to(ROOT)
        except ValueError:
            self.send_error(404)
            return
        if not target.is_file():
            self.send_error(404)
            return
        try:
            body = target.read_bytes()
        except OSError:
            self.send_error(404)
            return
        content_type = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        if target.name == "index.html":
            body = body.replace(b"__HUB_LOCAL_TOKEN__", TOKEN.encode("ascii"))
            content_type = "text/html; charset=utf-8"
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:
        if urlparse(self.path).path != "/api/fs/write":
            self.send_error(404)
            return
        if not self._authorized():
            return
        if not self.headers.get("Content-Type", "").startswith("application/json"):
            self._json(415, {"error": "JSON gövdesi gerekli."})
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            size = 0
        if size <= 0 or size > MAX_BODY:
            self._json(413, {"error": "İstek boş veya 50 MB sınırını aşıyor."})
            return
        try:
            payload = json.loads(self.rfile.read(size))
            root = Path(payload["path"]).expanduser().resolve(strict=True)
            files = payload["files"]
            overwrite = bool(payload.get("overwrite", False))
            if not root.is_dir() or not isinstance(files, list):
                raise ValueError("Hedef klasör veya dosya listesi geçersiz.")
        except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
            self._json(400, {"error": f"İstek okunamadı: {exc}"})
            return

        result = {"written": [], "skipped": [], "errors": []}
        for spec in files:
            rel = str(spec.get("path", "")) if isinstance(spec, dict) else ""
            content = spec.get("content", "") if isinstance(spec, dict) else ""
            candidate = Path(rel)
            normalized = rel.replace("\\", "/")
            if (not rel or candidate.is_absolute() or normalized.startswith("/")
                    or (len(normalized) > 1 and normalized[1] == ":")
                    or any(part == ".." for part in normalized.split("/"))):
                result["errors"].append(f"Güvensiz dosya yolu: {rel}")
                continue
            try:
                target = (root / rel).resolve()
                target.relative_to(root)
                if target.exists() and not overwrite:
                    result["skipped"].append(rel)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(str(content), encoding="utf-8")
                result["written"].append({"path": rel,
                                          "bytes": len(str(content).encode("utf-8"))})
            except (OSError, ValueError, RuntimeError) as exc:
                result["errors"].append(f"{rel}: {exc}")
        self._json(200, result)

    def log_message(self, fmt: str, *args) -> None:
        print(f"[{self.log_date_time_string()}] {fmt % args}")


def main() -> None:
    global PORT
    server = None
    for port in range(8765, 8790):
        try:
            server = ThreadingHTTPServer((HOST, port), HubHandler)
            PORT = port
            break
        except OSError as exc:
            if exc.errno != errno.EADDRINUSE:
                raise
    if server is None:
        raise RuntimeError("8765–8789 aralığında boş yerel port bulunamadı.")
    print(f"Ollama AI Hub HTML: http://127.0.0.1:{PORT}", flush=True)
    print("Bu yerel servis klasör seçimi ve dosya yazımı için kullanılır.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nSunucu kapatılıyor...")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
