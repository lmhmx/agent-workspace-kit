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
    PROJECT_TASKS_REL,
    collect_git_status,
    is_in_container,
    read_docker_env,
    read_project_config,
    validate_project_config,
)
from .plugin_schema import check_plugin_conflicts, discover_active_plugins
from .verify import list_verify_specs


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
    dirty_paths: list[str] = []
    for x, y, rels in status_entries:
        xy = f"{x}{y}"
        if len(rels) > 1:
            dirty_lines.append(f"{xy} {rels[0]} -> {rels[-1]}")
            dirty_paths.append(rels[-1])
        else:
            dirty_lines.append(f"{xy} {rels[0]}")
            dirty_paths.append(rels[0])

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
        "dirty_paths": dirty_paths,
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
    docker_env = read_docker_env(root)
    target = (docker_env.get("DOCKER_TARGET") or "local").strip().lower()
    if target == "remote-ssh":
        host = (docker_env.get("REMOTE_SSH_HOST") or "").strip()
        rdir = (docker_env.get("REMOTE_PROJECT_DIR") or "").strip()
        return {
            "configured": configured,
            "mode": "remote-ssh",
            "in_container": False,
            "container": "box",
            "remote_host": host,
            "remote_dir": rdir,
            "status": "remote_configured" if (host and rdir) else "remote_incomplete",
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


def _collect_brief_tasks(root: Path) -> list[dict[str, Any]]:
    tasks_dir = root / PROJECT_TASKS_REL
    if not tasks_dir.is_dir():
        return []
    items: list[dict[str, Any]] = []
    for fp in sorted(tasks_dir.glob("*.md")):
        txt = fp.read_text(encoding="utf-8", errors="ignore")
        title = fp.stem
        for line in txt.splitlines():
            s = line.strip()
            if s.startswith("# "):
                title = s[2:].strip()
                break
        open_cnt = len(re.findall(r"^\s*[-*]\s+\[ \]", txt, re.MULTILINE))
        done_cnt = len(re.findall(r"^\s*[-*]\s+\[[xX]\]", txt, re.MULTILINE))
        items.append({"file": fp.name, "title": title, "open": open_cnt, "done": done_cnt})
    return items


_HUMAN_NOTE_SKIP_DIRS = {
    ".git",
    "__pycache__",
    ".venv",
    "venv",
    "node_modules",
    ".awkit",
    ".docker",
    ".devcontainer",
    ".agents",
    ".github",
    "dist",
    "build",
    "htmlcov",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    "reference",
    "releases",
    "legacy",
}
_HUMAN_NOTE_SKIP_FILES = {"docs/dev/decisions.md"}
_HUMAN_NOTE_EXTS = {
    ".md", ".txt", ".py", ".js", ".ts", ".tsx", ".jsx", ".tex",
    ".yml", ".yaml", ".toml", ".sh", ".ps1", ".c", ".cpp", ".h", ".hpp",
    ".rs", ".go", ".java", ".r", ".m",
}
_HASH_COMMENT_EXTS = {".py", ".sh", ".ps1", ".yml", ".yaml", ".toml", ".r"}
_JS_COMMENT_EXTS = {".js", ".ts", ".tsx", ".jsx"}
_C_FAMILY_COMMENT_EXTS = {".c", ".cpp", ".h", ".hpp", ".rs", ".go", ".java"}
_PCT_COMMENT_EXTS = {".tex", ".m"}
_CHAR_LITERAL_RE = re.compile(r"'(?:\\(?:x[0-9A-Fa-f]{2}|u\{[0-9A-Fa-f]+\}|u[0-9A-Fa-f]{4}|U[0-9A-Fa-f]{8}|.)|[^'\\])'")
_HUMAN_REVIEW_RE = re.compile(r"@HUMAN\[\s*to[- ]be[- ]reviewed\s*\]", re.IGNORECASE)
_HUMAN_TAG_RE = re.compile(r"@HUMAN\b")
_HUMAN_CODE_TAG_RE = re.compile(r"(?:^(?:#+|//+|/\*+|\*+|%+)[ \t]*@HUMAN\b|@HUMAN\s*[:：(\[])")
_MD_CHECKED_ITEM_RE = re.compile(r"^\s*[-*+]\s+\[[xX]\]\s+")
_MD_FENCE_RE = re.compile(r"^(`{3,}|~{3,})(.*)$")


def _extract_code_comment(
    line: str,
    ext: str,
    in_block_comment: bool,
    py_multiline_quote: str | None = None,
) -> tuple[str, bool, str | None]:
    """从单行源码中提取注释文本，跳过字符串字面量（含 Python 三引号多行串）与 Rust 生命周期等符号。"""
    if ext == ".py":
        i = 0
        n = len(line)
        quote: str | None = None
        while i < n:
            if py_multiline_quote is not None:
                if line[i] == "\\":
                    i += 2
                    continue
                if line.startswith(py_multiline_quote, i):
                    py_multiline_quote = None
                    i += 3
                    continue
                i += 1
                continue
            if quote is not None:
                if line[i] == "\\":
                    i += 2
                    continue
                if line[i] == quote:
                    quote = None
                i += 1
                continue
            if line.startswith('"""', i) or line.startswith("'''", i):
                py_multiline_quote = line[i : i + 3]
                i += 3
                continue
            ch = line[i]
            if ch in ("'", '"'):
                quote = ch
                i += 1
                continue
            if ch == "#":
                return line[i:], False, None
            i += 1
        return "", False, py_multiline_quote

    if ext in _HASH_COMMENT_EXTS:
        quote = None
        escaped = False
        for idx, ch in enumerate(line):
            if escaped:
                escaped = False
                continue
            if ch == "\\" and quote is not None:
                escaped = True
                continue
            if quote is not None:
                if ch == quote:
                    quote = None
                continue
            if ch in ("'", '"'):
                quote = ch
                continue
            if ch == "#":
                return line[idx:], False, None
        return "", False, None

    if ext in _PCT_COMMENT_EXTS:
        for idx, ch in enumerate(line):
            if ch == "%" and (idx == 0 or line[idx - 1] != "\\"):
                return line[idx:], False, None
        return "", False, None

    if ext in _JS_COMMENT_EXTS or ext in _C_FAMILY_COMMENT_EXTS:
        is_c_family = ext in _C_FAMILY_COMMENT_EXTS
        parts: list[str] = []
        i = 0
        n = len(line)
        quote = None
        escaped = False
        while i < n:
            if in_block_comment:
                end_idx = line.find("*/", i)
                if end_idx == -1:
                    parts.append(line[i:])
                    return " ".join(parts), True, None
                parts.append(line[i : end_idx + 2])
                in_block_comment = False
                i = end_idx + 2
                continue
            ch = line[i]
            if escaped:
                escaped = False
                i += 1
                continue
            if quote is not None:
                if ch == "\\":
                    escaped = True
                elif ch == quote:
                    quote = None
                i += 1
                continue
            if is_c_family:
                if ch == '"':
                    quote = ch
                    i += 1
                    continue
                if ch == "'":
                    m_char = _CHAR_LITERAL_RE.match(line, i)
                    if m_char:
                        i = m_char.end()
                        continue
                    i += 1
                    continue
            else:
                if ch in ("'", '"', "`"):
                    quote = ch
                    i += 1
                    continue
            if line.startswith("//", i):
                parts.append(line[i:])
                break
            if line.startswith("/*", i):
                in_block_comment = True
                i += 2
                continue
            i += 1
        return " ".join(parts), in_block_comment, None

    return line, False, None


def _collect_brief_human_notes(root: Path, limit: int | None = 15) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """全项目扫描带 @HUMAN / @HUMAN[to be reviewed] 的人类介入批注，优先保留未处理待办。"""
    targets: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(
            d for d in dirnames if d not in _HUMAN_NOTE_SKIP_DIRS and not d.endswith(".egg-info")
        )
        for fn in sorted(filenames):
            if fn == "AGENTS.md":
                continue
            fp = Path(dirpath) / fn
            if fp.suffix.lower() in _HUMAN_NOTE_EXTS:
                targets.append(fp)

    open_hits: list[dict[str, Any]] = []
    review_hits: list[dict[str, Any]] = []
    for fp in targets:
        try:
            rel = fp.relative_to(root).as_posix()
            if rel in _HUMAN_NOTE_SKIP_FILES or fp.stat().st_size > 262144:
                continue
            raw_text = fp.read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            continue
        ext = fp.suffix.lower()
        is_md = ext == ".md"
        is_text_doc = ext in (".md", ".txt")
        if is_md:
            raw_text = re.sub(
                r"<!--[\s\S]*?-->",
                lambda m: "\n" * m.group(0).count("\n"),
                raw_text,
            )
        raw_lines = raw_text.splitlines()
        fence_marker: tuple[str, int] | None = None
        in_block_comment = False
        py_multiline_quote: str | None = None
        for lineno, line in enumerate(raw_lines, 1):
            stripped = line.strip()
            if is_md:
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
            if is_md and _MD_CHECKED_ITEM_RE.match(line):
                continue
            if is_text_doc:
                candidate = re.sub(r"`[^`]*`", "", line) if is_md else line
                is_open_hit = bool(_HUMAN_TAG_RE.search(candidate))
            else:
                comment_txt, in_block_comment, py_multiline_quote = _extract_code_comment(
                    line, ext, in_block_comment, py_multiline_quote
                )
                if not comment_txt:
                    continue
                candidate = re.sub(r"`@HUMAN[^`]*`", "", comment_txt)
                is_open_hit = bool(_HUMAN_CODE_TAG_RE.search(candidate.lstrip()))
            if _HUMAN_REVIEW_RE.search(candidate):
                status = "to_be_reviewed"
            elif is_open_hit:
                status = "open"
            else:
                continue
            snippet = stripped[:100] + ("…" if len(stripped) > 100 else "")
            item = {"file": rel, "line": lineno, "text": snippet, "status": status}
            if status == "open":
                open_hits.append(item)
            else:
                review_hits.append(item)

    combined = open_hits + review_hits
    hits = combined if limit is None else combined[:limit]
    truncated = max(0, len(combined) - len(hits))
    meta = {
        "open": len(open_hits),
        "to_be_reviewed": len(review_hits),
        "truncated": truncated,
    }
    return hits, meta


def _collect_brief_verify(root: Path, *, config: dict[str, Any] | None = None) -> tuple[list[dict[str, Any]], str | None]:
    try:
        specs = list_verify_specs(root, config=config)
        return list(specs.values()), None
    except ValueError as exc:
        return [], str(exc)


def _has_unstaged_work_without_handoff(dirty_paths: list[str]) -> bool:
    if not dirty_paths:
        return False
    meta_files = {"README.md", "AGENTS.md", ".gitignore", ".gitattributes"}
    meta_prefixes = (".awkit/", "docs/dev/", ".docker/", ".devcontainer/")
    has_work = any(
        p not in meta_files and not p.startswith(meta_prefixes)
        for p in dirty_paths
    )
    has_handoff = any(
        p in ("README.md", "AGENTS.md") or p.startswith("docs/dev/tasks/")
        for p in dirty_paths
    )
    return has_work and not has_handoff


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
    tasks = _collect_brief_tasks(root)
    human_notes, human_notes_meta = _collect_brief_human_notes(root, limit=None if all_human else 15)
    verify_items, verify_error = ([], None) if config_error else _collect_brief_verify(root, config=project_cfg)
    completed_tasks = [tt["file"] for tt in tasks if tt["open"] == 0 and tt["done"] > 0]
    dirty_paths = git_info.pop("dirty_paths", [])
    handoff_hint = _has_unstaged_work_without_handoff(dirty_paths)
    readme_status = _extract_readme_status(root / "README.md")
    plugins_doc = PLUGINS_DOC_REL if (root / PLUGINS_DOC_REL).is_file() else None
    devcontainer_warnings = _collect_devcontainer_warnings(root)

    err_parts: list[str] = []
    if config_error:
        err_parts.append(config_error)
    for pname, perrs in sorted(plugin_errors.items()):
        err_parts.append(f"插件 {pname}: {'; '.join(perrs)}")
    if verify_error:
        err_parts.append(verify_error)

    ok = not plugin_errors and verify_error is None and config_error is None
    payload: dict[str, Any] = {
        "ok": ok,
        "root": str(root),
        "readme_status": readme_status,
        "human_notes": human_notes,
        "human_notes_truncated": human_notes_meta["truncated"],
        "human_notes_total": {
            "open": human_notes_meta["open"],
            "to_be_reviewed": human_notes_meta["to_be_reviewed"],
        },
        "verify": verify_items,
        "verify_error": verify_error,
        "config_error": config_error,
        "config_warnings": config_warnings,
        "plugins": plugins_summary,
        "plugins_doc": plugins_doc,
        "plugin_errors": plugin_errors,
        "tasks": tasks,
        "completed_tasks": completed_tasks,
        "git": git_info,
        "container": _collect_brief_container(root),
        "devcontainer_warnings": devcontainer_warnings,
        "handoff_reminder": handoff_hint,
    }
    if not ok:
        payload["error"] = "; ".join(err_parts)
    if as_json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0 if ok else 1

    if config_error:
        print(f"[FAIL] {config_error}", file=__import__("sys").stderr)

    print("=== 开工状态快照 (awkit brief) ===")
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

    if human_notes:
        open_notes = [h for h in human_notes if h.get("status") != "to_be_reviewed"]
        review_notes = [h for h in human_notes if h.get("status") == "to_be_reviewed"]
        if open_notes:
            print(f"[人类待办 @HUMAN ({len(open_notes)})]")
            for hn in open_notes:
                print(f"  - {hn['file']}:L{hn['line']} -> {hn['text']}")
        if review_notes:
            print(f"[待人类验收 @HUMAN[to be reviewed] ({len(review_notes)})]")
            for hn in review_notes:
                print(f"  - {hn['file']}:L{hn['line']} -> {hn['text']}")
        if human_notes_meta["truncated"] > 0:
            print(
                f"  [提示] @HUMAN 批注已截断显示（省略 {human_notes_meta['truncated']} 条；"
                f"总计待办={human_notes_meta['open']}, 待验收={human_notes_meta['to_be_reviewed']}）"
            )

    if verify_items:
        vnames = ", ".join(v["name"] for v in verify_items)
        print(f"[项目验证项 ({len(verify_items)})] {vnames} -> awkit run --verify <name> | --all")
    elif verify_error:
        print(f"  [WARN] verify 配置校验失败: {verify_error}")

    if tasks:
        print(f"[项目任务清单 ({len(tasks)})]")
        for tt in tasks:
            print(f"  - {tt['file']}: {tt['title']}（待办={tt['open']}, 已完成={tt['done']}）")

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
    elif c.get("mode") == "remote-ssh":
        if c.get("status") == "remote_configured":
            print(
                f"[容器] 模式=remote-ssh (host={c.get('remote_host', '')}, dir={c.get('remote_dir', '')}) — "
                "本地为控制桩，业务代码与容器命令须在远程服务器原位执行（详见 awkit plugin show remote-docker）"
            )
        else:
            print(
                "[容器] 模式=remote-ssh (配置不完整：请人类在 .docker/.env 补全 "
                "REMOTE_SSH_HOST=<SSH别名> 与 REMOTE_PROJECT_DIR=<远程绝对路径>)"
            )
    elif c.get("configured"):
        print(f"[容器] {c['container']} -> {c['status']} (模式=local)")
    else:
        print("[容器] 未启用（本机模式，按项目独立虚拟环境运行）")
    for dw in devcontainer_warnings:
        print(f"[WARN] {dw}")

    if handoff_hint:
        print("[提醒] 检测到工作区存在业务文件未提交改动，但 README.md「当前进展」尚未更新（阶段收工时请记得刷新交接状态）。")
    if completed_tasks:
        print(f"[提醒] 以下任务清单已全部完成，建议直接删除（位于 {PROJECT_TASKS_REL}/）: {', '.join(completed_tasks)}")
    return 0 if ok else 1


def run_brief(dest: Path, *, as_json: bool = False, all_human: bool = False) -> int:
    root = Path(dest).resolve()
    return _run_brief(root, as_json, all_human=all_human)
