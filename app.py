#!/usr/bin/env python3
"""PaperRead entry point.

    python app.py                 # 启动本地网页工作台（默认）
    python app.py serve           # 同上，可加 --port 8765 --no-browser
    python app.py run a.pdf ...   # 命令行批量生成，结果写入 data/runs/
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from paperread import __version__, config  # noqa: E402
from paperread.pipeline import JobManager  # noqa: E402
from paperread.web import serve  # noqa: E402


def _ensure_output_streams() -> None:
    """pythonw.exe has no console: send print()/tracebacks to data/app.log."""
    if sys.stdout is not None and sys.stderr is not None:
        return
    try:
        config.ensure_dirs()
        log = open(config.DATA_DIR / "app.log", "a", encoding="utf-8", buffering=1)
        if sys.stdout is None:
            sys.stdout = log
        if sys.stderr is None:
            sys.stderr = log
    except Exception:
        pass


def _cmd_serve(args) -> int:
    config.ensure_dirs()
    _ensure_output_streams()
    manager = JobManager(max_workers=2)
    serve(manager=manager, host=args.host, port=args.port, open_browser=not args.no_browser)
    return 0


def _cmd_run(args) -> int:
    config.ensure_dirs()
    manager = JobManager(max_workers=1, print_logs=not args.quiet)
    failures = 0
    for pdf in args.files:
        path = Path(pdf).expanduser()
        if not path.is_file():
            print(f"[跳过] 找不到文件：{path}", file=sys.stderr)
            failures += 1
            continue
        try:
            job = manager.create_run_from_path(path, submit=False)
        except Exception as exc:
            print(f"[失败] {path.name}: {exc}", file=sys.stderr)
            failures += 1
            continue
        result = manager.run_sync(job["id"])
        run_dir = config.RUNS_DIR / job["id"]
        if result.get("status") == "done":
            print(f"\n[完成] {path.name}")
            print(f"  标题：{result.get('title')}")
            print(f"  文稿：{run_dir / 'article.md'}")
            print(f"  图片：{run_dir / 'figures'}")
            print(f"  封面：{run_dir / 'cover.jpg'}\n")
        else:
            print(f"\n[失败] {path.name}: {result.get('error')}\n", file=sys.stderr)
            failures += 1
    return 1 if failures else 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="paperread",
        description="把科研论文 PDF 变成微信公众号推文（本地工作台 + DeepSeek deepseek-flash）",
    )
    parser.add_argument("--version", action="version", version=f"PaperRead {__version__}")
    sub = parser.add_subparsers(dest="cmd")

    p_serve = sub.add_parser("serve", help="启动本地网页工作台（默认命令）")
    p_serve.add_argument("--host", default="127.0.0.1")
    p_serve.add_argument("--port", type=int, default=8765)
    p_serve.add_argument("--no-browser", action="store_true")
    p_serve.set_defaults(func=_cmd_serve)

    p_run = sub.add_parser("run", help="命令行方式生成一或多篇论文推文")
    p_run.add_argument("files", nargs="+", help="一个或多个 PDF 路径")
    p_run.add_argument("--quiet", action="store_true", help="不打印逐步日志")
    p_run.set_defaults(func=_cmd_run)
    return parser


def main(argv=None) -> int:
    _ensure_output_streams()
    parser = build_parser()
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and not argv[0].startswith("-") and argv[0] not in ("serve", "run"):
        # Friendly default: `python app.py a.pdf` behaves like `run a.pdf`
        argv = ["run"] + argv
    args = parser.parse_args(argv)
    if not getattr(args, "cmd", None):
        args = parser.parse_args(["serve"])
    return args.func(args)


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
        sys.stderr.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    except Exception:
        pass
    raise SystemExit(main())
