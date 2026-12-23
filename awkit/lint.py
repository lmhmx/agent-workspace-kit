#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""通用模块化项目只读质检（lint）调度器（纯标准库，Level 3 领域编排层）。

核心不变量：
- 始终加载内置 `awkit/lint_checks/check_governance.py`（名称 `governance` 为系统保留，禁止覆盖）；
- 自动发现活跃内置/本地插件的 `checks/check_*.py`（支持单文件覆写），并通过 `_plugin_import_scope`
  在 `run(ctx)` 期间隔离各插件同目录辅助模块，防止跨插件同名模块串扰；
- 全程保持纯只读，不修改业务文件或清单。
"""
from __future__ import annotations

import argparse
import contextlib
import importlib.util
import io
import json
import re
import sys
from pathlib import Path
from typing import Any

from .common import (
    CONFIG_REL,
    PROJECT_PLUGINS_REL,
    configure_stdio,
    read_project_config,
    resolve_default_dest,
    validate_project_config,
)
from .lint_checks import LintContext, resolve_path
from .plugin_schema import check_plugin_conflicts, discover_active_plugins, resolve_plugin_file

BUILTIN_CHECKS_DIR = Path(__file__).resolve().parent / "lint_checks"


def _load_check_file(
    fp: Path,
    mod_name: str,
    source_label: str,
    modules: dict[str, Any],
    load_errors: dict[str, str],
    name_sources: dict[str, str],
    check_plugins: dict[str, str],
    plugin_id: str | None = None,
) -> None:
    fallback_name = fp.stem.removeprefix("check_")
    spec = importlib.util.spec_from_file_location(mod_name, fp)
    if spec is None or spec.loader is None:
        load_errors[fallback_name] = f"无法创建模块加载器: {source_label}"
        return
    mod = importlib.util.module_from_spec(spec)
    prev_mod = sys.modules.get(mod_name)
    sys.modules[mod_name] = mod
    try:
        spec.loader.exec_module(mod)
    except Exception as exc:
        if prev_mod is None:
            sys.modules.pop(mod_name, None)
        else:
            sys.modules[mod_name] = prev_mod
        load_errors[fallback_name] = f"{type(exc).__name__}: {exc}"
        return
    check_name = getattr(mod, "NAME", fallback_name)
    if check_name == "governance" and (plugin_id is not None or fp.name != "check_governance.py"):
        load_errors[fp.stem] = f"插件名 'governance' 为系统保留模块，禁止覆盖 ({source_label})"
        return
    if check_name in modules:
        load_errors[f"{plugin_id}:{fp.stem}" if plugin_id else fp.stem] = (
            f"插件名 {check_name!r} 与 {name_sources[check_name]} 冲突 ({source_label})"
        )
        return
    if hasattr(mod, "run"):
        modules[check_name] = mod
        name_sources[check_name] = source_label
        if plugin_id is not None:
            check_plugins[check_name] = plugin_id


@contextlib.contextmanager
def _plugin_import_scope(search_dirs: list[Path], local_cache: dict[str, Any]):
    """隔离单个插件的同目录/scripts 搜索路径与本地辅助模块缓存，保证高优先级目录（如覆写目录）始终在前。"""
    resolved_roots = [d.resolve() for d in search_dirs if d.is_dir()]
    root_strs = [str(d) for d in resolved_roots]
    root_str_set = set(root_strs)
    orig_sys_path = list(sys.path)
    sys.path[:] = root_strs + [p for p in orig_sys_path if p not in root_str_set]

    saved_conflicts: dict[str, Any] = {}
    for mname, mobj in local_cache.items():
        if mname in sys.modules and sys.modules[mname] is not mobj:
            saved_conflicts[mname] = sys.modules[mname]
        sys.modules[mname] = mobj

    before_keys = set(sys.modules.keys())
    try:
        yield
    finally:
        sys.path[:] = orig_sys_path
        for mname in list(sys.modules.keys()):
            if mname.startswith(("awkit.", "kit_plugin_")) or mname in ("awkit", "lint_checks"):
                continue
            mobj = sys.modules.get(mname)
            mfile = getattr(mobj, "__file__", None) if mobj is not None else None
            if isinstance(mfile, str) and mfile:
                try:
                    mfp = Path(mfile).resolve()
                except OSError:
                    mfp = None
                if mfp is not None and any(mfp == r or r in mfp.parents for r in resolved_roots):
                    if mname not in before_keys or mname in local_cache:
                        local_cache[mname] = mobj
                        sys.modules.pop(mname, None)
        for mname, orig_mod in saved_conflicts.items():
            sys.modules[mname] = orig_mod


def discover_checks(
    checks_dir: Path,
    root: Path | None = None,
    plugins: dict[str, tuple[Path, dict[str, Any], str]] | None = None,
) -> tuple[dict[str, Any], dict[str, str], dict[str, str]]:
    modules: dict[str, Any] = {}
    load_errors: dict[str, str] = {}
    name_sources: dict[str, str] = {}
    check_plugins: dict[str, str] = {}

    if checks_dir.is_dir():
        for fp in sorted(checks_dir.glob("check_*.py")):
            _load_check_file(
                fp=fp,
                mod_name=f"awkit.lint_checks.{fp.stem}",
                source_label=fp.name,
                modules=modules,
                load_errors=load_errors,
                name_sources=name_sources,
                check_plugins=check_plugins,
                plugin_id=None,
            )

    for pid, (pdir, pdata, source) in sorted((plugins or {}).items()):
        checks_cfg = (pdata.get("contributions") or {}).get("checks") or {}
        rel_dir = checks_cfg.get("dir")
        if not isinstance(rel_dir, str) or not rel_dir.strip():
            continue
        norm_rel_dir = rel_dir.strip().replace("\\", "/")
        p_checks_dir = (pdir / Path(*norm_rel_dir.split("/"))).resolve()
        ov_checks_dir = ((root / PROJECT_PLUGINS_REL / pid / Path(*norm_rel_dir.split("/"))).resolve() if root is not None else None)
        if not p_checks_dir.is_dir() and not (ov_checks_dir is not None and ov_checks_dir.is_dir()):
            continue
        p_scripts_dir = (pdir / "scripts").resolve()
        ov_scripts_dir = ((root / PROJECT_PLUGINS_REL / pid / "scripts").resolve() if root is not None else None)
        safe_pid = re.sub(r"[^A-Za-z0-9_]", "_", pid)
        # 高优先级目录排在前面：ov_checks -> ov_scripts -> plugin_checks -> plugin_scripts
        scope_dirs = [d for d in (ov_checks_dir, ov_scripts_dir, p_checks_dir, p_scripts_dir) if d is not None and d.is_dir()]
        plugin_mod_cache: dict[str, Any] = {}
        before_check_names = set(modules.keys())
        with _plugin_import_scope(scope_dirs, plugin_mod_cache):
            seen_files: set[str] = set()
            if p_checks_dir.is_dir():
                for fp in sorted(p_checks_dir.glob("check_*.py")):
                    seen_files.add(fp.name)
                    eff_fp = (
                        resolve_plugin_file(root, pid, pdir, f"{norm_rel_dir}/{fp.name}")
                        if root is not None
                        else fp
                    ) or fp
                    eff_src = f"override:{pid}/{norm_rel_dir}/{fp.name}" if eff_fp != fp else f"{source}:{pid}/{rel_dir}/{fp.name}"
                    _load_check_file(
                        fp=eff_fp,
                        mod_name=f"kit_plugin_{safe_pid}_{fp.stem}",
                        source_label=eff_src,
                        modules=modules,
                        load_errors=load_errors,
                        name_sources=name_sources,
                        check_plugins=check_plugins,
                        plugin_id=pid,
                    )
            if ov_checks_dir is not None and ov_checks_dir.is_dir():
                for fp in sorted(ov_checks_dir.glob("check_*.py")):
                    if fp.name in seen_files:
                        continue
                    _load_check_file(
                        fp=fp,
                        mod_name=f"kit_plugin_{safe_pid}_{fp.stem}",
                        source_label=f"override:{pid}/{norm_rel_dir}/{fp.name}",
                        modules=modules,
                        load_errors=load_errors,
                        name_sources=name_sources,
                        check_plugins=check_plugins,
                        plugin_id=pid,
                    )
        for added_name in set(modules.keys()) - before_check_names:
            setattr(modules[added_name], "_awkit_import_scope", (scope_dirs, plugin_mod_cache))

    return modules, load_errors, check_plugins


_configure_stdio = configure_stdio


def load_config(config_path: Path) -> dict[str, Any]:
    if not config_path.is_file():
        return {"enabled": ["governance"], "disabled": [], "targets": {}, "options": {}, "enabled_plugins": []}
    data = json.loads(config_path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError(f"{config_path.name} 根节点必须是 JSON 对象")
    return data


def _cli_triggered(mod: Any, args: argparse.Namespace) -> bool:
    triggers = getattr(mod, "CLI_TRIGGERS", ())
    for attr in triggers:
        val = getattr(args, attr, None)
        if val:
            return True
    return False


def main(argv: list[str] | None = None, *, configure_io: bool = True) -> int:
    if configure_io:
        _configure_stdio()
    fast_ap = argparse.ArgumentParser(add_help=False)
    fast_ap.add_argument("--dest", type=Path, default=None)
    fast_ap.add_argument("--agents", type=Path, default=None)
    fast_ap.add_argument("--config", type=Path, default=None)
    fast_args, _ = fast_ap.parse_known_args(argv)

    root = resolve_default_dest(fast_args.dest)
    agents_path = resolve_path(root, fast_args.agents) if fast_args.agents is not None else (root / "AGENTS.md")
    cfg_path = resolve_path(root, fast_args.config) if fast_args.config is not None else (root / CONFIG_REL)

    raw_config: dict[str, Any] = {}
    cfg_load_err: str | None = None
    cfg_schema_warnings: list[str] = []
    try:
        raw_config = load_config(cfg_path) if fast_args.config is not None else (read_project_config(root, strict=True) or load_config(cfg_path))
        cfg_errs, cfg_schema_warnings = validate_project_config(raw_config)
        if cfg_errs:
            cfg_load_err = "; ".join(cfg_errs)
    except Exception as exc:
        cfg_load_err = f"质检配置文件加载失败 ({cfg_path}): {exc}"

    if cfg_load_err is None:
        valid_plugins, plugin_errors = discover_active_plugins(root, config=raw_config)
        conflict_errs = check_plugin_conflicts(
            [(pid, pdir, pdata) for pid, (pdir, pdata, _) in sorted(valid_plugins.items())],
            root=root,
        )
        if conflict_errs:
            plugin_errors["_conflicts"] = conflict_errs
    else:
        valid_plugins, plugin_errors = discover_active_plugins(root, config={})

    checks, load_errors, check_plugins = discover_checks(BUILTIN_CHECKS_DIR, root=root, plugins=valid_plugins)

    ap = argparse.ArgumentParser(prog="awkit lint", description=__doc__)
    ap.add_argument("--dest", type=Path, default=None, help="目标项目根目录（默认自动向上定位 .awkit 项目根或当前目录）")
    ap.add_argument("--config", type=Path, default=None, help="质检配置文件路径（默认 <dest>/.awkit/config.json）")
    ap.add_argument("--list", action="store_true", help="列出已安装的检查模块及启用状态")
    ap.add_argument("--only", action="append", default=[], help="仅运行指定模块（可重复或逗号分隔）")
    ap.add_argument("--skip", action="append", default=[], help="跳过指定模块（可重复或逗号分隔）")
    ap.add_argument("--agents", type=Path, default=None, help="AGENTS.md 路径")
    ap.add_argument("--json", action="store_true", help="以结构化 JSON 输出检查结果")

    for name in list(checks.keys()):
        mod = checks[name]
        reg = getattr(mod, "register_args", None)
        if callable(reg):
            try:
                reg(ap)
            except (argparse.ArgumentError, ValueError, TypeError) as exc:
                load_errors[name] = f"CLI 参数注册冲突 ({type(exc).__name__}): {exc}"
                checks.pop(name, None)

    args = ap.parse_args(argv)
    if cfg_load_err is not None:
        if args.json:
            print(json.dumps({"ok": False, "error": cfg_load_err, "checks": [], "executed": [], "skipped": [], "issues": [cfg_load_err], "warnings": [], "logs": []}, ensure_ascii=False))
        else:
            print(f"[FAIL] {cfg_load_err}", file=sys.stderr)
        return 1

    disabled_set = {x for x in (raw_config.get("disabled") or []) if isinstance(x, str)}
    plugin_default_options: dict[str, dict[str, Any]] = {}
    plugin_enabled: list[str] = []
    plugin_on_demand: set[str] = set()
    for pid, (_, pdata, _) in sorted(valid_plugins.items()):
        checks_cfg = (pdata.get("contributions") or {}).get("checks") or {}
        d_opts = checks_cfg.get("default_options") or {}
        if isinstance(d_opts, dict) and d_opts:
            plugin_default_options[pid] = dict(d_opts)
        if pid in disabled_set:
            continue
        for cname in checks_cfg.get("enable") or []:
            if cname not in plugin_enabled:
                plugin_enabled.append(cname)
        for cname in checks_cfg.get("on_demand") or []:
            plugin_on_demand.add(cname)
    config = dict(raw_config)
    config["options"] = dict(raw_config.get("options") or {})

    def _is_disabled(check_name: str) -> bool:
        pid = check_plugins.get(check_name)
        return check_name in disabled_set or (pid is not None and pid in disabled_set)

    enabled_cfg: list[str] = []
    for cname in list(config.get("enabled", ["governance"])) + plugin_enabled:
        if cname not in enabled_cfg and not _is_disabled(cname):
            enabled_cfg.append(cname)

    def _check_mode(check_name: str) -> str:
        if _is_disabled(check_name):
            return "disabled"
        if check_name in enabled_cfg:
            return "enabled"
        if check_name in plugin_on_demand:
            return "on_demand"
        return "disabled"

    if args.list:
        if args.json:
            payload: dict[str, Any] = {
                "ok": not plugin_errors,
                "checks": [
                    {
                        "name": name,
                        "enabled": name in enabled_cfg,
                        "mode": _check_mode(name),
                        "plugin": check_plugins.get(name),
                        "description": getattr(mod, "DESCRIPTION", ""),
                    }
                    for name, mod in checks.items()
                ],
                "load_errors": load_errors,
                "plugin_errors": plugin_errors,
            }
            if plugin_errors:
                payload["error"] = "; ".join(f"{k}: {'; '.join(v)}" for k, v in sorted(plugin_errors.items()))
            print(json.dumps(payload, ensure_ascii=False, indent=2))
            return 1 if plugin_errors else 0
        print("=== 已安装质检模块 ===")
        for name, mod in checks.items():
            state = _check_mode(name)
            pid = check_plugins.get(name)
            src_tag = f" (plugin:{pid})" if pid else ""
            desc = getattr(mod, "DESCRIPTION", "")
            print(f"  - {name} [{state}]{src_tag}: {desc}")
        for name, err in sorted(load_errors.items()):
            state = _check_mode(name)
            print(f"  - {name} [{state}, load_error]: {err}")
        for pname, perrs in sorted(plugin_errors.items()):
            print(f"  [WARN] 插件 {pname} 校验失败: {'; '.join(perrs)}", file=sys.stderr)
        return 1 if plugin_errors else 0

    only_set = {x.strip() for item in args.only for x in item.split(",") if x.strip()}
    skip_set = {x.strip() for item in args.skip for x in item.split(",") if x.strip()}

    if only_set:
        bad_loads = {n: load_errors[n] for n in sorted(only_set) if n in load_errors}
        if bad_loads:
            msg = f"质检模块加载失败: {bad_loads}"
            if args.json:
                print(json.dumps({"ok": False, "error": msg, "checks": [], "executed": [], "skipped": [], "issues": [msg], "warnings": [], "logs": []}, ensure_ascii=False))
            else:
                print(f"[FAIL] {msg}", file=sys.stderr)
            return 1
        unknown = sorted(only_set - set(checks))
        if unknown:
            msg = f"--only 包含未安装模块: {unknown}"
            if args.json:
                print(json.dumps({"ok": False, "error": msg, "checks": [], "executed": [], "skipped": [], "issues": [msg], "warnings": [], "logs": []}, ensure_ascii=False))
            else:
                print(f"[FAIL] {msg}", file=sys.stderr)
            return 1
        to_run = [name for name in checks if name in only_set and name not in skip_set]
    else:
        bad_enabled = {n: load_errors[n] for n in enabled_cfg if n in load_errors and n not in skip_set}
        if bad_enabled:
            msg = f"已启用质检模块加载失败: {bad_enabled}"
            if args.json:
                print(json.dumps({"ok": False, "error": msg, "checks": [], "executed": [], "skipped": [], "issues": [msg], "warnings": [], "logs": []}, ensure_ascii=False))
            else:
                print(f"[FAIL] {msg}", file=sys.stderr)
            return 1
        missing_cfg = sorted(set(enabled_cfg) - set(checks) - set(load_errors))
        if missing_cfg:
            msg = f"已启用质检清单包含未安装模块: {missing_cfg}"
            if args.json:
                print(json.dumps({"ok": False, "error": msg, "checks": [], "executed": [], "skipped": [], "issues": [msg], "warnings": [], "logs": []}, ensure_ascii=False))
            else:
                print(f"[FAIL] {msg}", file=sys.stderr)
            return 1
        to_run = [name for name in enabled_cfg if name in checks and name not in skip_set]
        targets_cfg = config.get("targets") or {}
        for name, mod in checks.items():
            if name in to_run or name in skip_set:
                continue
            if _cli_triggered(mod, args):
                to_run.append(name)
            elif not _is_disabled(name) and isinstance(targets_cfg, dict) and targets_cfg.get(name):
                to_run.append(name)

    ctx = LintContext(
        root=root,
        config=config,
        args=args,
        agents_path=agents_path,
        check_plugins=check_plugins,
        plugin_default_options=plugin_default_options,
    )

    all_issues: list[str] = [
        f"插件 {pname} 校验失败: {'; '.join(perrs)}"
        for pname, perrs in sorted(plugin_errors.items())
        if pname != "_config"
    ]
    all_warnings: list[str] = list(cfg_schema_warnings)
    captured_logs: list[str] = []

    for name in to_run:
        mod_obj = checks[name]
        imp_scope = getattr(mod_obj, "_awkit_import_scope", None)
        scope_cm = _plugin_import_scope(imp_scope[0], imp_scope[1]) if imp_scope is not None else contextlib.nullcontext()
        if args.json:
            buf = io.StringIO()
            try:
                with contextlib.redirect_stdout(buf), scope_cm:
                    iss, warn = mod_obj.run(ctx)
            except Exception as exc:
                iss = [f"[{name}] 检查模块运行异常 ({type(exc).__name__}): {exc}"]
                warn = []
            out_txt = buf.getvalue().strip()
            if out_txt:
                captured_logs.extend(out_txt.splitlines())
        else:
            try:
                with scope_cm:
                    iss, warn = mod_obj.run(ctx)
            except Exception as exc:
                iss = [f"[{name}] 检查模块运行异常 ({type(exc).__name__}): {exc}"]
                warn = []
        all_issues.extend(iss)
        all_warnings.extend(warn)

    skipped_names = {item["check"] for item in ctx.skipped}
    executed = [name for name in to_run if name not in skipped_names]
    if not to_run or not executed:
        all_issues.append("未实际执行任何质检模块（请检查 enabled 配置、targets 或传入按需检查参数）")

    if args.json:
        out_payload: dict[str, Any] = {
            "ok": not all_issues,
            "checks": to_run,
            "executed": executed,
            "skipped": ctx.skipped,
            "issues": all_issues,
            "warnings": all_warnings,
            "logs": captured_logs,
        }
        if all_issues:
            out_payload["error"] = "; ".join(all_issues)
        print(json.dumps(out_payload, ensure_ascii=False, indent=2))
        return 1 if all_issues else 0

    if all_warnings:
        print("\n[WARN] 提示性核查项（不阻断门禁）:")
        for item in all_warnings:
            print("  -", item)

    if all_issues:
        print("\n[FAIL] 发现以下问题:")
        for item in all_issues:
            print("  -", item)
        return 1

    print(f"\n[OK] 全部已执行体检项通过（执行={len(executed)}, 跳过={len(ctx.skipped)}）。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
