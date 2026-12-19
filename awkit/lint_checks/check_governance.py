#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""核心内置质检模块：AGENTS.md 容量与 Part B 防篡改、A3/A4 上限、插件契约与同步、decisions/桥接/密钥兜底校验。"""
from __future__ import annotations

from dataclasses import dataclass
import importlib.util
import json
import os
import re
from pathlib import Path
from typing import Any

from awkit import common
from awkit.lint_checks import (
    COMPOSE_REL,
    LintContext,
    check_plugin_conflicts,
    check_plugins_sync_status,
    discover_active_plugins,
    normalize_compose_for_hash,
    parse_kit_version_from_agents,
    resolve_plugin_file,
    sha256_file,
    sha256_norm,
)

NAME = "governance"
DESCRIPTION = "检查 AGENTS.md 容量/Part B 防篡改/A3-A4 上限、插件契约与同步、decisions/桥接文件、.gitignore 与日志同步"

PART_B_RE = common.PART_B_RE
STRAY_ROOT_FILES = ("SUMMARY.md", "notes.txt", "TODO.md")
BRIDGE_FILES = ("CLAUDE.md", "GEMINI.md", ".github/copilot-instructions.md")
NESTED_SKIP_DIRS = {".git", ".awkit", "legacy", "reference", "node_modules", ".venv", "__pycache__"}
WIN_ABS_RE = re.compile(r"""(?:['"][A-Za-z]:[\\/]|/mnt/[a-z]/)""")
SKILL_FRONTMATTER_RE = re.compile(r"\A---[ \t]*\n(?:(.*?)\n)?---[ \t]*(?:\n|\Z)", re.DOTALL)


def _exists_case_sensitive(base_dir: Path, rel_link: str) -> bool:
    norm = rel_link.replace("\\", "/")
    if norm.startswith("/"):
        return False
    cur = base_dir.resolve()
    parts = [p for p in norm.split("/") if p and p != "."]
    if not parts:
        return cur.exists()
    for part in parts:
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


def _extract_sec0_norm(agents_txt: str) -> str:
    return common.extract_sec0_normalized(agents_txt)


def _sha256_norm(text: str) -> str:
    return sha256_norm(text)


def _sha256_file(path: Path) -> str:
    return sha256_file(path)


def _is_raw_template(agents_txt: str) -> bool:
    return ("{{" + "KIT_VERSION}}") in agents_txt


def _extract_h2_section(text: str, prefix: str) -> str:
    lines = text.splitlines()
    start: int | None = None
    for idx, line in enumerate(lines):
        if line.startswith("## ") and prefix in line:
            start = idx + 1
            continue
        if start is not None and (line.startswith("## ") or line.startswith("# ")):
            return "\n".join(lines[start:idx])
    if start is not None:
        return "\n".join(lines[start:])
    return ""


@dataclass(frozen=True)
class AgentsThresholds:
    """AGENTS.md 容量、软阈值与分区条目上限配置。"""

    max_total_lines: int = 240
    warn_total_lines: int = 160
    max_part_a_lines: int = 120
    warn_part_a_lines: int = 90
    max_total_chars: int = 14000
    warn_total_chars: int = 10000
    max_part_a_chars: int = 7500
    a3_max_items: int = 8
    a4_max_rows: int = 12
    bullet_max_chars: int = 120

    @classmethod
    def from_options(cls, opts: dict[str, Any]) -> "AgentsThresholds":
        return cls(
            max_total_lines=int(opts.get("agents_max_lines", 240)),
            warn_total_lines=int(opts.get("agents_warn_lines", 160)),
            max_part_a_lines=int(opts.get("part_a_max_lines", 120)),
            warn_part_a_lines=int(opts.get("part_a_warn_lines", 90)),
            max_total_chars=int(opts.get("agents_max_chars", 14000)),
            warn_total_chars=int(opts.get("agents_warn_chars", 10000)),
            max_part_a_chars=int(opts.get("part_a_max_chars", 7500)),
            a3_max_items=int(opts.get("a3_max_items", 8)),
            a4_max_rows=int(opts.get("a4_max_rows", 12)),
            bullet_max_chars=int(opts.get("bullet_max_chars", 120)),
        )


def _lint_agents(
    root: Path,
    agents_path: Path,
    cfg: AgentsThresholds,
) -> tuple[list[str], list[str], str]:
    issues: list[str] = []
    warnings: list[str] = []
    if not agents_path.is_file():
        return [f"AGENTS.md 不存在: {agents_path}"], warnings, ""

    txt = agents_path.read_text(encoding="utf-8-sig")
    lines = txt.splitlines()
    part_a_idx = next((i for i, l in enumerate(lines) if l.startswith("# Part A")), None)
    part_b_idx = next(
        (i for i, l in enumerate(lines) if l.startswith("<!-- KIT:PART-B BEGIN") or l.startswith("# Part B")),
        None,
    )
    total_lines = len(lines)
    if part_a_idx is not None:
        end_idx = part_b_idx if (part_b_idx is not None and part_b_idx > part_a_idx) else total_lines
        pa_slice = lines[part_a_idx:end_idx]
        while pa_slice and not pa_slice[-1].strip():
            pa_slice.pop()
        if pa_slice and re.match(r"^---+$", pa_slice[-1].strip()):
            pa_slice.pop()
            while pa_slice and not pa_slice[-1].strip():
                pa_slice.pop()
        part_a_lines = len(pa_slice)
        part_a_txt = "\n".join(pa_slice)
    else:
        part_a_lines = 0
        part_a_txt = ""
    total_chars = len(txt)
    part_a_chars = len(part_a_txt)

    print(
        f"[AGENTS] 行数={total_lines}/{cfg.max_total_lines} (Part A={part_a_lines}/{cfg.max_part_a_lines}), "
        f"字符数={total_chars}/{cfg.max_total_chars} (Part A={part_a_chars}/{cfg.max_part_a_chars})"
    )
    if part_a_idx is None:
        issues.append("AGENTS.md 缺少 '# Part A' 一级标题")
    if total_lines > cfg.max_total_lines:
        issues.append(f"AGENTS.md 全文行数超限: {total_lines} > {cfg.max_total_lines}")
    elif cfg.warn_total_lines > 0 and total_lines > cfg.warn_total_lines:
        warnings.append(f"AGENTS.md 全文行数接近上限（建议精简或下沉至 docs/dev/）: {total_lines} > {cfg.warn_total_lines}（硬限 {cfg.max_total_lines}）")
    if part_a_lines > cfg.max_part_a_lines:
        issues.append(f"AGENTS.md Part A 行数超限: {part_a_lines} > {cfg.max_part_a_lines}")
    elif cfg.warn_part_a_lines > 0 and part_a_lines > cfg.warn_part_a_lines:
        warnings.append(f"AGENTS.md Part A 行数接近上限（建议精简或下沉至 docs/dev/）: {part_a_lines} > {cfg.warn_part_a_lines}（硬限 {cfg.max_part_a_lines}）")
    if total_chars > cfg.max_total_chars:
        issues.append(f"AGENTS.md 全文字符数超限: {total_chars} > {cfg.max_total_chars}")
    elif cfg.warn_total_chars > 0 and total_chars > cfg.warn_total_chars:
        warnings.append(f"AGENTS.md 全文字符数接近上限（建议精简或下沉至 docs/dev/）: {total_chars} > {cfg.warn_total_chars}（硬限 {cfg.max_total_chars}）")
    if part_a_chars > cfg.max_part_a_chars:
        issues.append(f"AGENTS.md Part A 字符数超限: {part_a_chars} > {cfg.max_part_a_chars}")

    a3_sec = _extract_h2_section(part_a_txt, "A3.")
    if a3_sec:
        a3_items = [l for l in a3_sec.splitlines() if l.lstrip().startswith("- ")]
        if len(a3_items) > cfg.a3_max_items:
            issues.append(f"AGENTS.md A3 条目超限: {len(a3_items)} > {cfg.a3_max_items}")

    date_suffix_re = re.compile(r"（(?:\d{4}-\d{2}-\d{2}|\{\{INIT_DATE\}\})）[。.]?\s*$")
    for sec_name in ("A1.", "A3."):
        sec_txt = _extract_h2_section(part_a_txt, sec_name)
        if not sec_txt:
            continue
        for item in [l.strip() for l in sec_txt.splitlines() if l.lstrip().startswith("- ")]:
            if "[U]" in item:
                continue
            if len(item) > cfg.bullet_max_chars:
                warnings.append(f"AGENTS.md {sec_name} 存在过长条目（{len(item)} > {cfg.bullet_max_chars} 字）: {item[:36]}…")
            if not date_suffix_re.search(item):
                warnings.append(f"AGENTS.md {sec_name} 条目建议在末尾标注日期（YYYY-MM-DD）: {item[:36]}…")

    a4_sec = _extract_h2_section(part_a_txt, "A4.")
    if a4_sec:
        tbl_rows = [l for l in a4_sec.splitlines() if l.lstrip().startswith("|")]
        data_rows = max(0, len(tbl_rows) - 2) if len(tbl_rows) >= 2 else 0
        if data_rows > cfg.a4_max_rows:
            issues.append(f"AGENTS.md A4 路由表条目超限: {data_rows} > {cfg.a4_max_rows}")

    cleaned_txt = re.sub(r"```[\s\S]*?```", "", txt)
    cleaned_txt = re.sub(r"`[^`\n]+`", "", cleaned_txt)
    broken: list[str] = []
    for m in re.finditer(r"\[[^\]]+\]\(([^)#\s]+)(?:#[^)]*)?\)", cleaned_txt):
        rel = m.group(1).strip()
        if not rel or rel.startswith(("http://", "https://", "mailto:", "#")) or "<" in rel:
            continue
        if not _exists_case_sensitive(root, rel):
            broken.append(rel)
    if broken:
        issues.append(f"AGENTS.md 断链 {len(broken)} 处: {broken}")

    return issues, warnings, txt


def _lint_nested_agents(
    root: Path,
    root_agents_path: Path,
    max_lines: int,
    extra_skip_dirs: set[str] | None = None,
) -> tuple[list[str], list[str]]:
    issues: list[str] = []
    warnings: list[str] = []
    skip_dirs = NESTED_SKIP_DIRS | (extra_skip_dirs or set())
    root_resolved = root.resolve()
    root_agents_resolved = root_agents_path.resolve()
    nested_files: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root_resolved):
        is_root = Path(dirpath) == root_resolved
        dirnames[:] = sorted(
            d
            for d in dirnames
            if d not in skip_dirs and not (is_root and re.match(r"^legacy_\d{8}-\d{6}$", d))
        )
        if "AGENTS.md" in filenames:
            fp = Path(dirpath) / "AGENTS.md"
            fp_resolved = fp.resolve()
            if fp_resolved == root_agents_resolved or fp_resolved.parent == root_resolved:
                continue
            nested_files.append(fp)

    if not nested_files:
        return issues, warnings

    print(f"[AGENTS-NESTED] 检查 {len(nested_files)} 份子目录 AGENTS.md (上限={max_lines} 行)")
    for fp in nested_files:
        rel = fp.relative_to(root_resolved).as_posix()
        txt = fp.read_text(encoding="utf-8-sig")
        lines = txt.splitlines()
        if len(lines) > max_lines:
            issues.append(f"子目录 {rel} 行数超限: {len(lines)} > {max_lines}")
        cleaned = re.sub(r"```[\s\S]*?```", "", txt)
        if re.search(r"^#\s+Part\s+B\b", cleaned, re.MULTILINE):
            issues.append(f"子目录 {rel} 不得重复包含 '# Part B'（仅保留局部约定）")
        if re.search(r"^##\s+A1\.", cleaned, re.MULTILINE):
            issues.append(f"子目录 {rel} 不得重复包含 '## A1.'（全局根目录章节仅保留在根目录 AGENTS.md）")
        cleaned_links = re.sub(r"`[^`\n]+`", "", cleaned)
        broken: list[str] = []
        for m in re.finditer(r"\[[^\]]+\]\(([^)#\s]+)(?:#[^)]*)?\)", cleaned_links):
            link = m.group(1).strip()
            if not link or link.startswith(("http://", "https://", "mailto:", "#")) or "<" in link:
                continue
            if not _exists_case_sensitive(fp.parent, link):
                broken.append(link)
        if broken:
            issues.append(f"子目录 {rel} 断链 {len(broken)} 处: {broken}")

    return issues, warnings


def _resolve_manifest_path(root: Path) -> Path | None:
    primary = root / common.MANIFEST_REL
    return primary if primary.is_file() else None


def _lint_manifest(root: Path, agents_txt: str) -> tuple[list[str], list[str]]:
    issues: list[str] = []
    warnings: list[str] = []
    is_raw = _is_raw_template(agents_txt)
    manifest_path = _resolve_manifest_path(root)
    if manifest_path is None:
        if not is_raw and agents_txt:
            issues.append("缺少 .awkit/manifest.json（Part B 🔒 防篡改基线缺失；存量项目请运行 awkit upgrade --adopt）")
        return issues, warnings

    manifest_rel = manifest_path.relative_to(root).as_posix()
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as exc:
        return [f"{manifest_rel} 解析失败: {exc}"], warnings

    part_b_cfg = manifest.get("part_b", {})
    expected_part_b = part_b_cfg.get("sha256")
    expected_sec0 = part_b_cfg.get("sec0_sha256")
    override_note = part_b_cfg.get("override")
    pending = manifest.get("pending_conflicts", [])
    m = PART_B_RE.search(agents_txt)
    if not expected_part_b:
        if "AGENTS.md" not in pending:
            issues.append(f"{manifest_rel} 缺少 part_b.sha256 基线哈希")
    else:
        if not m:
            msg = "AGENTS.md 缺少 KIT:PART-B 标记块或已被破坏"
            if override_note:
                warnings.append(f"{msg}（已登记 override: {override_note}）")
            else:
                issues.append(msg)
        else:
            actual_hash = _sha256_norm(m.group(1))
            if actual_hash != expected_part_b:
                if override_note:
                    warnings.append(f"AGENTS.md Part B 🔒 已被定制（override: {override_note}），升级时需人工合并")
                else:
                    issues.append(
                        "AGENTS.md Part B 🔒 哈希与 .awkit/manifest.json 不一致（AI 严禁修改 Part B 只读区或 .awkit/manifest.json；"
                        "人类定制规则请由用户在 Part A A1 新增 `[U]` 条目）"
                    )

    if expected_sec0 and agents_txt:
        actual_sec0 = _sha256_norm(_extract_sec0_norm(agents_txt))
        if actual_sec0 != expected_sec0:
            if override_note:
                warnings.append(f"AGENTS.md 0. 阅读须知 🔒 已被定制（override: {override_note}）")
            else:
                issues.append("AGENTS.md 0. 阅读须知 🔒 与 .awkit/manifest.json 不一致（AI 不得篡改只读区）")

    if m and agents_txt:
        trailing = agents_txt[m.end(1) :].strip()
        if trailing:
            if override_note:
                warnings.append(f"AGENTS.md KIT:PART-B END 之后存在定制内容（override: {override_note}）")
            else:
                issues.append("AGENTS.md 在 KIT:PART-B END 之后存在未授权内容")

    resolved_conflicts = manifest.get("resolved_conflicts", {})
    if not isinstance(resolved_conflicts, dict):
        resolved_conflicts = {}

    drifted: list[str] = []
    for rel_path, expected_hash in manifest.get("managed", {}).items():
        fp = root / rel_path
        if not fp.is_file():
            drifted.append(f"{rel_path}(缺失)")
            continue
        if rel_path == COMPOSE_REL:
            actual = _sha256_norm(normalize_compose_for_hash(fp.read_text(encoding="utf-8-sig")))
        else:
            actual = _sha256_file(fp)
        if actual != expected_hash:
            rc_entry = resolved_conflicts.get(rel_path)
            if (
                isinstance(rc_entry, dict)
                and rc_entry.get("upstream_sha256") == expected_hash
                and rc_entry.get("merged_sha256") == actual
            ):
                continue
            drifted.append(rel_path)
    if drifted:
        hint = "（本机端口/GPU/挂载覆写建议放入 .docker/compose.override.yml 以免升级冲突）" if COMPOSE_REL in drifted else ""
        warnings.append(f"以下受管文件存在本地改动（升级模板时将生成 .new 提示合并）: {drifted[:8]}{hint}")

    if pending:
        warnings.append(f"存在待人工合并的模板升级冲突文件（请处理 .new 后运行 awkit upgrade --resolve 同步清单）: {pending[:8]}")

    # 自举仓库（同时含 awkit/、template/、plugins/）在提交前必须同步自举清单，从根源阻断忘记运行 awkit upgrade --dest .
    is_self_bootstrap = (root / "awkit").is_dir() and (root / "template").is_dir() and (root / "plugins").is_dir()
    if is_self_bootstrap:
        active_now, active_errs = discover_active_plugins(root, common.PLUGINS_DIR)
        if not active_errs:
            expected_pmeta = common.build_plugins_manifest_map(root, active_now)
            if manifest.get("plugins") != expected_pmeta or manifest.get("kit_version") != common.parse_kit_version():
                issues.append(
                    "管理项目自举清单 (.awkit/manifest.json) 与当前 template/ 或 plugins/ 源码不同步"
                    "（请先运行 `python -m awkit upgrade --dest . --allow-dirty`）"
                )

    return issues, warnings


def _lint_plugins(root: Path, agents_txt: str) -> tuple[list[str], list[str]]:
    issues: list[str] = []
    warnings: list[str] = []
    kit_version = parse_kit_version_from_agents(agents_txt)
    active_plugins, plugin_errors = discover_active_plugins(root, common.PLUGINS_DIR, kit_version=kit_version)

    for pname, errs in sorted(plugin_errors.items()):
        for err in errs:
            issues.append(f"插件 {pname} 契约校验失败: {err}")

    if active_plugins:
        print(f"[PLUGINS] 检查 {len(active_plugins)} 个已启用插件: {sorted(active_plugins)}")
        issues.extend(
            check_plugin_conflicts(
                [(pid, pdir, pdata) for pid, (pdir, pdata, _) in sorted(active_plugins.items())],
                root=root,
            )
        )

    warnings.extend(check_plugins_sync_status(root, kit_version=kit_version))
    return issues, warnings


def _lint_decisions(decisions_path: Path, max_lines: int, is_raw_template: bool = False) -> list[str]:
    issues: list[str] = []
    if not decisions_path.is_file():
        return [] if is_raw_template else [f"缺少决策记录文件: {decisions_path.as_posix()}"]
    txt = decisions_path.read_text(encoding="utf-8-sig")
    raw_matches = list(re.finditer(r"^##\s+(.+?)\s*$", txt, re.MULTILINE))
    if not raw_matches:
        return issues

    seen_ids: dict[int, int] = {}
    all_ids: set[int] = set()
    sections: list[tuple[int, str]] = []
    for idx, m in enumerate(raw_matches):
        raw_h = m.group(1).strip()
        dm = re.match(r"^D(\d+)(?:\s+.*|[：:–—-].*)?$", raw_h)
        if not dm:
            issues.append(f"decisions.md 存在非法二级标题（须为 '## DXXX'）: '## {raw_h}'")
            continue
        num = int(dm.group(1))
        if not re.match(r"^D\d+$", raw_h):
            issues.append(f"decisions.md 二级标题须严格采用 '## D{num:03d}' 格式: '## {raw_h}'")
        seen_ids[num] = seen_ids.get(num, 0) + 1
        all_ids.add(num)
        end = raw_matches[idx + 1].start() if idx + 1 < len(raw_matches) else len(txt)
        body = txt[m.end() : end]
        sections.append((num, body))

    if not all_ids:
        return issues

    dups = sorted(k for k, v in seen_ids.items() if v > 1)
    if dups:
        issues.append(f"decisions.md 存在重复决策编号: {[f'D{n:03d}' for n in dups]}")

    expected = list(range(1, len(all_ids) + 1))
    actual_sorted = sorted(all_ids)
    if actual_sorted != expected:
        issues.append(f"decisions.md 决策编号不连续（应从 D001 起连续递增）: {[f'D{n:03d}' for n in actual_sorted]}")
    elif [num for num, _ in sections] != expected:
        issues.append("decisions.md 决策编号未按递增顺序排列")

    for num, body in sections:
        non_empty = [l for l in body.splitlines() if l.strip()]
        if len(non_empty) > max_lines:
            issues.append(f"decisions.md D{num:03d} 正文超过 {max_lines} 行（当前 {len(non_empty)} 行）")
        for ref_m in re.finditer(r"已被\s*D(\d+)\s*替代", body):
            target_id = int(ref_m.group(1))
            if target_id not in all_ids:
                issues.append(f"decisions.md D{num:03d} 引用了不存在的替代决策 D{target_id:03d}")

    return issues


def _lint_issues_ledger(issues_path: Path, max_lines: int = 250) -> tuple[list[str], list[str]]:
    """校验按需创建的 docs/dev/issues.md（问题与排障台账）：编号格式、唯一性、OPEN/RESOLVED 状态与容量提醒。"""
    issues: list[str] = []
    warnings: list[str] = []
    if not issues_path.is_file():
        return issues, warnings

    raw_txt = issues_path.read_text(encoding="utf-8-sig", errors="replace")
    total_lines = len(raw_txt.splitlines())
    if max_lines > 0 and total_lines > max_lines:
        warnings.append(
            f"docs/dev/issues.md 行数过多（{total_lines} > {max_lines}），"
            "建议清理普通已解决（RESOLVED）条目，或将长期结论沉淀至 docs/dev/ 规范与 decisions.md"
        )

    cleaned = re.sub(r"```[\s\S]*?```", "", raw_txt)
    cleaned = re.sub(r"<!--[\s\S]*?-->", "", cleaned)
    matches = list(re.finditer(r"^##\s+(.+?)\s*$", cleaned, re.MULTILINE))
    if not matches:
        return issues, warnings

    seen_ids: dict[int, int] = {}
    status_re = re.compile(r"^\s*[-*]\s+(?:\*\*状态\*\*|状态)\s*[：:]\s*(OPEN|RESOLVED)\b", re.IGNORECASE | re.MULTILINE)
    for idx, m in enumerate(matches):
        raw_h = m.group(1).strip()
        im = re.match(r"^I(\d+)(?:$|\s+.+|[：:–—-].*)$", raw_h)
        if not im:
            issues.append(f"issues.md 二级标题须以 '## IXXX' 编号开头（如 '## I001 简短标题'）: '## {raw_h}'")
            continue
        num = int(im.group(1))
        seen_ids[num] = seen_ids.get(num, 0) + 1
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(cleaned)
        body = cleaned[m.end() : end]
        if not status_re.search(body):
            issues.append(f"issues.md I{num:03d} 缺少有效状态声明（须包含 '- **状态**：OPEN' 或 '- **状态**：RESOLVED'）")

    dups = sorted(k for k, v in seen_ids.items() if v > 1)
    if dups:
        issues.append(f"issues.md 存在重复问题编号: {[f'I{n:03d}' for n in dups]}")
    return issues, warnings


def _lint_bridges_and_hygiene(root: Path) -> tuple[list[str], list[str]]:
    issues: list[str] = []
    warnings: list[str] = []

    for rel in BRIDGE_FILES:
        fp = root / rel
        if not fp.is_file():
            continue
        raw = fp.read_text(encoding="utf-8")
        non_empty = [l for l in raw.splitlines() if l.strip()]
        if len(non_empty) > 5 or "AGENTS.md" not in raw:
            issues.append(f"工具桥接文件 {rel} 须保持 ≤ 5 行且仅指向 AGENTS.md")

    gitignore_path = root / ".gitignore"
    if not gitignore_path.is_file():
        issues.append("缺少 .gitignore（须包含 .env / *.pem / *.key 等敏感密钥兜底忽略规则）")
    else:
        gi_lines = {
            l.strip()
            for l in gitignore_path.read_text(encoding="utf-8-sig").splitlines()
            if l.strip() and not l.strip().startswith("#")
        }
        missing_patterns: list[str] = []
        if not any(pat in gi_lines for pat in (".env", ".env*", ".env.*", "*.env")):
            missing_patterns.append(".env")
        for pat in ("*.pem", "*.key"):
            if pat not in gi_lines:
                missing_patterns.append(pat)
        if missing_patterns:
            issues.append(f".gitignore 缺少敏感密钥兜底忽略规则: {missing_patterns}")

    stray_hits: list[str] = []
    for name in STRAY_ROOT_FILES:
        if (root / name).exists():
            stray_hits.append(name)
    for fp in root.glob("test_*.py"):
        if fp.is_file():
            stray_hits.append(fp.name)
    if stray_hits:
        warnings.append(f"根目录存在疑似杂散临时文件（建议归入 .awkit/tmp/ 或 tests/）: {sorted(stray_hits)}")

    scan_dirs: list[Path] = []
    for rel_dir in ("src", "scripts"):
        cand = root / rel_dir
        if cand.is_dir():
            scan_dirs.append(cand)

    if scan_dirs:
        abs_hits: list[str] = []
        scan_exts = {".py", ".json", ".yml", ".yaml", ".sh"}
        for sdir in scan_dirs:
            for fp in sorted(sdir.rglob("*")):
                if not fp.is_file() or "__pycache__" in fp.parts or fp.suffix.lower() not in scan_exts:
                    continue
                rel_posix = fp.relative_to(root).as_posix()
                for ln, line in enumerate(fp.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
                    if WIN_ABS_RE.search(line):
                        abs_hits.append(f"{rel_posix}:L{ln}")
                        if len(abs_hits) >= 5:
                            break
                if len(abs_hits) >= 5:
                    break
            if len(abs_hits) >= 5:
                break
        if abs_hits:
            warnings.append(f"业务/自定义脚本疑似硬编码宿主机绝对路径（违反 B5 路径边界）: {abs_hits}")

    return issues, warnings


def _lint_docs(
    root: Path,
    agents_txt: str,
    decision_max_lines: int,
    task_max_lines: int = 150,
    issues_max_lines: int = 250,
) -> tuple[list[str], list[str]]:
    issues: list[str] = []
    warnings: list[str] = []
    is_raw = _is_raw_template(agents_txt)
    docs_dev = root / "docs" / "dev"
    awkit_dir = root / ".awkit"
    decisions_path = docs_dev / "decisions.md"
    md_files: list[Path] = [decisions_path]
    if docs_dev.is_dir():
        for extra in sorted(docs_dev.glob("*.md")):
            if extra not in md_files:
                md_files.append(extra)

    readme_path = root / "README.md"
    if not is_raw:
        if not readme_path.is_file():
            warnings.append("缺少根目录 README.md（无法承载项目概况与阶段交接锚点）")
        else:
            rm_txt = readme_path.read_text(encoding="utf-8-sig", errors="replace")
            m_prog = re.search(r"^##\s+当前进展\b", rm_txt, re.MULTILINE)
            if not m_prog:
                warnings.append("README.md 缺少 '## 当前进展' 交接章节（awkit brief 将无法提取项目进展快照）")
            else:
                prog_sec = _extract_h2_section(rm_txt, "当前进展")
                if not any(ln.lstrip().startswith(("- ", "* ")) for ln in prog_sec.splitlines()):
                    warnings.append("README.md '## 当前进展' 章节缺少列表条目，建议维护当前阶段、验证结论与阻塞状态")

    tasks_dir = docs_dev / "tasks"
    if tasks_dir.is_dir():
        for tp in sorted(tasks_dir.glob("*.md")):
            md_files.append(tp)
            tp_txt = tp.read_text(encoding="utf-8-sig", errors="ignore")
            tp_lines = len(tp_txt.splitlines())
            if task_max_lines > 0 and tp_lines > task_max_lines:
                warnings.append(
                    f"docs/dev/tasks/{tp.name} 行数过多（{tp_lines} > {task_max_lines}），建议精简或将长期规范沉淀至 docs/dev/"
                )
            open_cnt = len(re.findall(r"^\s*[-*]\s+\[ \]", tp_txt, re.MULTILINE))
            done_cnt = len(re.findall(r"^\s*[-*]\s+\[[xX]\]", tp_txt, re.MULTILINE))
            if open_cnt == 0 and done_cnt > 0:
                warnings.append(
                    f"docs/dev/tasks/{tp.name} 任务项已全部完成（{done_cnt}/{done_cnt}），更新 README.md「当前进展」后可直接删除"
                )

    broken: list[str] = []
    for md_p in md_files:
        if not md_p.is_file():
            continue
        raw = md_p.read_text(encoding="utf-8")
        cleaned = re.sub(r"```[\s\S]*?```", "", raw)
        cleaned = re.sub(r"`[^`\n]+`", "", cleaned)
        for m in re.finditer(r"\[[^\]]+\]\(([^)#\s]+)(?:#[^)]*)?\)", cleaned):
            rel = m.group(1).strip()
            if not rel or rel.startswith(("http://", "https://", "mailto:", "#")) or "<" in rel:
                continue
            if not _exists_case_sensitive(md_p.parent, rel):
                broken.append(f"{md_p.relative_to(root)} -> {rel}")

    if broken:
        issues.append(f"工程文档相对链接断链 {len(broken)} 处: {broken[:5]}")
    else:
        print(f"[DOCS] 工程文档断链=0（检查 {sum(1 for p in md_files if p.is_file())} 份文档）")

    issues.extend(_lint_decisions(decisions_path, decision_max_lines, is_raw_template=_is_raw_template(agents_txt)))
    iss_l, warn_l = _lint_issues_ledger(docs_dev / "issues.md", max_lines=issues_max_lines)
    issues.extend(iss_l)
    warnings.extend(warn_l)

    active_plugins, _ = discover_active_plugins(root, common.PLUGINS_DIR, kit_version=parse_kit_version_from_agents(agents_txt))
    has_changelog = "changelog" in active_plugins or (awkit_dir / "events.jsonl").is_file()
    if has_changelog:
        cl_dir = active_plugins["changelog"][0] if "changelog" in active_plugins else (common.PLUGINS_DIR / "changelog")
        log_tool_path = resolve_plugin_file(root, "changelog", cl_dir, "scripts/log_tool.py")
        if log_tool_path is None or not log_tool_path.is_file() or not (awkit_dir / "log_schema.json").is_file() or not (awkit_dir / "events.jsonl").is_file():
            issues.append("缺少 .awkit/log_schema.json 或 .awkit/events.jsonl")
        else:
            spec = importlib.util.spec_from_file_location("_log_tool_gov", log_tool_path)
            if spec is None or spec.loader is None:
                issues.append(f"无法加载日志工具: {log_tool_path}")
            else:
                log_tool = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(log_tool)
                log_issues, stats = log_tool.validate_all(root)
                if log_issues:
                    for item in log_issues:
                        if "不同步" in item:
                            warnings.append(f"日志提示（需同步渲染）: {item}")
                        else:
                            issues.append(f"日志校验: {item}")
                else:
                    level_keys = [k for k in stats if k != "total"]
                    stat_detail = ", ".join(f"{k}={stats[k]}" for k in level_keys)
                    print(f"[DOCS] 日志校验通过: events={stats['total']} ({stat_detail}), changelog.md 已同步")
                    readme_path = root / "README.md"
                    readme_txt = readme_path.read_text(encoding="utf-8-sig") if readme_path.is_file() else ""
                    if "尚无业务交付件。" in readme_txt or "待开展首批任务" in readme_txt:
                        events, _ = log_tool.load_events(root)
                        has_work = any(
                            isinstance(ev, dict)
                            and ev.get("level") in ("M", "C")
                            and ev.get("tool") != "create_project"
                            for ev in events
                        )
                        if has_work:
                            warnings.append("events.jsonl 已有业务变更，但 README.md「当前进展」仍为初始化状态（请及时刷新交接）")
    return issues, warnings


def _parse_frontmatter_fields(fm_body: str) -> dict[str, str]:
    fields: dict[str, str] = {}
    lines = fm_body.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        if not line.strip() or line.lstrip().startswith("#"):
            i += 1
            continue
        m = re.match(r"^([A-Za-z0-9_-]+)\s*:(.*)$", line)
        if not m:
            i += 1
            continue
        key = m.group(1)
        val = m.group(2).strip()
        i += 1
        if re.match(r"^[|>](?:[+-]\d*|\d+[+-]?)?(?:\s+#.*)?$", val):
            block_lines: list[str] = []
            while i < len(lines) and (not lines[i].strip() or lines[i][0] in (" ", "\t")):
                if lines[i].strip():
                    block_lines.append(lines[i].strip())
                i += 1
            val = " ".join(block_lines).strip()
        elif not val:
            cont_lines: list[str] = []
            while i < len(lines) and (not lines[i].strip() or lines[i][0] in (" ", "\t")):
                stripped = lines[i].strip()
                if stripped and not stripped.startswith("#"):
                    cont_lines.append(stripped)
                i += 1
            val = " ".join(cont_lines).strip()
        elif val.startswith('"'):
            qm = re.match(r'^"((?:[^"\\]|\\.)*)"(?:\s+#.*)?$', val)
            if qm:
                val = qm.group(1).strip()
        elif val.startswith("'"):
            qm = re.match(r"^'((?:[^']|'')*)'(?:\s+#.*)?$", val)
            if qm:
                val = qm.group(1).strip()
        elif val.startswith("#"):
            val = ""
        else:
            val = re.sub(r"\s+#.*$", "", val).strip()
            cont_lines = [val]
            while i < len(lines) and (not lines[i].strip() or lines[i][0] in (" ", "\t")):
                stripped = lines[i].strip()
                if stripped and not stripped.startswith("#"):
                    cont_lines.append(stripped)
                i += 1
            val = " ".join(cont_lines).strip()
            if val.lower() in ("null", "~"):
                val = ""
        fields[key] = val
    return fields


def _lint_skills(root: Path, max_lines: int) -> tuple[list[str], list[str]]:
    skills_dir = root / ".agents" / "skills"
    if not skills_dir.is_dir():
        return [], []
    skill_files = sorted(p for p in skills_dir.glob("*/SKILL.md") if p.is_file())
    if not skill_files:
        return [], []

    issues: list[str] = []
    warnings: list[str] = []
    print(f"[SKILLS] 检查 {len(skill_files)} 份技能文档 (建议上限={max_lines} 行)")
    for fp in skill_files:
        rel_skill = fp.relative_to(root).as_posix()
        txt = fp.read_text(encoding="utf-8-sig")
        lines = txt.splitlines()
        if max_lines > 0 and len(lines) > max_lines:
            warnings.append(
                f"技能文档 {rel_skill} 行数超过建议上限（建议精简或拆分附属参考）: {len(lines)} > {max_lines}"
            )

        fm_match = SKILL_FRONTMATTER_RE.match(txt)
        if not fm_match:
            issues.append(f"技能文档 {rel_skill} 缺少合法 YAML frontmatter（需以 --- 包裹并声明 name 与 description）")
            body = txt
        else:
            fields = _parse_frontmatter_fields(fm_match.group(1) or "")
            missing_keys = [k for k in ("name", "description") if not fields.get(k)]
            if missing_keys:
                issues.append(f"技能文档 {rel_skill} frontmatter 缺少非空字段: {missing_keys}")
            body = txt[fm_match.end() :]

        cleaned = re.sub(r"```[\s\S]*?```", "", body)
        cleaned = re.sub(r"`[^`\n]+`", "", cleaned)
        broken: list[str] = []
        for m in re.finditer(r"\[[^\]]+\]\(([^)#\s]+)(?:#[^)]*)?\)", cleaned):
            link = m.group(1).strip()
            if not link or link.startswith(("http://", "https://", "mailto:", "#")) or "<" in link:
                continue
            if not _exists_case_sensitive(fp.parent, link):
                broken.append(link)
        if broken:
            issues.append(f"技能文档 {rel_skill} 断链 {len(broken)} 处: {broken}")

    return issues, warnings


def run(ctx: LintContext) -> tuple[list[str], list[str]]:
    opts = ctx.options(NAME)
    agents_cfg = AgentsThresholds.from_options(opts)
    nested_max_lines = int(opts.get("nested_agents_max_lines", 80))
    raw_nested_skips = opts.get("nested_agents_skip_dirs") or []
    extra_nested_skips = (
        {str(x).strip() for x in raw_nested_skips if isinstance(x, str) and str(x).strip()}
        if isinstance(raw_nested_skips, list)
        else set()
    )
    decision_max_lines = int(opts.get("decision_max_lines", 5))
    skill_max_lines = int(opts.get("skill_max_lines", 150))
    task_max_lines = int(opts.get("task_max_lines", 150))
    issues_max_lines = int(opts.get("issues_max_lines", 250))
    agents_path = ctx.agents_path or (ctx.root / "AGENTS.md")

    issues, warnings, agents_txt = _lint_agents(ctx.root, agents_path, agents_cfg)
    n_iss, n_warn = _lint_nested_agents(ctx.root, agents_path, nested_max_lines, extra_nested_skips)
    issues.extend(n_iss)
    warnings.extend(n_warn)

    p_iss, p_warn = _lint_plugins(ctx.root, agents_txt)
    issues.extend(p_iss)
    warnings.extend(p_warn)

    s_iss, s_warn = _lint_skills(ctx.root, skill_max_lines)
    issues.extend(s_iss)
    warnings.extend(s_warn)

    m_iss, m_warn = _lint_manifest(ctx.root, agents_txt)
    issues.extend(m_iss)
    warnings.extend(m_warn)

    h_iss, h_warn = _lint_bridges_and_hygiene(ctx.root)
    issues.extend(h_iss)
    warnings.extend(h_warn)

    doc_iss, doc_warn = _lint_docs(
        ctx.root,
        agents_txt,
        decision_max_lines,
        task_max_lines=task_max_lines,
        issues_max_lines=issues_max_lines,
    )
    issues.extend(doc_iss)
    warnings.extend(doc_warn)
    return issues, warnings
