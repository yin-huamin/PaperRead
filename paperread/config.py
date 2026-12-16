from __future__ import annotations

import json
import os
import shutil
from copy import deepcopy
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
RUNS_DIR = DATA_DIR / "runs"
BACKUPS_DIR = DATA_DIR / "prompt_backups"
PROMPT_FILE = ROOT / "prompt.txt"
PROMPT_ORIGINAL_FILE = DATA_DIR / "prompt.original.txt"
TECH_CONTRACT_FILE = ROOT / "technical_contract.md"
CONFIG_FILE = ROOT / "config.json"

DEFAULTS = {
    "author": "Ethan",
    "account_name": "MetagenomeBioin",
    "model": "deepseek-flash",
    "base_url": "https://api.deepseek.com",
    "thinking": True,
    "reasoning_effort": "high",
    "max_tokens": 32768,
    "file_expires_seconds": 86400,
    "figure_dpi": 200,
    "cover_ratio": 2.35,
    "cover_source_figure": 1,
    "clipboard_image_max_width": 1080,
    "disclaimer": (
        "本内容由AI根据提供的科研论文文本自动总结生成。AI致力于提供准确、客观的学术摘要，"
        "但可能存在理解偏差或细节遗漏。建议在引用或进行深入研究时，参考原始论文以获取最准确的信息。"
        "点击原文链接阅读论文。"
    ),
}

ALLOWED_CONFIG_KEYS = set(DEFAULTS) | {"cover_source_figure"}


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def ensure_dirs() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    BACKUPS_DIR.mkdir(parents=True, exist_ok=True)


def read_dotenv(path: Path | None = None) -> dict[str, str]:
    """Read simple KEY=VALUE lines from .env (no interpolation)."""
    path = path or (ROOT / ".env")
    values: dict[str, str] = {}
    if not path.exists():
        return values
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError:
        return values
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        values[key] = value
    return values


def get_api_key() -> str:
    dotenv = read_dotenv()
    for key in ("DEEPSEEK_API_KEY",):
        val = os.environ.get(key) or dotenv.get(key)
        if val and val.strip():
            return val.strip()
    return ""


def load_config() -> dict:
    """Defaults < config.json < environment overrides (for a few fields)."""
    cfg = deepcopy(DEFAULTS)
    if CONFIG_FILE.exists():
        try:
            user_cfg = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
            if isinstance(user_cfg, dict):
                for k, v in user_cfg.items():
                    if k in ALLOWED_CONFIG_KEYS:
                        cfg[k] = v
        except (OSError, ValueError):
            pass
    dotenv = read_dotenv()
    if os.environ.get("DEEPSEEK_BASE_URL"):
        cfg["base_url"] = os.environ["DEEPSEEK_BASE_URL"]
    elif dotenv.get("DEEPSEEK_BASE_URL"):
        cfg["base_url"] = dotenv["DEEPSEEK_BASE_URL"]
    if os.environ.get("DEEPSEEK_MODEL"):
        cfg["model"] = os.environ["DEEPSEEK_MODEL"]
    elif dotenv.get("DEEPSEEK_MODEL"):
        cfg["model"] = dotenv["DEEPSEEK_MODEL"]
    cfg["base_url"] = str(cfg["base_url"]).rstrip("/")
    return cfg


def save_config(patch: dict) -> dict:
    cfg = load_config()
    for k, v in patch.items():
        if k in ALLOWED_CONFIG_KEYS:
            cfg[k] = v
    # basic validation / coercion
    cfg["thinking"] = bool(cfg.get("thinking", True))
    if cfg.get("reasoning_effort") not in ("low", "high", "max"):
        cfg["reasoning_effort"] = "high"
    try:
        cfg["max_tokens"] = int(cfg.get("max_tokens", 32768))
    except (TypeError, ValueError):
        cfg["max_tokens"] = 32768
    try:
        ratio = float(cfg.get("cover_ratio", 2.35))
        cfg["cover_ratio"] = ratio if 1.0 < ratio < 4.0 else 2.35
    except (TypeError, ValueError):
        cfg["cover_ratio"] = 2.35
    for k in ("author", "account_name", "model", "base_url", "reasoning_effort"):
        cfg[k] = str(cfg.get(k, DEFAULTS[k])).strip() or DEFAULTS[k]
    CONFIG_FILE.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    return cfg


def get_prompt_text() -> str:
    if not PROMPT_FILE.exists():
        raise FileNotFoundError(f"找不到 prompt.txt：{PROMPT_FILE}")
    return PROMPT_FILE.read_text(encoding="utf-8")


def get_tech_contract() -> str:
    if not TECH_CONTRACT_FILE.exists():
        raise FileNotFoundError(f"找不到技术格式约定文件：{TECH_CONTRACT_FILE}")
    return TECH_CONTRACT_FILE.read_text(encoding="utf-8")


def _snapshot_original_prompt() -> None:
    ensure_dirs()
    if not PROMPT_ORIGINAL_FILE.exists() and PROMPT_FILE.exists():
        shutil.copyfile(PROMPT_FILE, PROMPT_ORIGINAL_FILE)


def save_prompt_text(text: str) -> None:
    ensure_dirs()
    _snapshot_original_prompt()
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    target = BACKUPS_DIR / f"prompt-{stamp}.txt"
    if PROMPT_FILE.exists():
        shutil.copyfile(PROMPT_FILE, target)
    PROMPT_FILE.write_text(text, encoding="utf-8")


def restore_original_prompt() -> str:
    ensure_dirs()
    _snapshot_original_prompt()
    if not PROMPT_ORIGINAL_FILE.exists():
        raise FileNotFoundError("没有可恢复的初始 prompt 备份")
    text = PROMPT_ORIGINAL_FILE.read_text(encoding="utf-8")
    save_prompt_text(text)
    return text


def public_config() -> dict:
    cfg = load_config()
    cfg = dict(cfg)
    cfg["api_key_configured"] = bool(get_api_key())
    return cfg
