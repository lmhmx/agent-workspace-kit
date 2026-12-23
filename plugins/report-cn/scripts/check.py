#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""中文技术报告文档质检工具（report-cn，纯 Python 标准库）。

支持检查 Markdown / LaTeX / Word (.docx) / PowerPoint (.pptx) 文档，
所有参数通过 CLI 显式传入，亦可通过 `--config <json>` 显式加载纯 JSON 规则文件。

用法示例：
    awkit run report-cn check -- --docx docs/out.docx
    awkit run report-cn check -- --md docs/draft.md --prose-style --banned 内部代号A,内部代号B
    awkit run report-cn check -- --config docs/dev/report_check.json --json
"""
from __future__ import annotations

import argparse
import contextlib
import importlib.util
import io
import json
import sys
from pathlib import Path
from typing import Any

try:
    from awkit.plugin_sdk import configure_stdio as _configure_stdio, get_project_root as _sdk_get_root
except ImportError:
    def _configure_stdio() -> None:
        for stream in (sys.stdout, sys.stderr):
            reconf = getattr(stream, "reconfigure", None)
            if callable(reconf):
                try:
                    reconf(encoding="utf-8", errors="replace")
                except Exception:
                    pass

    def _sdk_get_root(explicit: Path | str | None = None, *, script_file: str | Path | None = None) -> Path:
        if explicit is not None and str(explicit).strip():
            return Path(explicit).expanduser().resolve()
        cur = Path.cwd().resolve()
        for cand in (cur, *cur.parents):
            if (cand / ".awkit").is_dir() or (cand / ".git").exists():
                return cand
        return cur


FORMAT_NAMES: tuple[str, ...] = ("markdown", "tex", "docx", "pptx")
_CLI_FILE_ATTR: dict[str, str] = {
    "markdown": "md",
    "tex": "tex",
    "docx": "docx",
    "pptx": "pptx",
}
_FORMAT_FILE_MAP: dict[str, str] = {
    "markdown": "check_markdown.py",
    "tex": "check_tex.py",
    "docx": "check_docx.py",
    "pptx": "check_pptx.py",
}


def _resolve_plugin_dirs(root: Path) -> tuple[Path, Path]:
    script_dir = Path(__file__).resolve().parent
    # 若脚本位于项目单文件覆写目录 .awkit/plugins/report-cn/scripts，回退内置插件目录
    builtin_dir = script_dir.parent
    try:
        from awkit.common import PLUGINS_DIR
        cand = PLUGINS_DIR / "report-cn"
        if cand.is_dir():
            builtin_dir = cand
    except ImportError:
        pass
    override_dir = root / ".awkit" / "plugins" / "report-cn"
    return override_dir, builtin_dir


def _setup_import_paths(root: Path) -> tuple[Path, Path]:
    ov_dir, bi_dir = _resolve_plugin_dirs(root)
    priority_dirs = [
        ov_dir / "checks",
        bi_dir / "checks",
        ov_dir / "scripts",
        bi_dir / "scripts",
    ]
    resolved = [str(d.resolve()) for d in priority_dirs if d.is_dir()]
    resolved_set = set(resolved)
    sys.path[:] = resolved + [p for p in sys.path if p not in resolved_set]
    return ov_dir, bi_dir


def _load_module_from_file(mod_name: str, fp: Path) -> Any:
    spec = importlib.util.spec_from_file_location(mod_name, fp)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"无法创建模块加载器: {fp}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    spec.loader.exec_module(mod)
    return mod


def _resolve_file(ov_dir: Path, bi_dir: Path, rel: str) -> Path | None:
    ov_fp = ov_dir / Path(*rel.split("/"))
    if ov_fp.is_file():
        return ov_fp
    bi_fp = bi_dir / Path(*rel.split("/"))
    if bi_fp.is_file():
        return bi_fp
    return None


def _load_and_validate_config(cfg_path: Path) -> dict[str, Any]:
    if not cfg_path.is_file():
        raise FileNotFoundError(f"规则配置文件不存在: {cfg_path}")
    data = json.loads(cfg_path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError(f"规则配置文件根节点必须是 JSON 对象: {cfg_path}")
    if "files" in data:
        raise ValueError("规则配置文件禁止在顶层设置 'files'，请将待检文件写入 markdown.files / tex.files / docx.files / pptx.files")
    for fmt in FORMAT_NAMES:
        if fmt not in data or data[fmt] is None:
            continue
        sec = data[fmt]
        if not isinstance(sec, dict):
            raise ValueError(f"规则配置 '{fmt}' 必须是 JSON 对象")
        if "files" in sec and sec["files"] is not None:
            files_val = sec["files"]
            if isinstance(files_val, str):
                if not files_val.strip():
                    raise ValueError(f"规则配置 '{fmt}.files' 不能为空字符串")
            elif isinstance(files_val, list):
                if not all(isinstance(x, str) and x.strip() for x in files_val):
                    raise ValueError(f"规则配置 '{fmt}.files' 列表元素必须是非空字符串")
            else:
                raise ValueError(f"规则配置 '{fmt}.files' 必须是字符串或字符串列表")
    return data


def _emit_error(msg: str, as_json: bool) -> int:
    if as_json:
        print(
            json.dumps(
                {
                    "ok": False,
                    "error": msg,
                    "checks": [],
                    "executed": [],
                    "skipped": [],
                    "issues": [msg],
                    "warnings": [],
                    "logs": [],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        print(f"[FAIL] {msg}", file=sys.stderr)
    return 1


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="awkit run report-cn check",
        description="检查中文技术报告文档（Markdown / LaTeX / Word / PowerPoint）",
    )
    ap.add_argument("--dest", type=Path, default=None, help="目标项目根目录（默认自动向上定位 .awkit 项目根或当前目录）")
    ap.add_argument("--config", type=Path, default=None, help="可选：显式指定 JSON 规则配置文件路径")
    ap.add_argument("--md", type=Path, action="append", default=[], help="待检查的 Markdown 文件（可重复）")
    ap.add_argument("--tex", type=Path, action="append", default=[], help="待检查的 LaTeX 主文件（可重复）")
    ap.add_argument("--docx", type=Path, action="append", default=[], help="待检查的 Word (.docx) 文件（可重复）")
    ap.add_argument("--pptx", type=Path, action="append", default=[], help="待检查的 PowerPoint (.pptx) 文件（可重复）")
    ap.add_argument("--banned", action="append", default=[], help="额外项目禁用词（可重复或逗号分隔，硬拦截）")
    ap.add_argument("--prose-style", action="store_true", help="开启可选文风节奏告警（超长段/括号堆砌）")
    ap.add_argument("--check-freshness", action="store_true", help="开启 results/ 时间戳滞后复核提醒")
    ap.add_argument("--forbid-dollar", action="store_true", help="将 LaTeX 裸美元符 $ 升级为硬拦截")
    ap.add_argument("--ai-terms-level", choices=("warn", "error"), default=None, help="高频 AI 嫌疑词告警级别（覆盖配置）")
    ap.add_argument("--min-font-pt", type=float, default=None, help="PPTX 最小字号阈值（默认 10.0pt）")
    ap.add_argument("--only", action="append", default=[], help="仅运行指定格式检查器（markdown/tex/docx/pptx）")
    ap.add_argument("--skip", action="append", default=[], help="跳过指定格式检查器")
    ap.add_argument("--json", action="store_true", help="以结构化 JSON 输出检查结果")
    return ap


def main(argv: list[str] | None = None) -> int:
    _configure_stdio()
    args = build_parser().parse_args(argv)
    root = _sdk_get_root(args.dest, script_file=__file__)

    cfg: dict[str, Any] = {}
    if args.config is not None:
        cfg_path = args.config if args.config.is_absolute() else (root / args.config)
        if not cfg_path.is_file() and (Path.cwd() / args.config).is_file():
            cfg_path = (Path.cwd() / args.config).resolve()
        try:
            cfg = _load_and_validate_config(cfg_path)
        except (FileNotFoundError, ValueError, json.JSONDecodeError, OSError) as exc:
            return _emit_error(str(exc), args.json)

    only_set = {x.strip().lower() for item in args.only for x in item.split(",") if x.strip()}
    skip_set = {x.strip().lower() for item in args.skip for x in item.split(",") if x.strip()}
    unknown_only = sorted(only_set - set(FORMAT_NAMES))
    if unknown_only:
        return _emit_error(f"--only 包含未知格式检查器: {unknown_only}（可选: {list(FORMAT_NAMES)}）", args.json)

    to_run: list[str] = []
    if only_set:
        to_run = [fmt for fmt in FORMAT_NAMES if fmt in only_set and fmt not in skip_set]
    else:
        for fmt in FORMAT_NAMES:
            if fmt in skip_set:
                continue
            cli_files = getattr(args, _CLI_FILE_ATTR[fmt], [])
            sec = cfg.get(fmt)
            has_cfg_files = isinstance(sec, dict) and bool(sec.get("files"))
            if cli_files or has_cfg_files:
                to_run.append(fmt)

    if not to_run:
        return _emit_error("未指定任何待检文档（请传入 --md/--tex/--docx/--pptx，或在 --config JSON 中配置对应格式的 files）", args.json)

    ov_dir, bi_dir = _setup_import_paths(root)
    doc_common_fp = _resolve_file(ov_dir, bi_dir, "checks/_doc_common.py")
    if doc_common_fp is None:
        return _emit_error("缺少 checks/_doc_common.py 模块", args.json)
    try:
        doc_common = _load_module_from_file("_doc_common", doc_common_fp)
    except Exception as exc:
        return _emit_error(f"加载 _doc_common.py 失败 ({type(exc).__name__}): {exc}", args.json)

    ctx = doc_common.CheckContext(root=root, config=cfg, args=args)
    all_issues: list[str] = []
    all_warnings: list[str] = []
    captured_logs: list[str] = []

    for fmt in to_run:
        mod_fp = _resolve_file(ov_dir, bi_dir, f"checks/{_FORMAT_FILE_MAP[fmt]}")
        if mod_fp is None:
            all_issues.append(f"[{fmt}] 缺少检查模块: checks/{_FORMAT_FILE_MAP[fmt]}")
            continue
        try:
            mod = _load_module_from_file(f"_report_cn_check_{fmt}", mod_fp)
        except Exception as exc:
            all_issues.append(f"[{fmt}] 检查模块加载失败 ({type(exc).__name__}): {exc}")
            continue
        if args.json:
            buf = io.StringIO()
            try:
                with contextlib.redirect_stdout(buf):
                    iss, warn = mod.run(ctx)
            except Exception as exc:
                iss = [f"[{fmt}] 检查模块运行异常 ({type(exc).__name__}): {exc}"]
                warn = []
            out_txt = buf.getvalue().strip()
            if out_txt:
                captured_logs.extend(out_txt.splitlines())
        else:
            try:
                iss, warn = mod.run(ctx)
            except Exception as exc:
                iss = [f"[{fmt}] 检查模块运行异常 ({type(exc).__name__}): {exc}"]
                warn = []
        all_issues.extend(iss)
        all_warnings.extend(warn)

    skipped_names = {item["check"] for item in ctx.skipped}
    executed = [fmt for fmt in to_run if fmt not in skipped_names]
    if not executed and not all_issues:
        all_issues.append("未实际执行任何文档检查（请检查 --md/--tex/--docx/--pptx 或 --config 中对应格式的 files）")

    if args.json:
        payload: dict[str, Any] = {
            "ok": not all_issues,
            "checks": to_run,
            "executed": executed,
            "skipped": ctx.skipped,
            "issues": all_issues,
            "warnings": all_warnings,
            "logs": captured_logs,
        }
        if all_issues:
            payload["error"] = "; ".join(all_issues)
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 1 if all_issues else 0

    if all_warnings:
        print("\n[WARN] 提示性核查项（不阻断门禁）:")
        for item in all_warnings:
            print("  -", item)

    if all_issues:
        print("\n[FAIL] 发现以下问题:")
        for item in all_issues:
            print("  -", item)
        return 1

    print(f"\n[OK] 全部已执行文档检查通过（执行={len(executed)}, 跳过={len(ctx.skipped)}）。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
