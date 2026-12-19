#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Markdown 技术文档质量检查模块。"""
from __future__ import annotations

import argparse
import importlib.util
import re
import sys
from pathlib import Path

from awkit.lint_checks import LintContext


def _load_doc_common():
    common_path = Path(__file__).resolve().parent / "_doc_common.py"
    mod_name = "_report_cn_doc_common"
    existing = sys.modules.get(mod_name)
    if existing is not None and getattr(existing, "__file__", None) == str(common_path):
        return existing
    spec = importlib.util.spec_from_file_location(mod_name, common_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"无法加载插件共享模块: {common_path}")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    spec.loader.exec_module(mod)
    return mod


_doc_common = _load_doc_common()
ISOLATED_YANJIU_RE = _doc_common.ISOLATED_YANJIU_RE
LONG_CN_PAREN_RE = _doc_common.LONG_CN_PAREN_RE
SCI_NOTATION_RE = _doc_common.SCI_NOTATION_RE
check_deliverable_freshness = _doc_common.check_deliverable_freshness
check_terms_in_units = _doc_common.check_terms_in_units
cjk_char_len = _doc_common.cjk_char_len
register_shared_args = _doc_common.register_shared_args
resolve_cli_path = _doc_common.resolve_cli_path

_INLINE_CODE_RE = re.compile(r"(?<!`)(`+)(?!`)(.+?)(?<!`)\1(?!`)")
_MD_NON_PROSE_RE = re.compile(
    r"^(?:[#>|]|[-*+]\s+|\d+\.\s+|(?:(?:-\s*){3,}|(?:\*\s*){3,}|(?:_\s*){3,})$)"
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
    md_files = [resolve_cli_path(ctx.root, p) for p in getattr(ctx.args, "md", [])]
    if not md_files:
        md_files = ctx.targets(NAME)
    if not md_files:
        reason = "未指定 --md 且未配置 .awkit/config.json targets.markdown"
        ctx.mark_skipped(NAME, reason)
        print(f"[SKIP] {NAME}: {reason}")
        return issues, warnings

    for md_path in md_files:
        if not md_path.is_file():
            issues.append(f"Markdown 文件不存在: {md_path}")
            continue

        lines = md_path.read_text(encoding="utf-8-sig", errors="replace").splitlines()
        fence_char = ""
        fence_len = 0
        active_lines: list[tuple[int, str]] = []
        for idx, line in enumerate(lines, 1):
            stripped = line.lstrip()
            m_fence = re.match(r"^(`{3,}|~{3,})", stripped)
            if m_fence:
                tok = m_fence.group(1)
                info = stripped[len(tok):]
                if not fence_char:
                    if not (tok[0] == "`" and "`" in info):
                        fence_char, fence_len = tok[0], len(tok)
                        continue
                elif tok[0] == fence_char and len(tok) >= fence_len and info.strip() == "":
                    fence_char, fence_len = "", 0
                    continue
            if not fence_char:
                active_lines.append((idx, _INLINE_CODE_RE.sub("", line)))

        units = [(f"L{i}", l) for i, l in active_lines]
        t_iss, t_warn = check_terms_in_units(f"[MD:{md_path.name}]", units, ctx, check_name=NAME)
        issues.extend(t_iss)
        warnings.extend(t_warn)
        warnings.extend(check_deliverable_freshness(md_path, ctx, prefix=f"[MD:{md_path.name}]", check_name=NAME))

        sci_hits = [i for i, l in active_lines if SCI_NOTATION_RE.search(l)]
        if sci_hits:
            issues.append(f"[MD:{md_path.name}] 代码式科学计数法出现于 L{sci_hits[:5]}")

        zwsp_hits = [i for i, l in active_lines if "\u200b" in l]
        if zwsp_hits:
            issues.append(f"[MD:{md_path.name}] 含零宽空格 U+200B 出现于 L{zwsp_hits[:5]}")

        prose_blocks: list[tuple[int, str]] = []
        cur_start: int | None = None
        cur_parts: list[str] = []
        prev_ln = 0
        for ln, l in active_lines:
            s = l.strip()
            is_non_prose = not s or bool(_MD_NON_PROSE_RE.match(s))
            if is_non_prose or (cur_start is not None and ln != prev_ln + 1):
                if cur_start is not None:
                    prose_blocks.append((cur_start, "".join(cur_parts)))
                    cur_start, cur_parts = None, []
                if is_non_prose:
                    prev_ln = ln
                    continue
            if cur_start is None:
                cur_start = ln
            cur_parts.append(s)
            prev_ln = ln
        if cur_start is not None:
            prose_blocks.append((cur_start, "".join(cur_parts)))

        long_paras = [ln for ln, blk in prose_blocks if cjk_char_len(blk) > 350]
        if long_paras:
            warnings.append(f"[MD:{md_path.name}] 超长自然段（>350字）共 {len(long_paras)} 段（L{long_paras[:5]}）")

        paren_chains = [ln for ln, blk in prose_blocks if blk.count("（") >= 4]
        if paren_chains:
            warnings.append(f"[MD:{md_path.name}] 中文括号串烧（单段≥4对）共 {len(paren_chains)} 段（L{paren_chains[:5]}）")

        long_parens = [i for i, l in active_lines if LONG_CN_PAREN_RE.search(l)]
        if long_parens:
            warnings.append(f"[MD:{md_path.name}] 超长中文括号（≥25字）共 {len(long_parens)} 行（L{long_parens[:5]}）")

        isolated = [i for i, l in active_lines if ISOLATED_YANJIU_RE.search(l)]
        if isolated:
            warnings.append(f"[MD:{md_path.name}] 疑似孤立“研究”主语残痕共 {len(isolated)} 行（L{isolated[:5]}）")

        print(f"[MD] {md_path.name}: 扫描正文行数={len(active_lines)}")
    return issues, warnings
