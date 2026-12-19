#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""文档类质检模块共享常量、参数注册与禁用词加载工具。"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import TYPE_CHECKING

try:
    from awkit.lint_checks import resolve_path
except ImportError:
    def resolve_path(root: Path, path: Path) -> Path:
        return path if path.is_absolute() else (root / path)

if TYPE_CHECKING:
    from awkit.lint_checks import LintContext

_DEFAULT_AI_TERMS: list[str] = [
    "筑底", "护航", "兜底", "托底", "第一梯队", "前三强", "短板",
    "高度吻合", "完全一致", "充分证明", "坚实基础", "赋能", "抓手",
    "本研究", "补充试验", "早期针对", "原最优解", "联合实测",
]


def load_general_terms(root: Path | None = None) -> list[str]:
    terms_path = Path(__file__).resolve().parent / "terms" / "general.json"
    if root is not None:
        override = root / ".awkit" / "plugins" / "report-cn" / "checks" / "terms" / "general.json"
        if override.is_file():
            terms_path = override
    if not terms_path.is_file():
        return list(_DEFAULT_AI_TERMS)
    try:
        data = json.loads(terms_path.read_text(encoding="utf-8-sig"))
        terms: list[str] = []
        for group in data.get("categories", {}).values():
            terms.extend(str(x).strip() for x in group if str(x).strip())
        terms.extend(str(x).strip() for x in data.get("terms", []) if str(x).strip())
        return list(dict.fromkeys(terms)) or list(_DEFAULT_AI_TERMS)
    except Exception:
        return list(_DEFAULT_AI_TERMS)


AI_BANNED_TERMS: list[str] = load_general_terms()
PROJECT_BANNED_TERMS: list[str] = []

SCI_NOTATION_RE = re.compile(r"(?<![A-Za-z0-9_\\])\d+(?:\.\d+)?[eE][+-]?\d+(?![A-Za-z0-9_])")
ISOLATED_YANJIU_RE = re.compile(r"[，。；]研究(?:通过|固定|采用|同步|将|对)")
LONG_CN_PAREN_RE = re.compile(r"（[^（）]{25,}）")


def register_shared_args(parser: argparse.ArgumentParser) -> None:
    """为文档类质检插件安全注册共享的 --extra-banned 参数（避免多模块重复注册冲突）。"""
    if not any("--extra-banned" in act.option_strings for act in parser._actions):
        parser.add_argument("--extra-banned", type=Path, help="可选：额外禁用词文件（.txt 或 .json）")


def resolve_cli_path(root: Path, raw: Path | str) -> Path:
    """解析 CLI 传入的路径：优先相对 root，若不存在且相对 CWD 存在则回退至 CWD。"""
    p = raw if isinstance(raw, Path) else Path(raw)
    if p.is_absolute():
        return p
    cand = resolve_path(root, p)
    if cand.exists():
        return cand
    cwd_cand = (Path.cwd() / p).resolve()
    if cwd_cand.exists():
        return cwd_cand
    return cand


def cjk_char_len(text: str) -> int:
    return len(re.sub(r"\s+", "", text))


def load_extra_banned(path: Path | None) -> list[str]:
    if path is None:
        return []
    if not path.is_file():
        raise FileNotFoundError(f"额外禁用词文件不存在: {path}")
    text = path.read_text(encoding="utf-8-sig").strip()
    if not text:
        return []
    if path.suffix.lower() == ".json":
        data = json.loads(text)
        if not isinstance(data, list):
            raise ValueError("--extra-banned JSON 文件必须为字符串数组")
        return [str(x).strip() for x in data if str(x).strip()]
    return [
        line.strip()
        for line in text.splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]


def make_snippet(text: str, term: str, radius: int = 18) -> str:
    clean = re.sub(r"\s+", " ", text).strip()
    idx = clean.find(term)
    if idx < 0:
        return clean[:40]
    start = max(0, idx - radius)
    end = min(len(clean), idx + len(term) + radius)
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(clean) else ""
    return f"{prefix}{clean[start:idx]}【{term}】{clean[idx + len(term):end]}{suffix}"


def _scan_units(units: list[tuple[str, str]], term: str, max_samples: int) -> tuple[int, list[tuple[str, str]]]:
    total = 0
    samples: list[tuple[str, str]] = []
    for loc, text in units:
        cnt = text.count(term)
        if cnt <= 0:
            continue
        total += cnt
        if len(samples) < max_samples:
            samples.append((loc, make_snippet(text, term)))
    return total, samples


def check_terms_in_units(
    prefix: str,
    units: list[tuple[str, str]],
    ctx: LintContext,
    max_samples: int = 5,
    check_name: str | None = None,
) -> tuple[list[str], list[str]]:
    issues: list[str] = []
    warnings: list[str] = []
    opts = ctx.options(check_name)
    ai_terms_level = str(opts.get("ai_terms_level", "warn")).lower()
    default_max = int(opts.get("ai_terms_max_count", 2))
    term_max_counts = {str(k): int(v) for k, v in opts.get("term_max_counts", {}).items()}
    allowed = {str(x).strip() for x in opts.get("allowed_terms", []) if str(x).strip()}
    cfg_banned = [str(x).strip() for x in opts.get("banned_terms", []) if str(x).strip()]
    raw_extra = getattr(ctx.args, "extra_banned", None)
    extra_path = resolve_cli_path(ctx.root, raw_extra) if raw_extra else None
    cli_banned = load_extra_banned(extra_path) if extra_path else []
    cfg_extra_file = opts.get("extra_banned_file")
    file_banned: list[str] = []
    if isinstance(cfg_extra_file, str) and cfg_extra_file.strip():
        fp = resolve_cli_path(ctx.root, cfg_extra_file.strip())
        if fp.is_file():
            file_banned = load_extra_banned(fp)

    base_ai_terms = load_general_terms(ctx.root)
    hard_banned = [t for t in dict.fromkeys(PROJECT_BANNED_TERMS + cfg_banned + file_banned + cli_banned) if t not in allowed]
    soft_terms = [
        t
        for t in dict.fromkeys(list(base_ai_terms) + list(term_max_counts.keys()))
        if t not in allowed and t not in hard_banned
    ]

    for term in hard_banned:
        total, samples = _scan_units(units, term, max_samples)
        if total > 0:
            lines = [f"{prefix} 项目禁用词 [{term}] 共出现 {total} 次（硬拦截）:"]
            lines.extend(f"        {loc}: {snip}" for loc, snip in samples)
            issues.append("\n".join(lines))

    for term in soft_terms:
        limit = term_max_counts.get(term, default_max)
        total, samples = _scan_units(units, term, max_samples)
        if total > limit:
            lines = [f"{prefix} 高频 AI 嫌疑词 [{term}] 共出现 {total} 次（上限 {limit}，请结合上下文复核）:"]
            lines.extend(f"        {loc}: {snip}" for loc, snip in samples)
            msg = "\n".join(lines)
            if ai_terms_level == "error":
                issues.append(msg)
            else:
                warnings.append(msg)

    return issues, warnings
