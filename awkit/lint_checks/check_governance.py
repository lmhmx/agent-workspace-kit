#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""极简治理检查（L2）：校验 .gitignore 密钥兜底、核心文档相对路径断链，以及 reference/ 只读与 releases/ 只增不改保护。"""
from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

from awkit.lint_checks import LintContext
from awkit.plugin_sync import check_plugins_sync_status

NAME = "governance"
DESCRIPTION = "检查 .gitignore 敏感密钥兜底、核心文档断链及 reference/releases 只读冻结保护"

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
    md_files: list[Path] = []
    seen: set[Path] = set()
    for cand in (root / "README.md", root / "AGENTS.md"):
        if cand not in seen:
            seen.add(cand)
            md_files.append(cand)
    docs_dir = root / "docs"
    if docs_dir.is_dir():
        for fp in sorted(docs_dir.rglob("*.md")):
            rel_parts = fp.relative_to(docs_dir).parts
            if any(part.startswith(".") for part in rel_parts):
                continue
            if fp not in seen:
                seen.add(fp)
                md_files.append(fp)
    broken: list[str] = []
    for fp in md_files:
        if not fp.is_file():
            continue
        raw = fp.read_text(encoding="utf-8-sig", errors="replace")
        cleaned = re.sub(r"<!--[\s\S]*?-->", "", raw)
        cleaned = re.sub(r"`[^`\n]+`", "", re.sub(r"```[\s\S]*?```", "", cleaned))
        for m in _LINK_RE.finditer(cleaned):
            rel = m.group(1).strip()
            if (
                not rel
                or rel.startswith(("http://", "https://", "mailto:", "tel:", "file:", "data:", "#"))
                or "<" in rel
            ):
                continue
            if not _exists_case_sensitive(fp.parent, rel):
                broken.append(f"{fp.relative_to(root).as_posix()} -> {rel}")
    return [f"核心文档相对链接断链 {len(broken)} 处: {broken[:5]}"] if broken else []


def _parse_porcelain_entry(line: str) -> tuple[str, str, list[str]]:
    x = line[0]
    y = line[1]
    raw = line[3:].strip()
    parts = [p.strip() for p in raw.split(" -> ")] if " -> " in raw else [raw]
    cleaned: list[str] = []
    for p in parts:
        if len(p) >= 2 and p.startswith('"') and p.endswith('"'):
            p = p[1:-1]
        norm = p.replace("\\", "/")
        if norm:
            cleaned.append(norm)
    return x, y, cleaned


def _check_protected_dirs(root: Path) -> tuple[list[str], list[str]]:
    if not (root / "reference").exists() and not (root / "releases").exists():
        return [], []
    try:
        res = subprocess.run(
            ["git", "-c", "core.quotepath=false", "status", "--porcelain", "-uall", "--", "reference", "releases"],
            cwd=str(root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except OSError:
        return [], []
    if res.returncode != 0:
        return [], []

    ref_bad: list[str] = []
    ref_new: list[str] = []
    rel_bad: list[str] = []
    for line in res.stdout.splitlines():
        if len(line) < 4:
            continue
        x, y, rels = _parse_porcelain_entry(line)
        xy = f"{x}{y}"
        is_modified = (x in "MDRTU") or (y in "MDRTU")
        is_new = xy == "??" or x == "A"
        for idx, rel in enumerate(rels):
            is_rename_src = len(rels) > 1 and idx == 0
            if rel == "reference" or rel.startswith("reference/"):
                if is_modified or is_rename_src:
                    if rel not in ref_bad:
                        ref_bad.append(rel)
                elif is_new and rel not in ref_new:
                    ref_new.append(rel)
            elif rel == "releases" or rel.startswith("releases/"):
                if (is_modified or is_rename_src) and rel not in rel_bad:
                    rel_bad.append(rel)

    issues: list[str] = []
    warnings: list[str] = []
    if ref_bad:
        issues.append(f"reference/ 为只读原始资料目录，禁止修改或删除已入库文件: {ref_bad[:5]}")
    if rel_bad:
        issues.append(f"releases/ 为对外定稿冻结目录（仅允许追加新批次），禁止改写或删除已有文件: {rel_bad[:5]}")
    if ref_new:
        warnings.append(f"reference/ 存在新增未提交文件（若为人类新增原始资料请忽略，AI 严禁写入）: {ref_new[:5]}")
    return issues, warnings


def run(ctx: LintContext) -> tuple[list[str], list[str]]:
    issues = _check_gitignore(ctx.root) + _check_doc_links(ctx.root)
    prot_issues, prot_warnings = _check_protected_dirs(ctx.root)
    issues.extend(prot_issues)
    sync_warnings = check_plugins_sync_status(ctx.root)
    return issues, [*prot_warnings, *sync_warnings]
