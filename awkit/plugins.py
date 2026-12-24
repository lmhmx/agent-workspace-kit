#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""混合模式插件管理、按需文档/工具调度与脚手架引擎（纯标准库）。"""
from __future__ import annotations

import importlib.metadata
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from . import common, plugin_schema, plugin_sync
from .common import (
    COMPOSE_REL,
    CONFIG_REL,
    PROJECT_PLUGINS_REL,
    TMP_DIR_REL,
    read_project_config,
    write_project_config,
)

_DEFAULT_PLUGINS_DIR = common.PLUGINS_DIR
PLUGINS_DIR = _DEFAULT_PLUGINS_DIR


def _effective_plugins_dir(plugins_dir: Path | None = None) -> Path:
    if plugins_dir is not None:
        return plugins_dir
    if PLUGINS_DIR != _DEFAULT_PLUGINS_DIR:
        return PLUGINS_DIR
    return common.PLUGINS_DIR


def validate_plugin_dir(plugin_dir: Path) -> tuple[dict[str, Any] | None, list[str]]:
    return plugin_schema.validate_plugin_dir(plugin_dir)


def discover_builtin_plugins(plugins_dir: Path | None = None) -> dict[str, tuple[Path, dict[str, Any]]]:
    root_dir = _effective_plugins_dir(plugins_dir)
    out: dict[str, tuple[Path, dict[str, Any]]] = {}
    if not root_dir.is_dir():
        return out
    for entry in sorted(root_dir.iterdir(), key=lambda p: p.name):
        if entry.name.startswith(".") or entry.name == "__pycache__" or not entry.is_dir():
            continue
        data, errs = validate_plugin_dir(entry)
        if errs or data is None:
            raise RuntimeError(f"内置插件 {entry.name} 契约校验失败:\n  - " + "\n  - ".join(errs))
        out[data["id"]] = (entry, data)
    return out


def discover_project_plugins(dest: Path) -> dict[str, tuple[Path, dict[str, Any]]]:
    valid, errors = plugin_schema.discover_active_plugins(dest, _effective_plugins_dir())
    if errors:
        msgs = [f"{k}: {'; '.join(v)}" for k, v in sorted(errors.items())]
        raise ValueError("项目插件校验失败:\n  - " + "\n  - ".join(msgs))
    return {pid: (pdir, pdata) for pid, (pdir, pdata, _) in valid.items()}


def format_plugins_list(
    builtin_plugins: dict[str, tuple[Path, dict[str, Any]]],
    installed_plugins: dict[str, tuple[Path, dict[str, Any]]] | None = None,
    *,
    root: Path | None = None,
) -> str:
    lines: list[str] = ["内置可用插件:"]
    for pid, (pdir, pdata) in sorted(builtin_plugins.items()):
        is_inst = bool(installed_plugins and pid in installed_plugins)
        cap = plugin_sync.summarize_plugin_capabilities(pid, pdir, pdata, root=root, source="builtin", installed=is_inst)
        inst_tag = " [已启用]" if is_inst else ""
        tags_str = f"  [{' | '.join(cap['tags'])}]" if cap["tags"] else ""
        lines.append(f"  - {pid} (v{cap['version']}){inst_tag}{tags_str}\n      {cap['description']}")

    if installed_plugins is not None:
        custom = [
            (pid, pdir, pdata)
            for pid, (pdir, pdata) in sorted(installed_plugins.items())
            if pid not in builtin_plugins
        ]
        if custom:
            lines.append("")
            lines.append("项目自定义插件:")
            for pid, pdir, pdata in custom:
                cap = plugin_sync.summarize_plugin_capabilities(pid, pdir, pdata, root=root, source="local", installed=True)
                tags_str = f"  [{' | '.join(cap['tags'])}]" if cap["tags"] else ""
                lines.append(f"  - {pid} (v{cap['version']}){tags_str}\n      {cap['description']}")
    lines.append("\n用法示例:")
    lines.append("  awkit plugin show report-cn --summary")
    lines.append("  awkit plugin show report-cn")
    lines.append("  awkit init --dest ../my_proj --name my_proj --plugins sci-compute,report-cn")
    lines.append("  awkit plugin add report-cn --dest .")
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


def sync_project_plugins(dest: Path) -> dict[str, Any]:
    res = plugin_sync.sync_plugins(
        dest,
        builtin_plugins_dir=_effective_plugins_dir(),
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
        active_map, plugin_errs = plugin_schema.discover_active_plugins(
            dest_res, _effective_plugins_dir()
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
            plugin_sync.summarize_plugin_capabilities(
                pid,
                pdir,
                pdata,
                root=dest_res if is_project else None,
                source="builtin",
                installed=bool(installed is not None and pid in installed),
            )
            for pid, (pdir, pdata) in builtin.items()
        ],
        "installed": [
            plugin_sync.summarize_plugin_capabilities(
                pid,
                pdir,
                pdata,
                root=dest_res,
                source=installed_meta.get(pid, {}).get("source", "builtin" if pid in builtin else "local"),
                installed=True,
            )
            for pid, (pdir, pdata) in (installed or {}).items()
        ],
        "errors": plugin_errs,
        **({"error": err_msg} if err_msg else {}),
    }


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
    cfg = read_project_config(dest_res)
    enabled_list = [str(x).strip() for x in (cfg.get("plugins") or []) if isinstance(x, str) and str(x).strip()]

    if spec in builtin:
        src_dir, pdata = builtin[spec]
        pid = pdata["id"]
        src_kind = "builtin"
    else:
        cand = Path(spec).expanduser().resolve()
        if not cand.is_dir():
            raise ValueError(f"未找到内置插件或本地插件目录: {spec}")
        pdata, errs = validate_plugin_dir(cand)
        if errs or pdata is None:
            raise ValueError("插件契约校验失败:\n  - " + "\n  - ".join(errs))
        pid = pdata["id"]
        if pid in builtin:
            raise ValueError(f"本地插件 ID {pid!r} 与内置插件重名")
        src_dir = cand
        src_kind = "local"

    cur_active, cur_errs = plugin_schema.discover_active_plugins(dest_res, _effective_plugins_dir())
    if cur_errs:
        raise ValueError(f"当前项目存在损坏插件，请先修复: {cur_errs}")

    if pid in cur_active and not force:
        raise ValueError(f"插件 {pid!r} 已启用（如需覆盖或重同步请传 --force）")

    # Conflict check with candidate
    candidate_list = [
        (k, pdir, data) for k, (pdir, data, _) in cur_active.items() if k != pid
    ] + [(pid, src_dir, pdata)]
    conflicts = plugin_schema.check_plugin_conflicts(candidate_list, root=dest_res)
    if conflicts:
        raise ValueError("插件冲突检测未通过:\n  - " + "\n  - ".join(conflicts))

    if src_kind == "builtin":
        if pid not in enabled_list:
            enabled_list.append(pid)
        cfg["plugins"] = sorted(dict.fromkeys(enabled_list))
        write_project_config(dest_res, cfg)
    else:
        dst_dir = dest_res / PROJECT_PLUGINS_REL / pid
        _copy_plugin_dir(src_dir, dst_dir)

    sync_res = sync_project_plugins(dest_res)
    if sync_res["errors"]:
        raise RuntimeError("插件同步失败:\n  - " + "\n  - ".join(sync_res["errors"]))

    return pid, {
        "source": src_kind,
        "version": str(pdata["version"]),
        "sync": sync_res,
    }


def remove_plugin(dest: Path, plugin_id: str, *, force: bool = False) -> dict[str, Any]:
    dest_res = dest.resolve()
    cfg = read_project_config(dest_res)
    enabled_list = [str(x).strip() for x in (cfg.get("plugins") or []) if isinstance(x, str) and str(x).strip()]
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
        cfg["plugins"] = [x for x in enabled_list if x != plugin_id]
        write_project_config(dest_res, cfg)
    if removed_local:
        shutil.rmtree(local_dir)
    elif local_dir.is_dir():
        if force:
            shutil.rmtree(local_dir)
        else:
            overrides_preserved = True

    sync_res = sync_project_plugins(dest_res)
    if sync_res["errors"]:
        raise RuntimeError("插件卸载同步失败:\n  - " + "\n  - ".join(sync_res["errors"]))

    return {"removed": plugin_id, "overrides_preserved": overrides_preserved, "sync": sync_res}


def _resolve_plugin_entry(dest_res: Path, plugin_id: str) -> tuple[Path, dict[str, Any], str, bool]:
    builtin = discover_builtin_plugins()
    active, _ = plugin_schema.discover_active_plugins(dest_res, _effective_plugins_dir())
    if plugin_id in active:
        pdir, pdata, src = active[plugin_id]
        return pdir, pdata, src, True
    if plugin_id in builtin:
        pdir, pdata = builtin[plugin_id]
        return pdir, pdata, "builtin", False
    raise FileNotFoundError(f"未找到插件: {plugin_id}")


def get_plugin_info(dest: Path, plugin_id: str) -> dict[str, Any]:
    """返回单个插件的结构化能力摘要（未启用插件亦可查看）。"""
    dest_res = dest.resolve()
    pdir, pdata, src, installed = _resolve_plugin_entry(dest_res, plugin_id)
    return plugin_sync.summarize_plugin_capabilities(
        plugin_id,
        pdir,
        pdata,
        root=dest_res if installed else None,
        source=src,
        installed=installed,
    )


def show_plugin_doc(
    dest: Path,
    plugin_id: str,
    rel_file: str | None = None,
    *,
    list_files: bool = False,
    summary_only: bool = False,
) -> str:
    """查看插件能力卡片、SKILL.md 或指定内部文件（优先项目单文件覆写）。"""
    dest_res = dest.resolve()
    pdir, pdata, src, installed = _resolve_plugin_entry(dest_res, plugin_id)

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

    info = plugin_sync.summarize_plugin_capabilities(
        plugin_id,
        pdir,
        pdata,
        root=dest_res if installed else None,
        source=src,
        installed=installed,
    )
    if summary_only:
        return plugin_sync.render_plugin_card_md(info, heading_level=1).rstrip()

    if rel_file and rel_file.strip():
        target_rel = rel_file.strip()
        fp = plugin_schema.resolve_plugin_file(dest_res, plugin_id, pdir, target_rel)
        if fp is None or not fp.is_file():
            raise FileNotFoundError(f"插件 {plugin_id} 中不存在文件: {target_rel}")
        return fp.read_text(encoding="utf-8-sig")

    target_rel = str(pdata.get("skill") or "SKILL.md")
    fp = plugin_schema.resolve_plugin_file(dest_res, plugin_id, pdir, target_rel)
    if fp is None or not fp.is_file():
        raise FileNotFoundError(f"插件 {plugin_id} 中不存在文件: {target_rel}")
    skill_txt = fp.read_text(encoding="utf-8-sig").rstrip()
    card_md = plugin_sync.render_plugin_card_md(info, heading_level=1).rstrip()
    return f"{card_md}\n\n---\n\n{skill_txt}"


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


_PEP508_NAME_RE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)")


def _extract_pkg_name(spec: str) -> str:
    m = _PEP508_NAME_RE.match(spec.strip())
    return m.group(1) if m else spec.strip()


def _probe_python_pkg_versions(target_py: str, pkg_specs: list[str]) -> dict[str, str | None]:
    """检查指定 Python 解释器下各 PEP 508 依赖的已安装版本（未安装为 None）。"""
    names = [_extract_pkg_name(s) for s in pkg_specs]
    if not names:
        return {}
    if Path(target_py).resolve() == Path(sys.executable).resolve():
        out: dict[str, str | None] = {}
        for nm in names:
            try:
                out[nm] = importlib.metadata.version(nm)
            except importlib.metadata.PackageNotFoundError:
                out[nm] = None
        return out
    probe_code = (
        "import importlib.metadata as m, json, sys;"
        "names = json.loads(sys.argv[1]);"
        "out = {};\n"
        "for n in names:\n"
        "    try:\n"
        "        out[n] = m.version(n)\n"
        "    except Exception:\n"
        "        out[n] = None\n"
        "print(json.dumps(out))"
    )
    try:
        res = subprocess.run(
            [target_py, "-c", probe_code, json.dumps(names)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            check=False,
        )
        if res.returncode == 0 and res.stdout.strip():
            parsed = json.loads(res.stdout.strip())
            if isinstance(parsed, dict):
                return {str(k): (str(v) if v is not None else None) for k, v in parsed.items()}
    except Exception:
        pass
    return {nm: None for nm in names}


def collect_project_requirements(dest: Path) -> dict[str, Any]:
    """汇总项目已启用插件（含单文件覆写）声明的 python / apt / commands 依赖。"""
    dest_res = dest.resolve()
    active, errs = plugin_schema.discover_active_plugins(dest_res, _effective_plugins_dir())
    if errs:
        msgs = [f"{k}: {'; '.join(v)}" for k, v in sorted(errs.items())]
        raise ValueError("项目插件校验失败:\n  - " + "\n  - ".join(msgs))
    valid_map = {pid: (pdir, pdata) for pid, (pdir, pdata, _) in active.items()}
    return plugin_sync.collect_plugin_requirements(valid_map, root=dest_res)


def manage_project_requirements(
    dest: Path,
    *,
    out: Path | None = None,
    install: bool = False,
    python_exe: Path | None = None,
    capture_output: bool = False,
) -> dict[str, Any]:
    """汇总、本机环境体检（commands + python）、按需导出或安装活跃插件依赖。"""
    dest_res = dest.resolve()
    reqs = collect_project_requirements(dest_res)
    dep_lines: list[str] = reqs["python_lines"]
    pkg_specs: list[str] = reqs["python_specs"]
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

    cmd_status = []
    for cmd_name, pids in reqs["commands"]:
        which_path = shutil.which(cmd_name)
        cmd_status.append(
            {
                "command": cmd_name,
                "found": bool(which_path),
                "path": which_path or "",
                "plugins": pids,
            }
        )

    py_versions = _probe_python_pkg_versions(target_py, pkg_specs)
    python_status = []
    for spec in pkg_specs:
        nm = _extract_pkg_name(spec)
        ver = py_versions.get(nm)
        python_status.append(
            {
                "spec": spec,
                "name": nm,
                "installed": ver is not None,
                "version": ver,
                "plugins": sorted(dict.fromkeys(reqs["python_sources"].get(spec, []))),
            }
        )

    matched_spec, delta_apt = plugin_sync.match_docker_base_image(reqs["apt_packages"])

    return {
        "ok": True,
        "dest": str(dest_res),
        "python": target_py,
        "lines": dep_lines,
        "packages": pkg_specs,
        "python_status": python_status,
        "commands": cmd_status,
        "apt_packages": sorted(reqs["apt_packages"]),
        "matched_image": matched_spec.image,
        "delta_apt": delta_apt,
        "out_file": out_written,
        "installed": bool(install),
        "exit_code": 0,
    }


def list_project_plugin_tools(dest: Path) -> dict[str, Any]:
    """汇总当前项目活跃插件声明的可运行脚本工具清单（供 awkit run --list 使用）。"""
    dest_res = dest.resolve()
    valid_plugins, plugin_errors = plugin_schema.discover_active_plugins(dest_res, _effective_plugins_dir())
    tools: list[dict[str, Any]] = []
    for pid, (_, pdata, source) in sorted(valid_plugins.items()):
        for item in (pdata.get("contributions") or {}).get("tools") or []:
            rel_script = str(item["script"]).strip().replace("\\", "/")
            while rel_script.startswith("./"):
                rel_script = rel_script[2:]
            raw_name = item.get("name")
            tname = str(raw_name).strip() if isinstance(raw_name, str) and raw_name.strip() else Path(rel_script).stem
            raw_usage = item.get("usage")
            tusage = (
                str(raw_usage).strip()
                if isinstance(raw_usage, str) and raw_usage.strip()
                else f"awkit run {pid} {tname}"
            )
            tools.append(
                {
                    "plugin": pid,
                    "source": source,
                    "tool": tname,
                    "script": f"awkit run {pid} {tname}",
                    "raw_script": rel_script,
                    "summary": str(item["summary"]),
                    "usage": tusage,
                }
            )
    return {
        "ok": not plugin_errors,
        "plugins": sorted(valid_plugins.keys()),
        "plugin_errors": plugin_errors,
        "tools": tools,
    }


def _run_plugin_tool_in_docker(
    dest_res: Path,
    plugin_id: str,
    pdir: Path,
    candidate_rel: str,
    extra_args: list[str],
) -> int:
    if not (dest_res / COMPOSE_REL).is_file():
        print(f"[FAIL] 指定了 --docker，但项目未启用容器编排（缺少 {COMPOSE_REL}）。", file=sys.stderr)
        return 1

    norm_rel = candidate_rel.strip().replace("\\", "/").lstrip("./")
    pdir_res = pdir.resolve()
    try:
        pdir_rel = pdir_res.relative_to(dest_res)
    except ValueError:
        pdir_rel = None

    def _exec_container(c_script: str, c_scripts_dir: str | None) -> int:
        cmd: list[str] = [
            "docker",
            "compose",
            "-f",
            COMPOSE_REL,
            "exec",
            "-T",
            "-e",
            "AWKIT_PROJECT_ROOT=/workspace",
            "-e",
            f"AWKIT_PLUGIN_ID={plugin_id}",
            "-e",
            "PYTHONSAFEPATH=1",
        ]
        if c_scripts_dir:
            cmd.extend(["-e", f"PYTHONPATH={c_scripts_dir}"])
        cmd.extend(["box", "python", c_script, *extra_args])
        return subprocess.run(cmd, cwd=str(dest_res), check=False).returncode

    if pdir_rel is not None:
        base_posix = pdir_rel.as_posix().rstrip("/")
        c_script = f"/workspace/{base_posix}/{norm_rel}"
        c_scripts_dir = f"/workspace/{base_posix}/scripts" if (pdir_res / "scripts").is_dir() else None
        return _exec_container(c_script, c_scripts_dir)

    tmp_root = dest_res / TMP_DIR_REL
    tmp_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=f"_docker_run_{plugin_id}_", dir=str(tmp_root)) as stage_dir:
        stage_path = Path(stage_dir)
        ignore_fn = shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo")
        shutil.copytree(pdir_res, stage_path, dirs_exist_ok=True, ignore=ignore_fn)
        ov_dir = dest_res / PROJECT_PLUGINS_REL / plugin_id
        if ov_dir.is_dir() and not (ov_dir / "plugin.json").is_file():
            shutil.copytree(ov_dir, stage_path, dirs_exist_ok=True, ignore=ignore_fn)
        stage_rel = stage_path.relative_to(dest_res).as_posix()
        c_script = f"/workspace/{stage_rel}/{norm_rel}"
        c_scripts_dir = f"/workspace/{stage_rel}/scripts" if (stage_path / "scripts").is_dir() else None
        return _exec_container(c_script, c_scripts_dir)


def run_plugin_tool(
    dest: Path,
    plugin_id: str,
    tool_name: str,
    extra_args: list[str],
    *,
    in_docker: bool = False,
) -> int:
    """调度内置或自定义插件的脚本工具（注入 AWKIT_PROJECT_ROOT 与 PYTHONPATH，支持 --docker）。"""
    dest_res = dest.resolve()
    try:
        common.read_project_config(dest_res, strict=True)
    except ValueError as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1
    active, errs = plugin_schema.discover_active_plugins(dest_res, _effective_plugins_dir())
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
        raw_name = item.get("name")
        tname = str(raw_name).strip() if isinstance(raw_name, str) and raw_name.strip() else ""
        if (
            (tname and tname == target_norm)
            or srel == target_norm
            or Path(srel).name == target_norm
            or Path(srel).stem == target_norm
        ):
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

    if in_docker and not common.is_in_container():
        return _run_plugin_tool_in_docker(dest_res, plugin_id, pdir, candidate_rel, extra_args)

    pkg_parent = str(Path(__file__).resolve().parent.parent)
    ov_scripts_dir = dest_res / PROJECT_PLUGINS_REL / plugin_id / "scripts"
    builtin_scripts_dir = pdir / "scripts"
    pp_parts: list[str] = []
    for cand_dir in (ov_scripts_dir, builtin_scripts_dir):
        if cand_dir.is_dir():
            s_dir = str(cand_dir.resolve())
            if s_dir not in pp_parts:
                pp_parts.append(s_dir)
    if pkg_parent not in pp_parts:
        pp_parts.append(pkg_parent)
    old_pp = os.environ.get("PYTHONPATH", "")
    if old_pp:
        for seg in old_pp.split(os.pathsep):
            if seg and seg not in pp_parts:
                pp_parts.append(seg)
    new_pp = os.pathsep.join(pp_parts)
    env = {
        **os.environ,
        "AWKIT_PROJECT_ROOT": str(dest_res),
        "AWKIT_PLUGIN_ID": plugin_id,
        "PYTHONPATH": new_pp,
        "PYTHONSAFEPATH": "1",
    }
    target_py = sys.executable if common.is_in_container() else resolve_target_python(dest_res)
    res = subprocess.run([target_py, str(script_fp), *extra_args], cwd=str(dest_res), env=env, check=False)
    return res.returncode
