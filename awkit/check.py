#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""工作区底线只读体检（awkit check，纯标准库，Level 3 领域编排层）。

零配置、零插件检查耦合，固定校验 5 项底线：
1. `.awkit/config.json` 与已启用插件契约/冲突校验；
2. `.gitignore` 敏感密钥兜底忽略规则（`.env` / `*.pem` / `*.key`）；
3. 核心文档（`README.md`、`AGENTS.md`、`docs/**/*.md`）大小写敏感相对路径断链；
4. `reference/` 只读与 `releases/` 只增不改保护（Git 工作区状态）；
5. `.docker/` 与 `.awkit/PLUGINS.md` 插件同步漂移告警。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

from .common import (
    collect_git_status,
    configure_stdio,
    read_project_config,
    resolve_default_dest,
    validate_project_config,
)
from .plugin_schema import check_plugin_conflicts, discover_active_plugins
from .plugin_sync import check_plugins_sync_status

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


def _check_protected_dirs(root: Path) -> tuple[list[str], list[str]]:
    if not (root / "reference").exists() and not (root / "releases").exists():
        return [], []
    is_git, entries = collect_git_status(root, paths=("reference", "releases"))
    if not is_git:
        return [], []

    ref_bad: list[str] = []
    ref_new: list[str] = []
    rel_bad: list[str] = []
    for x, y, rels in entries:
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


def run_check(root: Path, *, as_json: bool = False) -> int:
    root_res = Path(root).resolve()
    issues: list[str] = []
    warnings: list[str] = []

    raw_config: dict[str, Any] = {}
    cfg_ok = True
    try:
        raw_config = read_project_config(root_res, strict=True)
        cfg_errs, cfg_warns = validate_project_config(raw_config)
        warnings.extend(cfg_warns)
        if cfg_errs:
            issues.extend(cfg_errs)
            cfg_ok = False
    except ValueError as exc:
        issues.append(str(exc))
        cfg_ok = False

    if cfg_ok:
        valid_plugins, plugin_errors = discover_active_plugins(root_res, config=raw_config)
        conflict_errs = check_plugin_conflicts(
            [(pid, pdir, pdata) for pid, (pdir, pdata, _) in sorted(valid_plugins.items())],
            root=root_res,
        )
        if conflict_errs:
            plugin_errors["_conflicts"] = conflict_errs
        for pname, perrs in sorted(plugin_errors.items()):
            if pname != "_config":
                issues.append(f"插件 {pname} 校验失败: {'; '.join(perrs)}")

    issues.extend(_check_gitignore(root_res))
    issues.extend(_check_doc_links(root_res))
    prot_issues, prot_warnings = _check_protected_dirs(root_res)
    issues.extend(prot_issues)
    warnings.extend(prot_warnings)
    if cfg_ok:
        warnings.extend(check_plugins_sync_status(root_res))

    if as_json:
        payload: dict[str, Any] = {
            "ok": not issues,
            "root": str(root_res),
            "issues": issues,
            "warnings": warnings,
        }
        if issues:
            payload["error"] = "; ".join(issues)
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 1 if issues else 0

    if warnings:
        print("\n[WARN] 提示性核查项（不阻断门禁）:")
        for item in warnings:
            print("  -", item)

    if issues:
        print("\n[FAIL] 发现以下问题:")
        for item in issues:
            print("  -", item)
        return 1

    print("\n[OK] 工作区底线体检全部通过。")
    return 0


def main(argv: list[str] | None = None, *, configure_io: bool = True) -> int:
    if configure_io:
        configure_stdio()
    ap = argparse.ArgumentParser(prog="awkit check", description="运行工作区底线只读体检（密钥兜底、文档断链、冻结目录与插件同步漂移）")
    ap.add_argument("--dest", type=Path, default=None, help="目标项目根目录（默认自动向上定位 .awkit 项目根或当前目录）")
    ap.add_argument("--json", action="store_true", help="以结构化 JSON 输出检查结果")
    args = ap.parse_args(argv)
    return run_check(resolve_default_dest(args.dest), as_json=args.json)


if __name__ == "__main__":
    raise SystemExit(main())
