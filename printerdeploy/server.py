"""Lokaler Webserver: Browser-Oberfläche + JSON-API (nur 127.0.0.1, mit Sitzungstoken)."""

from __future__ import annotations

import datetime as _dt
import json
import mimetypes
import os
import secrets
import socket
import threading
import traceback
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

from . import APP_NAME, __version__
from .builder import (BuildError, Builder, DUPLEX_MODES, PAPER_SIZES, normalize_printer, port_name,
                      printer_product_id, validate_printer)
from .iserv import IServ, IServError
from .library import DriverLibrary, ImportError_, find_7zip
from .storage import Store

WEB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
MAX_UPLOAD = 2 * 1024 ** 3


class ApiError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


class App:
    def __init__(self, store: Store):
        self.store = store
        self.library = DriverLibrary(store)
        self.builder = Builder(store, self.library)
        self.token = secrets.token_urlsafe(24)
        self.lock = threading.Lock()  # Bauen/Hochladen nacheinander

    def iserv(self) -> IServ:
        return IServ(self.store.config()["server"])

    # ------------------------------------------------------------------ Zustand
    def state(self) -> dict:
        cfg = self.store.config()
        printers = self.store.printers()
        packages = self.store.packages()
        for p in printers:
            p["portName"] = port_name(p["protocol"], p["address"], p["portNumber"], p["lprQueue"])
            p["packageVersion"] = (packages.get(p["id"]) or {}).get("packageVersion")
            try:
                p["driverPackage"] = self.builder.driver_info(p)["productId"]
            except Exception:
                p["driverPackage"] = None
        return {
            "app": {"name": APP_NAME, "version": __version__, "dataDir": self.store.data_dir,
                    "sevenZip": bool(find_7zip())},
            "config": cfg,
            "drivers": self.library.list(),
            "printers": printers,
            "options": {"paperSizes": PAPER_SIZES, "duplexModes": DUPLEX_MODES},
        }

    # ------------------------------------------------------------------ Drucker
    def save_printer(self, data: dict) -> dict:
        cfg = self.store.config()
        original_id = (data.get("originalId") or "").strip()
        p = normalize_printer(data, cfg)
        errors = validate_printer(p, self.library)
        existing = self.store.printer(p["id"])
        if existing and p["id"] != original_id:
            errors.append(f"Es gibt bereits einen Drucker mit der Paket-ID {p['id']}.")
        if original_id and original_id != p["id"] and self.store.packages().get(original_id):
            errors.append("Die Paket-ID kann nach dem ersten Erzeugen nicht mehr geändert werden.")
        if errors:
            raise ApiError(" ".join(errors))
        now = _dt.datetime.now().isoformat(timespec="seconds")
        old = self.store.printer(original_id) if original_id else None
        p["createdAt"] = (old or {}).get("createdAt", now)
        p["updatedAt"] = now
        if original_id and original_id != p["id"]:
            self.store.delete_printer(original_id)
        self.store.upsert_printer(p)
        return p

    def _printer(self, pid: str) -> dict:
        p = self.store.printer(pid)
        if not p:
            raise ApiError("Drucker nicht gefunden.", 404)
        return p

    def build(self, pid: str) -> dict:
        with self.lock:
            try:
                return self.builder.build_printer(self._printer(pid))
            except BuildError as exc:
                raise ApiError(str(exc))

    def upload(self, pid: str) -> dict:
        with self.lock:
            printer = self._printer(pid)
            srv = self.iserv()
            try:
                info = self.builder.driver_info(printer)
            except Exception:
                raise ApiError("Treiber oder Modell des Druckers fehlt in der Bibliothek.")
            ids = [info["productId"], printer["id"]]
            markers = srv.server_markers(ids)
            foreign = [i for i, m in markers.items() if m.get("foreign")]
            if foreign:
                raise ApiError(f"Auf dem IServ gibt es bereits ein fremdes Paket mit der ID {', '.join(foreign)}. "
                               "Bitte eine andere Paket-ID wählen.")
            try:
                result = self.builder.build_printer(printer, server=markers)
            except BuildError as exc:
                raise ApiError(str(exc))
            todo = [pkg["path"] for pkg in result["packages"] if pkg["needsUpload"]]
            if todo:
                output = srv.upload(todo)
            else:
                output = "Beide Pakete sind auf dem IServ bereits aktuell – nichts hochzuladen."
            result["output"] = output
            result["uploaded"] = [os.path.basename(t) for t in todo]
            return result

    # ------------------------------------------------------------------ HTTP-Routing
    def handle(self, method: str, path: str, query: dict, body: bytes | None, handler) -> tuple[int, object]:
        parts = [unquote(p) for p in path.strip("/").split("/")][1:]  # ohne "api"
        data = {}
        if body and handler.headers.get("Content-Type", "").startswith("application/json"):
            data = json.loads(body.decode("utf-8") or "{}")

        if method == "GET" and parts == ["state"]:
            return 200, self.state()
        if method == "POST" and parts == ["config"]:
            cfg = self.store.save_config(_clean_config(data))
            return 200, {"config": cfg}

        if parts[:1] == ["drivers"]:
            if method == "POST" and parts == ["drivers", "import"]:
                try:
                    return 200, {"driver": self.library.import_path(data.get("path", ""))}
                except ImportError_ as exc:
                    raise ApiError(str(exc))
            if method == "POST" and parts == ["drivers", "upload"]:
                length = int(handler.headers.get("Content-Length") or 0)
                if length <= 0 or length > MAX_UPLOAD:
                    raise ApiError("Ungültige Dateigröße.")
                name = unquote(handler.headers.get("X-Filename") or "treiber.zip")
                try:
                    return 200, {"driver": self.library.import_upload(name, handler.rfile, length)}
                except ImportError_ as exc:
                    raise ApiError(str(exc))
            if len(parts) == 2 and method == "GET":
                try:
                    return 200, {"driver": self.library.meta(parts[1])}
                except KeyError:
                    raise ApiError("Treiber nicht gefunden.", 404)
            if len(parts) == 2 and method == "DELETE":
                users = [p["name"] for p in self.store.printers() if p["driver"]["libId"] == parts[1]]
                if users:
                    raise ApiError("Treiber wird noch verwendet von: " + ", ".join(users))
                try:
                    self.library.delete(parts[1])
                except (KeyError, FileNotFoundError):
                    raise ApiError("Treiber nicht gefunden.", 404)
                return 200, {"ok": True}

        if parts[:1] == ["printers"]:
            if method == "POST" and parts == ["printers", "suggest-id"]:
                cfg = self.store.config()
                return 200, {"id": printer_product_id(cfg["prefixes"]["printer"], data.get("name", ""))}
            if method == "POST" and parts == ["printers"]:
                return 200, {"printer": self.save_printer(data)}
            if len(parts) == 2 and method == "DELETE":
                self._printer(parts[1])
                self.store.delete_printer(parts[1])
                return 200, {"ok": True}
            if len(parts) == 3 and method == "POST" and parts[2] == "build":
                return 200, self.build(parts[1])
            if len(parts) == 3 and method == "POST" and parts[2] == "upload":
                return 200, self.upload(parts[1])
            if len(parts) == 3 and method == "POST" and parts[2] == "assign":
                p = self._printer(parts[1])
                remove = bool(data.get("remove"))
                products = [p["id"]]
                if not remove:
                    # Treiberpaket ausdrücklich mit vormerken: IServ setzt eine Abhängigkeit nicht erneut,
                    # wenn deren letzter Lauf fehlgeschlagen ist (im Test beobachtet).
                    try:
                        products.insert(0, self.builder.driver_info(p)["productId"])
                    except Exception:
                        pass
                out = self.iserv().assign(list(data.get("hosts") or []), products,
                                          apply_now=bool(data.get("apply")), remove=remove)
                return 200, {"output": out}

        if parts[:1] == ["iserv"]:
            if method == "POST" and parts == ["iserv", "test"]:
                return 200, {"result": self.iserv().test()}
            if method == "GET" and parts == ["iserv", "hosts"]:
                return 200, self.iserv().hosts()
            if method == "GET" and parts == ["iserv", "status"]:
                ids = []
                for p in self.store.printers():
                    ids.append(p["id"])
                    try:
                        ids.append(self.builder.driver_info(p)["productId"])
                    except Exception:
                        pass
                return 200, {"states": self.iserv().status(sorted(set(ids)))}

        if method == "POST" and parts == ["tcptest"]:
            return 200, _tcp_test(data.get("address", ""), int(data.get("port") or 9100))

        raise ApiError("Unbekannte Anfrage.", 404)


def _clean_config(data: dict) -> dict:
    out: dict = {}
    srv = data.get("server") or {}
    if srv:
        out["server"] = {
            "host": str(srv.get("host", "")).strip(),
            "user": str(srv.get("user", "root")).strip() or "root",
            "port": int(srv.get("port") or 22),
            "identityFile": str(srv.get("identityFile", "")).strip(),
            "webUrl": str(srv.get("webUrl", "")).strip(),
        }
    pre = data.get("prefixes") or {}
    if pre:
        from .storage import slugify
        out["prefixes"] = {k: (slugify(str(pre.get(k, "")), 30) + "-").lstrip("-") for k in ("printer", "driver") if k in pre}
    return out


def _tcp_test(address: str, port: int) -> dict:
    try:
        with socket.create_connection((address, port), timeout=3):
            return {"ok": True, "message": f"{address}:{port} ist von diesem Rechner aus erreichbar."}
    except OSError as exc:
        return {"ok": False, "message": f"{address}:{port} nicht erreichbar ({exc.strerror or exc})."}


def make_handler(app: App):
    class Handler(BaseHTTPRequestHandler):
        server_version = f"{APP_NAME}/{__version__}"

        def log_message(self, fmt, *args):  # ruhiges Terminal
            pass

        def _send(self, status: int, payload, content_type="application/json; charset=utf-8"):
            body = payload if isinstance(payload, bytes) else json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            self.wfile.write(body)

        def _host_ok(self) -> bool:
            host = (self.headers.get("Host") or "").split(":")[0]
            return host in ("127.0.0.1", "localhost")

        def _dispatch(self, method: str):
            if not self._host_ok():
                return self._send(403, {"error": "Zugriff nur über 127.0.0.1."})
            url = urlparse(self.path)
            if url.path.startswith("/api/"):
                if not secrets.compare_digest(self.headers.get("X-Token", ""), app.token):
                    return self._send(403, {"error": "Sitzung ungültig – bitte die Anwendung über den Link im Terminal öffnen."})
                body = None
                if method in ("POST", "PUT") and not url.path.endswith("/drivers/upload"):
                    length = int(self.headers.get("Content-Length") or 0)
                    body = self.rfile.read(length) if length else b""
                try:
                    status, payload = app.handle(method, url.path, parse_qs(url.query), body, self)
                    return self._send(status, payload)
                except ApiError as exc:
                    return self._send(exc.status, {"error": str(exc)})
                except IServError as exc:
                    return self._send(502, {"error": str(exc)})
                except Exception as exc:
                    traceback.print_exc()
                    return self._send(500, {"error": f"Interner Fehler: {exc}"})
            if method != "GET":
                return self._send(405, {"error": "Nicht erlaubt"})
            rel = "index.html" if url.path in ("/", "") else url.path.lstrip("/")
            full = os.path.normpath(os.path.join(WEB_DIR, rel))
            if not full.startswith(WEB_DIR + os.sep) or not os.path.isfile(full):
                return self._send(404, {"error": "Nicht gefunden"})
            with open(full, "rb") as fh:
                content = fh.read()
            ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
            if ctype.startswith("text/") or ctype in ("application/javascript",):
                ctype += "; charset=utf-8"
            return self._send(200, content, ctype)

        def do_GET(self):
            self._dispatch("GET")

        def do_POST(self):
            self._dispatch("POST")

        def do_DELETE(self):
            self._dispatch("DELETE")

    return Handler


def serve(port: int = 8765, open_browser: bool = True, data_dir: str | None = None) -> None:
    store = Store(data_dir)
    app = App(store)
    httpd = None
    for candidate in [port] + list(range(port + 1, port + 20)):
        try:
            httpd = ThreadingHTTPServer(("127.0.0.1", candidate), make_handler(app))
            port = candidate
            break
        except OSError:
            continue
    if httpd is None:
        raise SystemExit("Kein freier Port gefunden.")
    url = f"http://127.0.0.1:{port}/#t={app.token}"
    print(f"{APP_NAME} {__version__} läuft.", flush=True)
    print(f"Daten: {store.data_dir}")
    print(f"Im Browser öffnen: {url}")
    print("Beenden mit Strg+C.", flush=True)
    if open_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nBeendet.")
    finally:
        httpd.server_close()
