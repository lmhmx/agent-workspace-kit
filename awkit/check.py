#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""工作区底线体检与项目验证调度器（awkit check，纯标准库，Level 3 领域编排层）。

支持三种模式：
- `awkit check`：运行内置 5 项工作区底线只读检查（配置/插件契约、密钥兜底、文档断链、`reference/` & `releases/` 保护、同步漂移）；
- `awkit check --list` / `awkit check <name1,name2>`：列出或按显式名称运行 `.awkit/config.json` 中 `checks` 定义的项目检查项；
- `awkit check --all`：先运行工作区底线检查，再全量运行所有已声明的 `checks` 项目检查项。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from .common import (
    COMPOSE_REL,
    CONFIG_REL,
    collect_git_status,
    configure_stdio,
    is_in_container,
    list_check_specs,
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


def run_workspace_check(root: Path) -> tuple[list[str], list[str]]:
    """运行内置 5 项工作区底线只读检查，返回 (issues, warnings)。"""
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
    return issues, warnings


def _build_check_env(root: Path, in_docker: bool) -> dict[str, str] | None:
    """本机执行时若项目存在 .venv 且未激活其他 VIRTUAL_ENV，优先将其 bin/Scripts 前置到 PATH。"""
    if in_docker or is_in_container() or os.environ.get("VIRTUAL_ENV", "").strip():
        return None
    venv_dir = root / ".venv"
    if not venv_dir.is_dir():
        return None
    bin_dir = venv_dir / ("Scripts" if os.name == "nt" else "bin")
    if not bin_dir.is_dir():
        return None
    env = dict(os.environ)
    old_path = env.get("PATH", "")
    env["PATH"] = f"{bin_dir}{os.pathsep}{old_path}" if old_path else str(bin_dir)
    env["VIRTUAL_ENV"] = str(venv_dir)
    return env


def _build_exec_plan(cmd: str, in_docker: bool) -> tuple[list[str] | str, bool]:
    if in_docker and not is_in_container():
        return ["docker", "compose", "-f", COMPOSE_REL, "exec", "-T", "box", "sh", "-lc", cmd], False
    return cmd, True


def _validate_docker_exec(root_res: Path, *, as_json: bool) -> int | None:
    if not (root_res / COMPOSE_REL).is_file():
        msg = f"指定了 --docker，但项目未启用容器编排（缺少 {COMPOSE_REL}）。"
        if as_json:
            print(json.dumps({"ok": False, "error": msg}, ensure_ascii=False, indent=2))
        else:
            print(f"[FAIL] {msg}", file=sys.stderr)
        return 1
    return None


def _execute_project_checks(
    root_res: Path,
    specs: dict[str, dict[str, Any]],
    selected: list[str],
    *,
    in_docker: bool,
    fail_fast: bool,
    dry_run: bool,
    as_json: bool,
) -> tuple[bool, list[dict[str, Any]]]:
    check_env = _build_check_env(root_res, in_docker)
    results: list[dict[str, Any]] = []
    overall_ok = True
    for name in selected:
        cmd = specs[name]["cmd"]
        popen_args, use_shell = _build_exec_plan(cmd, in_docker)
        if dry_run:
            results.append(
                {
                    "name": name,
                    "cmd": cmd,
                    "in_docker": bool(in_docker and not is_in_container()),
                    "dry_run": True,
                    "ok": True,
                    "returncode": 0,
                }
            )
            if not as_json:
                env_tag = "[docker] " if (in_docker and not is_in_container()) else ""
                print(f"[DRY-RUN] {name}: {env_tag}{cmd}")
            continue

        if not as_json:
            print(f"[CHECK] 运行 {name}: {cmd}")

        t0 = time.monotonic()
        if as_json:
            proc = subprocess.run(
                popen_args,
                shell=use_shell,
                cwd=str(root_res),
                env=check_env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
        else:
            proc = subprocess.run(
                popen_args,
                shell=use_shell,
                cwd=str(root_res),
                env=check_env,
                check=False,
            )
        elapsed = round(time.monotonic() - t0, 3)
        ok = proc.returncode == 0
        if not ok:
            overall_ok = False
        entry: dict[str, Any] = {
            "name": name,
            "cmd": cmd,
            "ok": ok,
            "returncode": proc.returncode,
            "elapsed_sec": elapsed,
        }
        if as_json:
            entry["stdout"] = proc.stdout
            entry["stderr"] = proc.stderr
        results.append(entry)
        if not as_json:
            status = "PASS" if ok else f"FAIL (rc={proc.returncode})"
            print(f"[CHECK] {name}: {status} ({elapsed:.2f}s)")
        if not ok and fail_fast:
            break
    return overall_ok, results


def run_check(
    root: Path,
    *,
    names: list[str] | None = None,
    run_all: bool = False,
    list_only: bool = False,
    in_docker: bool = False,
    fail_fast: bool = False,
    dry_run: bool = False,
    as_json: bool = False,
) -> int:
    """运行工作区底线检查，或按 `--list` / 显式名称 / `--all` 调度 `.awkit/config.json` 中 `checks`。"""
    root_res = Path(root).resolve()
    parsed_names: list[str] = []
    for raw in names or []:
        for part in raw.split(","):
            tok = part.strip()
            if tok and tok not in parsed_names:
                parsed_names.append(tok)

    if list_only:
        try:
            specs = list_check_specs(root_res)
        except ValueError as exc:
            if as_json:
                print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False, indent=2))
            else:
                print(f"[FAIL] {exc}", file=sys.stderr)
            return 1
        items = list(specs.values())
        if as_json:
            print(json.dumps({"ok": True, "root": str(root_res), "checks": items}, ensure_ascii=False, indent=2))
            return 0
        if not items:
            print(f'当前项目未配置项目检查项（可在 {CONFIG_REL} 添加 "checks": {{"unit": "..."}}）。')
            return 0
        print(f"=== 项目自定义检查项 ({len(items)}) ===")
        for item in items:
            desc = f" — {item['desc']}" if item["desc"] else ""
            print(f"  - {item['name']}{desc}")
            print(f"      cmd: {item['cmd']}")
        print("提示：支持 `awkit check <name1,name2>` 或 `awkit check --all`。")
        return 0

    if not parsed_names and not run_all:
        issues, warnings = run_workspace_check(root_res)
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

    try:
        specs = list_check_specs(root_res)
    except ValueError as exc:
        if as_json:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False, indent=2))
        else:
            print(f"[FAIL] {exc}", file=sys.stderr)
        return 1

    if parsed_names:
        unknown = [n for n in parsed_names if n not in specs]
        if unknown:
            msg = f"未知检查项: {', '.join(unknown)}（可用: {', '.join(specs) or '无'}）"
            if as_json:
                print(json.dumps({"ok": False, "error": msg, "available": list(specs)}, ensure_ascii=False, indent=2))
            else:
                print(f"[FAIL] {msg}", file=sys.stderr)
            return 1
        if in_docker and not is_in_container():
            rc_dk = _validate_docker_exec(root_res, as_json=as_json)
            if rc_dk is not None:
                return rc_dk
        ok, results = _execute_project_checks(
            root_res,
            specs,
            parsed_names,
            in_docker=in_docker,
            fail_fast=fail_fast,
            dry_run=dry_run,
            as_json=as_json,
        )
        if as_json:
            print(
                json.dumps(
                    {"ok": ok, "root": str(root_res), "selected": parsed_names, "results": results},
                    ensure_ascii=False,
                    indent=2,
                )
            )
        else:
            passed = sum(1 for r in results if r["ok"])
            tag = "DRY-RUN" if dry_run else ("PASS" if ok else "FAIL")
            print(f"=== 检查汇总 ({tag}): {passed}/{len(results)} 通过 ===")
        return 0 if ok else 1

    # --all：先跑工作区底线体检，再跑全部项目检查项
    issues, warnings = run_workspace_check(root_res)
    ws_ok = not issues
    if not as_json:
        if warnings:
            print("\n[WARN] 提示性核查项（不阻断门禁）:")
            for item in warnings:
                print("  -", item)
        if issues:
            print("\n[FAIL] 工作区底线体检发现以下问题:")
            for item in issues:
                print("  -", item)
        else:
            print("[OK] 工作区底线体检通过。")

    selected = list(specs.keys())
    if selected and (ws_ok or not fail_fast):
        if in_docker and not is_in_container():
            rc_dk = _validate_docker_exec(root_res, as_json=as_json)
            if rc_dk is not None:
                return rc_dk
        checks_ok, results = _execute_project_checks(
            root_res,
            specs,
            selected,
            in_docker=in_docker,
            fail_fast=fail_fast,
            dry_run=dry_run,
            as_json=as_json,
        )
    else:
        checks_ok = True
        results = []

    overall_ok = ws_ok and checks_ok
    if as_json:
        payload = {
            "ok": overall_ok,
            "root": str(root_res),
            "issues": issues,
            "warnings": warnings,
            "selected": selected,
            "results": results,
        }
        if issues:
            payload["error"] = "; ".join(issues)
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    elif selected and results:
        passed = sum(1 for r in results if r["ok"])
        tag = "DRY-RUN" if dry_run else ("PASS" if overall_ok else "FAIL")
        print(f"=== 全量检查汇总 ({tag}): 底线={'PASS' if ws_ok else 'FAIL'}, 项目检查={passed}/{len(results)} ===")
    return 0 if overall_ok else 1


def main(argv: list[str] | None = None, *, configure_io: bool = True) -> int:
    if configure_io:
        configure_stdio()
    ap = argparse.ArgumentParser(
        prog="awkit check",
        description="运行工作区底线体检，或按名称 / --all 运行 .awkit/config.json 中 checks 定义的项目检查项",
    )
    ap.add_argument("names", nargs="*", help="可选：要运行的项目检查项名称（空格或逗号分隔；省略时仅运行工作区底线体检）")
    ap.add_argument("--dest", type=Path, default=None, help="目标项目根目录（默认自动向上定位 .awkit 项目根或当前目录）")
    ap.add_argument("--list", action="store_true", help="列出当前项目声明的检查项 (checks)")
    ap.add_argument("--all", dest="run_all", action="store_true", help="同时运行工作区底线体检与全部项目检查项")
    ap.add_argument("--docker", dest="in_docker", action="store_true", help="在 Docker box 容器内转发执行项目检查命令")
    ap.add_argument("--fail-fast", action="store_true", help="首个检查失败后立即中止后续执行")
    ap.add_argument("--dry-run", action="store_true", help="仅预演将执行的项目检查命令，不实际运行")
    ap.add_argument("--json", action="store_true", help="以结构化 JSON 输出检查结果")
    args = ap.parse_args(argv)
    return run_check(
        resolve_default_dest(args.dest),
        names=args.names,
        run_all=args.run_all,
        list_only=args.list,
        in_docker=args.in_docker,
        fail_fast=args.fail_fast,
        dry_run=args.dry_run,
        as_json=args.json,
    )


if __name__ == "__main__":
    raise SystemExit(main())
