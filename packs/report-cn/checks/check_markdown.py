#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Markdown 技术文档质量检查模块。"""
from __future__ import annotations

import argparse
import re
from pathlib import Path

from lint_checks import LintContext, resolve_path
from lint_checks._doc_common import (
    ISOLATED_YANJIU_RE,
    LONG_CN_PAREN_RE,
    SCI_NOTATION_RE,
    check_terms_in_units,
    cjk_char_len,
    register_shared_args,
)

NAME = "markdown"
DESCRIPTION = "检查 Markdown 正文禁用词、科学计数法、零宽空格与段落节奏"
CLI_TRIGGERS = ("md",)


def register_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--md", type=Path, action="append", default=[], help="待检查的 Markdown 文件")
    register_shared_args(parser)


def run(ctx: LintContext) -> tuple[list[str], list[str]]:
    issues: list[str] = []
    warnings: list[str] = []
    md_files = [resolve_path(ctx.root, p) for p in getattr(ctx.args, "md", [])]
    if not md_files:
        md_files = ctx.targets(NAME)
    if not md_files:
        reason = "未指定 --md 且未配置 lint_config.json targets.markdown"
        ctx.mark_skipped(NAME, reason)
        print(f"[SKIP] {NAME}: {reason}")
        return issues, warnings

    for md_path in md_files:
        if not md_path.is_file():
            issues.append(f"Markdown 文件不存在: {md_path}")
            continue

        lines = md_path.read_text(encoding="utf-8").splitlines()
        in_code = False
        active_lines: list[tuple[int, str]] = []
        for idx, line in enumerate(lines, 1):
            if line.strip().startswith("```"):
                in_code = not in_code
                continue
            if not in_code:
                active_lines.append((idx, re.sub(r"`[^`\n]+`", "", line)))

        units = [(f"L{i}", l) for i, l in active_lines]
        t_iss, t_warn = check_terms_in_units(f"[MD:{md_path.name}]", units, ctx)
        issues.extend(t_iss)
        warnings.extend(t_warn)

        sci_hits = [i for i, l in active_lines if SCI_NOTATION_RE.search(l)]
        if sci_hits:
            issues.append(f"[MD:{md_path.name}] 代码式科学计数法出现于 L{sci_hits[:5]}")

        zwsp_hits = [i for i, l in active_lines if "\u200b" in l]
        if zwsp_hits:
            issues.append(f"[MD:{md_path.name}] 含零宽空格 U+200B 出现于 L{zwsp_hits[:5]}")

        long_paras = [
            i for i, l in active_lines
            if l.strip() and not l.lstrip().startswith(("#", "|", "-", "*", ">")) and cjk_char_len(l) > 350
        ]
        if long_paras:
            warnings.append(f"[MD:{md_path.name}] 超长自然段（>350字）共 {len(long_paras)} 行（L{long_paras[:5]}）")

        paren_chains = [i for i, l in active_lines if not l.lstrip().startswith("|") and l.count("（") >= 4]
        if paren_chains:
            warnings.append(f"[MD:{md_path.name}] 中文括号串烧（单段≥4对）共 {len(paren_chains)} 行（L{paren_chains[:5]}）")

        long_parens = [i for i, l in active_lines if LONG_CN_PAREN_RE.search(l)]
        if long_parens:
            warnings.append(f"[MD:{md_path.name}] 超长中文括号（≥25字）共 {len(long_parens)} 行（L{long_parens[:5]}）")

        isolated = [i for i, l in active_lines if ISOLATED_YANJIU_RE.search(l)]
        if isolated:
            warnings.append(f"[MD:{md_path.name}] 疑似孤立“研究”主语残痕共 {len(isolated)} 行（L{isolated[:5]}）")

        print(f"[MD] {md_path.name}: 扫描正文行数={len(active_lines)}")
    return issues, warnings
