#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Docker 项目编排与预置共享基础镜像管理（纯标准库，Level 3 领域编排层）。"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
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
    detect_host_user,
    is_in_container,
    read_docker_env,
    write_devcontainer_file,
    write_docker_env,
)
from .plugin_sync import CatalogImageSpec


def required_image_for_project(dest: Path) -> tuple[CatalogImageSpec, list[str]]:
    """根据项目活跃插件的 apt 依赖并集，匹配 1 张预置共享基础镜像与差量 apt。"""
    active, plugin_errs = plugin_schema.discover_active_plugins(dest, common.PLUGINS_DIR)
    if plugin_errs:
        msgs = [f"{k}: {'; '.join(v)}" for k, v in sorted(plugin_errs.items())]
        raise ValueError("项目插件校验失败: " + "; ".join(msgs))
    valid_plugins = {pid: (pdir, pdata) for pid, (pdir, pdata, _) in active.items()}
    reqs = plugin_sync.collect_plugin_requirements(valid_plugins, root=dest)
    return plugin_sync.match_docker_base_image(reqs["apt_packages"])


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
    spec: CatalogImageSpec,
    *,
    build_args: dict[str, str] | None = None,
    no_cache: bool = False,
) -> list[str]:
    cmd = ["docker", "build", "-f", str(spec.dockerfile), "-t", spec.image]
    if no_cache:
        cmd.append("--no-cache")
    for k, v in (build_args or {}).items():
        cmd.extend(["--build-arg", f"{k}={v}"])
    cmd.append(str(DOCKER_BASE_DIR))
    return cmd


def _extract_dockerfile_custom_section(df_text: str) -> str:
    """提取用户现有 .docker/Dockerfile 中 `# === 项目自定义安装区` 后的自定义安装指令。"""
    marker = "# === 项目自定义安装区"
    idx = df_text.find(marker)
    if idx < 0:
        return ""
    after_marker = df_text[idx:]
    lines = after_marker.splitlines()
    if len(lines) <= 1:
        return ""
    custom_lines = lines[1:]
    while custom_lines and (
        not custom_lines[-1].strip() or custom_lines[-1].strip() == "WORKDIR /workspace"
    ):
        custom_lines.pop()
    while custom_lines and not custom_lines[0].strip():
        custom_lines.pop(0)
    return "\n".join(custom_lines)


def _merge_dockerfile_custom_section(rendered_df: str, custom_block: str) -> str:
    if not custom_block.strip():
        return rendered_df
    anchor = "WORKDIR /workspace"
    if anchor in rendered_df:
        return rendered_df.replace(anchor, f"{custom_block}\n\n{anchor}", 1)
    sep = "\n" if rendered_df.endswith("\n") else "\n\n"
    return f"{rendered_df}{sep}{custom_block}\n"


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
        print("[FAIL] 检测到当前位于容器内，预置共享基础镜像请在宿主机执行 `awkit docker build`。")
        return 1

    dest_res = dest.resolve()
    try:
        catalog = plugin_sync.load_docker_catalog()
        by_name = {spec.name: spec for spec in catalog}
        if build_all:
            plan = catalog
        elif targets:
            plan = []
            seen: set[str] = set()
            for t in targets:
                if t not in by_name:
                    avail = ", ".join(by_name)
                    raise ValueError(f"未知预置基础镜像 {t!r}（可用: {avail}）")
                if t not in seen:
                    seen.add(t)
                    plan.append(by_name[t])
        else:
            matched, _ = required_image_for_project(dest_res)
            plan = [matched]
    except (ValueError, FileNotFoundError, OSError) as exc:
        print(f"[FAIL] {exc}", file=sys.stderr)
        return 1

    if not dry_run and not shutil.which("docker"):
        print("[FAIL] 本机未检测到 docker 命令，请先安装或启动 Docker。", file=sys.stderr)
        return 1

    build_args = _resolve_build_args(dest_res, apt_mirror, pip_index_url)
    force_build = rebuild or no_cache
    built_any = False
    for spec in plan:
        exists = False if (force_build or dry_run) else docker_image_exists(spec.image)
        if exists is True and not force_build:
            print(f"[SKIP] 预置基础镜像已存在: {spec.name} ({spec.image})")
            continue
        cmd = build_image_command(spec, build_args=build_args, no_cache=no_cache)
        if dry_run:
            print(f"[DRY-RUN] {spec.name} ({spec.image}): {' '.join(cmd)}")
            built_any = True
            continue
        print(f"[BUILD] 正在构建 {spec.name} ({spec.image}) ...")
        res = subprocess.run(cmd, check=False)
        if res.returncode != 0:
            print(f"[FAIL] 构建预置基础镜像失败: {spec.name} ({spec.image})", file=sys.stderr)
            return res.returncode
        built_any = True

    if not built_any and not dry_run:
        print("[OK] 所需预置基础镜像均已就绪。")
    elif not dry_run:
        print("[OK] 预置基础镜像构建完成。")
    return 0


def cmd_list_images(*, dest: Path, as_json: bool = False) -> int:
    dest_res = dest.resolve()
    catalog = plugin_sync.load_docker_catalog()
    match_err: str | None = None
    required_name: str | None = None
    if dest_res.is_dir():
        try:
            matched, _ = required_image_for_project(dest_res)
            required_name = matched.name
        except ValueError as exc:
            match_err = str(exc)

    rows: list[dict[str, Any]] = []
    for spec in catalog:
        exists = docker_image_exists(spec.image)
        rows.append(
            {
                "name": spec.name,
                "image": spec.image,
                "apt_count": len(spec.apt_packages),
                "required_by_project": spec.name == required_name,
                "present": exists,
            }
        )
    if as_json:
        payload: dict[str, Any] = {"ok": match_err is None, "images": rows}
        if match_err:
            payload["error"] = match_err
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 1 if match_err else 0
    print("=== 预置共享基础镜像 (catalog.json) ===")
    if match_err:
        print(f"  [FAIL] 项目插件校验异常: {match_err}", file=sys.stderr)
    for r in rows:
        req_tag = " [本项目匹配]" if r["required_by_project"] else ""
        if r["present"] is True:
            st = "已存在"
        elif r["present"] is False:
            st = "未构建"
        else:
            st = "未知(容器内/无docker)"
        print(f"  - {r['name']}: {r['image']} | 预装APT={r['apt_count']} | 状态={st}{req_tag}")
    return 1 if match_err else 0


def inspect_docker_bootstrap(root: Path) -> dict[str, Any]:
    """探测宿主机 Docker 与项目匹配到的预置基础镜像状态，返回定制引导信息。"""
    if not (root / COMPOSE_REL).is_file():
        return {"status": "disabled", "mode": "host", "missing_images": [], "recommended_command": ""}
    if is_in_container():
        return {"status": "in_container", "mode": "container", "missing_images": [], "recommended_command": ""}

    try:
        matched, _ = required_image_for_project(root)
    except (ValueError, FileNotFoundError, OSError) as exc:
        return {
            "status": "invalid_image_chain",
            "mode": "local",
            "missing_images": [],
            "error": str(exc),
            "recommended_command": "",
        }
    up_cmd = f"docker compose -f {COMPOSE_REL} up -d --build"
    if not shutil.which("docker"):
        build_cmd = f"awkit docker build {matched.name} --dest {root}"
        return {
            "status": "docker_cli_unavailable",
            "mode": "local",
            "missing_images": [matched.name],
            "recommended_command": f"{build_cmd} && {up_cmd}",
        }

    exists = docker_image_exists(matched.image)
    if exists is None:
        return {
            "status": "docker_unavailable",
            "mode": "local",
            "missing_images": [],
            "recommended_command": f"awkit docker build --dest . && {up_cmd}",
        }
    if not exists:
        return {
            "status": "missing_base_images",
            "mode": "local",
            "missing_images": [matched.name],
            "recommended_command": f"awkit docker build {matched.name} --dest . && {up_cmd}",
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
    if st == "invalid_image_chain":
        lines.append(f"[WARN] 预置基础镜像匹配异常: {bootstrap.get('error', '')}")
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
        if st == "missing_base_images" and missing:
            lines.append(f"[DOCKER] 本机缺少预置基础镜像 ({', '.join(missing)})，请先在宿主机构建：\n  {rec_cmd}")
        return lines

    steps: list[str] = []
    if st == "missing_base_images" and missing:
        steps.append(f"构建所需预置基础镜像（仅本机首次需要）：awkit docker build {' '.join(missing)} --dest .")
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

    saved_custom_df = ""
    if force and (docker_dir / "Dockerfile").is_file():
        saved_custom_df = _extract_dockerfile_custom_section(
            (docker_dir / "Dockerfile").read_text(encoding="utf-8-sig")
        )

    preserved_user_files = {"requirements.txt", "apt-packages.txt"}
    for src_fp in sorted(DOCKER_PROJECT_TEMPLATE_DIR.rglob("*")):
        if not src_fp.is_file():
            continue
        rel = src_fp.relative_to(DOCKER_PROJECT_TEMPLATE_DIR)
        if "__pycache__" in rel.parts or src_fp.suffix.lower() in (".pyc", ".pyo") or src_fp.name == ".env":
            continue
        dst_fp = docker_dir / rel
        if force and rel.as_posix() in preserved_user_files and dst_fp.is_file():
            continue
        dst_fp.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_fp, dst_fp)

    leftovers: list[str] = []
    for fp in sorted(docker_dir.rglob("*")):
        if not fp.is_file() or fp.name == ".env":
            continue
        txt = fp.read_text(encoding="utf-8-sig")
        rendered = txt.replace("{{PROJECT_NAME}}", name)
        if fp == docker_dir / "Dockerfile" and saved_custom_df:
            rendered = _merge_dockerfile_custom_section(rendered, saved_custom_df)
        fp.write_text(rendered, encoding="utf-8", newline="\n")
        hits = LEFTOVER_RE.findall(rendered)
        if hits:
            leftovers.append(f"{fp.relative_to(dest_res)}: {sorted(set(hits))}")
    if leftovers:
        raise RuntimeError(f"容器模板存在未替换占位符: {leftovers}")

    existing_env = read_docker_env(dest_res)
    uid_gid = detect_host_uid_gid()
    fonts_dir = detect_host_fonts_dir()
    host_user = (detect_host_user() or None) if "HOST_USER" not in existing_env else None
    write_docker_env(
        dest_res,
        fonts_dir=fonts_dir or None,
        uid_gid=uid_gid if uid_gid != (0, 0) else None,
        host_user=host_user,
    )

    dc_path = write_devcontainer_file(dest_res, title or name) if devcontainer else None

    sync_res: dict[str, Any] = {}
    if sync_plugins:
        sync_res = plugin_sync.sync_plugins(
            dest_res,
            builtin_plugins_dir=common.PLUGINS_DIR,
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
    as_json: bool = False,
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
        if as_json:
            print(json.dumps({"ok": False, "dest": str(dest_res), "error": str(exc)}, ensure_ascii=False, indent=2))
        else:
            print(f"[FAIL] {exc}", file=sys.stderr)
        return 1

    if build_image:
        rc_img = cmd_build_image(dest=dest_res, targets=[])
        if rc_img != 0:
            if as_json:
                print(
                    json.dumps(
                        {
                            "ok": False,
                            "dest": str(dest_res),
                            "error": f"预置基础镜像构建失败 (exit={rc_img})",
                            **res,
                        },
                        ensure_ascii=False,
                        indent=2,
                    )
                )
            return rc_img

    if as_json:
        print(json.dumps({"ok": True, "dest": str(dest_res), **res}, ensure_ascii=False, indent=2))
        return 0

    print(f"[OK] 已生成容器配置 (.docker/) [name={res['project_name']}]: {res['docker_dir']}")
    print(f"  - 已生成/更新本机环境配置: {DOCKER_ENV_REL}")
    if res.get("devcontainer"):
        print(f"  - 已生成 Dev Container 桥接: {DEVCONTAINER_REL}")
    sync = res.get("sync") or {}
    if sync.get("compose_updated"):
        print(f"  - 已同步 {COMPOSE_REL} 插件编排区块 (box_base_image={sync.get('box_base_image') or '-'})")
    if sync.get("deps_updated"):
        print(f"  - 已同步依赖文件插件区块: {', '.join(sync['deps_updated'])}")

    bootstrap = res.get("bootstrap") or {}
    for line in format_bootstrap_guidance(bootstrap, compact=True):
        if line.startswith("[WARN]"):
            print(line, file=sys.stderr)
        else:
            print(line)
    return 0
