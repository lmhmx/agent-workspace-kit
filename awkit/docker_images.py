#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Docker 共享基础镜像声明式注册、拓扑排序与构建管理（纯标准库）。"""
from __future__ import annotations

import base64
import csv
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from . import common, plugin_schema, plugin_sync
from .common import (
    COMPOSE_REL,
    DEVCONTAINER_REL,
    DOCKER_BASE_DIR,
    DOCKER_ENV_REL,
    DOCKER_PROJECT_TEMPLATE_DIR,
    LEFTOVER_RE,
    NAME_RE,
    detect_host_fonts_dir,
    detect_host_uid_gid,
    is_in_container,
    read_docker_env,
    write_devcontainer_file,
    write_docker_env,
)


@dataclass(frozen=True)
class BaseImageSpec:
    name: str
    image: str
    base_from: str | None
    dockerfile: Path
    context: Path
    source: str
    override_context: Path | None = None


def collect_base_images_checked(dest: Path | None = None) -> tuple[dict[str, BaseImageSpec], dict[str, list[str]]]:
    """收集全部共享基础镜像并校验本地插件（fail-closed 返回错误映射）。"""
    default_base_img = common.parse_base_image()
    registry: dict[str, BaseImageSpec] = {
        "base": BaseImageSpec(
            name="base",
            image=default_base_img,
            base_from=None,
            dockerfile=DOCKER_BASE_DIR / "Dockerfile.base",
            context=DOCKER_BASE_DIR,
            source="builtin",
        )
    }
    plugin_errors: dict[str, list[str]] = {}

    def _scan_dir(pdir: Path, source_label: str) -> None:
        pj = pdir / "plugin.json"
        if not pj.is_file():
            return
        if source_label == "local":
            pdata, perrs = plugin_schema.validate_plugin_dir(pdir)
            if perrs or pdata is None:
                plugin_errors[pdir.name] = perrs or ["plugin.json 校验失败"]
                return
        else:
            try:
                pdata = json.loads(pj.read_text(encoding="utf-8-sig"))
            except (OSError, json.JSONDecodeError):
                return
            if not isinstance(pdata, dict):
                return
        pid = str(pdata.get("id") or pdir.name).strip()
        docker_cfg = (pdata.get("contributions") or {}).get("docker") or {}
        if not isinstance(docker_cfg, dict):
            return
        df_rel = docker_cfg.get("base_dockerfile")
        bimg = docker_cfg.get("base_image")
        if not isinstance(df_rel, str) or not df_rel.strip() or not isinstance(bimg, str) or not bimg.strip():
            return
        df_path, df_err = plugin_schema.resolve_within_dir(pdir, df_rel, "contributions.docker.base_dockerfile")
        if df_err or df_path is None:
            return
        eff_df = (
            plugin_schema.resolve_plugin_file(dest, pid, pdir, df_rel)
            if dest is not None
            else df_path
        ) or df_path
        if not eff_df.is_file():
            return
        ctx_rel = docker_cfg.get("base_context")
        ov_ctx_dir: Path | None = None
        if isinstance(ctx_rel, str) and ctx_rel.strip():
            ctx_path, ctx_err = plugin_schema.resolve_within_dir(pdir, ctx_rel, "contributions.docker.base_context")
            ctx_dir = ctx_path if (not ctx_err and ctx_path is not None and ctx_path.is_dir()) else df_path.parent
            if dest is not None:
                ov_cand = dest / common.PROJECT_PLUGINS_REL / pid / Path(*ctx_rel.strip().replace("\\", "/").split("/"))
                if ov_cand.is_dir() and any(p.is_file() for p in ov_cand.rglob("*")):
                    ov_ctx_dir = ov_cand.resolve()
        else:
            ctx_dir = df_path.parent
            if dest is not None and eff_df != df_path:
                ov_ctx_dir = eff_df.parent
        eff_source = "override" if (eff_df != df_path or ov_ctx_dir is not None) else source_label
        raw_from = docker_cfg.get("base_from")
        base_from = raw_from.strip() if isinstance(raw_from, str) and raw_from.strip() else "base"
        registry[pid] = BaseImageSpec(
            name=pid,
            image=bimg.strip(),
            base_from=base_from,
            dockerfile=eff_df,
            context=ctx_dir,
            source=eff_source,
            override_context=ov_ctx_dir,
        )

    if common.PLUGINS_DIR.is_dir():
        for entry in sorted(common.PLUGINS_DIR.iterdir(), key=lambda p: p.name):
            if entry.is_dir() and not entry.name.startswith("."):
                _scan_dir(entry, "builtin")

    if dest is not None:
        local_dir = dest / common.PROJECT_PLUGINS_REL
        if local_dir.is_dir():
            for entry in sorted(local_dir.iterdir(), key=lambda p: p.name):
                if entry.is_dir() and not entry.name.startswith("."):
                    _scan_dir(entry, "local")

    return registry, plugin_errors


def collect_base_images(dest: Path | None = None) -> dict[str, BaseImageSpec]:
    """收集全部共享基础镜像：内置 base + 所有声明了 base_dockerfile 的内置/自定义插件。"""
    registry, _ = collect_base_images_checked(dest)
    return registry


def resolve_build_order(registry: dict[str, BaseImageSpec], target_names: list[str]) -> list[BaseImageSpec]:
    """按 base_from 依赖做拓扑排序，检测未知镜像或循环依赖。"""
    ordered: list[BaseImageSpec] = []
    visited: dict[str, int] = {}  # 0=unvisited, 1=visiting, 2=done

    def _visit(name: str) -> None:
        state = visited.get(name, 0)
        if state == 2:
            return
        if state == 1:
            raise ValueError(f"检测到基础镜像循环依赖: {name}")
        if name not in registry:
            raise ValueError(f"未知基础镜像 {name!r}（可用: {', '.join(sorted(registry))}）")
        visited[name] = 1
        spec = registry[name]
        if spec.base_from:
            _visit(spec.base_from)
        visited[name] = 2
        ordered.append(spec)

    for t in target_names:
        _visit(t)
    return ordered


def required_images_for_project(dest: Path, registry: dict[str, BaseImageSpec]) -> list[BaseImageSpec]:
    """返回项目当前启用插件所需的基础镜像构建链（默认仅 ['base']）。"""
    active, plugin_errs = plugin_schema.discover_active_plugins(dest, common.PLUGINS_DIR)
    if plugin_errs:
        msgs = [f"{k}: {'; '.join(v)}" for k, v in sorted(plugin_errs.items())]
        raise ValueError("项目插件校验失败: " + "; ".join(msgs))
    target_names: list[str] = ["base"]
    for pid, (_, pdata, _) in sorted(active.items()):
        bimg = ((pdata.get("contributions") or {}).get("docker") or {}).get("base_image")
        if isinstance(bimg, str) and bimg.strip():
            if pid in registry:
                target_names.append(pid)
            else:
                for spec in registry.values():
                    if spec.image == bimg.strip():
                        target_names.append(spec.name)
                        break
    return resolve_build_order(registry, target_names)


def docker_image_exists(image: str) -> bool | None:
    """检查本机 Docker 镜像是否存在；无 docker CLI 或不可连接时返回 None。"""
    if is_in_container():
        return None
    docker_bin = shutil.which("docker")
    if not docker_bin:
        return None
    try:
        res = subprocess.run(
            [docker_bin, "image", "inspect", image],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=3,
            check=False,
        )
        return res.returncode == 0
    except Exception:
        return None


def docker_image_awkit_version(image: str) -> str | None:
    """读取本机基础镜像 LABEL awkit.version（不存在、未标注或不可连接时返回 None）。"""
    if is_in_container():
        return None
    docker_bin = shutil.which("docker")
    if not docker_bin:
        return None
    try:
        res = subprocess.run(
            [docker_bin, "image", "inspect", "-f", '{{index .Config.Labels "awkit.version"}}', image],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=3,
            check=False,
        )
    except Exception:
        return None
    if res.returncode != 0:
        return None
    val = res.stdout.strip()
    if not val or val in ("unknown", "<no value>"):
        return None
    return val


def _resolve_build_args(
    dest: Path | None,
    apt_mirror: str | None,
    pip_index_url: str | None,
) -> dict[str, str]:
    env_vals = read_docker_env(dest) if (dest is not None and (dest / ".docker").is_dir()) else {}
    args: dict[str, str] = {}
    if apt_mirror is not None:
        args["APT_MIRROR"] = apt_mirror
    elif "APT_MIRROR" in env_vals:
        args["APT_MIRROR"] = env_vals["APT_MIRROR"]
    if pip_index_url is not None:
        args["PIP_INDEX_URL"] = pip_index_url
    elif "PIP_INDEX_URL" in env_vals:
        args["PIP_INDEX_URL"] = env_vals["PIP_INDEX_URL"]
    return args


def build_image_command(
    spec: BaseImageSpec,
    *,
    registry: dict[str, BaseImageSpec] | None = None,
    build_args: dict[str, str] | None = None,
    no_cache: bool = False,
    awkit_version: str | None = None,
) -> list[str]:
    cmd = ["docker", "build", "-f", str(spec.dockerfile), "-t", spec.image]
    if no_cache:
        cmd.append("--no-cache")
    for k, v in (build_args or {}).items():
        cmd.extend(["--build-arg", f"{k}={v}"])
    if spec.name == "base":
        ver = awkit_version or common.parse_kit_version()
        cmd.extend(["--build-arg", f"AWKIT_VERSION={ver}"])
    if spec.base_from:
        parent_img = ""
        if registry and spec.base_from in registry:
            parent_img = registry[spec.base_from].image
        elif spec.base_from == "base":
            parent_img = common.parse_base_image()
        if parent_img:
            cmd.extend(["--build-arg", f"BASE_IMAGE={parent_img}"])
    cmd.append(str(spec.context))
    return cmd


def build_local_awkit_wheel(dest_dir: Path) -> Path:
    """用纯标准库将当前宿主机 awkit（含 _bundled/template 与 _bundled/plugins）打包为本地 wheel。"""
    ver = common.parse_kit_version()
    dest_dir.mkdir(parents=True, exist_ok=True)
    dist_name = "agent_workspace_kit"
    whl_path = dest_dir / f"{dist_name}-{ver}-py3-none-any.whl"
    dist_info = f"{dist_name}-{ver}.dist-info"

    pkg_dir = Path(__file__).resolve().parent
    records: list[tuple[str, str, int]] = []

    def _skip_rel(parts: tuple[str, ...]) -> bool:
        if "__pycache__" in parts:
            return True
        if parts and parts[-1].endswith((".pyc", ".pyo")):
            return True
        return False

    def _collect_tree(src_root: Path, arc_prefix: str, *, skip_top: set[str] | None = None) -> list[tuple[str, Path]]:
        items: list[tuple[str, Path]] = []
        if not src_root.is_dir():
            return items
        for fp in sorted(src_root.rglob("*"), key=lambda p: p.relative_to(src_root).as_posix()):
            if not fp.is_file():
                continue
            rel = fp.relative_to(src_root)
            if _skip_rel(rel.parts):
                continue
            if skip_top and rel.parts and rel.parts[0] in skip_top:
                continue
            if rel.parts[:2] == ("docker_base", "_awkit_dist") and fp.suffix.lower() == ".whl":
                continue
            if rel.parts[:3] == ("docker_base", "project_template", ".env"):
                continue
            items.append((f"{arc_prefix}/{rel.as_posix()}", fp))
        return items

    file_entries: list[tuple[str, Path]] = []
    file_entries.extend(_collect_tree(pkg_dir, "awkit", skip_top={"_bundled"}))
    file_entries.extend(_collect_tree(common.TEMPLATE_DIR, "awkit/_bundled/template"))
    file_entries.extend(_collect_tree(common.PLUGINS_DIR, "awkit/_bundled/plugins"))

    with zipfile.ZipFile(whl_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        def _write_bytes(arcname: str, data: bytes, *, executable: bool = False) -> None:
            zinfo = zipfile.ZipInfo(arcname)
            zinfo.compress_type = zipfile.ZIP_DEFLATED
            mode = 0o100755 if executable else 0o100644
            zinfo.external_attr = (mode & 0xFFFF) << 16
            zf.writestr(zinfo, data)
            digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode("ascii")
            records.append((arcname, f"sha256={digest}", len(data)))

        for arcname, src_fp in file_entries:
            is_exec = src_fp.suffix.lower() == ".sh" or (os.name != "nt" and os.access(src_fp, os.X_OK))
            _write_bytes(arcname, src_fp.read_bytes(), executable=is_exec)

        _write_bytes(
            f"{dist_info}/METADATA",
            (
                "Metadata-Version: 2.1\n"
                "Name: agent-workspace-kit\n"
                f"Version: {ver}\n"
                "Requires-Python: >=3.11\n"
            ).encode("utf-8"),
        )
        _write_bytes(
            f"{dist_info}/WHEEL",
            (
                "Wheel-Version: 1.0\n"
                "Generator: awkit\n"
                "Root-Is-Purelib: true\n"
                "Tag: py3-none-any\n"
            ).encode("utf-8"),
        )
        _write_bytes(
            f"{dist_info}/entry_points.txt",
            "[console_scripts]\nawkit = awkit.cli:main\nagent-workspace-kit = awkit.cli:main\n".encode("utf-8"),
        )

        rec_buf = io.StringIO(newline="")
        writer = csv.writer(rec_buf, lineterminator="\n")
        for arcname, sha_val, size in records:
            writer.writerow([arcname, sha_val, str(size)])
        writer.writerow([f"{dist_info}/RECORD", "", ""])
        zf.writestr(f"{dist_info}/RECORD", rec_buf.getvalue().encode("utf-8"))

    return whl_path


def cmd_build_image(
    *,
    dest: Path,
    targets: list[str],
    build_all: bool = False,
    rebuild: bool = False,
    no_cache: bool = False,
    dry_run: bool = False,
    apt_mirror: str | None = None,
    pip_index_url: str | None = None,
) -> int:
    if is_in_container():
        print("[FAIL] 检测到当前位于容器内，共享基础镜像请在宿主机执行 `awkit docker build`。")
        return 1

    dest_res = dest.resolve()
    registry, scan_errs = collect_base_images_checked(dest_res if dest_res.is_dir() else None)
    if scan_errs:
        msgs = [f"{k}: {'; '.join(v)}" for k, v in sorted(scan_errs.items())]
        print(f"[FAIL] 插件契约校验失败: {'; '.join(msgs)}", file=sys.stderr)
        return 1
    try:
        if build_all:
            plan = resolve_build_order(registry, sorted(registry.keys()))
        elif targets:
            plan = resolve_build_order(registry, targets)
        else:
            plan = required_images_for_project(dest_res, registry)
    except ValueError as exc:
        print(f"[FAIL] {exc}")
        return 1

    if not dry_run and not shutil.which("docker"):
        print("[FAIL] 本机未检测到 docker 命令，请先安装或启动 Docker。")
        return 1

    build_args = _resolve_build_args(dest_res, apt_mirror, pip_index_url)
    force_build = rebuild or no_cache
    built_any = False
    for spec in plan:
        exists = False if (force_build or dry_run) else docker_image_exists(spec.image)
        if exists is True and not force_build:
            print(f"[SKIP] 基础镜像已存在: {spec.name} ({spec.image})")
            continue
        if dry_run:
            cmd = build_image_command(spec, registry=registry, build_args=build_args, no_cache=no_cache)
            print(f"[DRY-RUN] {spec.name} ({spec.image}): {' '.join(cmd)}")
            built_any = True
            continue
        print(f"[BUILD] 正在构建 {spec.name} ({spec.image}) ...")
        if spec.name == "base":
            with tempfile.TemporaryDirectory(prefix="awkit-base-ctx-") as tmp_dir:
                tmp_ctx = Path(tmp_dir)
                shutil.copytree(
                    spec.context,
                    tmp_ctx,
                    dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo", "*.whl", "project_template"),
                )
                build_local_awkit_wheel(tmp_ctx / "_awkit_dist")
                eff_spec = replace(spec, dockerfile=tmp_ctx / spec.dockerfile.name, context=tmp_ctx)
                cmd = build_image_command(eff_spec, registry=registry, build_args=build_args, no_cache=no_cache)
                res = subprocess.run(cmd, check=False)
        elif spec.override_context is not None:
            with tempfile.TemporaryDirectory(prefix=f"awkit-{spec.name}-ctx-") as tmp_dir:
                tmp_ctx = Path(tmp_dir)
                shutil.copytree(
                    spec.context,
                    tmp_ctx,
                    dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"),
                )
                if spec.override_context.is_dir():
                    shutil.copytree(
                        spec.override_context,
                        tmp_ctx,
                        dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"),
                    )
                eff_df_path = tmp_ctx / spec.dockerfile.name
                if spec.dockerfile.is_file():
                    shutil.copy2(spec.dockerfile, eff_df_path)
                eff_spec = replace(spec, dockerfile=eff_df_path, context=tmp_ctx)
                cmd = build_image_command(eff_spec, registry=registry, build_args=build_args, no_cache=no_cache)
                res = subprocess.run(cmd, check=False)
        else:
            cmd = build_image_command(spec, registry=registry, build_args=build_args, no_cache=no_cache)
            res = subprocess.run(cmd, check=False)
        if res.returncode != 0:
            print(f"[FAIL] 构建基础镜像失败: {spec.name} ({spec.image})")
            return res.returncode
        built_any = True

    if not built_any and not dry_run:
        print("[OK] 所需共享基础镜像均已就绪。")
    elif not dry_run:
        print("[OK] 共享基础镜像构建完成。")
    return 0


def cmd_list_images(*, dest: Path, as_json: bool = False) -> int:
    dest_res = dest.resolve()
    registry, scan_errs = collect_base_images_checked(dest_res if dest_res.is_dir() else None)
    chain_err: str | None = None
    if scan_errs:
        chain_err = "; ".join(f"{k}: {'; '.join(v)}" for k, v in sorted(scan_errs.items()))
    required: set[str] = set()
    if dest_res.is_dir() and chain_err is None:
        try:
            required = {s.name for s in required_images_for_project(dest_res, registry)}
        except ValueError as exc:
            chain_err = str(exc)
    host_ver = common.parse_kit_version()
    rows: list[dict[str, Any]] = []
    for name in sorted(registry):
        spec = registry[name]
        exists = docker_image_exists(spec.image)
        img_awkit_ver = docker_image_awkit_version(spec.image) if exists is True else None
        rows.append(
            {
                "name": spec.name,
                "image": spec.image,
                "base_from": spec.base_from,
                "source": spec.source,
                "required_by_project": spec.name in required,
                "present": exists,
                "awkit_version": img_awkit_ver,
            }
        )
    if as_json:
        payload: dict[str, Any] = {"ok": chain_err is None, "images": rows}
        if chain_err:
            payload["error"] = chain_err
        if scan_errs:
            payload["errors"] = scan_errs
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 1 if chain_err else 0
    print("=== 可用共享基础镜像 ===")
    if chain_err:
        print(f"  [FAIL] 项目基础镜像依赖链异常: {chain_err}", file=sys.stderr)
    for r in rows:
        req_tag = " [本项目需要]" if r["required_by_project"] else ""
        if r["present"] is True:
            if r["awkit_version"]:
                stale = (
                    common.parse_semver(r["awkit_version"]) is not None
                    and common.parse_semver(host_ver) is not None
                    and common.parse_semver(r["awkit_version"]) < common.parse_semver(host_ver)  # type: ignore[operator]
                )
                st = f"已存在 (awkit=v{r['awkit_version']}{', 建议 --rebuild 同步宿主机 v' + host_ver if stale else ''})"
            else:
                st = "已存在"
        elif r["present"] is False:
            st = "未构建"
        else:
            st = "未知(容器内/无docker)"
        parent = f" (基于 {r['base_from']})" if r["base_from"] else ""
        print(f"  - {r['name']}: {r['image']}{parent} | 来源={r['source']} | 状态={st}{req_tag}")
    return 1 if chain_err else 0


def cmd_show_image(*, dest: Path, name: str | None = None) -> int:
    dest_res = dest.resolve()
    registry, scan_errs = collect_base_images_checked(dest_res if dest_res.is_dir() else None)
    if scan_errs:
        msgs = [f"{k}: {'; '.join(v)}" for k, v in sorted(scan_errs.items())]
        print(f"[FAIL] 插件契约校验失败: {'; '.join(msgs)}", file=sys.stderr)
        return 1
    target = name.strip() if name and name.strip() else ""
    if not target:
        try:
            req = required_images_for_project(dest_res, registry) if dest_res.is_dir() else [registry["base"]]
        except ValueError as exc:
            print(f"[FAIL] {exc}")
            return 1
        target = req[-1].name
    if target not in registry:
        print(f"[FAIL] 未知基础镜像 {target!r}（可用: {', '.join(sorted(registry))}）")
        return 1
    spec = registry[target]
    print(f"# {spec.name} -> {spec.image} ({spec.dockerfile})")
    print(spec.dockerfile.read_text(encoding="utf-8-sig"), end="")
    return 0


def inspect_docker_bootstrap(root: Path, kit_version: str | None = None) -> dict[str, Any]:
    """探测宿主机 Docker 与项目所需基础镜像状态，返回定制的一行启动指令。"""
    if not (root / COMPOSE_REL).is_file():
        return {"status": "disabled", "mode": "host", "missing_images": [], "recommended_command": ""}
    if is_in_container():
        return {"status": "in_container", "mode": "container", "missing_images": [], "recommended_command": ""}
    docker_env = read_docker_env(root)
    if (docker_env.get("DOCKER_TARGET") or "local").strip().lower() == "remote-ssh":
        return {"status": "remote", "mode": "remote-ssh", "missing_images": [], "recommended_command": ""}

    registry, scan_errs = collect_base_images_checked(root)
    if scan_errs:
        msgs = [f"{k}: {'; '.join(v)}" for k, v in sorted(scan_errs.items())]
        return {
            "status": "invalid_image_chain",
            "mode": "local",
            "missing_images": [],
            "error": "; ".join(msgs),
            "recommended_command": "",
        }
    try:
        required = required_images_for_project(root, registry)
    except ValueError as exc:
        return {
            "status": "invalid_image_chain",
            "mode": "local",
            "missing_images": [],
            "error": str(exc),
            "recommended_command": "",
        }
    up_cmd = f"docker compose -f {COMPOSE_REL} up -d --build"
    if not shutil.which("docker"):
        build_cmd = f"awkit docker build --dest {root}"
        return {
            "status": "docker_cli_unavailable",
            "mode": "local",
            "missing_images": [spec.name for spec in required],
            "recommended_command": f"{build_cmd} && {up_cmd}" if required else up_cmd,
        }

    missing: list[str] = []
    for spec in required:
        exists = docker_image_exists(spec.image)
        if exists is None:
            return {
                "status": "docker_unavailable",
                "mode": "local",
                "missing_images": [],
                "recommended_command": f"awkit docker build --dest . && {up_cmd}",
            }
        if not exists:
            missing.append(spec.name)
    if missing:
        targets = " ".join(missing)
        return {
            "status": "missing_base_images",
            "mode": "local",
            "missing_images": missing,
            "recommended_command": f"awkit docker build {targets} --dest . && {up_cmd}",
        }
    return {"status": "ready", "mode": "local", "missing_images": [], "recommended_command": up_cmd}


def format_bootstrap_guidance(
    bootstrap: dict[str, Any],
    *,
    ready_heading: str = "",
    missing_heading: str = "后续步骤：",
    extra_steps: list[str] | None = None,
    compact: bool = False,
) -> list[str]:
    """将 inspect_docker_bootstrap() 的结果格式化为统一的宿主机/容器引导文案行。"""
    st = str(bootstrap.get("status") or "")
    rec_cmd = str(bootstrap.get("recommended_command") or "")
    missing = [str(x) for x in (bootstrap.get("missing_images") or []) if x]
    lines: list[str] = []

    if st == "in_container":
        lines.append(
            f"[WARN] 当前运行在容器内，{COMPOSE_REL} 或容器依赖已更新；"
            f"请回到宿主机执行 `awkit plugin sync && docker compose -f {COMPOSE_REL} up -d --build`（或 Rebuild Container）使其生效。"
        )
        return lines
    if st == "remote":
        lines.append("[DOCKER] 当前为 remote-ssh 模式，请在远程服务器原位构建并启动容器。")
        return lines
    if st == "invalid_image_chain":
        lines.append(f"[WARN] 基础镜像依赖链配置异常: {bootstrap.get('error', '')}")
        return lines
    if st == "docker_cli_unavailable":
        if compact:
            lines.append("[DOCKER] 未检测到本机 docker 命令；安装 Docker 后可按 .docker/README.md 构建并启动容器。")
        elif rec_cmd:
            lines.append(f"[DOCKER] 未检测到本机 docker 命令；安装 Docker 后可执行：\n  {rec_cmd}")
        return lines
    if st == "docker_unavailable":
        lines.append(f"[DOCKER] 本机 Docker 守护进程未就绪；启动 Docker 后可执行：\n  {rec_cmd}")
        return lines

    if compact:
        if st == "ready" and rec_cmd:
            lines.append(f"[DOCKER] 本机已具备所需基础镜像，可直接启动：\n  {rec_cmd}")
        elif st == "missing_base_images":
            lines.append(f"[DOCKER] 本机缺少基础镜像 ({', '.join(missing)})，请先在宿主机构建：\n  {rec_cmd}")
        return lines

    steps: list[str] = []
    if st == "missing_base_images" and missing:
        steps.append(f"构建所需基础镜像（仅本机首次需要）：awkit docker build {' '.join(missing)} --dest .")
    steps.append(f"启动统一工作容器 box：docker compose -f {COMPOSE_REL} up -d --build")
    for extra in extra_steps or ():
        steps.append(extra)

    heading = ready_heading if st == "ready" else missing_heading
    if heading:
        lines.append(heading)
    for idx, step in enumerate(steps, 1):
        lines.append(f"  {idx}) {step}")
    return lines


def init_project_docker(
    dest: Path,
    *,
    project_name: str | None = None,
    force: bool = False,
    devcontainer: bool = False,
    title: str | None = None,
    sync_plugins: bool = True,
) -> dict[str, Any]:
    """为项目目录初始化或重建 .docker/ 容器编排，并按需同步已启用插件与 .devcontainer。"""
    dest_res = dest.resolve()
    if not dest_res.is_dir():
        raise ValueError(f"目标项目目录不存在: {dest_res}")
    if not DOCKER_PROJECT_TEMPLATE_DIR.is_dir():
        raise FileNotFoundError(f"未找到容器模板目录: {DOCKER_PROJECT_TEMPLATE_DIR}")

    if project_name is not None:
        name = project_name.strip()
        if not NAME_RE.match(name):
            raise ValueError(f"非法 --name {project_name!r}（须以小写字母或数字开头，仅含 a-z/0-9/_/-）")
    else:
        name = common.infer_project_name(dest_res)

    docker_dir = dest_res / ".docker"
    if docker_dir.exists() and not force:
        existing_non_env = [p.name for p in docker_dir.iterdir() if p.name != ".env"]
        if (docker_dir / "compose.yml").exists() or existing_non_env:
            raise FileExistsError(f"目标目录已存在容器配置 {docker_dir}（如需覆盖重置请传 --force）")

    shutil.copytree(
        DOCKER_PROJECT_TEMPLATE_DIR,
        docker_dir,
        dirs_exist_ok=True,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo", ".env"),
    )

    leftovers: list[str] = []
    for fp in sorted(docker_dir.rglob("*")):
        if not fp.is_file() or fp.name == ".env":
            continue
        txt = fp.read_text(encoding="utf-8-sig")
        rendered = txt.replace("{{PROJECT_NAME}}", name)
        fp.write_text(rendered, encoding="utf-8", newline="\n")
        hits = LEFTOVER_RE.findall(rendered)
        if hits:
            leftovers.append(f"{fp.relative_to(dest_res)}: {sorted(set(hits))}")
    if leftovers:
        raise RuntimeError(f"容器模板存在未替换占位符: {leftovers}")

    active, _ = plugin_schema.discover_active_plugins(dest_res, common.PLUGINS_DIR)
    needs_host_fonts = any(
        bool((pdata.get("contributions") or {}).get("docker", {}).get("needs_host_fonts"))
        for _, pdata, _ in active.values()
    )
    uid_gid = detect_host_uid_gid()
    fonts_dir = detect_host_fonts_dir() if needs_host_fonts else ""
    write_docker_env(
        dest_res,
        fonts_dir=fonts_dir or None,
        uid_gid=uid_gid if uid_gid != (0, 0) else None,
    )

    dc_path = write_devcontainer_file(dest_res, title or name) if devcontainer else None

    sync_res: dict[str, Any] = {}
    if sync_plugins:
        sync_res = plugin_sync.sync_plugins(
            dest_res,
            builtin_plugins_dir=common.PLUGINS_DIR,
            kit_version=common.parse_kit_version(),
            sync_skills=False,
        )
        flat_errs = plugin_sync.flatten_sync_errors(sync_res.get("errors"))
        sync_res["errors"] = flat_errs
        if flat_errs:
            raise RuntimeError("插件同步校验失败:\n  - " + "\n  - ".join(flat_errs))

    return {
        "docker_dir": str(docker_dir),
        "project_name": name,
        "devcontainer": str(dc_path) if dc_path else None,
        "sync": sync_res,
        "bootstrap": inspect_docker_bootstrap(dest_res),
    }


def cmd_init_docker(
    *,
    dest: Path,
    project_name: str | None = None,
    title: str | None = None,
    devcontainer: bool = False,
    force: bool = False,
    build_image: bool = False,
) -> int:
    """为现有项目按需生成 .docker/ 容器编排并同步已启用插件。"""
    dest_res = dest.resolve()
    try:
        res = init_project_docker(
            dest_res,
            project_name=project_name,
            force=force,
            devcontainer=devcontainer,
            title=title,
            sync_plugins=True,
        )
    except (ValueError, FileNotFoundError, FileExistsError, RuntimeError, OSError) as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1

    print(f"[OK] 已生成容器配置 (.docker/) [name={res['project_name']}]: {res['docker_dir']}")
    print(f"  - 已生成/更新本机环境配置: {DOCKER_ENV_REL}")
    if res.get("devcontainer"):
        print(f"  - 已生成 Dev Container 桥接: {DEVCONTAINER_REL}")
    sync = res.get("sync") or {}
    if sync.get("compose_updated"):
        print(f"  - 已同步 {COMPOSE_REL} 插件编排区块 (box_base_image={sync.get('box_base_image') or '-'})")
    if sync.get("deps_updated"):
        print(f"  - 已同步依赖文件插件区块: {', '.join(sync['deps_updated'])}")

    if build_image:
        rc_img = cmd_build_image(dest=dest_res, targets=[])
        if rc_img != 0:
            return rc_img

    bootstrap = res.get("bootstrap") or {}
    for line in format_bootstrap_guidance(bootstrap, compact=True):
        if line.startswith("[WARN]"):
            print(line, file=sys.stderr)
        else:
            print(line)
    return 0
