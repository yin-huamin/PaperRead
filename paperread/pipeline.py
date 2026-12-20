from __future__ import annotations

import copy
import json
import os
import re
import secrets
import shutil
import threading
import time
import traceback
from datetime import datetime
from pathlib import Path

from . import article, config, pdf_tools
from .deepseek import DeepSeekClient, DeepSeekError, DeepSeekInterrupted

ACTIVE_STATUSES = {"queued", "parsing", "uploading", "generating", "finalizing"}
MAX_PDF_BYTES = 100 * 1024 * 1024
RUN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{5,80}$")
FOLDER_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{1,64}$")


class PipelineError(RuntimeError):
    pass


class JobInterrupted(RuntimeError):
    pass


class JobControl:
    """Per-run user controls (pause / cancel) for one background worker."""

    def __init__(self):
        self.pause = threading.Event()
        self.cancel = threading.Event()

    def stop_requested(self) -> bool:
        return self.pause.is_set() or self.cancel.is_set()

    def reason(self) -> str | None:
        if self.cancel.is_set():
            return "cancel"
        if self.pause.is_set():
            return "pause"
        return None


def _check_control(control: JobControl | None) -> None:
    if control is None:
        return
    if control.cancel.is_set():
        raise JobInterrupted("cancel")
    if control.pause.is_set():
        raise JobInterrupted("pause")


def _clean_folder_name(name) -> str:
    if not isinstance(name, str):
        raise ValueError("文件夹名称必须是字符串")
    clean = re.sub(r"\s+", " ", name).strip()
    if not clean:
        raise ValueError("文件夹名称不能为空")
    if len(clean) > 40:
        raise ValueError("文件夹名称不能超过 40 个字符")
    return clean


def _write_json_atomic(path: Path, data: dict) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def safe_filename(name: str, default: str = "论文.pdf") -> str:
    name = (name or "").replace("\\", "/").split("/")[-1].strip()
    name = re.sub(r'[<>:"|?*\x00-\x1f]', "_", name)
    name = name.strip(" .")
    if len(name) > 160:
        stem, ext = os.path.splitext(name)
        name = stem[: 160 - len(ext)] + ext
    return name or default


def _project_root() -> Path:
    return config.ROOT


class JobManager:
    """Persisted job/folder store plus controllable background workers."""

    def __init__(self, max_workers: int = 2, print_logs: bool = False):
        config.ensure_dirs()
        self._lock = threading.RLock()
        self._cond = threading.Condition(self._lock)
        self._jobs: dict[str, dict] = {}
        self._max_workers = max(1, int(max_workers))
        self.print_logs = print_logs
        self._pending: list[str] = []
        self._running: set[str] = set()
        self._controls: dict[str, JobControl] = {}
        self._workers: list[threading.Thread] = []
        self._workers_started = False
        self._folders_path = config.DATA_DIR / "folders.json"
        self._folders: list[dict] = []
        self._load_folders()
        self._load_existing()
        self._normalize_job_folders()
        self._restore_prompt_snapshot()

    # --------------------------------------------------------------- startup
    def _restore_prompt_snapshot(self) -> None:
        try:
            config._snapshot_original_prompt()
        except Exception:
            pass

    def _load_existing(self) -> None:
        if not config.RUNS_DIR.exists():
            return
        for run_dir in sorted(config.RUNS_DIR.iterdir()):
            if not run_dir.is_dir():
                continue
            jf = run_dir / "job.json"
            if not jf.exists():
                continue
            try:
                job = json.loads(jf.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not isinstance(job, dict) or not job.get("id"):
                continue
            if job.get("status") in ACTIVE_STATUSES:
                job["status"] = "failed"
                job["message"] = "失败"
                job["error"] = "服务上次关闭时任务被中断，请点击“重新生成”。"
                job["pause_requested"] = False
                job["cancel_requested"] = False
                job["updated_at"] = config.now_iso()
                try:
                    _write_json_atomic(jf, job)
                except OSError:
                    pass
            self._jobs[job["id"]] = job

    def _load_folders(self) -> None:
        try:
            data = json.loads(self._folders_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        raw = data.get("folders") if isinstance(data, dict) else data
        if not isinstance(raw, list):
            return
        folders: list[dict] = []
        seen_ids: set[str] = set()
        seen_names: set[str] = set()
        for item in raw:
            if not isinstance(item, dict):
                continue
            folder_id = str(item.get("id") or "").strip()
            name = re.sub(r"\s+", " ", str(item.get("name") or "")).strip()
            if not FOLDER_ID_RE.match(folder_id) or not name or len(name) > 40:
                continue
            if folder_id in seen_ids or name.casefold() in seen_names:
                continue
            seen_ids.add(folder_id)
            seen_names.add(name.casefold())
            folders.append({
                "id": folder_id,
                "name": name,
                "created_at": str(item.get("created_at") or config.now_iso()),
            })
        self._folders = folders

    def _save_folders_locked(self) -> None:
        _write_json_atomic(self._folders_path, {"folders": self._folders})

    def _normalize_job_folders(self) -> None:
        valid = {f["id"] for f in self._folders}
        with self._lock:
            for job in self._jobs.values():
                folder_id = job.get("folder_id")
                if folder_id not in valid:
                    job["folder_id"] = None

    def _ensure_workers_locked(self) -> None:
        if self._workers_started:
            return
        self._workers_started = True
        for index in range(self._max_workers):
            thread = threading.Thread(
                target=self._worker_loop,
                name=f"paperread-worker-{index + 1}",
                daemon=True,
            )
            thread.start()
            self._workers.append(thread)

    def _enqueue_locked(self, job_id: str) -> None:
        job = self._jobs.get(job_id)
        if job is None or job.get("status") != "queued":
            return
        if job_id in self._pending or job_id in self._running:
            return
        self._ensure_workers_locked()
        self._pending.append(job_id)
        self._cond.notify()

    def _worker_loop(self) -> None:
        while True:
            with self._cond:
                while not self._pending:
                    self._cond.wait()
                job_id = self._pending.pop(0)
                job = self._jobs.get(job_id)
                if job is None or job.get("status") != "queued" or job_id in self._running:
                    continue
                control = JobControl()
                self._running.add(job_id)
                self._controls[job_id] = control
            try:
                self._run_wrapped(job_id, control)
            finally:
                with self._cond:
                    self._running.discard(job_id)
                    if self._controls.get(job_id) is control:
                        self._controls.pop(job_id, None)
                    self._cond.notify_all()

    # ------------------------------------------------------------- accessors
    def _run_dir(self, job_id: str) -> Path:
        if not RUN_ID_RE.match(job_id or ""):
            raise KeyError("任务不存在")
        return config.RUNS_DIR / job_id

    @staticmethod
    def _summary(job: dict) -> dict:
        keys = (
            "id",
            "filename",
            "size",
            "created_at",
            "updated_at",
            "status",
            "message",
            "progress",
            "error",
            "title",
            "duration_s",
            "figure_count",
            "folder_id",
            "pause_requested",
            "cancel_requested",
        )
        out = {k: job.get(k) for k in keys}
        out["pause_requested"] = bool(job.get("pause_requested"))
        out["cancel_requested"] = bool(job.get("cancel_requested"))
        out["figure_count"] = len(job.get("figures") or [])
        return out

    def list_jobs(self) -> list[dict]:
        with self._lock:
            jobs = [self._summary(j) for j in self._jobs.values()]
        jobs.sort(key=lambda j: (j.get("created_at") or "", j.get("id") or ""), reverse=True)
        return jobs

    # --------------------------------------------------------------- folders
    def list_folders(self) -> list[dict]:
        with self._lock:
            return copy.deepcopy(self._folders)

    def _new_folder_id_locked(self) -> str:
        existing = {f.get("id") for f in self._folders}
        while True:
            fid = "f-" + secrets.token_hex(4)
            if fid not in existing:
                return fid

    def create_folder(self, name) -> dict:
        clean = _clean_folder_name(name)
        with self._cond:
            if any(f["name"].casefold() == clean.casefold() for f in self._folders):
                raise ValueError("已存在同名文件夹")
            folder = {
                "id": self._new_folder_id_locked(),
                "name": clean,
                "created_at": config.now_iso(),
            }
            self._folders.append(folder)
            self._save_folders_locked()
            return copy.deepcopy(folder)

    def rename_folder(self, folder_id: str, name) -> dict:
        clean = _clean_folder_name(name)
        with self._cond:
            folder = next((f for f in self._folders if f["id"] == folder_id), None)
            if folder is None:
                raise KeyError("文件夹不存在")
            if any(
                f["id"] != folder_id and f["name"].casefold() == clean.casefold()
                for f in self._folders
            ):
                raise ValueError("已存在同名文件夹")
            if folder["name"] != clean:
                folder["name"] = clean
                self._save_folders_locked()
            return copy.deepcopy(folder)

    def delete_folder(self, folder_id: str) -> None:
        with self._cond:
            folder = next((f for f in self._folders if f["id"] == folder_id), None)
            if folder is None:
                raise KeyError("文件夹不存在")
            self._folders = [f for f in self._folders if f["id"] != folder_id]
            self._save_folders_locked()
            affected = [
                job_id for job_id, job in self._jobs.items()
                if job.get("folder_id") == folder_id
            ]
            for job_id in affected:
                self._mutate(job_id, folder_id=None)

    def move_job(self, job_id: str, folder_id: str | None) -> dict:
        with self._cond:
            if job_id not in self._jobs:
                raise KeyError("任务不存在")
            if folder_id in ("", "none", "null"):
                folder_id = None
            if folder_id is not None:
                if not isinstance(folder_id, str):
                    raise ValueError("文件夹不存在")
                if not any(f["id"] == folder_id for f in self._folders):
                    raise ValueError("文件夹不存在")
            return self._mutate(job_id, folder_id=folder_id)

    def get(self, job_id: str) -> dict:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                raise KeyError("任务不存在")
            return copy.deepcopy(job)

    def _mutate(self, job_id: str, **fields) -> dict:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                raise KeyError("任务不存在")
            job = copy.deepcopy(job)
            job.update(fields)
            job["updated_at"] = config.now_iso()
            _write_json_atomic(self._run_dir(job_id) / "job.json", job)
            self._jobs[job_id] = job
            return copy.deepcopy(job)

    def log(self, job_id: str, message: str) -> None:
        line = f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {message}"
        if self.print_logs:
            print(line, flush=True)
        try:
            with self._lock:
                log_path = self._run_dir(job_id) / "job.log"
                log_path.parent.mkdir(parents=True, exist_ok=True)
                with open(log_path, "a", encoding="utf-8") as fh:
                    fh.write(line + "\n")
        except Exception:
            pass

    # -------------------------------------------------------------- controls
    def pause_job(self, job_id: str) -> dict:
        with self._cond:
            job = self._jobs.get(job_id)
            if job is None:
                raise KeyError("任务不存在")
            status = job.get("status")
            control = self._controls.get(job_id)
            if status == "paused":
                return copy.deepcopy(job)
            if control is not None:
                if control.cancel.is_set():
                    raise ValueError("任务正在取消，不能暂停")
                control.pause.set()
                return self._mutate(
                    job_id,
                    pause_requested=True,
                    message="正在暂停：等待当前步骤停止…",
                )
            if status == "queued":
                try:
                    self._pending.remove(job_id)
                except ValueError:
                    pass
                return self._mutate(
                    job_id,
                    status="paused",
                    message="已暂停，可点击“继续”",
                    pause_requested=False,
                    cancel_requested=False,
                )
            raise ValueError("当前任务不能暂停")

    def resume_job(self, job_id: str) -> dict:
        with self._cond:
            job = self._jobs.get(job_id)
            if job is None:
                raise KeyError("任务不存在")
            if job_id in self._running:
                self._cond.wait_for(lambda: job_id not in self._running, timeout=3.0)
                job = self._jobs.get(job_id)
                if job is None:
                    raise KeyError("任务不存在")
                if job_id in self._running:
                    raise ValueError("任务正在停止，请稍后再试")
            if job.get("status") != "paused":
                raise ValueError("只有已暂停的任务可以继续")
            updated = self._mutate(
                job_id,
                status="queued",
                message="排队中…",
                progress=2,
                error="",
                pause_requested=False,
                cancel_requested=False,
                duration_s=None,
            )
            self._enqueue_locked(job_id)
            return copy.deepcopy(updated)

    def cancel_job(self, job_id: str) -> dict:
        with self._cond:
            job = self._jobs.get(job_id)
            if job is None:
                raise KeyError("任务不存在")
            status = job.get("status")
            control = self._controls.get(job_id)
            if status == "canceled":
                return copy.deepcopy(job)
            if control is not None:
                control.cancel.set()
                control.pause.clear()
                return self._mutate(
                    job_id,
                    cancel_requested=True,
                    pause_requested=False,
                    message="正在取消：等待当前步骤停止…",
                )
            if status == "queued":
                try:
                    self._pending.remove(job_id)
                except ValueError:
                    pass
                return self._mutate(
                    job_id,
                    status="canceled",
                    message="已取消",
                    error="",
                    pause_requested=False,
                    cancel_requested=False,
                )
            if status in ACTIVE_STATUSES:
                return self._mutate(
                    job_id,
                    status="canceled",
                    message="已取消",
                    error="",
                    pause_requested=False,
                    cancel_requested=False,
                )
            if status == "paused":
                return self._mutate(
                    job_id,
                    status="canceled",
                    message="已取消",
                    error="",
                    pause_requested=False,
                    cancel_requested=False,
                )
            raise ValueError("任务已经结束，不能取消")

    # --------------------------------------------------------------- creation
    def _new_id(self) -> str:
        while True:
            rid = datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(3)
            if rid not in self._jobs:
                return rid

    def create_run_from_bytes(self, data: bytes, filename: str, submit: bool = True) -> dict:
        if not data:
            raise ValueError("文件为空")
        if len(data) > MAX_PDF_BYTES:
            raise ValueError("PDF 超过 100 MB，DeepSeek 文件接口无法接收")
        if not data.lstrip()[:5].startswith(b"%PDF"):
            raise ValueError("看起来不是 PDF 文件")
        display_name = safe_filename(filename)
        rid = self._new_id()
        run_dir = config.RUNS_DIR / rid
        run_dir.mkdir(parents=True, exist_ok=False)
        (run_dir / "source.pdf").write_bytes(data)
        cfg = config.load_config()
        job = {
            "id": rid,
            "filename": display_name,
            "size": len(data),
            "created_at": config.now_iso(),
            "updated_at": config.now_iso(),
            "status": "queued",
            "message": "排队中…",
            "progress": 2,
            "error": "",
            "title": "",
            "model": cfg.get("model"),
            "reasoning_effort": cfg.get("reasoning_effort"),
            "figures": [],
            "cover": {},
            "warnings": [],
            "usage": {},
            "finish_reason": "",
            "duration_s": None,
            "folder_id": None,
        }
        with self._cond:
            self._jobs[rid] = job
            _write_json_atomic(run_dir / "job.json", job)
            if submit:
                self._enqueue_locked(rid)
        return copy.deepcopy(job)

    def create_run_from_path(self, pdf_path: str | Path, filename: str | None = None, submit: bool = True) -> dict:
        path = Path(pdf_path)
        data = path.read_bytes()
        return self.create_run_from_bytes(data, filename or path.name, submit=submit)

    def regenerate(self, job_id: str) -> dict:
        job = self.get(job_id)
        src = self._run_dir(job_id) / "source.pdf"
        if not src.exists():
            raise ValueError("找不到原始 PDF，无法重新生成")
        return self.create_run_from_bytes(src.read_bytes(), job.get("filename") or "论文.pdf")

    def delete_job(self, job_id: str) -> None:
        run_dir = self._run_dir(job_id)
        with self._cond:
            job = self._jobs.get(job_id)
            if job is None:
                raise KeyError("任务不存在")
            if (
                job.get("status") in ACTIVE_STATUSES
                or job_id in self._running
                or job_id in self._pending
            ):
                raise ValueError("任务正在运行或排队，请先暂停或取消后再删除")
            self._jobs.pop(job_id, None)
            try:
                self._pending.remove(job_id)
            except ValueError:
                pass
        try:
            if run_dir.exists():
                shutil.rmtree(run_dir)
        except OSError as exc:
            with self._cond:
                self._jobs[job_id] = job
            raise ValueError(f"删除论文文件失败：{exc}") from exc

    # ------------------------------------------------------------------- run
    def _finish_interrupted(self, job_id: str, control: JobControl, t0: float) -> None:
        elapsed = round(time.time() - t0, 1)
        if control.reason() == "cancel":
            self.log(job_id, "任务已取消")
            self._mutate(
                job_id,
                status="canceled",
                message="已取消",
                error="",
                pause_requested=False,
                cancel_requested=False,
                duration_s=elapsed,
            )
        else:
            self.log(job_id, "任务已暂停")
            self._mutate(
                job_id,
                status="paused",
                message="已暂停，可点击“继续”",
                error="",
                pause_requested=False,
                cancel_requested=False,
                duration_s=elapsed,
            )

    def _run_wrapped(self, job_id: str, control: JobControl | None = None) -> None:
        control = control or JobControl()
        t0 = time.time()
        try:
            if control.reason():
                raise JobInterrupted(control.reason())
            self._run(job_id, control, t0)
        except (JobInterrupted, DeepSeekInterrupted):
            self._finish_interrupted(job_id, control, t0)
        except (PipelineError, DeepSeekError) as exc:
            if control.reason():
                self._finish_interrupted(job_id, control, t0)
                return
            self.log(job_id, f"任务失败：{exc}")
            self._mutate(
                job_id,
                status="failed",
                message="失败",
                error=str(exc),
                pause_requested=False,
                cancel_requested=False,
                duration_s=round(time.time() - t0, 1),
            )
        except Exception as exc:  # unexpected
            if control.reason():
                self._finish_interrupted(job_id, control, t0)
                return
            self.log(job_id, "内部错误：\n" + traceback.format_exc())
            self._mutate(
                job_id,
                status="failed",
                message="失败",
                error=f"内部错误：{type(exc).__name__}: {exc}",
                pause_requested=False,
                cancel_requested=False,
                duration_s=round(time.time() - t0, 1),
            )

    def _run(self, job_id: str, control: JobControl, t0: float) -> None:
        cfg = config.load_config()
        run_dir = self._run_dir(job_id)
        source = run_dir / "source.pdf"
        if not source.exists():
            raise PipelineError("找不到源 PDF")
        _check_control(control)
        self.log(job_id, f"开始处理 {self.get(job_id).get('filename')}")

        # 1) local extraction
        self._mutate(job_id, status="parsing", message="本地解析 PDF：提取文本、图注与图片…", progress=8)
        try:
            text = pdf_tools.extract_text(source)
            (run_dir / "extracted_text.txt").write_text(text, encoding="utf-8")
            figures = pdf_tools.extract_figures(source, run_dir, dpi=int(cfg.get("figure_dpi", 200)))
        except Exception as exc:
            raise PipelineError(f"PDF 解析失败：{exc}") from exc

        warnings: list[str] = []
        if not figures:
            warnings.append("没有自动识别到正文主图（Fig. N）；如果论文有图，可在生成后手动上传替换图片。")
        cover = {}
        if figures:
            nums = {f["number"] for f in figures}
            wanted = int(cfg.get("cover_source_figure", 1) or 1)
            src_num = wanted if wanted in nums else figures[0]["number"]
            try:
                info = pdf_tools.make_cover(
                    run_dir / "figures" / f"fig{src_num}.png",
                    run_dir / "cover.jpg",
                    ratio=float(cfg.get("cover_ratio", 2.35)),
                )
                cover = {"file": "cover.jpg", "source_figure": src_num, **info}
            except Exception as exc:
                warnings.append(f"封面生成失败：{exc}")
        self._mutate(
            job_id,
            figures=figures,
            cover=cover,
            warnings=warnings,
            status="parsing",
            message=f"已提取 {len(figures)} 张正文图" + ("并生成封面" if cover else ""),
            progress=22,
        )
        self.log(job_id, f"本地解析完成：{len(text)} 字符文本，{len(figures)} 张图，封面 {'有' if cover else '无'}")
        _check_control(control)

        # 2) prompt + API
        api_key = config.get_api_key()
        if not api_key:
            raise PipelineError("未配置 DeepSeek API Key：请在项目目录 .env 中设置 DEEPSEEK_API_KEY 后重启应用")
        try:
            prompt_text = config.get_prompt_text()
            contract_text = config.get_tech_contract()
        except OSError as exc:
            raise PipelineError(f"读取 prompt 失败：{exc}") from exc

        _check_control(control)
        client = DeepSeekClient(api_key, cfg, log_fn=lambda msg: self.log(job_id, msg))
        file_id = None
        try:
            self._mutate(
                job_id,
                status="uploading",
                message="上传论文到 DeepSeek（图文版式解析，通常几秒到几十秒）…",
                progress=35,
            )
            file_id = client.upload_pdf(source, expires_seconds=int(cfg.get("file_expires_seconds", 86400)))
            _check_control(control)
            effort = cfg.get("reasoning_effort", "high") if cfg.get("thinking", True) else "off"
            self._mutate(
                job_id,
                status="generating",
                message=f"{cfg.get('model', 'deepseek-flash')} 正在阅读论文并撰写（思考强度 {effort}，通常 1–3 分钟）…",
                progress=50,
            )
            result = client.generate(
                prompt_text, contract_text, file_id, should_stop=control.stop_requested
            )
        finally:
            if file_id:
                try:
                    client.delete_file(file_id)
                except Exception:
                    pass

        # 3) validate + save
        _check_control(control)
        self._mutate(job_id, status="finalizing", message="校验栏目与版式…", progress=92)
        raw = result["content"].strip() + "\n"
        (run_dir / "article_raw.txt").write_text(raw, encoding="utf-8")
        parsed = article.parse_article(raw)
        if parsed["missing_sections"]:
            raise PipelineError(
                "模型输出缺少栏目：" + "、".join(parsed["missing_sections"]) + "。可点击“重新生成”。"
            )
        if not parsed["title"]:
            raise PipelineError("模型没有给出文章题目。请重试或在生成后手动补全题目。")
        if result.get("finish_reason") not in (None, "stop"):
            warnings.append(
                f"模型结束原因不是 stop（{result.get('finish_reason')}），正文可能不完整，请检查。"
            )
        (run_dir / "article.md").write_text(raw, encoding="utf-8")
        duration = round(time.time() - t0, 1)
        self._mutate(
            job_id,
            title=parsed["title"],
            status="done",
            message="完成",
            progress=100,
            error="",
            warnings=warnings,
            usage=result.get("usage") or {},
            finish_reason=result.get("finish_reason") or "",
            duration_s=duration,
            pause_requested=False,
            cancel_requested=False,
        )
        self.log(job_id, f"生成完成，用时 {duration}s，输出 {len(raw)} 字符")

    def run_sync(self, job_id: str) -> dict:
        self._run_wrapped(job_id, JobControl())
        return self.get(job_id)

    # --------------------------------------------------------------- markdown
    def get_markdown(self, job_id: str) -> str:
        self.get(job_id)  # validate id / existence
        path = self._run_dir(job_id) / "article.md"
        if not path.exists():
            return ""
        return path.read_text(encoding="utf-8")

    def save_markdown(self, job_id: str, markdown: str) -> dict:
        job = self.get(job_id)
        run_dir = self._run_dir(job_id)
        markdown = markdown or ""
        (run_dir / "article.md").write_text(markdown, encoding="utf-8")
        parsed = article.parse_article(markdown, fallback_title=Path(job.get("filename", "")).stem)
        title = parsed.get("title") or job.get("title") or Path(job.get("filename", "")).stem
        return self._mutate(job_id, title=title)

    # ---------------------------------------------------------- assets / edits
    def _find_figure_index(self, job: dict, number: int) -> int | None:
        for idx, fig in enumerate(job.get("figures") or []):
            if int(fig.get("number", -1)) == int(number):
                return idx
        return None

    def _refresh_cover_after_figure_change(self, job_id: str, number: int, cfg: dict) -> dict | None:
        job = self.get(job_id)
        cover = job.get("cover") or {}
        if not cover or int(cover.get("source_figure", -1)) != int(number):
            return None
        src = self._run_dir(job_id) / "figures" / f"fig{number}.png"
        if not src.exists():
            return None
        rect = cover.get("rect") if cover.get("rect") else None
        try:
            info = pdf_tools.make_cover(
                src, self._run_dir(job_id) / "cover.jpg",
                ratio=float(cfg.get("cover_ratio", 2.35)), rect_norm=rect,
            )
        except Exception:
            info = pdf_tools.make_cover(
                src, self._run_dir(job_id) / "cover.jpg",
                ratio=float(cfg.get("cover_ratio", 2.35)),
            )
        return {"file": "cover.jpg", "source_figure": number, **info}

    def replace_figure(self, job_id: str, number: int, data: bytes) -> dict:
        job = self.get(job_id)
        idx = self._find_figure_index(job, number)
        if idx is None:
            raise ValueError("找不到对应编号的图片")
        target = self._run_dir(job_id) / "figures" / f"fig{number}.png"
        w, h = pdf_tools.save_replacement_image(data, target)
        figures = copy.deepcopy(job.get("figures") or [])
        figures[idx].update({
            "file": f"figures/fig{number}.png",
            "width": w, "height": h, "source": "replaced",
        })
        cfg = config.load_config()
        cover = self._refresh_cover_after_figure_change(job_id, number, cfg)
        patch = {"figures": figures}
        if cover is not None:
            patch["cover"] = cover
        return self._mutate(job_id, **patch)

    def recrop_figure(self, job_id: str, number: int, page_no: int, rect_norm) -> dict:
        job = self.get(job_id)
        idx = self._find_figure_index(job, number)
        if idx is None:
            raise ValueError("找不到对应编号的图片")
        cfg = config.load_config()
        source = self._run_dir(job_id) / "source.pdf"
        target = self._run_dir(job_id) / "figures" / f"fig{number}.png"
        w, h = pdf_tools.recrop_figure(
            source, int(page_no), rect_norm, target, dpi=int(cfg.get("figure_dpi", 200))
        )
        # figure out page size from existing manifest or PDF
        import fitz  # local import to avoid extra work elsewhere

        doc = fitz.open(str(source))
        try:
            page = doc[int(page_no) - 1]
            pw, ph = page.rect.width, page.rect.height
        finally:
            doc.close()
        x0, y0, x1, y1 = [float(v) for v in rect_norm]
        figures = copy.deepcopy(job.get("figures") or [])
        figures[idx].update({
            "file": f"figures/fig{number}.png",
            "width": w, "height": h,
            "page": int(page_no),
            "bbox": [round(x0 * pw, 2), round(y0 * ph, 2), round(x1 * pw, 2), round(y1 * ph, 2)],
            "page_size": [round(pw, 2), round(ph, 2)],
            "source": "recrop",
        })
        cover = self._refresh_cover_after_figure_change(job_id, number, cfg)
        patch = {"figures": figures}
        if cover is not None:
            patch["cover"] = cover
        return self._mutate(job_id, **patch)

    def set_cover(self, job_id: str, source_figure: int | None = None, rect_norm=None) -> dict:
        job = self.get(job_id)
        figures = job.get("figures") or []
        if not figures:
            raise ValueError("还没有可用的论文图片")
        cover = job.get("cover") or {}
        number = int(source_figure or cover.get("source_figure") or figures[0]["number"])
        if self._find_figure_index(job, number) is None:
            raise ValueError("找不到对应编号的图片")
        cfg = config.load_config()
        src = self._run_dir(job_id) / "figures" / f"fig{number}.png"
        info = pdf_tools.make_cover(
            src, self._run_dir(job_id) / "cover.jpg",
            ratio=float(cfg.get("cover_ratio", 2.35)), rect_norm=rect_norm,
        )
        cover = {"file": "cover.jpg", "source_figure": number, **info}
        return self._mutate(job_id, cover=cover)
