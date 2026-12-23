#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""计算结果轻量溯源工具（纯 Python 标准库，零第三方依赖）。

用法示例：
    awkit run sci-compute provenance -- stamp results/exp1.json --script src/sim.py --param dt=0.01 --inputs data/case.csv
    awkit run sci-compute provenance -- inspect
    awkit run sci-compute provenance -- inspect results/exp1.json --json

亦可在计算脚本中直接导入使用：
    from provenance import record_provenance
    record_provenance("results/exp1.json", {"metric": 0.98}, script=__file__, params={"dt": 0.01})
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from typing import Any


try:
    from awkit.plugin_sdk import (
        configure_stdio as _configure_stdio,
        get_project_root as _sdk_get_root,
        load_plugin_config as _load_plugin_config,
    )
except ImportError:
    def _configure_stdio() -> None:
        for stream in (sys.stdout, sys.stderr):
            reconf = getattr(stream, "reconfigure", None)
            if callable(reconf):
                try:
                    reconf(encoding="utf-8", errors="replace")
                except Exception:
                    pass

    def _sdk_get_root(explicit: str | None = None, *, script_file: str | Path | None = None) -> Path:
        if explicit:
            return Path(explicit).expanduser().resolve()
        env_root = os.environ.get("AWKIT_PROJECT_ROOT", "").strip()
        if env_root and Path(env_root).is_dir():
            return Path(env_root).resolve()
        cur = Path.cwd().resolve()
        for cand in (cur, *cur.parents):
            if (cand / ".awkit").is_dir() or (cand / ".git").exists():
                return cand
        return cur

    def _load_plugin_config() -> dict[str, Any]:
        raw = os.environ.get("AWKIT_PLUGIN_CONFIG_JSON", "").strip()
        if not raw:
            return {}
        try:
            data = json.loads(raw)
            return data if isinstance(data, dict) else {}
        except json.JSONDecodeError:
            return {}


def _find_project_root(explicit: str | None = None) -> Path:
    return _sdk_get_root(explicit, script_file=__file__)


def _now_iso() -> str:
    tz_raw = os.environ.get("KIT_TZ_OFFSET", "").strip()
    if tz_raw:
        try:
            hours = float(tz_raw)
            tz = timezone(timedelta(hours=hours))
            return datetime.now(tz).isoformat(timespec="seconds")
        except ValueError:
            pass
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _rel_posix(root: Path, raw_path: str | Path) -> tuple[str, Path]:
    p = Path(raw_path).expanduser()
    resolved = p.resolve() if p.is_absolute() else (root / p).resolve()
    try:
        rel = resolved.relative_to(root.resolve()).as_posix()
    except ValueError:
        rel = str(raw_path).replace("\\", "/")
    return rel, resolved


def _git_info(root: Path) -> tuple[str | None, bool | None]:
    try:
        rev = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=str(root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            check=False,
        )
        if rev.returncode != 0:
            return None, None
        commit = (rev.stdout or "").strip() or None
        st = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=str(root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            check=False,
        )
        dirty = bool((st.stdout or "").strip()) if st.returncode == 0 else None
        return commit, dirty
    except (OSError, subprocess.SubprocessError):
        return None, None


def _parse_param_value(raw: str) -> Any:
    low = raw.lower()
    if low == "true":
        return True
    if low == "false":
        return False
    if low in ("null", "none"):
        return None
    try:
        return int(raw)
    except ValueError:
        pass
    try:
        return float(raw)
    except ValueError:
        pass
    return raw


def _parse_params(items: list[str] | None) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for item in items or []:
        if "=" not in item:
            raise ValueError(f"参数格式须为 KEY=VALUE，收到: {item!r}")
        k, v = item.split("=", 1)
        key = k.strip()
        if not key:
            raise ValueError(f"参数名不能为空: {item!r}")
        out[key] = _parse_param_value(v.strip())
    return out


def build_meta(
    root: Path,
    *,
    script: str | Path | None = None,
    params: dict[str, Any] | None = None,
    inputs: list[str | Path] | None = None,
    note: str | None = None,
) -> dict[str, Any]:
    """构造写入 JSON 顶层 `_meta` 的溯源字典。"""
    commit, dirty = _git_info(root)
    meta: dict[str, Any] = {
        "generated_at": _now_iso(),
    }
    if script is not None and str(script).strip():
        script_rel, _ = _rel_posix(root, script)
        meta["script"] = script_rel
    if commit is not None:
        meta["git_commit"] = commit
    if dirty is not None:
        meta["git_dirty"] = dirty
    if params:
        meta["params"] = dict(params)
    if inputs:
        in_hashes: dict[str, str] = {}
        for inp in inputs:
            if not str(inp).strip():
                continue
            inp_rel, inp_abs = _rel_posix(root, inp)
            if not inp_abs.is_file():
                raise FileNotFoundError(f"输入文件不存在: {inp}")
            in_hashes[inp_rel] = _sha256_file(inp_abs)
        if in_hashes:
            meta["inputs"] = in_hashes
    if note is not None and note.strip():
        meta["note"] = note.strip()
    return meta


def stamp_file(
    target: str | Path,
    *,
    root: str | Path | None = None,
    script: str | Path | None = None,
    params: dict[str, Any] | None = None,
    inputs: list[str | Path] | None = None,
    note: str | None = None,
) -> dict[str, Any]:
    """为已存在的 JSON 结果文件写入或刷新顶层 `_meta` 溯源信息。"""
    proj_root = _find_project_root(str(root) if root is not None else None)
    _, target_abs = _rel_posix(proj_root, target)
    if not target_abs.is_file():
        raise FileNotFoundError(f"目标结果文件不存在: {target}")
    try:
        payload = json.loads(target_abs.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"目标文件不是合法 JSON: {target} ({exc})") from exc
    if not isinstance(payload, dict):
        raise ValueError(f"仅支持顶层为 JSON 对象（dict）的结果文件: {target}")

    meta = build_meta(proj_root, script=script, params=params, inputs=inputs, note=note)
    payload["_meta"] = meta
    target_abs.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return meta


def record_provenance(
    target: str | Path,
    data: dict[str, Any],
    *,
    script: str | Path | None = None,
    params: dict[str, Any] | None = None,
    inputs: list[str | Path] | None = None,
    note: str | None = None,
    root: str | Path | None = None,
) -> Path:
    """在业务计算脚本中一键落盘结果数据与 `_meta` 溯源块。"""
    if not isinstance(data, dict):
        raise ValueError("data 必须为 dict（JSON 对象）")
    proj_root = _find_project_root(str(root) if root is not None else None)
    _, target_abs = _rel_posix(proj_root, target)
    target_abs.parent.mkdir(parents=True, exist_ok=True)
    meta = build_meta(proj_root, script=script, params=params, inputs=inputs, note=note)
    merged = dict(data)
    merged["_meta"] = meta
    target_abs.write_text(json.dumps(merged, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return target_abs


def inspect_path(
    target: str | Path | None = None,
    *,
    root: str | Path | None = None,
) -> list[dict[str, Any]]:
    """扫描目录或单个 JSON 结果文件，返回溯源状态摘要列表。"""
    proj_root = _find_project_root(str(root) if root is not None else None)
    if target is None:
        scan_path = proj_root / "results"
        if not scan_path.exists():
            return []
    else:
        _, scan_path = _rel_posix(proj_root, target)
        if not scan_path.exists():
            raise FileNotFoundError(f"路径不存在: {target}")

    files: list[Path]
    if scan_path.is_file():
        files = [scan_path]
    else:
        files = sorted(p for p in scan_path.rglob("*.json") if p.is_file())

    head_commit, _ = _git_info(proj_root)
    records: list[dict[str, Any]] = []
    for fp in files:
        rel, _ = _rel_posix(proj_root, fp)
        entry: dict[str, Any] = {
            "file": rel,
            "status": "ok",
            "flags": [],
        }
        try:
            obj = json.loads(fp.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError) as exc:
            entry["status"] = "invalid_json"
            entry["error"] = str(exc)
            records.append(entry)
            continue

        if not isinstance(obj, dict) or not isinstance(obj.get("_meta"), dict):
            entry["status"] = "untracked"
            records.append(entry)
            continue

        meta = obj["_meta"]
        entry["generated_at"] = meta.get("generated_at")
        entry["script"] = meta.get("script")
        entry["git_commit"] = meta.get("git_commit")
        entry["git_dirty"] = meta.get("git_dirty")
        if "params" in meta:
            entry["params"] = meta["params"]
        if "note" in meta:
            entry["note"] = meta["note"]

        flags: list[str] = []
        if meta.get("git_dirty") is True:
            flags.append("dirty_when_generated")
        if head_commit and meta.get("git_commit") and meta.get("git_commit") != head_commit:
            flags.append(f"commit_changed({meta['git_commit']}->{head_commit})")

        script_rel = meta.get("script")
        if isinstance(script_rel, str) and script_rel.strip():
            _, script_abs = _rel_posix(proj_root, script_rel)
            if not script_abs.is_file():
                flags.append("script_missing")
            else:
                try:
                    if script_abs.stat().st_mtime > fp.stat().st_mtime + 2.0:
                        flags.append("script_newer")
                except OSError:
                    pass

        inputs_map = meta.get("inputs")
        if isinstance(inputs_map, dict):
            for inp_rel, expected_sha in inputs_map.items():
                _, inp_abs = _rel_posix(proj_root, inp_rel)
                if not inp_abs.is_file():
                    flags.append(f"input_missing:{inp_rel}")
                elif isinstance(expected_sha, str) and expected_sha:
                    try:
                        actual_sha = _sha256_file(inp_abs)
                        if actual_sha != expected_sha:
                            flags.append(f"input_changed:{inp_rel}")
                    except OSError:
                        flags.append(f"input_unreadable:{inp_rel}")

        entry["flags"] = flags
        if any(f.startswith(("input_changed:", "input_missing:", "script_missing", "script_newer")) for f in flags):
            entry["status"] = "stale"
        elif any(f.startswith("commit_changed(") for f in flags):
            entry["status"] = "old_commit"
        elif flags:
            entry["status"] = "warn"
        records.append(entry)

    return records


    _stdout_reconf = None  # plugin_sdk / fallback handles stdio


def _cmd_stamp(args: argparse.Namespace) -> int:
    try:
        pcfg = _load_plugin_config()
        eff_note = args.note
        if eff_note is None:
            cfg_note = pcfg.get("default_note")
            if isinstance(cfg_note, str) and cfg_note.strip():
                eff_note = cfg_note.strip()
        params = _parse_params(args.param)
        meta = stamp_file(
            args.target,
            root=args.dest,
            script=args.script,
            params=params or None,
            inputs=args.inputs,
            note=eff_note,
        )
    except (FileNotFoundError, ValueError, OSError) as exc:
        if args.json:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False, indent=2))
        else:
            print(f"[ERR] {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps({"ok": True, "target": args.target, "_meta": meta}, ensure_ascii=False, indent=2))
        return 0

    parts = [f"time={meta['generated_at']}"]
    if meta.get("script"):
        parts.append(f"script={meta['script']}")
    if meta.get("git_commit"):
        dirty_tag = "*" if meta.get("git_dirty") else ""
        parts.append(f"git={meta['git_commit']}{dirty_tag}")
    if meta.get("inputs"):
        parts.append(f"inputs={len(meta['inputs'])}")
    print(f"[OK] 已写入溯源 _meta -> {args.target} ({', '.join(parts)})")
    return 0


def _cmd_inspect(args: argparse.Namespace) -> int:
    try:
        records = inspect_path(args.target, root=args.dest)
    except (FileNotFoundError, OSError) as exc:
        print(f"[ERR] {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(records, ensure_ascii=False, indent=2))
        return 0

    if not records:
        loc = args.target or "results/"
        print(f"[INFO] 未在 {loc} 找到任何 JSON 结果文件。")
        return 0

    print(f"=== 计算结果溯源核查 ({len(records)} 项) ===")
    for rec in records:
        st = rec["status"]
        rel = rec["file"]
        if st == "untracked":
            print(f"  - [{st}] {rel}（未记录 _meta，可运行 `awkit run sci-compute provenance -- stamp {rel}` 打标）")
            continue
        if st == "invalid_json":
            print(f"  - [{st}] {rel}（JSON 解析失败: {rec.get('error', '')}）")
            continue
        meta_bits: list[str] = []
        if rec.get("generated_at"):
            meta_bits.append(str(rec["generated_at"]))
        if rec.get("script"):
            meta_bits.append(f"script={rec['script']}")
        if rec.get("git_commit"):
            dirty_tag = "*" if rec.get("git_dirty") else ""
            meta_bits.append(f"git={rec['git_commit']}{dirty_tag}")
        flag_str = f" | 提示: {', '.join(rec['flags'])}" if rec.get("flags") else ""
        print(f"  - [{st}] {rel} ({', '.join(meta_bits)}){flag_str}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="provenance",
        description="计算结果轻量溯源工具（在 JSON 顶层写入/核查 _meta）",
    )
    sub = parser.add_subparsers(dest="subcmd", required=True)

    p_stamp = sub.add_parser("stamp", help="为已有 JSON 结果文件写入/刷新 _meta 溯源信息")
    p_stamp.add_argument("target", help="目标 JSON 文件路径（如 results/exp1.json）")
    p_stamp.add_argument("--script", default=None, help="生成该结果的脚本路径（如 src/sim.py）")
    p_stamp.add_argument("--param", action="append", default=[], help="记录关键参数（KEY=VALUE，可重复传入）")
    p_stamp.add_argument("--inputs", nargs="*", default=[], help="记录依赖输入文件路径并计算 SHA-256")
    p_stamp.add_argument("--note", default=None, help="可选说明备注")
    p_stamp.add_argument("--dest", default=None, help="项目根目录（默认自动向上定位）")
    p_stamp.add_argument("--json", action="store_true", help="以 JSON 格式输出")
    p_stamp.set_defaults(func=_cmd_stamp)

    p_insp = sub.add_parser("inspect", help="核查 results/ 或指定 JSON 文件的溯源状态")
    p_insp.add_argument("target", nargs="?", default=None, help="目标目录或单个 JSON 文件（默认 results/）")
    p_insp.add_argument("--dest", default=None, help="项目根目录（默认自动向上定位）")
    p_insp.add_argument("--json", action="store_true", help="以 JSON 格式输出")
    p_insp.set_defaults(func=_cmd_inspect)

    return parser


def main(argv: list[str] | None = None) -> int:
    _configure_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
