#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""AI 运行时护栏规则脚本（由底座 awkit hook 调度，亦可独立调用，纯标准库零依赖）。

用法示例：
    awkit run agent-hooks hook_guard -- session-start --format claude
    awkit run agent-hooks hook_guard -- pre-edit --path .awkit/manifest.json
    awkit run agent-hooks hook_guard -- pre-bash --cmd "git push --force"
    awkit run agent-hooks hook_guard -- stop --format text
"""
from __future__ import annotations

import argparse
from collections import Counter
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from types import ModuleType
from typing import Any


def _load_hook_utils() -> ModuleType:
    existing = sys.modules.get("awkit.hook_utils") or sys.modules.get("hook_utils")
    if existing is not None:
        return existing
    sp = Path(__file__).resolve()
    if len(sp.parents) >= 4:
        repo_root = str(sp.parents[3])
        if repo_root not in sys.path:
            sys.path.insert(0, repo_root)
    try:
        from awkit import hook_utils as mod
        return mod
    except ImportError:
        import hook_utils as mod  # type: ignore[import-not-found]
        return mod


_hu = _load_hook_utils()
EXIT_ALLOW: int = _hu.EXIT_ALLOW
HOOK_BUS_ENV: str = _hu.HOOK_BUS_ENV
cmd_basename = _hu.cmd_basename
configure_stdio = _hu.configure_stdio
emit_block = _hu.emit_block
extract_bash_command = _hu.extract_bash_command
extract_edit_inputs = _hu.extract_edit_inputs
extract_redirection_targets = _hu.extract_redirection_targets
extract_shell_wrapper_command = _hu.extract_shell_wrapper_command
extract_ssh_remote_command = _hu.extract_ssh_remote_command
normalize_repo_rel = _hu.normalize_repo_rel
parse_stdin_json = _hu.parse_stdin_json
path_eq = _hu.path_eq
read_stdin_text = _hu.read_stdin_text
resolve_format = _hu.resolve_format
resolve_project_root = _hu.resolve_project_root
split_shell_segments = _hu.split_shell_segments
strip_leading_wrappers = _hu.strip_leading_wrappers
tokenize_segment = _hu.tokenize_segment

PART_B_RE = re.compile(r"(<!--\s*KIT:PART-B BEGIN[^>]*-->.*?<!--\s*KIT:PART-B END\s*-->)", re.DOTALL)
PART_B_MARKER_RE = re.compile(r"KIT:PART-B", re.IGNORECASE)
PART_B_HEADING_RE = re.compile(r"(?m)^\s*(?:#\s+Part\s+B\b|##\s+B[1-5]\.)")
USER_RULE_LINE_RE = re.compile(r"^\s*-\s+\[U\]")

MANIFEST_REL_PATH = ".awkit/manifest.json"
HOST_ALLOWED_PY_PREFIXES = (".awkit/", "tests/")
CORE_MANAGED_PROTECTED: frozenset[str] = frozenset({
    ".docker/compose.yml",
    ".docker/Dockerfile.dockerignore",
    ".docker/README.md",
})
ALWAYS_PROTECTED_PLUGINS: frozenset[str] = frozenset({"agent-hooks", "remote-docker"})

PYTHON_BIN_RE = re.compile(r"^(?:python(?:\d+(?:\.\d+)*)?|py)$")
PY_LAUNCHER_VER_RE = re.compile(r"^-\d+(?:\.\d+)?(?:-\d+)?$")
PY_SRC_IMPORT_RE = re.compile(r"(?:^|[;\s])(?:from\s+src(?:\.|\s+import)|import\s+src(?:\b|\.))")

GIT_GLOBAL_OPTS_WITH_ARG = frozenset({
    "-C",
    "-c",
    "--git-dir",
    "--work-tree",
    "--namespace",
    "--super-prefix",
    "--config-env",
})
PYTHON_OPTS_WITH_ARG = frozenset({"-W", "-X", "--check-hash-based-pycs"})
DOCKER_GLOBAL_OPTS_WITH_ARG = frozenset({
    "-H",
    "--host",
    "--config",
    "-c",
    "--context",
    "-l",
    "--log-level",
    "--tlscacert",
    "--tlscert",
    "--tlskey",
})
COMPOSE_OPTS_WITH_ARG = frozenset({
    "-f",
    "--file",
    "-p",
    "--project-name",
    "--project-directory",
    "--env-file",
    "--profile",
    "--ansi",
    "--progress",
    "--parallel",
})
DOCKER_EXEC_OPTS_WITH_ARG = frozenset({
    "-e",
    "--env",
    "--env-file",
    "-u",
    "--user",
    "-w",
    "--workdir",
    "--index",
    "--detach-keys",
    "-v",
    "--volume",
    "--entrypoint",
    "--name",
    "-l",
    "--label",
    "-p",
    "--publish",
    "--network",
    "--net",
    "-m",
    "--memory",
    "--gpus",
    "--cpus",
    "--mount",
    "--platform",
    "-h",
    "--hostname",
    "--add-host",
    "--ipc",
    "--pid",
    "--uts",
    "--ulimit",
    "--shm-size",
    "--restart",
    "--pull",
    "--runtime",
    "--device",
    "--cap-add",
    "--cap-drop",
    "--security-opt",
    "--tmpfs",
    "--expose",
    "--log-driver",
    "--log-opt",
})
CP_MV_OPTS_WITH_ARG = frozenset({"-t", "--target-directory", "-S", "--suffix"})
PS_WRITE_PATH_OPTS = frozenset({"-path", "-literalpath", "-filepath"})
PS_WRITE_VALUE_OPTS = frozenset({
    "-value",
    "-encoding",
    "-width",
    "-filter",
    "-include",
    "-exclude",
    "-credential",
    "-delimiter",
    "-stream",
})
PS_REMOVE_VALUE_OPTS = frozenset({"-filter", "-include", "-exclude", "-credential", "-stream"})


def _is_manifest_path(rel: str) -> bool:
    return path_eq(rel, MANIFEST_REL_PATH)


def _is_agents_root_path(rel: str) -> bool:
    return path_eq(rel, "AGENTS.md")


def _is_env_secret_path(rel: str) -> bool:
    norm = rel.lower() if os.name == "nt" else rel
    if norm in (".docker/.env", ".env"):
        return True
    name = norm.rsplit("/", 1)[-1]
    if name == ".env":
        return True
    if name.startswith(".env.") and name != ".env.example":
        return True
    return False


def _load_manifest_protection_sets(root: Path) -> tuple[set[str], set[str]]:
    """返回 (受管文件路径集合, 内置受保护插件 ID 集合)。"""
    managed: set[str] = set(CORE_MANAGED_PROTECTED)
    builtin_plugins: set[str] = set(ALWAYS_PROTECTED_PLUGINS)
    try:
        from awkit.plugin_runtime import _default_builtin_plugins_dir

        b_dir = _default_builtin_plugins_dir()
        if b_dir.is_dir():
            for entry in b_dir.iterdir():
                if entry.is_dir() and not entry.name.startswith(".") and (entry / "plugin.json").is_file():
                    builtin_plugins.add(entry.name)
    except Exception:
        pass
    mp = root / MANIFEST_REL_PATH
    if mp.is_file():
        try:
            obj = json.loads(mp.read_text(encoding="utf-8-sig"))
        except Exception:
            obj = None
        if isinstance(obj, dict):
            m_map = obj.get("managed")
            if isinstance(m_map, dict):
                for rel_k in m_map:
                    if isinstance(rel_k, str) and rel_k.strip():
                        managed.add(rel_k.strip().replace("\\", "/"))
            p_map = obj.get("plugins")
            if isinstance(p_map, dict):
                for pid, pmeta in p_map.items():
                    if isinstance(pid, str) and isinstance(pmeta, dict) and pmeta.get("source") == "builtin":
                        builtin_plugins.add(pid)
            ep_list = obj.get("enabled_plugins")
            if isinstance(ep_list, list):
                for pid in ep_list:
                    if isinstance(pid, str) and pid.strip():
                        builtin_plugins.add(pid.strip())
    return managed, builtin_plugins


def _check_protected_edit_path(
    root: Path,
    rel: str,
    *,
    allow_existing_release_dir: bool = False,
    block_releases_always: bool = False,
) -> str | None:
    if _is_manifest_path(rel):
        return f"禁止直接编辑机器生成的清单文件 {rel}（该文件仅由模板工具维护，AI 不得手工修改）。"
    if _is_env_secret_path(rel):
        return f"B3 安全红线阻断直接编辑本机环境或密钥文件 {rel}（须由人类维护，缺变量时请告知人类需补全的变量名）。"

    norm_rel = rel.lower() if os.name == "nt" else rel
    if norm_rel == "reference" or norm_rel.startswith("reference/"):
        return f"B5 只读资料保护阻断修改或删除外部原始资料 {rel}（reference/ 一律只读，如需加工请复制到工作目录）。"
    if norm_rel == "releases" or norm_rel.startswith("releases/"):
        target_fp = root / rel
        if block_releases_always:
            return f"B2 对外冻结归档保护阻断删除、移动或还原 {rel}（releases/ 仅允许按指令追加新归档，既有冻结文件须由人类管理）。"
        if target_fp.exists() or target_fp.is_symlink():
            if not (allow_existing_release_dir and target_fp.is_dir()):
                return f"B2 对外冻结归档保护阻断改写或覆盖已冻结文件 {rel}（如需新版本请在 releases/ 下新建批次或新文件名）。"
    if norm_rel == ".git" or norm_rel.startswith(".git/"):
        return f"B3 安全红线阻断直接篡改 Git 内部元数据或钩子文件 {rel}。"
    if any(
        path_eq(rel, hp)
        for hp in (".claude/settings.json", ".claude/settings.local.json", ".cursor/hooks.json", ".vscode/tasks.json")
    ):
        return f"安全护栏自保护阻断直接修改客户端钩子或自动任务配置 {rel}（需由人类维护或通过 `awkit hook install` 显式管理）。"
    if any(path_eq(rel, bp) for bp in ("CLAUDE.md", "GEMINI.md", ".github/copilot-instructions.md")):
        return f"安全护栏阻断直接修改工具桥接入口文件 {rel}（桥接文件由 awkit 生成并仅指向 AGENTS.md，禁止注入额外指令）。"

    role = os.environ.get("AWKIT_AGENT_ROLE", "").strip().lower()
    if role == "subagent":
        is_tmp = norm_rel == ".awkit/tmp" or norm_rel.startswith(".awkit/tmp/")
        is_gov = (
            path_eq(rel, "README.md")
            or _is_agents_root_path(rel)
            or norm_rel.endswith("/agents.md")
            or path_eq(rel, "docs/dev/decisions.md")
            or path_eq(rel, "docs/dev/issues.md")
            or path_eq(rel, "docs/dev/changelog.md")
            or (not is_tmp and (norm_rel == ".awkit" or norm_rel.startswith(".awkit/")))
        )
        if is_gov:
            return (
                f"B4 父子 Agent 单一写口规范阻断子 Agent (AWKIT_AGENT_ROLE=subagent) 修改治理/交接文件 {rel}"
                "（仅允许返回结果由父 AI 统一验收更新）。"
            )

    raw_scope = os.environ.get("AWKIT_WRITE_SCOPE", "").strip()
    if raw_scope:
        is_tmp = norm_rel == ".awkit/tmp" or norm_rel.startswith(".awkit/tmp/")
        if not is_tmp:
            prefixes = [
                p.strip().replace("\\", "/").strip("/")
                for p in raw_scope.split(",")
                if p.strip().replace("\\", "/").strip("/")
            ]
            if prefixes:
                allowed = False
                for pref in prefixes:
                    p_cmp = pref.lower() if os.name == "nt" else pref
                    if norm_rel == p_cmp or norm_rel.startswith(p_cmp + "/"):
                        allowed = True
                        break
                if not allowed:
                    return f"并发写范围隔离 (AWKIT_WRITE_SCOPE={raw_scope}) 阻断越界修改 {rel}。"

    managed_files, builtin_plugins = _load_manifest_protection_sets(root)
    for m_rel in managed_files:
        if path_eq(rel, m_rel):
            return f"禁止直接编辑模板受管 🔒 文件 {rel}（调参请修改 .awkit/config.json 或 .docker/compose.override.yml）。"

    if norm_rel.startswith(".awkit/plugins/"):
        parts = rel.split("/")
        if len(parts) >= 3:
            pid = parts[2]
            if any(path_eq(pid, bp) for bp in ALWAYS_PROTECTED_PLUGINS):
                return f"禁止直接修改受保护内置插件目录 {rel}（AI 不可篡改内置护栏脚本）。"
            if len(parts) == 4 and path_eq(parts[3], "plugin.json") and any(path_eq(pid, bp) for bp in builtin_plugins):
                return f"禁止在 {rel} 伪造内置插件 plugin.json 遮蔽内置插件（单文件定制请使用 awkit plugin export）。"
    return None


def _find_sec0_end(agents_txt: str) -> int:
    candidates: list[int] = []
    m = PART_B_RE.search(agents_txt)
    if m:
        candidates.append(m.start(1))
    m_pa = re.search(r"^# Part A\b", agents_txt, re.MULTILINE)
    if m_pa:
        candidates.append(m_pa.start())
    m_pb = re.search(r"^# Part B\b", agents_txt, re.MULTILINE)
    if m_pb:
        candidates.append(m_pb.start())
    return min(candidates) if candidates else len(agents_txt)


def _extract_sec0_raw(agents_txt: str) -> str:
    return agents_txt[: _find_sec0_end(agents_txt)].replace("\r\n", "\n").strip()


def _extract_part_b_trailing(agents_txt: str) -> str:
    m = PART_B_RE.search(agents_txt)
    if not m:
        return ""
    return agents_txt[m.end(1) :].strip()


def _extract_user_rule_lines(agents_txt: str) -> Counter[str]:
    """提取 AGENTS.md 中非代码块、非 HTML 注释里的 `- [U]` 人类定制条目。"""
    cleaned = re.sub(r"```[\s\S]*?```", "", agents_txt.replace("\r\n", "\n"))
    cleaned = re.sub(r"<!--[\s\S]*?-->", "", cleaned)
    rules: Counter[str] = Counter()
    for line in cleaned.splitlines():
        if USER_RULE_LINE_RE.match(line):
            rules[line.strip()] += 1
    return rules


def _check_user_rules_preserved(orig_rules: Counter[str], new_txt: str) -> str | None:
    if not orig_rules:
        return None
    new_rules = _extract_user_rule_lines(new_txt)
    for rule_line, count in orig_rules.items():
        if new_rules.get(rule_line, 0) < count:
            preview = rule_line[:48] + ("…" if len(rule_line) > 48 else "")
            return f"禁止删除或修改 AGENTS.md 中带 [U] 的人类定制规则条目（AI 仅可建议）: {preview}"
    return None


def _check_agents_readonly(
    root: Path,
    content: str | None,
    edits: list[tuple[str, str, bool]],
) -> str | None:
    agents_path = root / "AGENTS.md"
    existing_txt = ""
    if agents_path.is_file():
        try:
            existing_txt = agents_path.read_text(encoding="utf-8-sig").replace("\r\n", "\n")
        except OSError:
            existing_txt = ""
    orig_m = PART_B_RE.search(existing_txt) if existing_txt else None
    orig_sec0 = _extract_sec0_raw(existing_txt) if orig_m else ""
    orig_trailing = _extract_part_b_trailing(existing_txt) if orig_m else ""
    orig_u_rules = _extract_user_rule_lines(existing_txt) if existing_txt else Counter()

    if content is not None:
        new_txt = content.replace("\r\n", "\n")
        if orig_m is not None:
            new_m = PART_B_RE.search(new_txt)
            if new_m is None:
                return "禁止删除或破坏 AGENTS.md 中的 KIT:PART-B 🔒 只读标记块。"
            if new_m.group(1) != orig_m.group(1):
                return "禁止修改 AGENTS.md 的 Part B 🔒 只读区内容（定制规则请写在 Part A A1 `[U]` 条目）。"
            if _extract_sec0_raw(new_txt) != orig_sec0:
                return "禁止修改 AGENTS.md 的 0. 阅读须知 🔒 只读区内容。"
            new_trailing = _extract_part_b_trailing(new_txt)
            if new_trailing and new_trailing != orig_trailing:
                return "禁止在 AGENTS.md 的 KIT:PART-B END 之外插入未授权内容。"
        elif PART_B_MARKER_RE.search(new_txt):
            return "禁止直接写入或篡改 AGENTS.md 的 KIT:PART-B 标记块。"
        u_err = _check_user_rules_preserved(orig_u_rules, new_txt)
        if u_err is not None:
            return u_err

    if edits:
        sim_txt = existing_txt
        sec0_slice = existing_txt[: _find_sec0_end(existing_txt)] if orig_m is not None else ""
        part_b_slice = orig_m.group(1) if orig_m is not None else ""
        for old_s, new_s, rep_all in edits:
            old_norm = old_s.replace("\r\n", "\n")
            new_norm = new_s.replace("\r\n", "\n")
            if old_norm == new_norm:
                continue
            if PART_B_MARKER_RE.search(old_norm) or PART_B_MARKER_RE.search(new_norm):
                return "禁止触碰 AGENTS.md 中的 KIT:PART-B 标记块。"
            if PART_B_HEADING_RE.search(old_norm) or PART_B_HEADING_RE.search(new_norm):
                return "禁止修改 AGENTS.md 中的 Part B 🔒 章节内容。"
            if orig_m is not None and old_norm:
                if old_norm in sec0_slice or old_norm in part_b_slice:
                    return "禁止修改 AGENTS.md 的 Part B / 0. 阅读须知 🔒 只读区内容。"
                if old_norm in sim_txt:
                    if rep_all:
                        sim_txt = sim_txt.replace(old_norm, new_norm)
                    else:
                        sim_txt = sim_txt.replace(old_norm, new_norm, 1)

        if orig_m is not None and sim_txt != existing_txt:
            new_m = PART_B_RE.search(sim_txt)
            if new_m is None or new_m.group(1) != orig_m.group(1):
                return "编辑结果篡改了 AGENTS.md 的 Part B 🔒 只读区内容。"
            if _extract_sec0_raw(sim_txt) != orig_sec0:
                return "编辑结果篡改了 AGENTS.md 的 0. 阅读须知 🔒 只读区内容。"
            new_trailing = _extract_part_b_trailing(sim_txt)
            if new_trailing and new_trailing != orig_trailing:
                return "编辑结果在 AGENTS.md 的 KIT:PART-B END 之外引入了未授权内容。"
        if sim_txt != existing_txt:
            u_err = _check_user_rules_preserved(orig_u_rules, sim_txt)
            if u_err is not None:
                return u_err

    return None


def _cmd_session_start(args: argparse.Namespace) -> int:
    in_bus = os.environ.get(HOOK_BUS_ENV) == "1"
    raw_stdin = read_stdin_text(wait_ms=150 if in_bus else (0 if args.format != "auto" else 50))
    payload, _ = parse_stdin_json(raw_stdin)
    root = resolve_project_root(args.root, payload, Path(__file__))
    fmt = resolve_format(args.format, payload)

    awkit_bin = shutil.which("awkit")
    cmd = [awkit_bin, "brief", "--dest", str(root)] if awkit_bin else [sys.executable, "-m", "awkit", "brief", "--dest", str(root)]
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    try:
        res = subprocess.run(
            cmd,
            cwd=str(root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            timeout=15,
            check=False,
        )
        out = (res.stdout or "").strip()
        err = (res.stderr or "").strip()
        if res.returncode == 0 and out:
            snapshot = f"{out}\n{err}" if err else out
        elif res.returncode != 0:
            detail = err or out or f"exit code {res.returncode}"
            snapshot = f"[agent-hooks] 开工快照执行返回非零状态（不阻断会话）: {detail}"
        else:
            snapshot = "[agent-hooks] awkit brief 未输出内容。"
    except (OSError, subprocess.SubprocessError) as exc:
        snapshot = f"[agent-hooks] 开工快照执行异常（不阻断会话）: {exc}"

    if fmt == "claude":
        print(
            json.dumps(
                {
                    "hookSpecificOutput": {
                        "hookEventName": "SessionStart",
                        "additionalContext": snapshot,
                    }
                },
                ensure_ascii=False,
            )
        )
    elif fmt == "cursor":
        print(json.dumps({"additional_context": snapshot}, ensure_ascii=False))
    else:
        print(snapshot)
    return EXIT_ALLOW


def _cmd_pre_edit(args: argparse.Namespace) -> int:
    in_bus = os.environ.get(HOOK_BUS_ENV) == "1"
    wait_ms = 150 if (args.path is None or in_bus) else 20
    raw_stdin = read_stdin_text(wait_ms=wait_ms)
    payload, json_err = parse_stdin_json(raw_stdin)
    if json_err is not None:
        if not args.path:
            return emit_block(f"pre-edit 收到非法 stdin JSON（fail-closed）: {json_err}")
        print(f"[WARN] pre-edit 忽略非法 stdin JSON（已使用 --path）: {json_err}", file=sys.stderr)

    root = resolve_project_root(args.root, payload, Path(__file__))
    stdin_path, content, edits = extract_edit_inputs(payload)
    target_raw = args.path or stdin_path
    if not target_raw or not target_raw.strip():
        return EXIT_ALLOW

    rel, in_repo = normalize_repo_rel(root, target_raw)
    if not in_repo or not rel:
        return EXIT_ALLOW

    prot_err = _check_protected_edit_path(root, rel)
    if prot_err is not None:
        return emit_block(prot_err)

    if _is_agents_root_path(rel):
        agents_err = _check_agents_readonly(root, content, edits)
        if agents_err is not None:
            return emit_block(agents_err)

    if path_eq(rel, "README.md"):
        rm_path = root / "README.md"
        if rm_path.is_file():
            try:
                cur_rm = rm_path.read_text(encoding="utf-8-sig").replace("\r\n", "\n")
            except OSError:
                cur_rm = ""
            if re.search(r"^##\s+当前进展\b", cur_rm, re.MULTILINE):
                sim_rm = content.replace("\r\n", "\n") if content is not None else cur_rm
                if content is None and edits:
                    for old_s, new_s, rep_all in edits:
                        o_n = old_s.replace("\r\n", "\n")
                        n_n = new_s.replace("\r\n", "\n")
                        if o_n and o_n in sim_rm:
                            sim_rm = sim_rm.replace(o_n, n_n) if rep_all else sim_rm.replace(o_n, n_n, 1)
                if (content is not None or edits) and not re.search(r"^##\s+当前进展\b", sim_rm, re.MULTILINE):
                    return emit_block("禁止删除或重命名 README.md 中的 '## 当前进展' 交接锚点章节（仅可更新章节内进展条目）。")

    return EXIT_ALLOW


def _extract_docker_inner_tokens(tokens: list[str]) -> list[str] | None:
    """若命令为 docker compose [-f ...] exec/run 或 docker exec/run，返回容器内命令片段；否则返回 None。"""
    if not tokens:
        return None
    base = cmd_basename(tokens[0])
    if base == "docker-compose":
        i = 1
        while i < len(tokens) and tokens[i].startswith("-"):
            if tokens[i] in COMPOSE_OPTS_WITH_ARG and i + 1 < len(tokens):
                i += 2
            else:
                i += 1
        if i >= len(tokens) or tokens[i] not in ("exec", "run"):
            return None
        i += 1
    elif base == "docker":
        i = 1
        while i < len(tokens) and tokens[i].startswith("-"):
            if tokens[i] in DOCKER_GLOBAL_OPTS_WITH_ARG and i + 1 < len(tokens):
                i += 2
            else:
                i += 1
        if i >= len(tokens):
            return None
        if tokens[i] == "compose":
            i += 1
            while i < len(tokens) and tokens[i].startswith("-"):
                if tokens[i] in COMPOSE_OPTS_WITH_ARG and i + 1 < len(tokens):
                    i += 2
                else:
                    i += 1
            if i >= len(tokens) or tokens[i] not in ("exec", "run"):
                return None
            i += 1
        elif tokens[i] in ("exec", "run"):
            i += 1
        else:
            return None
    else:
        return None

    while i < len(tokens) and tokens[i].startswith("-"):
        if tokens[i] == "--":
            i += 1
            break
        if tokens[i] in DOCKER_EXEC_OPTS_WITH_ARG and i + 1 < len(tokens):
            i += 2
        else:
            i += 1
    if i < len(tokens):
        i += 1
    return tokens[i:]


def _check_destructive_git(tokens: list[str], root: Path | None = None) -> str | None:
    if not tokens or cmd_basename(tokens[0]) != "git":
        return None
    i = 1
    n = len(tokens)
    while i < n:
        tok = tokens[i]
        if tok in GIT_GLOBAL_OPTS_WITH_ARG:
            i += 2
            continue
        if tok.startswith("-"):
            i += 1
            continue
        break
    if i >= n:
        return None
    subcmd = tokens[i]
    rest = tokens[i + 1 :]

    if subcmd == "push":
        for tok in rest:
            if tok == "--":
                break
            if tok == "--force" or (tok.startswith("-") and not tok.startswith("--") and "f" in tok[1:]):
                return "B3 安全红线阻断高危 Git 命令: 禁止未经明确同意执行 `git push --force` / `git push -f`。"
    elif subcmd == "reset":
        for tok in rest:
            if tok == "--":
                break
            if tok == "--hard":
                return "B3 安全红线阻断高危 Git 命令: 禁止未经明确同意执行 `git reset --hard`。"
    elif subcmd in ("checkout", "restore") and root is not None:
        path_args: list[str] = []
        if "--" in rest:
            dd_idx = rest.index("--")
            path_args.extend(rest[dd_idx + 1 :])
        elif subcmd == "restore":
            j = 0
            while j < len(rest):
                rtok = rest[j]
                if rtok in ("-s", "--source"):
                    j += 2
                    continue
                if rtok.startswith("-"):
                    j += 1
                    continue
                path_args.append(rtok)
                j += 1
        for pt in path_args:
            err = _check_protected_shell_target(
                root, pt, f"Git 还原受保护文件 (git {subcmd})", block_releases_always=True
            )
            if err is not None:
                return err
    return None


def _check_destructive_rm(tokens: list[str]) -> str | None:
    if not tokens:
        return None
    base = cmd_basename(tokens[0])
    if base == "rm":
        has_recursive = False
        has_force = False
        for tok in tokens[1:]:
            if tok == "--":
                break
            tl = tok.lower()
            if tl in ("--recursive", "-recurse"):
                has_recursive = True
            elif tl in ("--force", "-force"):
                has_force = True
            elif tok.startswith("-") and not tok.startswith("--") and len(tok) > 1:
                flags = tok[1:]
                if "r" in flags or "R" in flags:
                    has_recursive = True
                if "f" in flags:
                    has_force = True
        if has_recursive and has_force:
            return "B3 安全红线阻断高危删除命令: 禁止未经明确同意执行 `rm -rf` / 递归强制删除。"
        return None

    if base in ("remove-item", "ri"):
        has_recursive = False
        has_force = False
        for tok in tokens[1:]:
            if tok == "--":
                break
            tl = tok.lower()
            if tl == "--recursive" or (tl.startswith("-") and not tl.startswith("--") and len(tl) >= 2 and "-recurse".startswith(tl)):
                has_recursive = True
            elif tl == "--force" or (tl.startswith("-") and not tl.startswith("--") and len(tl) >= 2 and "-force".startswith(tl)):
                has_force = True
        if has_recursive and has_force:
            return "B3 安全红线阻断高危删除命令: 禁止未经明确同意执行 `Remove-Item -Recurse -Force` / 递归强制删除。"
    return None


def _check_protected_shell_target(
    root: Path,
    raw_tgt: str,
    action_desc: str,
    *,
    allow_existing_release_dir: bool = False,
    block_releases_always: bool = False,
) -> str | None:
    cleaned = raw_tgt.strip()
    if not cleaned or cleaned in ("/dev/null", "NUL", "nul", "-"):
        return None
    norm_raw = cleaned.replace("\\", "/")
    if norm_raw.startswith("/workspace/"):
        norm_raw = norm_raw[len("/workspace/") :]
    rel, in_repo = normalize_repo_rel(root, norm_raw)
    if not in_repo or not rel:
        return None
    if _is_agents_root_path(rel):
        return (
            f"{action_desc}命中只读保护: 禁止通过 Shell 命令直接覆写/修改 AGENTS.md"
            "（以免破坏 Part B 🔒 / [U] 规则；请通过编辑器工具局部更新 Part A ✏️）。"
        )
    prot_err = _check_protected_edit_path(
        root,
        rel,
        allow_existing_release_dir=allow_existing_release_dir,
        block_releases_always=block_releases_always,
    )
    if prot_err is not None:
        return f"{action_desc}命中只读保护: {prot_err}"
    return None


def _check_protected_shell_writes(root: Path, seg: str, tokens: list[str]) -> str | None:
    """拦截通过未加引号 Shell 输出重定向或 `tee` 改写受保护文件（AGENTS.md、.docker/.env、.awkit/manifest.json、受管文件与钩子配置等）。"""
    write_targets: list[str] = extract_redirection_targets(seg) if seg else []

    if tokens and cmd_basename(tokens[0]) == "tee":
        after_dd = False
        for tok in tokens[1:]:
            if not after_dd and tok == "--":
                after_dd = True
                continue
            if not after_dd and tok.startswith("-"):
                continue
            write_targets.append(tok)

    for raw_tgt in write_targets:
        err = _check_protected_shell_target(root, raw_tgt, "Shell 写入重定向")
        if err is not None:
            return err
    return None


def _check_protected_shell_mutations(root: Path, tokens: list[str]) -> str | None:
    """拦截通过 sed -i、cp/mv、PowerShell Set-Content/Out-File/Add-Content/Remove-Item 改写或删除受保护文件。"""
    if not tokens:
        return None
    base = cmd_basename(tokens[0])

    if base == "sed":
        in_place = False
        has_script_opt = False
        positional: list[str] = []
        after_dd = False
        i = 1
        n = len(tokens)
        while i < n:
            tok = tokens[i]
            if after_dd:
                positional.append(tok)
                i += 1
                continue
            if tok == "--":
                after_dd = True
                i += 1
                continue
            if tok == "--in-place" or tok.startswith("--in-place="):
                in_place = True
                i += 1
                continue
            if tok in ("-e", "--expression", "-f", "--file"):
                has_script_opt = True
                i += 2
                continue
            if tok.startswith(("--expression=", "--file=")):
                has_script_opt = True
                i += 1
                continue
            if tok in ("-l", "--line-length"):
                i += 2
                continue
            if tok.startswith("-") and not tok.startswith("--") and len(tok) > 1:
                flags = tok[1:]
                for pos, ch in enumerate(flags):
                    if ch == "i":
                        in_place = True
                        break
                    if ch in ("e", "f"):
                        has_script_opt = True
                        if pos == len(flags) - 1:
                            i += 1
                        break
                    if ch == "l":
                        if pos == len(flags) - 1:
                            i += 1
                        break
                i += 1
                continue
            positional.append(tok)
            i += 1
        if not in_place:
            return None
        targets = positional
        if not has_script_opt and targets:
            # 兼容 GNU `sed -i 's/a/b/' file` 与 BSD `sed -i '' 's/a/b/' file`
            if targets[0] == "" and len(targets) >= 2:
                targets = targets[2:]
            else:
                targets = targets[1:]
        for tgt in targets:
            err = _check_protected_shell_target(root, tgt, "Shell 原地修改 (sed -i)")
            if err is not None:
                return err
        return None

    if base in ("cp", "mv"):
        target_dir: str | None = None
        positional = []
        after_dd = False
        i = 1
        n = len(tokens)
        while i < n:
            tok = tokens[i]
            if after_dd:
                positional.append(tok)
                i += 1
                continue
            if tok == "--":
                after_dd = True
                i += 1
                continue
            if tok in ("-t", "--target-directory"):
                if i + 1 < n:
                    target_dir = tokens[i + 1]
                i += 2
                continue
            if tok.startswith("--target-directory="):
                target_dir = tok.split("=", 1)[1]
                i += 1
                continue
            if tok.startswith("-t") and len(tok) > 2:
                target_dir = tok[2:]
                i += 1
                continue
            if tok in CP_MV_OPTS_WITH_ARG:
                i += 2
                continue
            if tok.startswith("-") and tok != "-":
                i += 1
                continue
            positional.append(tok)
            i += 1

        dst_candidates: list[tuple[str, bool]] = []
        sources: list[str] = []
        if target_dir is not None:
            sources = positional
            dst_candidates.append((target_dir, True))
            base_dir = target_dir.replace("\\", "/").rstrip("/")
            for src in sources:
                src_name = src.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]
                if src_name:
                    dst_candidates.append((f"{base_dir}/{src_name}" if base_dir else src_name, False))
        elif len(positional) >= 2:
            sources = positional[:-1]
            dst = positional[-1]
            dst_norm = dst.replace("\\", "/")
            if dst_norm in ("/workspace", "/workspace/"):
                dst_probe = "."
            elif dst_norm.startswith("/workspace/"):
                dst_probe = dst_norm[len("/workspace/") :]
            else:
                dst_probe = dst_norm
            dst_rel, dst_in_repo = normalize_repo_rel(root, dst_probe)
            is_dst_dir = (
                dst_norm.endswith("/")
                or dst_norm in (".", "..")
                or len(sources) > 1
                or (dst_in_repo and dst_rel is not None and (root / dst_rel).is_dir())
            )
            dst_candidates.append((dst, is_dst_dir))
            if is_dst_dir:
                prefix = dst_norm.rstrip("/")
                for src in sources:
                    src_name = src.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]
                    if src_name:
                        dst_candidates.append((f"{prefix}/{src_name}" if prefix else src_name, False))

        for dst_cand, cand_is_dir in dst_candidates:
            err = _check_protected_shell_target(
                root, dst_cand, f"Shell 文件操作 ({base})", allow_existing_release_dir=cand_is_dir
            )
            if err is not None:
                return err
        if base == "mv":
            for src in sources:
                err = _check_protected_shell_target(
                    root, src, "Shell 移动受保护文件 (mv)", block_releases_always=True
                )
                if err is not None:
                    return err
        return None

    if base in ("set-content", "out-file", "add-content"):
        explicit_paths: list[str] = []
        positional = []
        i = 1
        n = len(tokens)
        while i < n:
            tok = tokens[i]
            tl = tok.lower()
            if tok == "--":
                positional.extend(tokens[i + 1 :])
                break
            if ":" in tl and tl.split(":", 1)[0] in PS_WRITE_PATH_OPTS:
                explicit_paths.append(tok.split(":", 1)[1])
                i += 1
                continue
            if tl in PS_WRITE_PATH_OPTS:
                if i + 1 < n:
                    explicit_paths.append(tokens[i + 1])
                i += 2
                continue
            if ":" in tl and tl.split(":", 1)[0] in PS_WRITE_VALUE_OPTS:
                i += 1
                continue
            if tl in PS_WRITE_VALUE_OPTS:
                i += 2
                continue
            if tok.startswith("-"):
                i += 1
                continue
            positional.append(tok)
            i += 1
        targets = explicit_paths if explicit_paths else (positional[:1] if positional else [])
        for tgt in targets:
            err = _check_protected_shell_target(root, tgt, f"PowerShell 写入命令 ({tokens[0]})")
            if err is not None:
                return err
        return None

    if base in ("remove-item", "ri"):
        del_targets: list[str] = []
        i = 1
        n = len(tokens)
        while i < n:
            tok = tokens[i]
            tl = tok.lower()
            if tok == "--":
                del_targets.extend(tokens[i + 1 :])
                break
            if ":" in tl and tl.split(":", 1)[0] in ("-path", "-literalpath"):
                del_targets.append(tok.split(":", 1)[1])
                i += 1
                continue
            if tl in ("-path", "-literalpath"):
                if i + 1 < n:
                    del_targets.append(tokens[i + 1])
                i += 2
                continue
            if ":" in tl and tl.split(":", 1)[0] in PS_REMOVE_VALUE_OPTS:
                i += 1
                continue
            if tl in PS_REMOVE_VALUE_OPTS:
                i += 2
                continue
            if tok.startswith("-"):
                i += 1
                continue
            del_targets.append(tok)
            i += 1
        for tgt in del_targets:
            err = _check_protected_shell_target(
                root, tgt, f"PowerShell 删除命令 ({tokens[0]})", block_releases_always=True
            )
            if err is not None:
                return err
        return None

    if base in ("rm", "unlink", "del", "erase"):
        rm_targets: list[str] = []
        after_dd = False
        for tok in tokens[1:]:
            if not after_dd and tok == "--":
                after_dd = True
                continue
            if not after_dd and tok.startswith("-") and tok != "-":
                continue
            rm_targets.append(tok)
        for tgt in rm_targets:
            err = _check_protected_shell_target(
                root, tgt, f"Shell 删除受保护文件 ({base})", block_releases_always=True
            )
            if err is not None:
                return err
        return None

    return None


def _check_host_business_python(root: Path, tokens: list[str]) -> str | None:
    if not tokens:
        return None
    base = cmd_basename(tokens[0])
    if not PYTHON_BIN_RE.match(base):
        return None

    i = 1
    n = len(tokens)
    while i < n:
        tok = tokens[i]
        if tok == "--":
            i += 1
            break
        if tok in PYTHON_OPTS_WITH_ARG:
            i += 2
            continue
        if base == "py" and PY_LAUNCHER_VER_RE.match(tok):
            i += 1
            continue
        if tok.startswith("--"):
            i += 1
            continue
        if tok.startswith("-") and len(tok) > 1:
            flags = tok[1:]
            consumed_next = False
            for pos, ch in enumerate(flags):
                if ch in ("W", "X"):
                    if pos == len(flags) - 1:
                        consumed_next = True
                    break
                if ch == "c":
                    code = flags[pos + 1 :] if pos + 1 < len(flags) else (tokens[i + 1] if i + 1 < n else "")
                    if code and PY_SRC_IMPORT_RE.search(code):
                        return (
                            "B5 容器沙箱规范阻断宿主机内联导入业务代码: `python -c ... src ...`"
                            "（业务代码请通过 `docker compose -f .docker/compose.yml exec box python ...` 在容器内执行）。"
                        )
                    return None
                if ch == "m":
                    mod_name = (flags[pos + 1 :] if pos + 1 < len(flags) else (tokens[i + 1] if i + 1 < n else "")).strip()
                    if mod_name == "src" or mod_name.startswith("src."):
                        return (
                            f"B5 容器沙箱规范阻断宿主机业务 Python 执行: `{tokens[0]} -m {mod_name}`"
                            "（请改用 `docker compose -f .docker/compose.yml exec box python ...` 在容器内执行）。"
                        )
                    return None
            i += 2 if consumed_next else 1
            continue
        break

    if i >= n:
        return None

    script_tok = tokens[i].strip()
    if not script_tok:
        return None

    norm_script = script_tok.replace("\\", "/")
    while norm_script.startswith("./"):
        norm_script = norm_script[2:]

    rel, in_repo = normalize_repo_rel(root, script_tok)
    target = rel if (in_repo and rel) else norm_script
    target_cmp = target.lower() if os.name == "nt" else target

    if target_cmp.startswith(HOST_ALLOWED_PY_PREFIXES):
        return None
    if target_cmp == "src" or target_cmp.startswith("src/"):
        return (
            f"容器沙箱规范阻断宿主机业务 Python 执行: `{script_tok}`"
            "（业务代码请通过 `docker compose -f .docker/compose.yml exec box python ...` 在容器内运行；仅 `.awkit/` 与 `tests/` 允许宿主机直跑）。"
        )
    return None


def _extract_awkit_subtokens(tokens: list[str]) -> list[str] | None:
    if not tokens:
        return None
    base = cmd_basename(tokens[0])
    if base in ("awkit", "agent-workspace-kit"):
        return tokens[1:]
    if PYTHON_BIN_RE.match(base):
        i = 1
        n = len(tokens)
        while i < n:
            tok = tokens[i]
            if tok == "-m" and i + 1 < n and tokens[i + 1] in ("awkit", "awkit.cli"):
                return tokens[i + 2 :]
            if tok.startswith("-m") and tok[2:] in ("awkit", "awkit.cli"):
                return tokens[i + 1 :]
            if not tok.startswith("-"):
                break
            i += 1
    return None


def _check_destructive_awkit(tokens: list[str]) -> str | None:
    sub = _extract_awkit_subtokens(tokens)
    if not sub:
        return None
    cmd = sub[0]
    rest = sub[1:]
    if cmd == "hook" and rest and rest[0] == "uninstall":
        return "安全护栏自保护阻断 AI 卸载钩子配置 (`awkit hook uninstall`): 如需卸载请由人类在终端手动执行。"
    if cmd == "upgrade" and "--force" in rest:
        return "安全护栏阻断 AI 执行强制覆盖升级 (`awkit upgrade --force`): 如确认丢弃受管区修改请由人类手动执行。"
    if cmd == "plugin" and len(rest) >= 2 and rest[0] == "remove" and any(t in ALWAYS_PROTECTED_PLUGINS for t in rest[1:]):
        return "安全护栏自保护阻断 AI 卸载运行时护栏插件 (`awkit plugin remove`): 如需禁用请由人类手动执行。"
    return None


def _check_command_string(root: Path, cmd: str, in_container: bool = False, depth: int = 0) -> str | None:
    if depth > 5 or not cmd.strip():
        return None
    for seg in split_shell_segments(cmd):
        tokens = strip_leading_wrappers(tokenize_segment(seg))

        write_err = _check_protected_shell_writes(root, seg, tokens)
        if write_err is not None:
            return write_err
        if not tokens:
            continue

        aw_err = _check_destructive_awkit(tokens)
        if aw_err is not None:
            return aw_err

        docker_inner = _extract_docker_inner_tokens(tokens)
        if docker_inner is not None:
            inner_tokens = strip_leading_wrappers(docker_inner)
            aw_in_err = _check_destructive_awkit(inner_tokens)
            if aw_in_err is not None:
                return aw_in_err
            g_err = _check_destructive_git(inner_tokens, root=root)
            if g_err is not None:
                return g_err
            r_err = _check_destructive_rm(inner_tokens)
            if r_err is not None:
                return r_err
            w_err = _check_protected_shell_writes(root, "", inner_tokens)
            if w_err is not None:
                return w_err
            m_err = _check_protected_shell_mutations(root, inner_tokens)
            if m_err is not None:
                return m_err
            wrapped_inner = extract_shell_wrapper_command(inner_tokens)
            if wrapped_inner is not None:
                sub_err = _check_command_string(root, wrapped_inner, in_container=True, depth=depth + 1)
                if sub_err is not None:
                    return sub_err
            continue

        ssh_remote = extract_ssh_remote_command(tokens)
        if ssh_remote is not None:
            sub_err = _check_command_string(root, ssh_remote, in_container=True, depth=depth + 1)
            if sub_err is not None:
                return sub_err
            continue

        g_err = _check_destructive_git(tokens, root=root)
        if g_err is not None:
            return g_err
        r_err = _check_destructive_rm(tokens)
        if r_err is not None:
            return r_err

        mut_err = _check_protected_shell_mutations(root, tokens)
        if mut_err is not None:
            return mut_err

        if not in_container and (root / ".docker" / "compose.yml").is_file():
            py_err = _check_host_business_python(root, tokens)
            if py_err is not None:
                return py_err

        wrapped = extract_shell_wrapper_command(tokens)
        if wrapped is not None:
            sub_err = _check_command_string(root, wrapped, in_container=in_container, depth=depth + 1)
            if sub_err is not None:
                return sub_err

    return None


def _cmd_pre_bash(args: argparse.Namespace) -> int:
    raw_stdin = "" if args.cmd is not None else read_stdin_text(wait_ms=150)
    payload, json_err = parse_stdin_json(raw_stdin)
    if json_err is not None:
        if not args.cmd:
            return emit_block(f"pre-bash 收到非法 stdin JSON（fail-closed）: {json_err}")
        print(f"[WARN] pre-bash 忽略非法 stdin JSON（已使用 --cmd）: {json_err}", file=sys.stderr)

    root = resolve_project_root(args.root, payload, Path(__file__))
    cmd_str = args.cmd if args.cmd is not None else extract_bash_command(payload)
    if not cmd_str or not cmd_str.strip():
        return EXIT_ALLOW

    err = _check_command_string(root, cmd_str)
    if err is not None:
        return emit_block(err)

    return EXIT_ALLOW


def _parse_porcelain_path(line: str) -> str:
    raw = line[3:].strip()
    if " -> " in raw:
        raw = raw.split(" -> ")[-1].strip()
    if len(raw) >= 2 and raw.startswith('"') and raw.endswith('"'):
        raw = raw[1:-1]
    return raw.replace("\\", "/")


def _cmd_stop(args: argparse.Namespace) -> int:
    in_bus = os.environ.get(HOOK_BUS_ENV) == "1"
    raw_stdin = read_stdin_text(wait_ms=150 if in_bus else 50)
    payload, _ = parse_stdin_json(raw_stdin)
    if isinstance(payload, dict) and payload.get("stop_hook_active") is True:
        return EXIT_ALLOW

    root = resolve_project_root(args.root, payload, Path(__file__))
    fmt = resolve_format(args.format, payload)

    if not (root / ".git").exists():
        return EXIT_ALLOW

    try:
        res = subprocess.run(
            ["git", "-c", "core.quotepath=false", "status", "--porcelain"],
            cwd=str(root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return EXIT_ALLOW

    if res.returncode != 0:
        return EXIT_ALLOW

    dirty_paths = [_parse_porcelain_path(line) for line in res.stdout.splitlines() if len(line) >= 4]
    has_work = any(
        p == "src"
        or p.startswith(("src/", "awkit/", "plugins/", "template/"))
        or p == "docs"
        or (p.startswith("docs/") and not p.startswith("docs/dev/"))
        for p in dirty_paths
    )
    has_handoff = any(
        path_eq(p, "README.md")
        or _is_agents_root_path(p)
        or path_eq(p, ".awkit/events.jsonl")
        or path_eq(p, "docs/dev/changelog.md")
        for p in dirty_paths
    )

    if not (has_work and not has_handoff):
        return EXIT_ALLOW

    reminder = "[提醒] 检测到 src/ 或 docs/ 存在未提交改动，但 README.md 尚未更新；如已完成阶段工作，请刷新「当前进展」（非阻断提醒）。"
    if fmt == "claude":
        print(json.dumps({"systemMessage": reminder}, ensure_ascii=False))
    elif fmt == "cursor":
        print(json.dumps({"user_message": reminder}, ensure_ascii=False))
    else:
        print(reminder)
    return EXIT_ALLOW


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument(
        "--root",
        type=Path,
        default=None,
        help="项目根目录（默认按 .awkit/plugins/<id>/scripts/ 或当前工作目录推断）",
    )
    sub = ap.add_subparsers(dest="subcmd", required=True)

    fmt_choices = ("auto", "claude", "cursor", "text")

    p_start = sub.add_parser("session-start", help="运行 awkit brief 输出开工状态快照（永不阻断）")
    p_start.add_argument("--root", type=Path, default=argparse.SUPPRESS, help="项目根目录（同全局 --root）")
    p_start.add_argument("--format", choices=fmt_choices, default="auto", help="输出格式（默认 auto 自动识别）")
    p_start.set_defaults(func=_cmd_session_start)

    p_edit = sub.add_parser("pre-edit", help="校验文件写入权限（清单/受管文件/.docker/.env/钩子接线/Part B 🔒/[U] 规则防篡改）")
    p_edit.add_argument("--root", type=Path, default=argparse.SUPPRESS, help="项目根目录（同全局 --root）")
    p_edit.add_argument("--path", default=None, help="目标文件路径（省略时从 stdin hook JSON 解析）")
    p_edit.add_argument("--format", choices=fmt_choices, default="auto", help="钩子协议格式（默认 auto）")
    p_edit.set_defaults(func=_cmd_pre_edit)

    p_bash = sub.add_parser("pre-bash", help="校验 Shell 命令（阻断 B3 高危 Git/rm -rf、受保护写入；Docker 模式下阻断宿主机业务 Python 执行）")
    p_bash.add_argument("--root", type=Path, default=argparse.SUPPRESS, help="项目根目录（同全局 --root）")
    p_bash.add_argument("--cmd", default=None, help="待执行命令文本（省略时从 stdin hook JSON 解析）")
    p_bash.add_argument("--format", choices=fmt_choices, default="auto", help="钩子协议格式（默认 auto）")
    p_bash.set_defaults(func=_cmd_pre_bash)

    p_stop = sub.add_parser("stop", help="收工前检查 src/ 或 docs/ 未交接改动并输出非阻断提醒")
    p_stop.add_argument("--root", type=Path, default=argparse.SUPPRESS, help="项目根目录（同全局 --root）")
    p_stop.add_argument("--format", choices=fmt_choices, default="auto", help="输出格式（默认 auto 自动识别）")
    p_stop.set_defaults(func=_cmd_stop)

    return ap


def main() -> int:
    configure_stdio()
    ap = build_parser()
    args = ap.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
