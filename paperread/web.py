from __future__ import annotations

import io
import json
import os
import re
import threading
import urllib.parse
import webbrowser
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import requests

from . import __version__, config, pdf_tools, render
from .pipeline import ACTIVE_STATUSES, RUN_ID_RE, JobManager, safe_filename

WEB_DIR = config.ROOT / "web"
MAX_UPLOAD = 100 * 1024 * 1024 + 4096
MAX_IMAGE = 30 * 1024 * 1024
MAX_JSON = 2 * 1024 * 1024


class HttpError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


class AppServer(ThreadingHTTPServer):
    daemon_threads = True
    # Do not enable SO_REUSEADDR: on Windows it lets two processes bind the
    # same port, which would make a restart silently serve stale code.
    allow_reuse_address = False

    def __init__(self, server_address, handler_cls, manager: JobManager):
        super().__init__(server_address, handler_cls)
        self.manager = manager


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # quiet request logs
        return

    # ------------------------------------------------------------- primitives
    @property
    def manager(self) -> JobManager:
        return self.server.manager  # type: ignore[attr-defined]

    def _send(self, status: int, body: bytes, content_type: str, headers: dict | None = None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def _json(self, obj, status: int = 200):
        self._send(status, json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                   "application/json; charset=utf-8")

    def _error(self, status: int, message: str):
        self._json({"error": message}, status)

    def _read_body(self, max_bytes: int) -> bytes:
        raw_len = self.headers.get("Content-Length")
        if raw_len is None:
            raise HttpError(411, "缺少 Content-Length")
        try:
            length = int(raw_len)
        except ValueError:
            raise HttpError(400, "Content-Length 无效")
        if length < 0:
            raise HttpError(400, "Content-Length 无效")
        if length > max_bytes:
            raise HttpError(413, f"请求内容过大（上限 {max_bytes // (1024 * 1024)} MB）")
        data = self.rfile.read(length) if length else b""
        if len(data) != length:
            raise HttpError(400, "请求体不完整")
        return data

    def _json_body(self) -> dict:
        raw = self._read_body(MAX_JSON)
        try:
            obj = json.loads(raw.decode("utf-8")) if raw else {}
        except (ValueError, UnicodeDecodeError):
            raise HttpError(400, "JSON 格式不正确")
        if not isinstance(obj, dict):
            raise HttpError(400, "JSON 必须是对象")
        return obj

    # ------------------------------------------------------------------ routes
    def do_GET(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")

    def do_PATCH(self):
        self._dispatch("PATCH")

    def do_DELETE(self):
        self._dispatch("DELETE")

    def _dispatch(self, method: str):
        try:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            if method == "GET" and not path.startswith("/api/"):
                self._serve_static(path)
                return
            self._route_api(method, path)
        except HttpError as exc:
            self._error(exc.status, exc.message)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except KeyError as exc:
            self._error(404, str(exc.args[0]) if exc.args else "任务不存在")
        except ValueError as exc:
            self._error(400, str(exc))
        except Exception as exc:  # keep the UI informed, never crash the server
            self._error(500, f"服务器内部错误：{type(exc).__name__}: {exc}")

    def _serve_static(self, path: str):
        if path in ("/", "/index.html"):
            file_path = WEB_DIR / "index.html"
            ctype = "text/html; charset=utf-8"
        elif path.startswith("/assets/"):
            name = path[len("/assets/"):]
            if "/" in name or "\\" in name or name in ("", ".", ".."):
                raise HttpError(404, "Not found")
            file_path = WEB_DIR / name
            ctype = {
                ".js": "application/javascript; charset=utf-8",
                ".css": "text/css; charset=utf-8",
                ".svg": "image/svg+xml",
                ".png": "image/png",
                ".ico": "image/x-icon",
            }.get(file_path.suffix.lower(), "application/octet-stream")
        elif path == "/favicon.ico":
            file_path = WEB_DIR / "favicon.svg"
            ctype = "image/svg+xml"
        else:
            raise HttpError(404, "Not found")
        if not file_path.is_file():
            raise HttpError(404, "Not found")
        self._send(200, file_path.read_bytes(), ctype)

    def _route_api(self, method: str, path: str):
        if path == "/api/health" and method == "GET":
            cfg = config.public_config()
            runs = self.manager.list_jobs()
            self._json({
                "ok": True,
                "version": __version__,
                "model": cfg.get("model"),
                "reasoning_effort": cfg.get("reasoning_effort"),
                "thinking": cfg.get("thinking"),
                "api_key_configured": cfg.get("api_key_configured"),
                "active_jobs": sum(1 for r in runs if r.get("status") in ACTIVE_STATUSES),
            })
            return

        if path == "/api/shutdown" and method == "POST":
            self._read_body(MAX_JSON)  # drain request body (keep-alive safe)
            active = [
                r for r in self.manager.list_jobs()
                if r.get("status") in ACTIVE_STATUSES
            ]
            if active:
                raise HttpError(409, "还有论文正在生成，请等它完成后再退出服务。")
            self._json({
                "ok": True,
                "message": "PaperRead 服务即将退出，可以关闭这个页面。",
            })
            threading.Timer(0.4, self.server.shutdown).start()
            return

        if path == "/api/runs":
            if method == "GET":
                self._json({
                    "runs": self.manager.list_jobs(),
                    "folders": self.manager.list_folders(),
                })
                return
            if method == "POST":
                filename = urllib.parse.unquote(self.headers.get("X-Filename") or "") or "论文.pdf"
                if len(filename) > 400:
                    raise HttpError(400, "文件名过长")
                data = self._read_body(MAX_UPLOAD)
                job = self.manager.create_run_from_bytes(data, filename)
                self._json({"id": job["id"]}, 201)
                return

        if path == "/api/folders":
            if method == "GET":
                self._json({"folders": self.manager.list_folders()})
                return
            if method == "POST":
                data = self._json_body()
                folder = self.manager.create_folder(data.get("name"))
                self._json({"folder": folder, "folders": self.manager.list_folders()}, 201)
                return

        fm = re.match(r"^/api/folders/([^/]+)$", path)
        if fm:
            folder_id = urllib.parse.unquote(fm.group(1))
            if method == "PATCH":
                data = self._json_body()
                folder = self.manager.rename_folder(folder_id, data.get("name"))
                self._json({"folder": folder, "folders": self.manager.list_folders()})
                return
            if method == "DELETE":
                self.manager.delete_folder(folder_id)
                self._json({"ok": True, "folders": self.manager.list_folders()})
                return

        if path == "/api/settings":
            if method == "GET":
                self._json(self._settings_payload())
                return
            if method == "POST":
                data = self._json_body()
                patch = {}
                for key, limit in (("author", 120), ("account_name", 120), ("model", 120), ("base_url", 300)):
                    if key in data:
                        if not isinstance(data[key], str):
                            raise HttpError(400, f"{key} 必须是字符串")
                        val = data[key].strip()
                        if len(val) > limit:
                            raise HttpError(400, f"{key} 太长")
                        patch[key] = val
                if "reasoning_effort" in data:
                    if data["reasoning_effort"] not in ("low", "high", "max"):
                        raise HttpError(400, "思考强度只能是 low / high / max")
                    patch["reasoning_effort"] = data["reasoning_effort"]
                if "thinking" in data:
                    patch["thinking"] = bool(data["thinking"])
                if patch:
                    config.save_config(patch)
                if "prompt" in data:
                    prompt = data["prompt"]
                    if not isinstance(prompt, str):
                        raise HttpError(400, "prompt 必须是字符串")
                    if not prompt.strip():
                        raise HttpError(400, "prompt 不能为空")
                    if len(prompt) > 300_000:
                        raise HttpError(400, "prompt 太长")
                    try:
                        current = config.get_prompt_text()
                    except OSError:
                        current = ""
                    if prompt != current:
                        config.save_prompt_text(prompt)
                self._json(self._settings_payload())
                return

        if path == "/api/prompt/restore" and method == "POST":
            self._read_body(MAX_JSON)  # drain request body (keep-alive safe)
            config.restore_original_prompt()
            self._json(self._settings_payload())
            return

        m = re.match(r"^/api/runs/([^/]+)(?:/(.*))?$", path)
        if not m:
            raise HttpError(404, "Not found")
        job_id = urllib.parse.unquote(m.group(1))
        rest = urllib.parse.unquote(m.group(2) or "")
        if not RUN_ID_RE.match(job_id):
            raise HttpError(404, "任务不存在")

        if rest == "" and method == "GET":
            job = self.manager.get(job_id)
            self._json({"job": job, "markdown": self.manager.get_markdown(job_id)})
            return

        if rest == "" and method == "DELETE":
            self.manager.delete_job(job_id)
            self._json({"ok": True})
            return

        if rest in ("pause", "resume", "cancel") and method == "POST":
            self._read_body(MAX_JSON)
            if rest == "pause":
                job = self.manager.pause_job(job_id)
            elif rest == "resume":
                job = self.manager.resume_job(job_id)
            else:
                job = self.manager.cancel_job(job_id)
            self._json({"job": job})
            return

        if rest == "folder" and method == "POST":
            data = self._json_body()
            job = self.manager.move_job(job_id, data.get("folder_id"))
            self._json({"ok": True, "job": job})
            return

        if rest == "markdown" and method == "POST":
            data = self._json_body()
            markdown = data.get("markdown", "")
            if not isinstance(markdown, str) or len(markdown) > 1_000_000:
                raise HttpError(400, "markdown 无效")
            self.manager.save_markdown(job_id, markdown)
            self._json({"ok": True, "title": self.manager.get(job_id).get("title", "")})
            return

        if rest == "render" and method == "POST":
            data = self._json_body()
            markdown = data.get("markdown", "")
            if not isinstance(markdown, str):
                raise HttpError(400, "markdown 无效")
            payload = self._render(job_id, markdown, mode="preview")
            self._json(payload)
            return

        if rest == "clipboard" and method == "POST":
            data = self._json_body()
            markdown = data.get("markdown", "")
            if not isinstance(markdown, str):
                raise HttpError(400, "markdown 无效")
            payload = self._render(job_id, markdown, mode="copy")
            payload["text"] = render.plain_text_from_markdown(markdown)
            self._json(payload)
            return

        if rest == "export" and method == "POST":
            data = self._json_body()
            markdown = data.get("markdown", "")
            if not isinstance(markdown, str):
                raise HttpError(400, "markdown 无效")
            job = self.manager.get(job_id)
            cfg = config.load_config()
            payload = self._render(job_id, markdown, mode="copy")
            title = (payload.get("meta") or {}).get("title") or Path(job.get("filename", "论文")).stem
            html_doc = render._standalone_html(title, payload["html"], cfg)
            filename = re.sub(r'[\\/:*?"<>|\r\n]+', "_", title).strip()[:90] or "推文"
            self._json({"html": html_doc, "filename": filename + ".html",
                        "meta": payload.get("meta"), "warnings": payload.get("warnings")})
            return

        if rest == "regenerate" and method == "POST":
            self._read_body(MAX_JSON)  # drain request body (keep-alive safe)
            new_job = self.manager.regenerate(job_id)
            self._json({"id": new_job["id"]})
            return

        if rest == "figures/replace" or rest.startswith("figures/"):
            fm = re.match(r"^figures/(\d+)(?:/(replace|recrop))?$", rest)
            if fm:
                number = int(fm.group(1))
                action = fm.group(2)
                if action == "replace" and method == "POST":
                    data = self._read_body(MAX_IMAGE)
                    job = self.manager.replace_figure(job_id, number, data)
                    self._json({"ok": True, "job": job})
                    return
                if action == "recrop" and method == "POST":
                    data = self._json_body()
                    page_no = int(data.get("page") or 0)
                    rect = data.get("rect")
                    job = self.manager.recrop_figure(job_id, number, page_no, rect)
                    self._json({"ok": True, "job": job})
                    return
                if action is None and method == "GET":
                    job = self.manager.get(job_id)
                    fig = next((f for f in job.get("figures") or [] if int(f.get("number", -1)) == number), None)
                    if not fig:
                        raise HttpError(404, "找不到图片")
                    path = config.RUNS_DIR / job_id / fig.get("file", f"figures/fig{number}.png")
                    if not path.is_file():
                        raise HttpError(404, "图片文件不存在")
                    self._send(200, path.read_bytes(), "image/png")
                    return

        pm = re.match(r"^pages/(\d+)$", rest)
        if pm and method == "GET":
            page_no = int(pm.group(1))
            pdf = config.RUNS_DIR / job_id / "source.pdf"
            if not pdf.is_file():
                raise HttpError(404, "源 PDF 不存在")
            try:
                data = pdf_tools.render_page_jpeg(pdf, page_no)
            except Exception:
                raise HttpError(404, "页码超出范围")
            self._send(200, data, "image/jpeg")
            return

        if rest == "cover.jpg" and method == "GET":
            path = config.RUNS_DIR / job_id / "cover.jpg"
            if not path.is_file():
                raise HttpError(404, "封面不存在")
            self._send(200, path.read_bytes(), "image/jpeg")
            return

        if rest == "cover" and method == "POST":
            data = self._json_body()
            source = data.get("source_figure")
            source = int(source) if source is not None else None
            rect = data.get("rect")
            job = self.manager.set_cover(job_id, source_figure=source, rect_norm=rect)
            self._json({"ok": True, "job": job})
            return

        if rest == "images.zip" and method == "GET":
            job = self.manager.get(job_id)
            run_dir = config.RUNS_DIR / job_id
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
                for fig in job.get("figures") or []:
                    p = run_dir / fig.get("file", "")
                    if p.is_file():
                        zf.write(p, f"图{int(fig['number'])}.png")
                cover = run_dir / "cover.jpg"
                if cover.is_file():
                    zf.write(cover, "封面.jpg")
                meta = (
                    f"标题：{job.get('title') or ''}\n"
                    f"作者：{config.load_config().get('author', '')}\n"
                )
                zf.writestr("文章信息.txt", meta)
            self._send(200, buf.getvalue(), "application/zip", {
                "Content-Disposition": f'attachment; filename="images-{job_id}.zip"'
            })
            return

        raise HttpError(404, "Not found")

    # ----------------------------------------------------------------- helpers
    def _settings_payload(self) -> dict:
        cfg = config.public_config()
        try:
            prompt = config.get_prompt_text()
        except OSError:
            prompt = ""
        try:
            contract = config.get_tech_contract()
        except OSError:
            contract = ""
        return {
            "settings": cfg,
            "prompt": prompt,
            "technical_contract": contract,
            "version": __version__,
        }

    def _render(self, job_id: str, markdown: str, mode: str) -> dict:
        job = self.manager.get(job_id)
        cfg = config.load_config()
        run_dir = config.RUNS_DIR / job_id
        figures = job.get("figures") or []
        nums = {int(f.get("number")) for f in figures}
        if mode == "copy":
            def resolver(n: int):
                fig = next((f for f in figures if int(f.get("number", -1)) == n), None)
                if not fig:
                    return None
                path = run_dir / fig.get("file", "")
                if not path.is_file():
                    return None
                return pdf_tools.image_to_data_uri(
                    path, max_width=int(cfg.get("clipboard_image_max_width", 1080)), quality=88
                )
        else:
            def resolver(n: int):
                fig = next((f for f in figures if int(f.get("number", -1)) == n), None)
                if not fig:
                    return None
                path = run_dir / fig.get("file", "")
                if not path.is_file():
                    return None
                return f"/api/runs/{job_id}/figures/{n}?v={int(path.stat().st_mtime)}"
        fallback_title = Path(job.get("filename") or "论文").stem
        return render.render_article(
            markdown, cfg, nums, resolver, mode=mode, fallback_title=fallback_title
        )


# ---------------------------------------------------------------------- serve
def _find_port(host: str, start: int, tries: int = 20) -> int:
    import socket

    for port in range(start, start + tries):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                try:
                    s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                except OSError:
                    pass
            try:
                s.bind((host, port))
                return port
            except OSError:
                continue
    raise RuntimeError(f"端口 {start}–{start + tries - 1} 都被占用")


def _probe_running_instance() -> str | None:
    """Return the URL of an already running PaperRead, if there is one."""
    info_path = config.DATA_DIR / "server.json"
    if not info_path.is_file():
        return None
    try:
        info = json.loads(info_path.read_text(encoding="utf-8"))
        saved_port = int(info.get("port", 0))
        if not (1 <= saved_port <= 65535):
            return None
        resp = requests.get(
            f"http://127.0.0.1:{saved_port}/api/health", timeout=1.5
        )
        data = resp.json()
        if resp.status_code == 200 and data.get("ok") and data.get("version") == __version__:
            return f"http://127.0.0.1:{saved_port}/"
    except Exception:
        return None
    return None


def serve(manager: JobManager | None = None, host: str = "127.0.0.1", port: int = 8765,
          open_browser: bool = True) -> None:
    existing = _probe_running_instance()
    if existing:
        print(f"PaperRead 已在运行：{existing}", flush=True)
        if open_browser:
            webbrowser.open(existing)
        return

    manager = manager or JobManager()
    actual_port = _find_port(host, port)
    server = AppServer((host, actual_port), Handler, manager)
    url = f"http://{host}:{actual_port}/"

    info_path = config.DATA_DIR / "server.json"
    wrote_info = False
    try:
        config.ensure_dirs()
        info_path.write_text(
            json.dumps(
                {
                    "port": actual_port,
                    "url": url,
                    "pid": os.getpid(),
                    "version": __version__,
                    "started_at": config.now_iso(),
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        wrote_info = True
    except OSError:
        wrote_info = False

    print(f"PaperRead 已启动：{url}", flush=True)
    print("按 Ctrl+C 停止服务。", flush=True)
    if open_browser:
        threading.Timer(0.7, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n正在停止…", flush=True)
    finally:
        server.server_close()
        if wrote_info:
            try:
                saved = json.loads(info_path.read_text(encoding="utf-8"))
                if int(saved.get("pid", -1)) == os.getpid():
                    info_path.unlink()
            except Exception:
                pass
