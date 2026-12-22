#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""极简治理检查（L2）：仅校验 .gitignore 密钥兜底与核心文档相对路径断链，不检查排版格式、字数或哈希。"""
from __future__ import annotations

import os
import re
from pathlib import Path

from awkit.lint_checks import LintContext

NAME = "governance"
DESCRIPTION = "检查 .gitignore 敏感密钥兜底忽略规则与核心文档相对链接断链"

_LINK_RE = re.compile(r"\[[^\]]+\]\(([^)#\s]+)(?:#[^)]*)?\)")


def _exists_case_sensitive(base_dir: Path, rel_link: str) -> bool:
    norm = rel_link.replace("\\", "/")
    if norm.startswith("/"):
        return False
    cur = base_dir.resolve()
    for part in (p for p in norm.split("/") if p and p != "."):
        if part == "..":
            cur = cur.parent
            continue
        if not cur.is_dir():
            return False
        try:
            entries = os.listdir(cur)
        except OSError:
            return False
        if part not in entries:
            return False
        cur = cur / part
    return cur.exists()


def _check_gitignore(root: Path) -> list[str]:
    gi = root / ".gitignore"
    if not gi.is_file():
        return ["缺少 .gitignore（须包含 .env / *.pem / *.key 等敏感密钥兜底忽略规则）"]
    lines = {
        l.strip()
        for l in gi.read_text(encoding="utf-8-sig").splitlines()
        if l.strip() and not l.strip().startswith("#")
    }
    missing: list[str] = []
    if not any(p in lines for p in (".env", ".env*", ".env.*", "*.env")):
        missing.append(".env")
    for pat in ("*.pem", "*.key"):
        if pat not in lines:
            missing.append(pat)
    return [f".gitignore 缺少敏感密钥兜底忽略规则: {missing}"] if missing else []


def _check_doc_links(root: Path) -> list[str]:
    md_files: list[Path] = [root / "README.md", root / "AGENTS.md"]
    for folder in (root / "docs" / "dev", root / "docs" / "dev" / "tasks"):
        if folder.is_dir():
            md_files.extend(sorted(folder.glob("*.md")))
    broken: list[str] = []
    for fp in md_files:
        if not fp.is_file():
            continue
        raw = fp.read_text(encoding="utf-8-sig", errors="replace")
        cleaned = re.sub(r"`[^`\n]+`", "", re.sub(r"```[\s\S]*?```", "", raw))
        for m in _LINK_RE.finditer(cleaned):
            rel = m.group(1).strip()
            if not rel or rel.startswith(("http://", "https://", "mailto:", "#")) or "<" in rel:
                continue
            if not _exists_case_sensitive(fp.parent, rel):
                broken.append(f"{fp.relative_to(root).as_posix()} -> {rel}")
    return [f"核心文档相对链接断链 {len(broken)} 处: {broken[:5]}"] if broken else []


def run(ctx: LintContext) -> tuple[list[str], list[str]]:
    issues = _check_gitignore(ctx.root) + _check_doc_links(ctx.root)
    return issues, []
