#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""混合模式插件管理、按需文档/工具调度与脚手架引擎（纯标准库）。"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from . import common, plugin_schema, plugin_sync
from .common import (
    COMPOSE_REL,
    CONFIG_REL,
    PROJECT_PLUGINS_REL,
    read_project_config,
    write_project_config,
)

_DEFAULT_PLUGINS_DIR = common.PLUGINS_DIR
PLUGINS_DIR = _DEFAULT_PLUGINS_DIR

PLUGIN_ID_RE = plugin_schema.PLUGIN_ID_RE
SKILL_STUB_MARKER = plugin_sync.PLUGIN_SKILL_MARKER_PREFIX

discover_active_plugins = plugin_schema.discover_active_plugins
check_plugin_conflicts = plugin_schema.check_plugin_conflicts
render_plugin_skill_stub = plugin_sync.render_plugin_skill_stub
apply_compose_plugin_blocks = plugin_sync.apply_compose_plugin_blocks
expected_box_base_image = plugin_sync.expected_box_base_image
expected_box_volumes = plugin_sync.expected_box_volumes
sync_plugins = plugin_sync.sync_plugins
check_plugins_sync_status = plugin_sync.check_plugins_sync_status


def _effective_plugins_dir(plugins_dir: Path | None = None) -> Path:
    if plugins_dir is not None:
        return plugins_dir
    if PLUGINS_DIR != _DEFAULT_PLUGINS_DIR:
        return PLUGINS_DIR
    return common.PLUGINS_DIR


def _resolve_project_kit_version(dest: Path) -> str | None:
    try:
        return common.parse_kit_version()
    except Exception:
        return None


def validate_plugin_dir(
    plugin_dir: Path,
    kit_version: str | None = None,
) -> tuple[dict[str, Any] | None, list[str]]:
    eff_ver = kit_version
    if eff_ver is None:
        try:
            eff_ver = common.parse_kit_version()
        except Exception:
            eff_ver = None
    return plugin_schema.validate_plugin_dir(plugin_dir, kit_version=eff_ver)


def discover_builtin_plugins(plugins_dir: Path | None = None) -> dict[str, tuple[Path, dict[str, Any]]]:
    root_dir = _effective_plugins_dir(plugins_dir)
    out: dict[str, tuple[Path, dict[str, Any]]] = {}
    if not root_dir.is_dir():
        return out
    kit_ver = common.parse_kit_version()
    for entry in sorted(root_dir.iterdir(), key=lambda p: p.name):
        if entry.name.startswith(".") or entry.name == "__pycache__" or not entry.is_dir():
            continue
        data, errs = validate_plugin_dir(entry, kit_version=kit_ver)
        if errs or data is None:
            raise RuntimeError(f"内置插件 {entry.name} 契约校验失败:\n  - " + "\n  - ".join(errs))
        out[data["id"]] = (entry, data)
    return out


def discover_project_plugins(dest: Path) -> dict[str, tuple[Path, dict[str, Any]]]:
    kit_ver = _resolve_project_kit_version(dest)
    valid, errors = discover_active_plugins(dest, _effective_plugins_dir(), kit_version=kit_ver)
    if errors:
        msgs = [f"{k}: {'; '.join(v)}" for k, v in sorted(errors.items())]
        raise ValueError("项目插件校验失败:\n  - " + "\n  - ".join(msgs))
    return {pid: (pdir, pdata) for pid, (pdir, pdata, _) in valid.items()}


def format_plugins_list(
    builtin_plugins: dict[str, tuple[Path, dict[str, Any]]],
    installed_plugins: dict[str, tuple[Path, dict[str, Any]]] | None = None,
) -> str:
    lines = ["内置可用插件:"]
    for pid, (_, pdata) in sorted(builtin_plugins.items()):
        installed_tag = " [已启用]" if (installed_plugins and pid in installed_plugins) else ""
        lines.append(f"  - {pid} (v{pdata['version']}){installed_tag}: {pdata['description']}")
    if installed_plugins is not None:
        custom = [
            (pid, pdata)
            for pid, (_, pdata) in sorted(installed_plugins.items())
            if pid not in builtin_plugins
        ]
        if custom:
            lines.append("项目自定义插件:")
            for pid, pdata in custom:
                lines.append(f"  - {pid} (v{pdata['version']}): {pdata['description']}")
    lines.append("\n用法示例:")
    lines.append("  awkit init --dest ../my_proj --name my_proj --plugins sci-compute,report-cn")
    lines.append("  awkit plugin add report-cn --dest .")
    lines.append("  awkit plugin show report-cn")
    return "\n".join(lines)


def resolve_plugin_specs(
    raw_specs: list[str] | None,
    builtin_plugins: dict[str, tuple[Path, dict[str, Any]]],
) -> list[tuple[str, Path, dict[str, Any], str]]:
    if raw_specs is None:
        return []
    tokens: list[str] = []
    for raw in raw_specs:
        for part in str(raw).split(","):
            tok = part.strip()
            if tok:
                tokens.append(tok)
    if not tokens:
        raise ValueError("--plugins 不能为空（可用: none、all、内置插件名或本地插件目录路径）")

    selected_ids: list[str] = []
    local_paths: dict[str, Path] = {}
    has_none = False
    for tok in tokens:
        low = tok.lower()
        if low == "none":
            has_none = True
            selected_ids.clear()
            local_paths.clear()
            continue
        if low == "all":
            if has_none:
                raise ValueError("--plugins 不能同时包含 none 与 all")
            for pid in sorted(builtin_plugins):
                if pid not in selected_ids:
                    selected_ids.append(pid)
            continue
        if tok.startswith("-"):
            rm_id = tok[1:].strip()
            if rm_id not in builtin_plugins and rm_id not in selected_ids:
                raise ValueError(f"未知的排除插件 {tok!r}（内置插件: {', '.join(sorted(builtin_plugins))}）")
            selected_ids = [x for x in selected_ids if x != rm_id]
            local_paths.pop(rm_id, None)
            continue
        if tok in builtin_plugins:
            if tok not in selected_ids:
                selected_ids.append(tok)
            continue
        cand_dir = Path(tok).expanduser()
        if cand_dir.is_dir():
            data, errs = validate_plugin_dir(cand_dir)
            if errs or data is None:
                raise ValueError(f"本地插件校验失败 ({cand_dir}): {'; '.join(errs)}")
            pid = data["id"]
            if pid in builtin_plugins:
                raise ValueError(f"本地插件 ID {pid!r} 与内置插件重名")
            local_paths[pid] = cand_dir.resolve()
            if pid not in selected_ids:
                selected_ids.append(pid)
            continue
        raise ValueError(f"未知插件或无效目录 {tok!r}（内置插件: {', '.join(sorted(builtin_plugins))}）")

    if has_none and len(tokens) > 1:
        raise ValueError("--plugins none 不能与其他插件同时指定")

    result: list[tuple[str, Path, dict[str, Any], str]] = []
    for pid in selected_ids:
        if pid in local_paths:
            pdir = local_paths[pid]
            pdata, _ = validate_plugin_dir(pdir)
            assert pdata is not None
            result.append((pid, pdir, pdata, "local"))
        else:
            pdir, pdata = builtin_plugins[pid]
            result.append((pid, pdir, pdata, "builtin"))
    return result


def sync_project_plugins(
    dest: Path,
    *,
    kit_version: str | None = None,
    sync_skills: bool = False,
) -> dict[str, Any]:
    eff_ver = kit_version or _resolve_project_kit_version(dest)
    res = sync_plugins(
        dest,
        builtin_plugins_dir=_effective_plugins_dir(),
        kit_version=eff_ver,
        sync_skills=sync_skills,
    )
    res["errors"] = plugin_sync.flatten_sync_errors(res.get("errors"))
    return res


def list_plugins_status(dest: Path) -> dict[str, Any]:
    """汇总内置可用插件与当前项目已安装插件状态（供 CLI 文本/JSON 渲染）。"""
    dest_res = dest.resolve()
    builtin = discover_builtin_plugins()
    is_project = dest_res.is_dir() and (
        (dest_res / CONFIG_REL).is_file()
        or (dest_res / PROJECT_PLUGINS_REL).is_dir()
    )
    installed: dict[str, tuple[Path, dict[str, Any]]] | None = None
    installed_meta: dict[str, dict[str, str]] = {}
    plugin_errs: dict[str, list[str]] = {}
    if is_project:
        active_map, plugin_errs = discover_active_plugins(
            dest_res, _effective_plugins_dir(), kit_version=_resolve_project_kit_version(dest_res)
        )
        installed = {pid: (pdir, pdata) for pid, (pdir, pdata, _) in active_map.items()}
        for pid, (_, _, src_kind) in active_map.items():
            installed_meta[pid] = {"source": src_kind}

    err_msg = (
        "; ".join(f"{k}: {'; '.join(v)}" for k, v in sorted(plugin_errs.items()))
        if plugin_errs
        else ""
    )
    return {
        "ok": not plugin_errs,
        "baseline_version": common.parse_kit_version(),
        "dest": str(dest_res),
        "is_project": is_project,
        "builtin_map": builtin,
        "installed_map": installed,
        "builtin": [
            {
                "id": pid,
                "name": pdata.get("name", pid),
                "version": pdata.get("version", "1.0.0"),
                "requires_kit": pdata.get("requires_kit", ""),
                "description": pdata.get("description", ""),
                "when": (pdata.get("activation") or {}).get("when", "")
                if isinstance(pdata.get("activation"), dict)
                else "",
                "installed": bool(installed is not None and pid in installed),
            }
            for pid, (_, pdata) in builtin.items()
        ],
        "installed": [
            {
                "id": pid,
                "name": pdata.get("name", pid),
                "version": pdata.get("version", "1.0.0"),
                "source": installed_meta.get(pid, {}).get("source", "builtin" if pid in builtin else "local"),
                "description": pdata.get("description", ""),
                "when": (pdata.get("activation") or {}).get("when", "")
                if isinstance(pdata.get("activation"), dict)
                else "",
            }
            for pid, (_, pdata) in (installed or {}).items()
        ],
        "errors": plugin_errs,
        **({"error": err_msg} if err_msg else {}),
    }


def validate_plugin_summary(target: Path) -> dict[str, Any]:
    """按 Plugin Contract v1 校验插件目录并返回结构化摘要。"""
    target_res = target.resolve()
    pdata, errs = validate_plugin_dir(target_res)
    ok = pdata is not None and not errs
    digest = plugin_schema.sha256_dir(target_res) if ok else ""
    summary: dict[str, Any] = {
        "ok": ok,
        "path": str(target_res),
        "id": pdata["id"] if pdata else target_res.name,
        "version": pdata.get("version", "") if pdata else "",
        "digest": digest,
        "errors": errs,
    }
    if errs:
        summary["error"] = "; ".join(errs)
    return summary


def _copy_plugin_dir(src_dir: Path, dst_dir: Path) -> None:
    if dst_dir.exists():
        shutil.rmtree(dst_dir)
    shutil.copytree(
        src_dir,
        dst_dir,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"),
    )


def install_plugin(dest: Path, spec: str, *, force: bool = False) -> tuple[str, dict[str, Any]]:
    dest_res = dest.resolve()
    builtin = discover_builtin_plugins()
    kit_ver = _resolve_project_kit_version(dest_res)
    cfg = read_project_config(dest_res)
    enabled_list = [str(x).strip() for x in (cfg.get("enabled_plugins") or []) if isinstance(x, str) and str(x).strip()]

    if spec in builtin:
        src_dir, pdata = builtin[spec]
        pid = pdata["id"]
        src_kind = "builtin"
    else:
        cand = Path(spec).expanduser().resolve()
        if not cand.is_dir():
            raise ValueError(f"未找到内置插件或本地插件目录: {spec}")
        pdata, errs = validate_plugin_dir(cand, kit_version=kit_ver)
        if errs or pdata is None:
            raise ValueError("插件契约校验失败:\n  - " + "\n  - ".join(errs))
        pid = pdata["id"]
        if pid in builtin:
            raise ValueError(f"本地插件 ID {pid!r} 与内置插件重名")
        src_dir = cand
        src_kind = "local"

    cur_active, cur_errs = discover_active_plugins(dest_res, _effective_plugins_dir(), kit_version=kit_ver)
    if cur_errs:
        raise ValueError(f"当前项目存在损坏插件，请先修复: {cur_errs}")

    if pid in cur_active and not force:
        raise ValueError(f"插件 {pid!r} 已启用（如需覆盖或重同步请传 --force）")

    # Conflict check with candidate
    candidate_list = [
        (k, pdir, data) for k, (pdir, data, _) in cur_active.items() if k != pid
    ] + [(pid, src_dir, pdata)]
    conflicts = check_plugin_conflicts(candidate_list, root=dest_res)
    if conflicts:
        raise ValueError("插件冲突检测未通过:\n  - " + "\n  - ".join(conflicts))

    if src_kind == "builtin":
        if pid not in enabled_list:
            enabled_list.append(pid)
        cfg["enabled_plugins"] = sorted(dict.fromkeys(enabled_list))
        write_project_config(dest_res, cfg)
    else:
        dst_dir = dest_res / PROJECT_PLUGINS_REL / pid
        _copy_plugin_dir(src_dir, dst_dir)

    sync_res = sync_project_plugins(dest_res, kit_version=kit_ver)
    if sync_res["errors"]:
        raise RuntimeError("插件同步失败:\n  - " + "\n  - ".join(sync_res["errors"]))

    return pid, {
        "source": src_kind,
        "version": str(pdata["version"]),
        "requires_docker": plugin_schema.plugin_requires_docker(pdata),
        "sync": sync_res,
    }


def remove_plugin(dest: Path, plugin_id: str, *, force: bool = False) -> dict[str, Any]:
    dest_res = dest.resolve()
    cfg = read_project_config(dest_res)
    enabled_list = [str(x).strip() for x in (cfg.get("enabled_plugins") or []) if isinstance(x, str) and str(x).strip()]
    local_dir = dest_res / PROJECT_PLUGINS_REL / plugin_id

    removed_builtin = plugin_id in enabled_list
    removed_local = local_dir.is_dir() and (local_dir / "plugin.json").is_file()
    if not removed_builtin and not removed_local:
        if local_dir.is_dir() and force:
            shutil.rmtree(local_dir)
            return {"removed": plugin_id, "overrides_preserved": False, "sync": sync_project_plugins(dest_res)}
        raise FileNotFoundError(f"项目未启用插件: {plugin_id}")

    overrides_preserved = False
    if removed_builtin:
        cfg["enabled_plugins"] = [x for x in enabled_list if x != plugin_id]
        write_project_config(dest_res, cfg)
    if removed_local:
        shutil.rmtree(local_dir)
    elif local_dir.is_dir():
        if force:
            shutil.rmtree(local_dir)
        else:
            overrides_preserved = True

    sync_res = sync_project_plugins(dest_res, kit_version=_resolve_project_kit_version(dest_res))
    if sync_res["errors"]:
        raise RuntimeError("插件卸载同步失败:\n  - " + "\n  - ".join(sync_res["errors"]))

    return {"removed": plugin_id, "overrides_preserved": overrides_preserved, "sync": sync_res}


def show_plugin_doc(
    dest: Path,
    plugin_id: str,
    rel_file: str | None = None,
    *,
    list_files: bool = False,
) -> str:
    """读取内置或自定义插件的 SKILL.md 或指定内部文件（优先项目单文件覆写）。"""
    dest_res = dest.resolve()
    builtin = discover_builtin_plugins()
    kit_ver = _resolve_project_kit_version(dest_res)
    active, _ = discover_active_plugins(dest_res, _effective_plugins_dir(), kit_version=kit_ver)
    if plugin_id in active:
        pdir, pdata, _ = active[plugin_id]
    elif plugin_id in builtin:
        pdir, pdata = builtin[plugin_id]
    else:
        raise FileNotFoundError(f"未找到插件: {plugin_id}")

    if list_files:
        base_files = {
            fp.relative_to(pdir).as_posix()
            for fp in pdir.rglob("*")
            if fp.is_file() and "__pycache__" not in fp.parts and fp.suffix.lower() not in (".pyc", ".pyo")
        }
        ov_dir = dest_res / PROJECT_PLUGINS_REL / plugin_id
        ov_files: set[str] = set()
        if ov_dir.is_dir() and ov_dir.resolve() != pdir.resolve() and not (ov_dir / "plugin.json").is_file():
            ov_files = {
                fp.relative_to(ov_dir).as_posix()
                for fp in ov_dir.rglob("*")
                if fp.is_file() and "__pycache__" not in fp.parts and fp.suffix.lower() not in (".pyc", ".pyo")
            }
        lines_out: list[str] = []
        for rel_f in sorted(base_files | ov_files):
            if rel_f in base_files and rel_f in ov_files:
                lines_out.append(f"{rel_f} [override]")
            elif rel_f in ov_files:
                lines_out.append(f"{rel_f} [override-only]")
            else:
                lines_out.append(rel_f)
        return "\n".join(lines_out)

    target_rel = rel_file.strip() if rel_file and rel_file.strip() else str((pdata.get("activation") or {}).get("skill", "SKILL.md"))
    fp = plugin_schema.resolve_plugin_file(dest_res, plugin_id, pdir, target_rel)
    if fp is None or not fp.is_file():
        raise FileNotFoundError(f"插件 {plugin_id} 中不存在文件: {target_rel}")
    return fp.read_text(encoding="utf-8-sig")


def resolve_target_python(dest: Path, explicit_python: Path | None = None) -> str:
    """解析插件依赖安装的目标 Python 解释器：--python > $VIRTUAL_ENV > <dest>/.venv > sys.executable。"""
    if explicit_python is not None:
        cand = explicit_python.expanduser().resolve()
        if not cand.is_file():
            raise FileNotFoundError(f"指定的 Python 解释器不存在: {cand}")
        return str(cand)
    sub_rels = (("Scripts", "python.exe"), ("bin", "python")) if os.name == "nt" else (("bin", "python"), ("Scripts", "python.exe"))
    venv_env = os.environ.get("VIRTUAL_ENV", "").strip()
    if venv_env:
        vroot = Path(venv_env)
        for dname, fname in sub_rels:
            vp = vroot / dname / fname
            if vp.is_file():
                return str(vp.resolve())
    proj_venv = dest.resolve() / ".venv"
    if proj_venv.is_dir():
        for dname, fname in sub_rels:
            vp = proj_venv / dname / fname
            if vp.is_file():
                return str(vp.resolve())
    return sys.executable


def collect_project_python_deps(dest: Path) -> tuple[list[str], list[str]]:
    """汇总项目已启用插件（含单文件覆写）声明的 Python 依赖，返回 (带注释区块行, 纯依赖包列表)。"""
    dest_res = dest.resolve()
    kit_ver = _resolve_project_kit_version(dest_res)
    active, errs = discover_active_plugins(dest_res, _effective_plugins_dir(), kit_version=kit_ver)
    if errs:
        msgs = [f"{k}: {'; '.join(v)}" for k, v in sorted(errs.items())]
        raise ValueError("项目插件校验失败:\n  - " + "\n  - ".join(msgs))
    valid_map = {pid: (pdir, pdata) for pid, (pdir, pdata, _) in active.items()}
    dep_lines = plugin_sync.collect_plugin_dep_lines(valid_map, "requirements_file", "requirements.txt", root=dest_res)
    pkg_specs = [ln for ln in dep_lines if ln.strip() and not ln.lstrip().startswith("#")]
    return dep_lines, pkg_specs


def manage_project_python_deps(
    dest: Path,
    *,
    out: Path | None = None,
    install: bool = False,
    python_exe: Path | None = None,
    capture_output: bool = False,
) -> dict[str, Any]:
    """汇总、按需导出或安装活跃插件声明的 Python 依赖。"""
    dest_res = dest.resolve()
    dep_lines, pkg_specs = collect_project_python_deps(dest_res)
    target_py = resolve_target_python(dest_res, python_exe)

    out_written: str | None = None
    if out is not None:
        out_fp = out if out.is_absolute() else (dest_res / out)
        old_txt = out_fp.read_text(encoding="utf-8-sig") if out_fp.is_file() else "# 项目 Python 依赖清单\n"
        new_txt = plugin_sync.apply_dep_file_plugin_block(old_txt, dep_lines)
        out_fp.parent.mkdir(parents=True, exist_ok=True)
        out_fp.write_text(new_txt, encoding="utf-8", newline="\n")
        out_written = str(out_fp.resolve())

    if install and pkg_specs:
        if capture_output:
            res = subprocess.run(
                [target_py, "-m", "pip", "install", *pkg_specs],
                cwd=str(dest_res),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
            if res.returncode != 0:
                return {
                    "ok": False,
                    "dest": str(dest_res),
                    "python": target_py,
                    "lines": dep_lines,
                    "packages": pkg_specs,
                    "out_file": out_written,
                    "installed": False,
                    "exit_code": res.returncode,
                    "error": ((res.stderr or "") + "\n" + (res.stdout or "")).strip()[-800:],
                }
        else:
            res = subprocess.run([target_py, "-m", "pip", "install", *pkg_specs], cwd=str(dest_res), check=False)
            if res.returncode != 0:
                return {
                    "ok": False,
                    "dest": str(dest_res),
                    "python": target_py,
                    "lines": dep_lines,
                    "packages": pkg_specs,
                    "out_file": out_written,
                    "installed": False,
                    "exit_code": res.returncode,
                    "error": "",
                }

    return {
        "ok": True,
        "dest": str(dest_res),
        "python": target_py,
        "lines": dep_lines,
        "packages": pkg_specs,
        "out_file": out_written,
        "installed": bool(install),
        "exit_code": 0,
    }


def export_plugin_file(dest: Path, plugin_id: str, rel_file: str, *, force: bool = False) -> Path:
    """从内置插件导出单个资源文件至项目 .awkit/plugins/<id>/<file> 以便项目级覆写。"""
    dest_res = dest.resolve()
    builtin = discover_builtin_plugins()
    if plugin_id not in builtin:
        raise FileNotFoundError(f"仅支持从内置插件导出文件，未知内置插件: {plugin_id}")
    pdir, _ = builtin[plugin_id]
    norm_rel, err = plugin_schema.safe_rel_posix(rel_file, "rel_file")
    if err or not norm_rel:
        raise ValueError(err or "非法相对路径")
    src_fp, s_err = plugin_schema.resolve_within_dir(pdir, norm_rel, "rel_file")
    if s_err or src_fp is None or not src_fp.is_file():
        raise FileNotFoundError(f"内置插件 {plugin_id} 中不存在文件: {norm_rel}")
    dst_fp = dest_res / PROJECT_PLUGINS_REL / plugin_id / Path(*norm_rel.split("/"))
    if dst_fp.exists() and not force:
        raise FileExistsError(f"目标覆写文件已存在（如需覆盖请传 --force）: {dst_fp}")
    dst_fp.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src_fp, dst_fp)
    return dst_fp


def list_project_plugin_tools(dest: Path) -> dict[str, Any]:
    """汇总当前项目活跃插件声明的可运行脚本工具清单（供 awkit run --list 使用）。"""
    dest_res = dest.resolve()
    kit_ver = _resolve_project_kit_version(dest_res)
    valid_plugins, plugin_errors = discover_active_plugins(dest_res, _effective_plugins_dir(), kit_version=kit_ver)
    tools: list[dict[str, Any]] = []
    for pid, (_, pdata, source) in sorted(valid_plugins.items()):
        for item in (pdata.get("contributions") or {}).get("tools") or []:
            rel_script = str(item["script"]).strip().replace("\\", "/")
            while rel_script.startswith("./"):
                rel_script = rel_script[2:]
            tname = Path(rel_script).stem
            tools.append(
                {
                    "plugin": pid,
                    "source": source,
                    "tool": tname,
                    "scenario": str(item["scenario"]),
                    "script": f"awkit run {pid} {tname}",
                    "raw_script": rel_script,
                    "summary": str(item["summary"]),
                    "usage": str(item["usage"]),
                }
            )
    return {
        "ok": not plugin_errors,
        "plugins": sorted(valid_plugins.keys()),
        "plugin_errors": plugin_errors,
        "tools": tools,
    }


def run_plugin_tool(dest: Path, plugin_id: str, tool_name: str, extra_args: list[str]) -> int:
    """调度内置或自定义插件的脚本工具（注入 AWKIT_PROJECT_ROOT 与 PYTHONPATH）。"""
    dest_res = dest.resolve()
    kit_ver = _resolve_project_kit_version(dest_res)
    try:
        plugin_cfg = common.read_plugin_config(dest_res, plugin_id, strict=True)
    except ValueError as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1
    active, errs = discover_active_plugins(dest_res, _effective_plugins_dir(), kit_version=kit_ver)
    builtin = discover_builtin_plugins()
    is_project = (dest_res / common.CONFIG_REL).is_file()
    if plugin_id in active:
        pdir, pdata, _ = active[plugin_id]
    elif plugin_id in errs:
        print(f"[FAIL] 插件 {plugin_id} 校验失败: {'; '.join(errs[plugin_id])}", file=sys.stderr)
        return 1
    elif plugin_id in builtin:
        if is_project:
            print(f"[FAIL] 当前项目未启用内置插件 {plugin_id!r}（请先执行 `awkit plugin add {plugin_id}`）", file=sys.stderr)
            return 1
        pdir, pdata = builtin[plugin_id]
    else:
        print(f"[FAIL] 未找到插件 {plugin_id!r}", file=sys.stderr)
        return 1

    target_norm = tool_name.strip().replace("\\", "/")
    candidate_rel: str | None = None
    for item in (pdata.get("contributions") or {}).get("tools") or []:
        if not isinstance(item, dict):
            continue
        srel = str(item.get("script") or "").strip().replace("\\", "/")
        if not srel:
            continue
        if srel == target_norm or Path(srel).name == target_norm or Path(srel).stem == target_norm:
            candidate_rel = srel
            break

    if candidate_rel is None:
        for cand in (
            target_norm,
            f"scripts/{target_norm}",
            f"scripts/{target_norm}.py",
        ):
            fp = plugin_schema.resolve_plugin_file(dest_res, plugin_id, pdir, cand)
            if fp is not None and fp.is_file():
                candidate_rel = cand
                break

    if candidate_rel is None:
        print(f"[FAIL] 插件 {plugin_id} 中未找到工具 {tool_name!r}", file=sys.stderr)
        return 1

    script_fp = plugin_schema.resolve_plugin_file(dest_res, plugin_id, pdir, candidate_rel)
    if script_fp is None or not script_fp.is_file():
        print(f"[FAIL] 插件工具文件不存在: {candidate_rel}", file=sys.stderr)
        return 1

    pkg_parent = str(Path(__file__).resolve().parent.parent)
    old_pp = os.environ.get("PYTHONPATH", "")
    new_pp = pkg_parent if not old_pp else f"{pkg_parent}{os.pathsep}{old_pp}"
    env = {
        **os.environ,
        "AWKIT_PROJECT_ROOT": str(dest_res),
        "AWKIT_PLUGIN_ID": plugin_id,
        "AWKIT_PLUGIN_CONFIG_JSON": json.dumps(plugin_cfg, ensure_ascii=False),
        "PYTHONPATH": new_pp,
    }
    target_py = sys.executable if common.is_in_container() else resolve_target_python(dest_res)
    res = subprocess.run([target_py, str(script_fp), *extra_args], cwd=str(dest_res), env=env, check=False)
    return res.returncode


def scaffold_new_plugin(
    plugin_id: str,
    dest: Path,
    *,
    name: str = "",
    with_check: bool = False,
    with_tool: bool = False,
    with_docker: bool = False,
    install: bool = False,
) -> dict[str, Any]:
    """生成开箱即用的自定义插件骨架；支持 --install 直接落盘至项目 .awkit/plugins/<id>/。"""
    pid = plugin_id.strip()
    if not PLUGIN_ID_RE.match(pid):
        raise ValueError(f"非法插件 ID {plugin_id!r}（须匹配 {PLUGIN_ID_RE.pattern}）")

    dest_res = dest.resolve()
    if not dest_res.is_dir():
        raise ValueError(f"目标目录不存在: {dest_res}")

    is_project = (dest_res / CONFIG_REL).is_file() or (dest_res / COMPOSE_REL).is_file()
    if install and not is_project:
        raise ValueError(
            f"--install 仅支持在派生项目根目录使用（未检测到 {CONFIG_REL} 或 {COMPOSE_REL}）: {dest_res}"
        )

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
    if with_tool:
        contributions["tools"] = [
            {
                "scenario": f"运行 {display_name} 示例工具脚本",
                "script": f"scripts/{safe_id}.py",
                "summary": f"{display_name} 示例 CLI 工具（支持 -o/--out 与 --json）",
                "usage": f"awkit run {pid} {safe_id} -- --help",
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
        "requires_kit": f">={common.parse_kit_version()}",
        "description": f"{display_name} 自定义插件",
        "activation": {"when": when_text, "skill": "SKILL.md"},
    }
    if contributions:
        manifest_obj["contributions"] = contributions

    skill_lines = [
        "---",
        f"name: {pid}",
        f'description: "{when_text.replace(chr(34), chr(92) + chr(34))}"',
        "---",
        "",
        f"# {display_name}（{pid}）",
        "",
        f"- 触发时机：{when_text}",
    ]
    if with_check:
        skill_lines.append(f"- 质检模块：`{check_name}`（`awkit lint --only {check_name}`）")
    if with_tool:
        skill_lines.append(f"- 工具脚本：`awkit run {pid} {safe_id} -- --json`")
    if with_docker:
        skill_lines.append("- Docker 依赖：`requirements.txt`（`awkit plugin sync` 自动合并至 `.docker/requirements.txt`）")

    created_files: list[str] = []
    target_dir.mkdir(parents=True, exist_ok=True)
    pj_path = target_dir / "plugin.json"
    pj_path.write_text(json.dumps(manifest_obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    created_files.append("plugin.json")

    sk_path = target_dir / "SKILL.md"
    sk_path.write_text("\n".join(skill_lines) + "\n", encoding="utf-8", newline="\n")
    created_files.append("SKILL.md")

    if with_check:
        chk_fp = target_dir / "checks" / f"check_{safe_id}.py"
        chk_fp.parent.mkdir(parents=True, exist_ok=True)
        chk_fp.write_text(
            "#!/usr/bin/env python3\n"
            "# -*- coding: utf-8 -*-\n"
            f'"""{display_name} 自定义质检模块。"""\n'
            "from __future__ import annotations\n\n"
            "from awkit.lint_checks import LintContext\n\n"
            f'NAME = "{check_name}"\n'
            f'DESCRIPTION = "{display_name} 自定义检查"\n\n\n'
            "def run(ctx: LintContext) -> tuple[list[str], list[str]]:\n"
            "    return [], []\n",
            encoding="utf-8",
            newline="\n",
        )
        created_files.append(f"checks/check_{safe_id}.py")

    if with_tool:
        tool_fp = target_dir / "scripts" / f"{safe_id}.py"
        tool_fp.parent.mkdir(parents=True, exist_ok=True)
        tool_fp.write_text(
            "#!/usr/bin/env python3\n"
            "# -*- coding: utf-8 -*-\n"
            f'"""{display_name} 示例插件工具（纯标准库，遵循 -o/--out 与 --json 公约）。"""\n'
            "from __future__ import annotations\n\n"
            "import argparse\n"
            "import json\n"
            "from pathlib import Path\n\n"
            "try:\n"
            "    from awkit.plugin_sdk import get_project_root, load_plugin_config\n"
            "except ImportError:\n"
            "    import os\n\n"
            "    def get_project_root(*, script_file=None):\n"
            '        env_root = os.environ.get("AWKIT_PROJECT_ROOT", "").strip()\n'
            "        return Path(env_root).resolve() if env_root and Path(env_root).is_dir() else Path.cwd()\n\n"
            "    def load_plugin_config() -> dict:\n"
            '        raw = os.environ.get("AWKIT_PLUGIN_CONFIG_JSON", "").strip()\n'
            "        if not raw:\n"
            "            return {}\n"
            "        try:\n"
            "            data = json.loads(raw)\n"
            "            return data if isinstance(data, dict) else {}\n"
            "        except json.JSONDecodeError:\n"
            "            return {}\n\n\n"
            "def main() -> int:\n"
            f'    ap = argparse.ArgumentParser(description="{display_name} 工具")\n'
            '    ap.add_argument("-o", "--out", type=Path, default=None, help="可选：输出文件路径")\n'
            '    ap.add_argument("--json", action="store_true", help="以 JSON 格式输出结果")\n'
            "    args = ap.parse_args()\n"
            "    payload = {\n"
            '        "ok": True,\n'
            f'        "plugin": "{pid}",\n'
            '        "project_root": str(get_project_root(script_file=__file__)),\n'
            '        "config": load_plugin_config(),\n'
            "    }\n"
            "    text = json.dumps(payload, ensure_ascii=False, indent=2)\n"
            "    if args.out is not None:\n"
            "        args.out.parent.mkdir(parents=True, exist_ok=True)\n"
            '        args.out.write_text(text + "\\n", encoding="utf-8", newline="\\n")\n'
            "    if args.json:\n"
            "        print(text)\n"
            "    else:\n"
            f'        print(f"[OK] {pid} tool executed (root={{payload[\'project_root\']}})")\n'
            "    return 0\n\n\n"
            'if __name__ == "__main__":\n'
            "    raise SystemExit(main())\n",
            encoding="utf-8",
            newline="\n",
        )
        created_files.append(f"scripts/{safe_id}.py")

    if with_docker:
        req_fp = target_dir / "requirements.txt"
        req_fp.write_text(f"# {pid} 增量 Python 依赖\n", encoding="utf-8", newline="\n")
        created_files.append("requirements.txt")

    sync_res: dict[str, Any] | None = None
    if install:
        sync_res = sync_project_plugins(dest_res, kit_version=_resolve_project_kit_version(dest_res))
        if sync_res["errors"]:
            raise RuntimeError("插件安装后同步失败:\n  - " + "\n  - ".join(sync_res["errors"]))

    return {
        "plugin_id": pid,
        "plugin_dir": str(target_dir),
        "installed": install,
        "files": created_files,
        "sync": sync_res,
    }
