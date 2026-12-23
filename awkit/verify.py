#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""按名称显式运行或全量运行业务验证调度器（纯标准库，Level 2 支撑层）。

在 `.awkit/config.json` 中支持可选的 `verify` 声明：
  "verify": {
    "unit": "python -m unittest tests/test_core.py",
    "report": {
      "cmd": "awkit run report-cn check -- --config docs/dev/report_check.json",
      "desc": "技术报告格式自检"
    }
  }

支持通过 `awkit run --verify` 按名称显式运行或全量运行（`--all`）。
"""
from __future__ import annotations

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
    is_in_container,
    read_docker_env,
    read_project_config,
)

VERIFY_NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$")


def list_verify_specs(root: Path, *, config: dict[str, Any] | None = None) -> dict[str, dict[str, Any]]:
    """读取并校验 `.awkit/config.json` 中的可选 `verify` 映射。"""
    cfg = config if config is not None else read_project_config(root, strict=True)
    if not cfg:
        return {}

    raw_verify = cfg.get("verify")
    if raw_verify is None:
        return {}
    if not isinstance(raw_verify, dict):
        raise ValueError(f"{CONFIG_REL} 的 verify 字段必须是对象（{{name: cmd | {{cmd, desc}}}}）")

    specs: dict[str, dict[str, Any]] = {}
    for raw_name, raw_val in raw_verify.items():
        name = str(raw_name).strip()
        if not name or not VERIFY_NAME_RE.match(name):
            raise ValueError(f"{CONFIG_REL} verify 名称非法: {raw_name!r}")
        if isinstance(raw_val, str):
            cmd = raw_val.strip()
            if not cmd:
                raise ValueError(f"{CONFIG_REL} verify.{name} 命令不能为空")
            specs[name] = {"name": name, "cmd": cmd, "desc": ""}
            continue
        if not isinstance(raw_val, dict):
            raise ValueError(f"{CONFIG_REL} verify.{name} 必须是命令字符串或对象")
        cmd = str(raw_val.get("cmd", "")).strip()
        if not cmd:
            raise ValueError(f"{CONFIG_REL} verify.{name}.cmd 不能为空")
        desc = str(raw_val.get("desc", "")).strip()
        specs[name] = {"name": name, "cmd": cmd, "desc": desc}
    return specs


def _build_verify_env(root: Path, in_docker: bool) -> dict[str, str] | None:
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


def _build_exec_plan(root: Path, cmd: str, in_docker: bool) -> tuple[list[str] | str, bool]:
    """返回 (popen_args, use_shell)。"""
    if in_docker and not is_in_container():
        return ["docker", "compose", "-f", COMPOSE_REL, "exec", "-T", "box", "sh", "-lc", cmd], False
    return cmd, True


def run_verify(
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
    """列出或执行 `.awkit/config.json` 中声明的业务验证项。"""
    root_res = root.resolve()
    try:
        specs = list_verify_specs(root_res)
    except ValueError as exc:
        if as_json:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False, indent=2))
        else:
            print(f"[FAIL] {exc}", file=sys.stderr)
        return 1

    if list_only or (not names and not run_all):
        items = list(specs.values())
        if as_json:
            print(json.dumps({"ok": True, "root": str(root_res), "verify": items}, ensure_ascii=False, indent=2))
            return 0
        if not items:
            print(f'当前项目未配置业务验证项（可在 {CONFIG_REL} 添加 "verify": {{"unit": "..."}}）。')
            return 0
        print(f"=== 项目业务验证项 ({len(items)}) ===")
        for item in items:
            desc = f" — {item['desc']}" if item["desc"] else ""
            print(f"  - {item['name']}{desc}")
            print(f"      cmd: {item['cmd']}")
        print("提示：支持 `awkit run --verify <name1,name2>` 或 `awkit run --verify --all`。")
        return 0

    if not specs:
        msg = f"当前项目未在 {CONFIG_REL} 中配置任何 verify 项。"
        if as_json:
            print(json.dumps({"ok": True, "selected": [], "results": [], "message": msg}, ensure_ascii=False, indent=2))
        else:
            print(f"[VERIFY] {msg}")
        return 0

    if in_docker and not is_in_container():
        if not (root_res / COMPOSE_REL).is_file():
            msg = f"指定了 --docker，但项目未启用容器编排（缺少 {COMPOSE_REL}）。"
            if as_json:
                print(json.dumps({"ok": False, "error": msg}, ensure_ascii=False, indent=2))
            else:
                print(f"[FAIL] {msg}", file=sys.stderr)
            return 1
        docker_target = (read_docker_env(root_res).get("DOCKER_TARGET") or "local").strip().lower()
        if docker_target == "remote-ssh":
            msg = (
                "当前项目配置为 DOCKER_TARGET=remote-ssh，无法在本地执行 `docker compose exec`；"
                "请在远程服务器原位执行或使用 `awkit run remote-docker remote_docker -- exec ...`。"
            )
            if as_json:
                print(json.dumps({"ok": False, "error": msg}, ensure_ascii=False, indent=2))
            else:
                print(f"[FAIL] {msg}", file=sys.stderr)
            return 1

    if run_all:
        selected = list(specs.keys())
    else:
        parsed_names: list[str] = []
        for raw in names or []:
            for part in raw.split(","):
                tok = part.strip()
                if tok and tok not in parsed_names:
                    parsed_names.append(tok)
        unknown = [n for n in parsed_names if n not in specs]
        if unknown:
            msg = f"未知验证项: {', '.join(unknown)}（可用: {', '.join(specs)}）"
            if as_json:
                print(json.dumps({"ok": False, "error": msg, "available": list(specs)}, ensure_ascii=False, indent=2))
            else:
                print(f"[FAIL] {msg}", file=sys.stderr)
            return 1
        selected = parsed_names

    verify_env = _build_verify_env(root_res, in_docker)
    results: list[dict[str, Any]] = []
    overall_ok = True
    for name in selected:
        spec = specs[name]
        cmd = spec["cmd"]
        popen_args, use_shell = _build_exec_plan(root_res, cmd, in_docker)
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
            print(f"[VERIFY] 运行 {name}: {cmd}")

        t0 = time.monotonic()
        if as_json:
            proc = subprocess.run(
                popen_args,
                shell=use_shell,
                cwd=str(root_res),
                env=verify_env,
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
                env=verify_env,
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
            print(f"[VERIFY] {name}: {status} ({elapsed:.2f}s)")
        if not ok and fail_fast:
            break

    if as_json:
        print(
            json.dumps(
                {
                    "ok": overall_ok,
                    "root": str(root_res),
                    "selected": selected,
                    "results": results,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        passed = sum(1 for r in results if r["ok"])
        tag = "DRY-RUN" if dry_run else ("PASS" if overall_ok else "FAIL")
        print(f"=== 验证汇总 ({tag}): {passed}/{len(results)} 通过 ===")
    return 0 if overall_ok else 1
