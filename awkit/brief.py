#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""项目开工状态快照（awkit brief，纯标准库，Level 3 领域编排层）。"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

from .common import (
    COMPOSE_REL,
    DEVCONTAINER_REL,
    PLUGINS_DOC_REL,
    PROJECT_PLUGINS_REL,
    collect_git_status,
    is_in_container,
    list_check_specs,
    read_project_config,
    validate_project_config,
)
from .plugin_schema import check_plugin_conflicts, discover_active_plugins


def _extract_readme_status(readme_path: Path) -> dict[str, list[str]]:
    if not readme_path.is_file():
        return {"progress": [], "focus": []}
    txt = re.sub(r"<!--[\s\S]*?-->", "", readme_path.read_text(encoding="utf-8-sig"))
    lines = txt.splitlines()
    progress: list[str] = []
    focus: list[str] = []

    in_progress = False
    for line in lines:
        if line.startswith("## "):
            in_progress = "当前进展" in line
            continue
        if in_progress:
            if line.startswith("#"):
                break
            stripped = line.strip()
            if stripped.startswith("- "):
                progress.append(stripped[2:])

    in_focus = False
    in_roadmap = False
    roadmap_items: list[str] = []
    for line in lines:
        if line.startswith("## "):
            in_roadmap = "未来规划" in line or "当前任务" in line
            in_focus = False
            continue
        if line.startswith("### "):
            in_focus = in_roadmap and "当前聚焦" in line
            continue
        if in_focus:
            if line.startswith("# "):
                break
            stripped = line.strip()
            if stripped.startswith("- "):
                focus.append(stripped[2:])
        elif in_roadmap:
            stripped = line.strip()
            if stripped.startswith("- "):
                roadmap_items.append(stripped[2:])

    if not focus and roadmap_items:
        focus = roadmap_items[:10]
    else:
        focus = focus[:10]
    return {"progress": progress, "focus": focus}


def _collect_brief_git(root: Path) -> dict[str, Any]:
    try:
        inside = subprocess.run(
            ["git", "rev-parse", "--is-inside-work-tree"],
            cwd=str(root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except OSError:
        return {"is_git": False}
    if inside.returncode != 0 or inside.stdout.strip().lower() != "true":
        return {"is_git": False}

    branch_res = subprocess.run(
        ["git", "rev-parse", "--abbrev-ref", "HEAD"],
        cwd=str(root),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    branch = branch_res.stdout.strip() if branch_res.returncode == 0 else "unknown"

    _is_git, status_entries = collect_git_status(root, untracked_files="normal")
    dirty_lines: list[str] = []
    for x, y, rels in status_entries:
        xy = f"{x}{y}"
        if len(rels) > 1:
            dirty_lines.append(f"{xy} {rels[0]} -> {rels[-1]}")
        else:
            dirty_lines.append(f"{xy} {rels[0]}")

    log_res = subprocess.run(
        ["git", "log", "-n", "3", "--oneline"],
        cwd=str(root),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    recent_commits = (
        [line.strip() for line in log_res.stdout.splitlines() if line.strip()]
        if log_res.returncode == 0
        else []
    )
    return {
        "is_git": True,
        "branch": branch,
        "dirty_count": len(dirty_lines),
        "dirty_preview": dirty_lines[:10],
        "recent_commits": recent_commits,
    }


def _collect_brief_container(root: Path) -> dict[str, Any]:
    configured = (root / COMPOSE_REL).is_file()
    if is_in_container():
        return {
            "configured": configured,
            "mode": "container",
            "in_container": True,
            "container": os.environ.get("HOSTNAME", "box"),
            "status": "running_inside",
        }
    if not configured:
        return {"configured": False, "mode": "host", "in_container": False, "container": None, "status": "none"}
    if not shutil.which("docker"):
        return {"configured": True, "mode": "local", "in_container": False, "container": "box", "status": "docker_cli_unavailable"}
    try:
        ps_res = subprocess.run(
            ["docker", "compose", "-f", COMPOSE_REL, "ps", "-a", "-q", "box"],
            cwd=str(root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=3,
            check=False,
        )
    except Exception:
        return {"configured": True, "mode": "local", "in_container": False, "container": "box", "status": "unavailable"}
    if ps_res.returncode != 0:
        return {"configured": True, "mode": "local", "in_container": False, "container": "box", "status": "unavailable"}
    cid = next((line.strip() for line in ps_res.stdout.splitlines() if line.strip()), "")
    if not cid:
        return {"configured": True, "mode": "local", "in_container": False, "container": "box", "status": "not_running"}
    try:
        insp = subprocess.run(
            ["docker", "inspect", "-f", "{{.Name}}|{{.State.Status}}", cid],
            cwd=str(root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=3,
            check=False,
        )
        if insp.returncode != 0 or not insp.stdout.strip():
            return {"configured": True, "mode": "local", "in_container": False, "container": "box", "status": "unavailable"}
        raw_name, _, raw_status = insp.stdout.strip().partition("|")
        cname = raw_name.lstrip("/") or "box"
        status = raw_status.strip() or "unknown"
        return {"configured": True, "mode": "local", "in_container": False, "container": cname, "status": status}
    except Exception:
        return {"configured": True, "mode": "local", "in_container": False, "container": "box", "status": "unavailable"}


_LOCAL_OVERRIDE_NAMES = frozenset(
    {
        "compose.override.yml",
        "compose.local.yml",
        "docker-compose.override.yml",
    }
)


def _collect_devcontainer_warnings(root: Path) -> list[str]:
    devc_path = root / DEVCONTAINER_REL
    if not devc_path.is_file():
        return []
    try:
        raw = devc_path.read_text(encoding="utf-8-sig")
    except OSError:
        return []
    compose_files: list[str] = []
    try:
        data = json.loads(raw)
        if isinstance(data, dict):
            dcf = data.get("dockerComposeFile")
            if isinstance(dcf, str) and dcf.strip():
                compose_files = [dcf.strip()]
            elif isinstance(dcf, list):
                compose_files = [str(item).strip() for item in dcf if isinstance(item, str) and item.strip()]
    except json.JSONDecodeError:
        found = re.findall(r'"([^"]*(?:compose\.override\.yml|compose\.local\.yml|docker-compose\.override\.yml))"', raw)
        compose_files = list(dict.fromkeys(found))

    warnings: list[str] = []
    for rel in compose_files:
        norm_rel = rel.replace("\\", "/")
        resolved = (devc_path.parent / Path(*norm_rel.split("/"))).resolve()
        if resolved.is_file():
            continue
        if resolved.name in _LOCAL_OVERRIDE_NAMES:
            try:
                disp = resolved.relative_to(root.resolve()).as_posix()
            except ValueError:
                disp = norm_rel
            warnings.append(
                f"{DEVCONTAINER_REL} 引用了缺失的本机覆写文件 {disp}"
                "（直接点击 Reopen in Container 将报错）；请先在宿主机运行："
                "awkit run vscode-devcontainer setup_devcontainer"
            )
    return warnings


_HUMAN_TAG_RE = re.compile(r"\[HUMAN\]")
_MD_FENCE_RE = re.compile(r"^(`{3,}|~{3,})(.*)$")


def _collect_brief_human_notes(root: Path, limit: int | None = 15) -> tuple[list[dict[str, Any]], int, int]:
    """轻量扫描核心协作文档（AGENTS.md / README.md / docs/**/*.md）中带 [HUMAN] 的人类强调重点。"""
    targets: list[Path] = []
    for name in ("AGENTS.md", "README.md"):
        fp = root / name
        if fp.is_file():
            targets.append(fp)
    docs_dir = root / "docs"
    if docs_dir.is_dir():
        for fp in sorted(docs_dir.rglob("*.md")):
            rel_parts = fp.relative_to(docs_dir).parts
            if any(part.startswith(".") for part in rel_parts):
                continue
            if fp.relative_to(root).as_posix() == "docs/dev/decisions.md":
                continue
            targets.append(fp)

    all_hits: list[dict[str, Any]] = []
    for fp in targets:
        try:
            if fp.stat().st_size > 262144:
                continue
            raw_text = fp.read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            continue
        rel = fp.relative_to(root).as_posix()
        cleaned_text = re.sub(
            r"<!--[\s\S]*?-->",
            lambda m: "\n" * m.group(0).count("\n"),
            raw_text,
        )
        fence_marker: tuple[str, int] | None = None
        for lineno, line in enumerate(cleaned_text.splitlines(), 1):
            stripped = line.strip()
            fm = _MD_FENCE_RE.match(stripped)
            if fm:
                f_seq, f_rest = fm.group(1), fm.group(2).strip()
                if fence_marker is None:
                    fence_marker = (f_seq[0], len(f_seq))
                    continue
                if f_seq[0] == fence_marker[0] and len(f_seq) >= fence_marker[1] and not f_rest:
                    fence_marker = None
                    continue
            if fence_marker is not None:
                continue
            candidate = re.sub(r"`[^`]*`", "", line)
            if _HUMAN_TAG_RE.search(candidate):
                snippet = stripped[:100] + ("…" if len(stripped) > 100 else "")
                all_hits.append({"file": rel, "line": lineno, "text": snippet})

    hits = all_hits if limit is None else all_hits[:limit]
    truncated = max(0, len(all_hits) - len(hits))
    return hits, truncated, len(all_hits)


def _collect_brief_checks(root: Path, *, config: dict[str, Any] | None = None) -> tuple[list[dict[str, Any]], str | None]:
    try:
        specs = list_check_specs(root, config=config)
        return list(specs.values()), None
    except ValueError as exc:
        return [], str(exc)


def _run_brief(root: Path, as_json: bool, *, all_human: bool = False) -> int:
    config_error: str | None = None
    config_warnings: list[str] = []
    try:
        project_cfg = read_project_config(root, strict=True)
    except ValueError as exc:
        config_error = str(exc)
        project_cfg = {}

    if config_error is None and project_cfg:
        cfg_errs, config_warnings = validate_project_config(project_cfg)
        if cfg_errs:
            config_error = "; ".join(cfg_errs)

    if config_error is None:
        valid_plugins, plugin_errors = discover_active_plugins(root, config=project_cfg)
        conflict_errs = check_plugin_conflicts(
            [(pid, pdir, pdata) for pid, (pdir, pdata, _) in sorted(valid_plugins.items())],
            root=root,
        )
        if conflict_errs:
            plugin_errors["_conflicts"] = conflict_errs
    else:
        valid_plugins, plugin_errors = discover_active_plugins(root, config={})

    plugins_summary: list[dict[str, Any]] = []
    for pid, (pdir, pdata, source) in sorted(valid_plugins.items()):
        tool_names = [
            Path(str(t["script"]).strip().replace("\\", "/")).stem
            for t in ((pdata.get("contributions") or {}).get("tools") or [])
            if isinstance(t, dict) and t.get("script")
        ]
        ov_count = 0
        if source == "builtin":
            ov_dir = root / PROJECT_PLUGINS_REL / pid
            if ov_dir.is_dir() and ov_dir.resolve() != pdir.resolve() and not (ov_dir / "plugin.json").is_file():
                ov_count = sum(
                    1
                    for fp in ov_dir.rglob("*")
                    if fp.is_file() and "__pycache__" not in fp.parts and fp.suffix.lower() not in (".pyc", ".pyo")
                )
        plugins_summary.append(
            {
                "id": pid,
                "name": str(pdata.get("name", pid)),
                "version": str(pdata.get("version", "")),
                "source": source,
                "tools": tool_names,
                "override_count": ov_count,
                "when": str((pdata.get("activation") or {}).get("when", "")),
                "show_cmd": f"awkit plugin show {pid}",
            }
        )

    git_info = _collect_brief_git(root)
    human_notes, human_notes_truncated, human_notes_total = _collect_brief_human_notes(
        root, limit=None if all_human else 15
    )
    check_items, checks_error = ([], None) if config_error else _collect_brief_checks(root, config=project_cfg)
    readme_status = _extract_readme_status(root / "README.md")
    plugins_doc = PLUGINS_DOC_REL if (root / PLUGINS_DOC_REL).is_file() else None
    devcontainer_warnings = _collect_devcontainer_warnings(root)

    err_parts: list[str] = []
    if config_error:
        err_parts.append(config_error)
    for pname, perrs in sorted(plugin_errors.items()):
        err_parts.append(f"插件 {pname}: {'; '.join(perrs)}")
    if checks_error:
        err_parts.append(checks_error)

    ok = not plugin_errors and checks_error is None and config_error is None
    payload: dict[str, Any] = {
        "ok": ok,
        "root": str(root),
        "readme_status": readme_status,
        "human_notes": human_notes,
        "human_notes_truncated": human_notes_truncated,
        "human_notes_total": human_notes_total,
        "checks": check_items,
        "checks_error": checks_error,
        "config_error": config_error,
        "config_warnings": config_warnings,
        "plugins": plugins_summary,
        "plugins_doc": plugins_doc,
        "plugin_errors": plugin_errors,
        "git": git_info,
        "container": _collect_brief_container(root),
        "devcontainer_warnings": devcontainer_warnings,
    }
    if not ok:
        payload["error"] = "; ".join(err_parts)
    if as_json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0 if ok else 1

    if config_error:
        print(f"[FAIL] {config_error}", file=__import__("sys").stderr)

    print("=== 开工状态快照 (awkit brief) ===")
    if human_notes:
        print(f"[人类强调重点 [HUMAN] ({len(human_notes)})]")
        for hn in human_notes:
            print(f"  - {hn['file']}:L{hn['line']} -> {hn['text']}")
        if human_notes_truncated > 0:
            print(
                f"  [提示] [HUMAN] 重点已截断显示（省略 {human_notes_truncated} 条；"
                f"总计={human_notes_total}，完整查看请加 --all-human）"
            )

    print("[项目进展与交接]")
    if readme_status["progress"]:
        for item in readme_status["progress"]:
            print(f"  - {item}")
    else:
        print("  - （未找到 README.md「当前进展」条目）")
    if readme_status["focus"]:
        print("[当前聚焦]")
        for item in readme_status["focus"]:
            print(f"  - {item}")

    plugins_doc_note = f"｜静态索引: {plugins_doc}" if plugins_doc and plugins_summary else ""
    print(f"[已启用插件 ({len(plugins_summary)}){plugins_doc_note}]")
    if plugins_summary:
        for p in plugins_summary:
            src_tag = f"[{p['source']}] " if p["source"] == "local" else ""
            meta_tag = f" (override: {p['override_count']})" if p.get("override_count") else ""
            print(f"  - {src_tag}{p['id']}{meta_tag}: {p['when']} -> {p['show_cmd']}")
    elif not plugin_errors:
        print("  - （无；可按需运行 awkit plugin add <id> 或放入 .awkit/plugins/<id>/）")
    for pname, errs in sorted(plugin_errors.items()):
        print(f"  [WARN] 插件 {pname} 校验失败: {'; '.join(errs)}")

    tool_plugins = [p for p in plugins_summary if p.get("tools")]
    if tool_plugins:
        print("[可用插件工具 (awkit run <plugin> <tool>)]")
        for p in tool_plugins:
            print(f"  - {p['id']}: {', '.join(p['tools'])}")

    if check_items:
        cnames = ", ".join(c["name"] for c in check_items)
        print(f"[项目检查项 ({len(check_items)})] {cnames} -> awkit check <name> | --all")
    elif checks_error:
        print(f"  [WARN] checks 配置校验失败: {checks_error}")

    g = payload["git"]
    if g.get("is_git"):
        print(f"[Git] 分支={g['branch']}, 未提交改动={g['dirty_count']}")
        for line in g["dirty_preview"]:
            print(f"  - {line}")
        recent_commits = g.get("recent_commits") or []
        if recent_commits:
            print("  最近提交:")
            for commit in recent_commits:
                print(f"    - {commit}")
    else:
        print("[Git] 非 Git 仓库")

    c = payload["container"]
    if c.get("in_container"):
        print(f"[容器] 当前运行在容器内 ({c['container']}) — 直接执行项目命令即可")
    elif c.get("configured"):
        print(f"[容器] {c['container']} -> {c['status']}")
    else:
        print("[容器] 未启用（本机模式，按项目独立虚拟环境运行）")
    for dw in devcontainer_warnings:
        print(f"[WARN] {dw}")
    return 0 if ok else 1


def run_brief(dest: Path, *, as_json: bool = False, all_human: bool = False) -> int:
    root = Path(dest).resolve()
    return _run_brief(root, as_json, all_human=all_human)
