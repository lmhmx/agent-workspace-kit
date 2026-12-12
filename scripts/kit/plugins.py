#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""VS Code 风格自包含插件目录管理与脚手架引擎（单源复用 template/ai_src/lint_checks/_plugin_runtime.py，纯标准库）。"""
from __future__ import annotations

import json
import shutil
from pathlib import Path
from types import ModuleType
from typing import Any

from scripts.kit import common
from scripts.kit.common import (
    COMPOSE_REL,
    MANIFEST_REL,
    REPO_ROOT,
    resolve_manifest_path,
    write_manifest,
)

# 加载单一真源 _plugin_runtime.py（零重复契约校验/哈希/同步实现）
_plugin_runtime: ModuleType = common.get_plugin_runtime()

_DEFAULT_PLUGINS_DIR = REPO_ROOT / "plugins"
PLUGINS_DIR = _DEFAULT_PLUGINS_DIR
PROJECT_PLUGINS_REL = "ai_plugins"

PLUGIN_ID_RE = _plugin_runtime.PLUGIN_ID_RE
HOOK_EVENTS = _plugin_runtime.HOOK_EVENTS
RESERVED_COMPOSE_SERVICES = _plugin_runtime.RESERVED_COMPOSE_SERVICES
SKILL_STUB_MARKER = _plugin_runtime.PLUGIN_SKILL_MARKER_PREFIX

# 直接委托单源运行时函数
sha256_dir = _plugin_runtime.sha256_dir
normalize_compose_for_hash = _plugin_runtime.normalize_compose_for_hash
discover_installed_plugins = _plugin_runtime.discover_installed_plugins
check_plugin_conflicts = _plugin_runtime.check_plugin_conflicts
render_plugin_skill_stub = _plugin_runtime.render_plugin_skill_stub
render_compose_plugins_include = _plugin_runtime.render_compose_plugins_include
apply_compose_plugins_include = _plugin_runtime.apply_compose_plugins_include
expected_plugin_compose_includes = _plugin_runtime.expected_plugin_compose_includes
render_gitignore_plugins_block = _plugin_runtime.render_gitignore_plugins_block
apply_gitignore_plugins_block = _plugin_runtime.apply_gitignore_plugins_block
sync_plugins = _plugin_runtime.sync_plugins
check_plugins_sync_status = _plugin_runtime.check_plugins_sync_status


def _rt() -> ModuleType:
    return common.get_plugin_runtime()


def _resolve_project_kit_version(dest: Path) -> str | None:
    """优先从目标派生项目的 AGENTS.md 或 .kit-manifest.json 解析基线版本，杜绝跨版本校验错位。"""
    rt = _rt()
    agents_p = dest / "AGENTS.md"
    if agents_p.is_file():
        try:
            ver = rt.parse_kit_version_from_agents(agents_p.read_text(encoding="utf-8-sig"))
            if ver:
                return ver
        except OSError:
            pass
    mp = resolve_manifest_path(dest)
    if mp is not None:
        try:
            m_obj = json.loads(mp.read_text(encoding="utf-8-sig"))
            ver = str(m_obj.get("kit_version", "")).strip() if isinstance(m_obj, dict) else ""
            if ver and rt.parse_semver(ver) is not None:
                return ver
        except Exception:
            pass
    try:
        return common.parse_kit_version()
    except Exception:
        return None


def _effective_plugins_dir(plugins_dir: Path | None = None) -> Path:
    if plugins_dir is not None:
        return plugins_dir
    if PLUGINS_DIR != _DEFAULT_PLUGINS_DIR:
        return PLUGINS_DIR
    return common.PLUGINS_DIR


def validate_plugin_dir(
    plugin_dir: Path,
    kit_version: str | None = None,
) -> tuple[dict[str, Any] | None, list[str]]:
    """委托单源 _plugin_runtime.validate_plugin_dir，默认以当前模板基线校验 requires_kit。"""
    eff_ver = kit_version
    if eff_ver is None:
        try:
            eff_ver = common.parse_kit_version()
        except Exception:
            eff_ver = None
    pdata, errs = _rt().validate_plugin_dir(plugin_dir, kit_version=eff_ver)
    return (pdata if not errs else None), errs


def discover_builtin_plugins(plugins_dir: Path | None = None) -> dict[str, tuple[Path, dict]]:
    """扫描仓库内置 plugins/*/plugin.json 目录。"""
    target = _effective_plugins_dir(plugins_dir)
    found: dict[str, tuple[Path, dict]] = {}
    if not target.is_dir():
        return found
    for manifest in sorted(target.glob("*/plugin.json")):
        data = json.loads(manifest.read_text(encoding="utf-8-sig"))
        pid = str(data.get("id", manifest.parent.name))
        found[pid] = (manifest.parent, data)
    return found


def discover_project_plugins(dest: Path) -> dict[str, tuple[Path, dict]]:
    """扫描派生项目 ai_plugins/*/plugin.json 目录（跳过 .new 待合并目录）。"""
    target = dest / PROJECT_PLUGINS_REL
    found: dict[str, tuple[Path, dict]] = {}
    if not target.is_dir():
        return found
    for manifest in sorted(target.glob("*/plugin.json")):
        if manifest.parent.name.endswith(".new"):
            continue
        data = json.loads(manifest.read_text(encoding="utf-8-sig"))
        pid = str(data.get("id", manifest.parent.name))
        found[pid] = (manifest.parent, data)
    return found


def format_plugins_list(
    builtin_plugins: dict[str, tuple[Path, dict]],
    installed_plugins: dict[str, tuple[Path, dict]] | None = None,
    installed_meta: dict[str, dict[str, str]] | None = None,
) -> str:
    lines: list[str] = []
    if installed_plugins is not None:
        lines.append("=== 当前项目已安装插件 (ai_plugins/) ===")
        if not installed_plugins:
            lines.append("  （暂无已安装插件）")
        for pid, (_, pdata) in installed_plugins.items():
            ver = pdata.get("version", "1.0.0")
            src = (installed_meta or {}).get(pid, {}).get("source", "builtin" if pid in builtin_plugins else "local")
            when = pdata.get("activation", {}).get("when", "")
            lines.append(f"  - {pid} (v{ver}, {src}): {pdata.get('description', '')}")
            if when:
                lines.append(f"      触发条件: {when}")
        lines.append("")

    lines.append("=== 内置可用插件目录 (plugins/) ===")
    if not builtin_plugins:
        lines.append("  （暂无内置插件）")
    for pid, (_, pdata) in builtin_plugins.items():
        ver = pdata.get("version", "1.0.0")
        mark = " [已安装]" if (installed_plugins is not None and pid in installed_plugins) else ""
        lines.append(f"  - {pid} (v{ver}){mark}: {pdata.get('description', '')}")
    return "\n".join(lines)


def resolve_plugin_specs(
    raw_specs: list[str] | None,
    builtin_plugins: dict[str, tuple[Path, dict]],
) -> list[tuple[str, Path, dict, str]]:
    """解析 --plugins 选择：默认空；支持 none、all、逗号/多次传参、-id 排除、内置插件名与本地插件目录路径。"""
    if not raw_specs:
        return []
    tokens = [tok.strip() for item in raw_specs for tok in item.split(",") if tok.strip()]
    if not tokens:
        return []

    if "none" in tokens:
        if any(t != "none" for t in tokens):
            raise ValueError("不能将 none 与其他插件混用")
        return []

    positives: list[str] = []
    excludes: list[str] = []
    for tok in tokens:
        if tok.startswith("-") and not Path(tok).expanduser().is_dir():
            ex = tok[1:].strip()
            if not ex:
                raise ValueError("非法排除语法 '-'（请指定插件 ID）")
            excludes.append(ex)
        else:
            positives.append(tok)

    selected: list[tuple[str, Path, dict, str]] = []
    seen_ids: set[str] = set()

    def _add_entry(pid: str, pdir: Path, pdata: dict, source_kind: str) -> None:
        if pid in seen_ids:
            return
        seen_ids.add(pid)
        selected.append((pid, pdir, pdata, source_kind))

    if "all" in positives:
        for pid, (pdir, pdata) in builtin_plugins.items():
            _add_entry(pid, pdir, pdata, "builtin")

    for tok in positives:
        if tok == "all":
            continue
        if tok in builtin_plugins:
            pdir, pdata = builtin_plugins[tok]
            _add_entry(tok, pdir, pdata, "builtin")
            continue
        cand = Path(tok).expanduser()
        if cand.is_dir():
            pdata, errs = validate_plugin_dir(cand)
            if errs or pdata is None:
                raise ValueError(f"本地插件校验失败 ({cand}): " + "; ".join(errs))
            _add_entry(pdata["id"], cand.resolve(), pdata, "local")
            continue
        raise ValueError(f"未知插件或无效本地目录: {tok!r}（内置可用: {list(builtin_plugins)}）")

    unknown_ex = [ex for ex in excludes if ex not in builtin_plugins and ex not in seen_ids]
    if unknown_ex:
        raise ValueError(f"排除列表中存在未知插件: {sorted(set(unknown_ex))}")

    exclude_set = set(excludes)
    return [entry for entry in selected if entry[0] not in exclude_set]


def _flatten_runtime_errors(err_map: dict[str, list[str]]) -> list[str]:
    out: list[str] = []
    for name, items in sorted(err_map.items()):
        if name.endswith(".new"):
            continue
        for item in items:
            out.append(f"{name}: {item}" if not item.startswith(name) else item)
    return out


def inspect_plugins_health(dest: Path, *, kit_version: str | None = None) -> dict[str, Any]:
    """只读聚合项目插件契约、冲突与宿主同步状态（委托单源 _plugin_runtime，按目标项目版本校验）。"""
    rt = _rt()
    eff_ver = kit_version or _resolve_project_kit_version(dest)
    valid_map, err_map = rt.discover_installed_plugins(dest, kit_version=eff_ver)
    errors = _flatten_runtime_errors(err_map)
    errors.extend(rt.check_plugin_conflicts([(pid, pdir, pdata) for pid, (pdir, pdata) in sorted(valid_map.items())]))
    out_of_sync = rt.check_plugins_sync_status(dest, kit_version=eff_ver)
    includes = rt.expected_plugin_compose_includes(valid_map)
    return {
        "ok": not errors and not out_of_sync,
        "plugins": sorted(valid_map.keys()),
        "errors": errors,
        "out_of_sync": out_of_sync,
        "compose_includes": includes,
    }


def sync_project_plugins(dest: Path, *, kit_version: str | None = None) -> dict[str, Any]:
    """委托单源 _plugin_runtime.sync_plugins 一次完成技能存根/.docker/compose.yml/.gitignore/种子/log_tags 与 .docker/.env 同步。"""
    dest = dest.resolve()
    rt = _rt()
    kit_ver = kit_version or _resolve_project_kit_version(dest)
    rt_res = rt.sync_plugins(dest, kit_version=kit_ver)
    valid_map, _ = rt.discover_installed_plugins(dest, kit_version=kit_ver)
    errors = _flatten_runtime_errors(rt_res.get("errors", {}))
    errors.extend(rt.check_plugin_conflicts([(pid, pdir, pdata) for pid, (pdir, pdata) in sorted(valid_map.items())]))
    env_updated = bool(rt_res.get("docker_env_updated", False))
    return {
        "ok": not errors,
        "plugins": list(rt_res.get("plugins", [])),
        "errors": errors,
        "written_skills": list(rt_res.get("skills_written", [])),
        "removed_skills": list(rt_res.get("skills_removed", [])),
        "compose_updated": bool(rt_res.get("compose_updated", False)),
        "compose_includes": list(rt_res.get("compose_includes", [])),
        "gitignore_updated": bool(rt_res.get("gitignore_updated", False)),
        "copied_seeds": list(rt_res.get("seeds_copied", [])),
        "log_tags_added": list(rt_res.get("log_tags_added", [])),
        "env_updated": env_updated,
        "docker_env_updated": env_updated,
    }


def _copy_plugin_dir(src_dir: Path, dst_dir: Path) -> None:
    shutil.copytree(
        src_dir,
        dst_dir,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"),
    )


def install_plugin(dest: Path, spec: str, *, force: bool = False) -> tuple[str, dict[str, Any]]:
    """原子安装内置插件或本地插件目录至 dest/ai_plugins/<id>/，同步技能/.docker/compose.yml 并更新清单。"""
    dest = dest.resolve()
    if not dest.is_dir():
        raise ValueError(f"目标项目目录不存在: {dest}")

    raw_spec = spec.strip()
    if not raw_spec or raw_spec in ("none", "all") or (raw_spec.startswith("-") and not Path(raw_spec).expanduser().is_dir()):
        raise ValueError(f"请指定单个内置插件名或本地插件目录路径: {spec!r}")

    builtin = discover_builtin_plugins()
    if raw_spec in builtin:
        src_dir, _ = builtin[raw_spec]
        source_kind = "builtin"
    else:
        cand = Path(raw_spec).expanduser()
        if not cand.is_dir():
            raise ValueError(f"未找到内置插件或本地目录: {raw_spec!r}（内置可用: {list(builtin)}）")
        src_dir = cand.resolve()
        source_kind = "local"

    proj_kit_ver = _resolve_project_kit_version(dest)
    pdata, errs = validate_plugin_dir(src_dir, kit_version=proj_kit_ver)
    if errs or pdata is None:
        raise ValueError("插件契约校验失败:\n" + "\n".join(f"  - {e}" for e in errs))

    pid = pdata["id"]
    target_dir = dest / PROJECT_PLUGINS_REL / pid
    if target_dir.exists() and not force:
        raise ValueError(f"插件 {pid!r} 已存在于 {target_dir}（如需覆盖请追加 --force）")

    rt = _rt()
    existing_valid, existing_err_map = rt.discover_installed_plugins(dest, kit_version=proj_kit_ver)
    other_plugins = [(ep_id, ep_dir, ep_data) for ep_id, (ep_dir, ep_data) in sorted(existing_valid.items()) if ep_id != pid]
    conflict_errs = rt.check_plugin_conflicts([*other_plugins, (pid, src_dir, pdata)])
    if conflict_errs:
        raise ValueError("插件冲突检测失败:\n" + "\n".join(f"  - {e}" for e in conflict_errs))

    target_dir.parent.mkdir(parents=True, exist_ok=True)
    backup_dir: Path | None = None
    if target_dir.exists():
        backup_dir = target_dir.parent / f".{pid}.install_bak"
        if backup_dir.exists():
            shutil.rmtree(backup_dir)
        shutil.move(str(target_dir), str(backup_dir))

    gi_path = dest / ".gitignore"
    old_gi_bytes = gi_path.read_bytes() if gi_path.is_file() else None
    try:
        _copy_plugin_dir(src_dir, target_dir)
        sync_res = sync_project_plugins(dest, kit_version=proj_kit_ver)
    except BaseException:
        if target_dir.exists():
            shutil.rmtree(target_dir, ignore_errors=True)
        if backup_dir is not None and backup_dir.exists():
            shutil.move(str(backup_dir), str(target_dir))
        if old_gi_bytes is not None:
            gi_path.write_bytes(old_gi_bytes)
        raise
    else:
        if backup_dir is not None and backup_dir.exists():
            shutil.rmtree(backup_dir, ignore_errors=True)

    digest = rt.sha256_dir(target_dir)
    manifest_fp = resolve_manifest_path(dest)
    if manifest_fp is not None:
        manifest = json.loads(manifest_fp.read_text(encoding="utf-8-sig"))
        manifest.setdefault("plugins", {})[pid] = {
            "version": str(pdata["version"]),
            "source": source_kind,
            "digest": digest,
        }
        write_manifest(dest, manifest)

    return pid, {
        "id": pid,
        "version": str(pdata["version"]),
        "source": source_kind,
        "digest": digest,
        "existing_warnings": _flatten_runtime_errors(existing_err_map),
        "sync": sync_res,
    }


def remove_plugin(dest: Path, plugin_id: str, *, force: bool = False) -> dict[str, Any]:
    """卸载项目 ai_plugins/<id>/，清理自动生成技能存根与 .docker/compose.yml include，保留用户种子数据并更新清单。"""
    dest = dest.resolve()
    if not dest.is_dir():
        raise ValueError(f"目标项目目录不存在: {dest}")
    pid = plugin_id.strip()
    if not _rt().PLUGIN_ID_RE.match(pid):
        raise ValueError(f"非法插件 ID: {plugin_id!r}")

    target_dir = dest / PROJECT_PLUGINS_REL / pid
    if not target_dir.is_dir():
        raise ValueError(f"插件 {pid!r} 未安装于 {dest / PROJECT_PLUGINS_REL}")

    manifest_fp = resolve_manifest_path(dest)
    manifest: dict | None = None
    if manifest_fp is not None:
        try:
            manifest = json.loads(manifest_fp.read_text(encoding="utf-8-sig"))
        except Exception:
            manifest = None

    if manifest is not None and not force:
        exp_digest = (manifest.get("plugins") or {}).get(pid, {}).get("digest", "")
        if exp_digest and _rt().sha256_dir(target_dir) != exp_digest:
            raise ValueError(f"插件 {pid!r} 存在本地改动，拒绝卸载（如需强制卸载请追加 --force）")

    preserved_seeds: list[str] = []
    pj = target_dir / "plugin.json"
    if pj.is_file():
        try:
            pdata = json.loads(pj.read_text(encoding="utf-8-sig"))
            for dst_rel in ((pdata.get("contributions") or {}).get("workspace_seeds") or {}).values():
                if (dest / dst_rel).exists():
                    preserved_seeds.append(Path(str(dst_rel).replace("\\", "/")).as_posix())
        except Exception:
            pass

    shutil.rmtree(target_dir)
    new_dir = dest / PROJECT_PLUGINS_REL / f"{pid}.new"
    if new_dir.is_dir():
        shutil.rmtree(new_dir)

    sync_res = sync_project_plugins(dest)

    if manifest is not None:
        manifest.setdefault("plugins", {}).pop(pid, None)
        if isinstance(manifest.get("resolved_conflicts"), dict):
            manifest["resolved_conflicts"].pop(f"{PROJECT_PLUGINS_REL}/{pid}", None)
        write_manifest(dest, manifest)

    return {
        "id": pid,
        "removed": True,
        "preserved_seeds": sorted(set(preserved_seeds)),
        "sync": sync_res,
    }


def scaffold_new_plugin(
    plugin_id: str,
    dest: Path,
    *,
    name: str = "",
    with_check: bool = False,
    with_hook: bool = False,
    with_docker: bool = False,
    install: bool = False,
) -> dict[str, Any]:
    """按 Plugin Contract v1 生成开箱即用的第三方插件骨架；支持 --install 直接落盘至项目 ai_plugins/<id>/。"""
    rt = _rt()
    pid = plugin_id.strip()
    if not rt.PLUGIN_ID_RE.match(pid):
        raise ValueError(f"非法插件 ID {plugin_id!r}（须匹配 {rt.PLUGIN_ID_RE.pattern}）")

    dest_res = dest.resolve()
    if not dest_res.is_dir():
        raise ValueError(f"目标目录不存在: {dest_res}")

    target_dir = (dest_res / PROJECT_PLUGINS_REL / pid) if install else (dest_res / pid)
    if target_dir.exists():
        raise ValueError(f"目标插件目录已存在: {target_dir}")

    safe_id = pid.replace("-", "_")
    check_name = f"{safe_id}_check" if safe_id == "governance" else safe_id
    display_name = name.strip() if name and name.strip() else pid
    when_text = f"执行与 {display_name}（{pid}）相关的任务时触发。"

    contributions: dict[str, Any] = {}
    if with_check:
        contributions["checks"] = {
            "dir": "checks",
            "enable": [check_name],
            "default_options": {},
        }
    if with_hook:
        hook_rel = f"scripts/hook_{safe_id}.py"
        contributions["hooks"] = {
            "pre-edit": hook_rel,
        }
        contributions["tools"] = [
            {
                "scenario": f"自测 {display_name} 运行时钩子",
                "script": hook_rel,
                "summary": f"{display_name} pre-edit 钩子脚本（由 ai_src/hook_bus.py 调度）",
                "usage": f"python ai_plugins/{pid}/{hook_rel} pre-edit --path src/example.py",
            }
        ]
    if with_docker:
        contributions["docker"] = {
            "requirements_file": "requirements.txt",
            "needs_host_fonts": False,
        }

    manifest_obj: dict[str, Any] = {
        "schema_version": 1,
        "id": pid,
        "name": display_name,
        "version": "0.1.0",
        "requires_kit": ">=0.6.0",
        "description": f"{display_name} 自定义插件",
        "activation": {
            "when": when_text,
            "skill": "SKILL.md",
        },
    }
    if contributions:
        manifest_obj["contributions"] = contributions

    skill_lines = [
        "---",
        f"name: {pid}",
        f'description: "{when_text.replace(chr(34), chr(92) + chr(34))}"',
        "---",
        "",
        f"# {display_name} (`{pid}`)",
        "",
        "## 适用场景",
        "",
        f"- {when_text}",
        "",
        "## 使用方式",
        "",
        f"- 按需编辑 `ai_plugins/{pid}/plugin.json` 与本文件补充工作流细则。",
    ]
    if with_check:
        skill_lines.append(f"- 质检模块：`python ai_src/lint.py --only {check_name}`")
    if with_hook:
        skill_lines.append(f"- 运行时钩子：由 `python ai_src/hook_bus.py pre-edit` 自动调度 `scripts/hook_{safe_id}.py`。")
    if with_docker:
        skill_lines.append(
            "- 容器依赖：在 `requirements.txt` 增补 Python 包后执行 `docker compose -f .docker/compose.yml up -d --build`。"
        )
    skill_txt = "\n".join(skill_lines) + "\n"

    created_files: list[str] = []
    try:
        target_dir.mkdir(parents=True, exist_ok=False)
        (target_dir / "plugin.json").write_text(
            json.dumps(manifest_obj, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        created_files.append("plugin.json")

        (target_dir / "SKILL.md").write_text(skill_txt, encoding="utf-8", newline="\n")
        created_files.append("SKILL.md")

        if with_check:
            chk_fp = target_dir / "checks" / f"check_{safe_id}.py"
            chk_fp.parent.mkdir(parents=True, exist_ok=True)
            chk_fp.write_text(
                "#!/usr/bin/env python3\n"
                "# -*- coding: utf-8 -*-\n"
                f'"""{display_name} 自定义质检模块。"""\n'
                "from __future__ import annotations\n\n"
                "from lint_checks import LintContext\n\n"
                f'NAME = "{check_name}"\n'
                f'DESCRIPTION = "{display_name} 自定义检查"\n\n\n'
                "def run(ctx: LintContext) -> tuple[list[str], list[str]]:\n"
                "    del ctx\n"
                "    return [], []\n",
                encoding="utf-8",
                newline="\n",
            )
            created_files.append(f"checks/check_{safe_id}.py")

        if with_hook:
            hook_fp = target_dir / "scripts" / f"hook_{safe_id}.py"
            hook_fp.parent.mkdir(parents=True, exist_ok=True)
            hook_fp.write_text(
                "#!/usr/bin/env python3\n"
                "# -*- coding: utf-8 -*-\n"
                f'"""{display_name} 自定义运行时钩子脚本（由 ai_src/hook_bus.py 调度，消费归一化 _awkit 负载）。"""\n'
                "from __future__ import annotations\n\n"
                "import argparse\n"
                "import json\n"
                "import sys\n\n\n"
                "def _read_payload() -> dict:\n"
                "    if sys.stdin is None or sys.stdin.isatty():\n"
                "        return {}\n"
                "    try:\n"
                "        raw = sys.stdin.read().strip()\n"
                "        obj = json.loads(raw) if raw else {}\n"
                "        return obj if isinstance(obj, dict) else {}\n"
                "    except Exception:\n"
                "        return {}\n\n\n"
                "def main(argv: list[str] | None = None) -> int:\n"
                "    ap = argparse.ArgumentParser(description=__doc__)\n"
                '    ap.add_argument("event", choices=("session-start", "pre-edit", "pre-bash", "stop"))\n'
                '    ap.add_argument("--root", default=".")\n'
                '    ap.add_argument("--format", default="auto")\n'
                '    ap.add_argument("--path", default="")\n'
                '    ap.add_argument("--cmd", default="")\n'
                "    args = ap.parse_args(argv)\n"
                "    payload = _read_payload()\n"
                '    aw = payload.get("_awkit") if isinstance(payload.get("_awkit"), dict) else {}\n'
                '    target_rel = str(aw.get("rel_path") or args.path or "")\n'
                '    command = str(aw.get("command") or args.cmd or "")\n'
                "    # 示例：命中自定义拦截条件时向 stderr 输出原因并 return 2\n"
                "    del target_rel, command\n"
                "    return 0\n\n\n"
                'if __name__ == "__main__":\n'
                "    raise SystemExit(main())\n",
                encoding="utf-8",
                newline="\n",
            )
            created_files.append(f"scripts/hook_{safe_id}.py")

        if with_docker:
            req_fp = target_dir / "requirements.txt"
            req_fp.write_text(
                f"# {pid} 插件 Python 依赖（由 .docker/Dockerfile 自动合并进 box 镜像）\n",
                encoding="utf-8",
                newline="\n",
            )
            created_files.append("requirements.txt")

        is_project = (dest_res / COMPOSE_REL).is_file() or (dest_res / MANIFEST_REL).is_file()
        proj_ver = _resolve_project_kit_version(dest_res) if (install and is_project) else None
        pdata, errs = validate_plugin_dir(target_dir, kit_version=proj_ver)
        if errs or pdata is None:
            raise ValueError("生成的插件骨架未通过契约校验:\n" + "\n".join(f"  - {e}" for e in errs))

        sync_res: dict[str, Any] | None = None
        if install and is_project:
            existing_valid, _ = rt.discover_installed_plugins(dest_res, kit_version=proj_ver)
            conflict_errs = rt.check_plugin_conflicts(
                [(ep_id, ep_dir, ep_data) for ep_id, (ep_dir, ep_data) in sorted(existing_valid.items())]
            )
            if conflict_errs:
                raise ValueError("新插件与项目既有插件存在冲突:\n" + "\n".join(f"  - {e}" for e in conflict_errs))
            sync_res = sync_project_plugins(dest_res, kit_version=proj_ver)
            manifest_fp = resolve_manifest_path(dest_res)
            if manifest_fp is not None:
                manifest = json.loads(manifest_fp.read_text(encoding="utf-8-sig"))
                manifest.setdefault("plugins", {})[pid] = {
                    "version": str(pdata["version"]),
                    "source": "local",
                    "digest": rt.sha256_dir(target_dir),
                }
                write_manifest(dest_res, manifest)
    except BaseException:
        if target_dir.exists():
            shutil.rmtree(target_dir, ignore_errors=True)
        raise

    return {
        "id": pid,
        "path": str(target_dir),
        "version": str(manifest_obj["version"]),
        "digest": rt.sha256_dir(target_dir),
        "files": created_files,
        "installed": bool(install and is_project) if install else False,
        "sync": sync_res,
    }
