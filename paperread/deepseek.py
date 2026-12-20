from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Callable

import requests

TRANSIENT_STATUS = {408, 409, 425, 429, 500, 502, 503, 504}
RETRY_DELAYS = (3, 10, 25)


class DeepSeekError(RuntimeError):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


class DeepSeekInterrupted(RuntimeError):
    """The user paused or cancelled an in-flight generation."""


def _error_text(resp: requests.Response, where: str) -> str:
    detail = ""
    try:
        data = resp.json()
        if isinstance(data, dict):
            err = data.get("error")
            if isinstance(err, dict):
                detail = str(err.get("message") or err.get("code") or "")
            elif err:
                detail = str(err)
            detail = detail or str(data.get("message") or data.get("errmsg") or "")
    except ValueError:
        detail = (resp.text or "").strip()[:300]
    detail = detail.strip()
    hint = {
        400: "请求参数不被接受",
        401: "API Key 无效或已失效",
        402: "DeepSeek 账户余额不足",
        403: "没有权限调用该接口",
        404: "接口不存在",
        413: "文件太大",
        429: "请求过于频繁",
        500: "DeepSeek 服务内部错误",
        502: "DeepSeek 网关错误",
        503: "DeepSeek 服务繁忙",
        504: "DeepSeek 解析超时",
    }.get(resp.status_code, "DeepSeek 请求失败")
    return f"{where}失败（HTTP {resp.status_code}）：{hint}" + (f"；{detail}" if detail else "")


def _is_transient(response: requests.Response) -> bool:
    return response.status_code in TRANSIENT_STATUS


def compose_generation_text(prompt_text: str, contract_text: str) -> str:
    return (
        prompt_text.strip()
        + "\n\n---\n\n"
        + contract_text.strip()
        + "\n\n---\n\n论文 PDF 见附件。请严格按上述要求直接输出最终文章。"
    )


class DeepSeekClient:
    def __init__(self, api_key: str, cfg: dict, log_fn: Callable[[str], None] | None = None):
        if not api_key:
            raise DeepSeekError("未配置 DeepSeek API Key：请在项目目录的 .env 中设置 DEEPSEEK_API_KEY")
        self.api_key = api_key
        self.base_url = str(cfg.get("base_url") or "https://api.deepseek.com").rstrip("/")
        self.model = str(cfg.get("model") or "deepseek-flash")
        self.cfg = cfg
        self.session = requests.Session()
        self.session.headers.update({"Authorization": f"Bearer {self.api_key}"})
        self.log_fn = log_fn or (lambda *_: None)

    # ------------------------------------------------------------------ files
    def upload_pdf(self, pdf_path: str | Path, expires_seconds: int = 86400) -> str:
        pdf_path = Path(pdf_path)
        expires_seconds = max(3600, min(2592000, int(expires_seconds or 86400)))
        last_error: Exception | None = None
        for attempt in range(1, 3):
            try:
                self.log_fn(f"上传 PDF 到 DeepSeek Files API（第 {attempt} 次）…")
                t0 = time.time()
                with open(pdf_path, "rb") as fh:
                    files = [
                        ("purpose", (None, "rich_layout_recognition")),
                        ("expires_after[anchor]", (None, "created_at")),
                        ("expires_after[seconds]", (None, str(expires_seconds))),
                        ("file", (pdf_path.name, fh, "application/pdf")),
                    ]
                    resp = self.session.post(
                        self.base_url + "/files", files=files, timeout=(20, 320)
                    )
                self.log_fn(f"文件上传返回 HTTP {resp.status_code}，用时 {time.time() - t0:.1f}s")
                if resp.status_code == 200:
                    data = resp.json()
                    file_id = data.get("id")
                    if not file_id:
                        raise DeepSeekError("文件上传成功但响应中没有 file_id")
                    return str(file_id)
                if _is_transient(resp):
                    raise DeepSeekError(_error_text(resp, "上传论文"), resp.status_code)
                raise DeepSeekError(_error_text(resp, "上传论文"), resp.status_code)
            except DeepSeekError as exc:
                if exc.status is not None and exc.status not in TRANSIENT_STATUS:
                    raise
                last_error = exc
            except requests.RequestException as exc:
                last_error = exc
                self.log_fn(f"上传出现网络异常：{type(exc).__name__}")
            if attempt < 2:
                time.sleep(4 if isinstance(last_error, DeepSeekError) else RETRY_DELAYS[0])
        if isinstance(last_error, DeepSeekError):
            raise last_error
        raise DeepSeekError(f"上传论文失败：{last_error}")

    def delete_file(self, file_id: str) -> bool:
        try:
            resp = self.session.delete(self.base_url + f"/files/{file_id}", timeout=(10, 30))
            if resp.status_code == 200:
                self.log_fn("已删除 DeepSeek 云端文件")
                return True
            self.log_fn(f"删除云端文件返回 HTTP {resp.status_code}（文件会按有效期自动过期）")
        except requests.RequestException as exc:
            self.log_fn(f"删除云端文件时网络异常：{type(exc).__name__}")
        return False

    # ------------------------------------------------------------------- chat
    def generate(self, prompt_text: str, contract_text: str, file_id: str,
                 should_stop: Callable[[], bool] | None = None) -> dict:
        user_text = compose_generation_text(prompt_text, contract_text)
        payload = {
            "model": self.model,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": user_text},
                        {"type": "file", "file_id": file_id},
                    ],
                }
            ],
            "thinking": {"type": "enabled" if self.cfg.get("thinking", True) else "disabled"},
            "max_tokens": int(self.cfg.get("max_tokens", 32768)),
            "stream": True,
        }
        if self.cfg.get("thinking", True):
            payload["reasoning_effort"] = str(self.cfg.get("reasoning_effort", "high"))

        last_error: Exception | None = None
        for attempt in range(1, 3):
            if should_stop and should_stop():
                raise DeepSeekInterrupted("generation stopped")
            t0 = time.time()
            try:
                self.log_fn(
                    f"调用 {self.model} 生成文章（第 {attempt} 次，thinking={self.cfg.get('reasoning_effort') if self.cfg.get('thinking', True) else 'off'}）…"
                )
                resp = self.session.post(
                    self.base_url + "/chat/completions",
                    json=payload,
                    timeout=(30, 1800),
                    stream=True,
                )
            except requests.RequestException as exc:
                last_error = exc
                self.log_fn(f"生成请求网络异常：{type(exc).__name__}")
                if attempt < 2:
                    time.sleep(RETRY_DELAYS[0])
                    continue
                raise DeepSeekError(f"调用模型失败：{exc}") from exc

            try:
                elapsed = time.time() - t0
                self.log_fn(f"模型返回 HTTP {resp.status_code}，用时 {elapsed:.1f}s")
                if resp.status_code != 200:
                    err = DeepSeekError(_error_text(resp, "生成文章"), resp.status_code)
                    if _is_transient(resp) and attempt < 2:
                        last_error = err
                        time.sleep(RETRY_DELAYS[0])
                        continue
                    raise err

                content_parts: list[str] = []
                usage: dict = {}
                finish_reason = None
                model = self.model
                self.log_fn("开始接收模型流式输出…")
                for raw in resp.iter_lines(decode_unicode=True):
                    if should_stop and should_stop():
                        raise DeepSeekInterrupted("generation stopped")
                    if not raw:
                        continue
                    line = raw.strip()
                    if not line.startswith("data:"):
                        continue
                    data_text = line[5:].strip()
                    if data_text == "[DONE]":
                        break
                    try:
                        data = json.loads(data_text)
                    except ValueError:
                        continue
                    if data.get("usage"):
                        usage = data.get("usage") or {}
                    if data.get("model"):
                        model = data["model"]
                    for choice in data.get("choices") or []:
                        delta = choice.get("delta") or {}
                        piece = delta.get("content")
                        if piece:
                            content_parts.append(piece)
                        if choice.get("finish_reason"):
                            finish_reason = choice.get("finish_reason")
                if should_stop and should_stop():
                    raise DeepSeekInterrupted("generation stopped")
                content = "".join(content_parts).strip()
                if not content:
                    raise DeepSeekError(
                        f"模型没有返回正文（finish_reason={finish_reason}）"
                    )
                elapsed = time.time() - t0
                self.log_fn(f"模型输出完成，用时 {elapsed:.1f}s，正文 {len(content)} 字符")
                return {
                    "content": content,
                    "reasoning_content": "",
                    "finish_reason": finish_reason,
                    "usage": usage,
                    "model": model,
                    "elapsed_s": round(elapsed, 1),
                }
            except DeepSeekInterrupted:
                raise
            except DeepSeekError:
                raise
            except requests.RequestException as exc:
                last_error = exc
                self.log_fn(f"接收模型输出时网络异常：{type(exc).__name__}")
                if attempt < 2:
                    time.sleep(RETRY_DELAYS[0])
                    continue
                raise DeepSeekError(f"调用模型失败：{exc}") from exc
            except Exception as exc:
                raise DeepSeekError(f"解析模型响应失败：{exc}") from exc
            finally:
                try:
                    resp.close()
                except Exception:
                    pass
        if last_error:
            raise DeepSeekError(f"生成文章失败：{last_error}")
        raise DeepSeekError("生成文章失败")
