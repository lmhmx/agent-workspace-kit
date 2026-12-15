#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""跨平台初始化 VS Code Dev Containers 共享插件卷、非 root 卷权限、.docker/compose.override.yml 与 .devcontainer/devcontainer.json（纯标准库）。

用法示例：
    python ai_plugins/vscode-devcontainer/scripts/setup_devcontainer.py
    python ai_plugins/vscode-devcontainer/scripts/setup_devcontainer.py --dry-run
    python ai_plugins/vscode-devcontainer/scripts/setup_devcontainer.py --check
    python ai_plugins/vscode-devcontainer/scripts/setup_devcontainer.py --skip-devcontainer
    python ai_plugins/vscode-devcontainer/scripts/setup_devcontainer.py --volume-name awkit_vscode_server_work
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

COMPOSE_REL = ".docker/compose.yml"
COMPOSE_OVERRIDE_REL = ".docker/compose.override.yml"
DOCKER_ENV_REL = ".docker/.env"
DEVCONTAINER_REL = ".devcontainer/devcontainer.json"
MOUNT_TARGET = "/tmp/.vscode-server"
DEFAULT_VOLUME_BASE = "awkit_vscode_server"
VOLUME_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")


class SetupError(RuntimeError):
    """初始化或安全合并失败（fail-closed，保留原有文件不破坏）。"""


def _configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconf = getattr(stream, "reconfigure", None)
        if callable(reconf):
            try:
                reconf(encoding="utf-8", errors="replace")
            except Exception:
                pass


def _infer_project_root() -> Path:
    here = Path(__file__).resolve()
    # ai_plugins/vscode-devcontainer/scripts/setup_devcontainer.py -> parents[3]
    if len(here.parents) >= 4:
        cand = here.parents[3]
        if (cand / COMPOSE_REL).is_file() or (cand / "AGENTS.md").is_file():
            return cand
    return Path.cwd().resolve()


def _parse_env_text(text: str) -> dict[str, str]:
    result: dict[str, str] = {}
    for raw in text.lstrip("\ufeff").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k, v = k.strip(), v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in ('"', "'"):
            v = v[1:-1]
        if k:
            result[k] = v
    return result


def read_docker_env(root: Path) -> dict[str, str]:
    fp = root / DOCKER_ENV_REL
    if not fp.is_file():
        return {}
    try:
        return _parse_env_text(fp.read_text(encoding="utf-8-sig"))
    except OSError:
        return {}


def resolve_uid_gid(root: Path, *, system: str | None = None) -> tuple[int, int]:
    """解析目标容器运行 UID/GID：优先读取 .docker/.env，其次在 Linux/macOS 探测当前用户，Windows 为 (0, 0)。"""
    env_map = read_docker_env(root)
    raw_uid = env_map.get("HOST_UID", "").strip()
    raw_gid = env_map.get("HOST_GID", "").strip()
    if raw_uid.isdigit() and raw_gid.isdigit():
        return int(raw_uid), int(raw_gid)
    sys_name = system or platform.system()
    if sys_name in ("Linux", "Darwin") and hasattr(os, "getuid") and hasattr(os, "getgid"):
        uid = int(raw_uid) if raw_uid.isdigit() else int(os.getuid())
        gid = int(raw_gid) if raw_gid.isdigit() else int(os.getgid())
        return uid, gid
    return 0, 0


def resolve_default_volume_name(uid: int, explicit_name: str | None = None) -> str:
    """方案 B 默认卷名：非 root 自动按 HOST_UID 隔离（awkit_vscode_server_<uid>），root/Windows 使用 awkit_vscode_server。"""
    if explicit_name is not None and explicit_name.strip():
        cand = explicit_name.strip()
        if not VOLUME_NAME_RE.match(cand):
            raise SetupError(f"非法 Docker 卷名 {explicit_name!r}（仅允许字母/数字/下划线/点/连字符，最多 64 字符）")
        return cand
    if uid > 0:
        return f"{DEFAULT_VOLUME_BASE}_{uid}"
    return DEFAULT_VOLUME_BASE


def render_override_snippet(volume_name: str, mount_target: str = MOUNT_TARGET) -> str:
    return (
        "# 本机私有 Compose 覆写（已 .gitignore，不入库）\n"
        f"# 将容器内 {mount_target} 挂载至宿主机持久化共享卷 {volume_name}，\n"
        "# 使 VS Code Server 与已装插件在 docker compose down / 重建镜像 / 跨项目切换时永久保留不重装。\n"
        "services:\n"
        "  box:\n"
        "    volumes:\n"
        f"      - {volume_name}:{mount_target}\n"
        "\n"
        "volumes:\n"
        f"  {volume_name}:\n"
        "    external: true\n"
    )


def _line_indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _is_code_line(line: str) -> bool:
    s = line.strip()
    return bool(s) and not s.startswith("#")


def _find_block_range(lines: list[str], start: int, end: int, parent_indent: int, key: str) -> tuple[int, int, int] | None:
    """在 [start, end) 内查找缩进等于 parent_indent 的 `key:` 块，返回 (header_idx, body_start, block_end)。"""
    pat = re.compile(rf"^\s*{re.escape(key)}\s*:(.*)$")
    for i in range(start, end):
        ln = lines[i]
        if not _is_code_line(ln):
            continue
        ind = _line_indent(ln)
        if ind != parent_indent:
            continue
        m = pat.match(ln)
        if not m:
            continue
        rest = m.group(1).split("#", 1)[0].strip()
        if rest:
            raise SetupError(
                f"检测到流式/单行 YAML 语法 `{ln.strip()}`，为防误改已拒绝自动合并；请手动合并下方片段。"
            )
        j = i + 1
        while j < end:
            if _is_code_line(lines[j]) and _line_indent(lines[j]) <= parent_indent:
                break
            j += 1
        return i, i + 1, j
    return None


def _last_code_line_index(lines: list[str], start: int, end: int, default_idx: int) -> int:
    for idx in range(end - 1, start - 1, -1):
        if _is_code_line(lines[idx]):
            return idx
    return default_idx


def _detect_child_indent(lines: list[str], start: int, end: int, parent_indent: int, fallback_step: int = 2) -> int:
    for i in range(start, end):
        if _is_code_line(lines[i]):
            ind = _line_indent(lines[i])
            if ind > parent_indent:
                return ind
    return parent_indent + fallback_step


def merge_compose_override_text(
    existing_text: str | None,
    volume_name: str,
    mount_target: str = MOUNT_TARGET,
) -> tuple[str, str]:
    """纯标准库安全合并 .docker/compose.override.yml，返回 (new_text, 'created'|'unchanged'|'merged')。"""
    if existing_text is None or not existing_text.strip():
        return render_override_snippet(volume_name, mount_target), "created"

    norm = existing_text.lstrip("\ufeff").replace("\r\n", "\n")
    if re.search(r"(^|\s)[&*][A-Za-z0-9_-]+", norm):
        raise SetupError("检测到 YAML 锚点/别名（& / *），为防破坏结构已拒绝自动合并；请手动合并下方片段。")

    lines = norm.splitlines()
    for ln in lines:
        if _is_code_line(ln) and "\t" in ln[: len(ln) - len(ln.lstrip())]:
            raise SetupError("检测到 Tab 缩进，YAML 不允许 Tab 缩进；请先改为空格缩进后重试。")

    target_spec = f"{volume_name}:{mount_target}"
    changed = False

    # 1. 处理 services -> box -> volumes
    svc_blk = _find_block_range(lines, 0, len(lines), 0, "services")
    if svc_blk is None:
        if lines and lines[-1].strip():
            lines.append("")
        lines.extend(
            [
                "services:",
                "  box:",
                "    volumes:",
                f"      - {target_spec}",
            ]
        )
        changed = True
    else:
        svc_hdr, svc_body, svc_end = svc_blk
        svc_child_ind = _detect_child_indent(lines, svc_body, svc_end, 0, 2)
        box_blk = _find_block_range(lines, svc_body, svc_end, svc_child_ind, "box")
        if box_blk is None:
            insert_after = _last_code_line_index(lines, svc_body, svc_end, svc_hdr)
            p1 = " " * svc_child_ind
            p2 = " " * (svc_child_ind + 2)
            p3 = " " * (svc_child_ind + 4)
            lines[insert_after + 1 : insert_after + 1] = [
                f"{p1}box:",
                f"{p2}volumes:",
                f"{p3}- {target_spec}",
            ]
            changed = True
        else:
            box_hdr, box_body, box_end = box_blk
            box_child_ind = _detect_child_indent(lines, box_body, box_end, svc_child_ind, 2)
            bvol_blk = _find_block_range(lines, box_body, box_end, box_child_ind, "volumes")
            if bvol_blk is None:
                insert_after = _last_code_line_index(lines, box_body, box_end, box_hdr)
                p2 = " " * box_child_ind
                p3 = " " * (box_child_ind + 2)
                lines[insert_after + 1 : insert_after + 1] = [
                    f"{p2}volumes:",
                    f"{p3}- {target_spec}",
                ]
                changed = True
            else:
                bvol_hdr, bvol_body, bvol_end = bvol_blk
                has_exact = False
                for i in range(bvol_body, bvol_end):
                    s = lines[i].strip()
                    if not s or s.startswith("#"):
                        continue
                    if s.startswith("-"):
                        val = s[1:].strip().split("#", 1)[0].strip().strip("'\"")
                        if val == target_spec or val.startswith(f"{target_spec}:"):
                            has_exact = True
                            break
                        parts = val.split(":")
                        if len(parts) >= 2 and parts[1] == mount_target and parts[0] != volume_name:
                            raise SetupError(
                                f"services.box.volumes 已挂载其他卷到 {mount_target}（{val!r}），"
                                f"与目标卷 {volume_name!r} 冲突；请先手动调整或传 --volume-name {parts[0]}。"
                            )
                if not has_exact:
                    list_ind = _detect_child_indent(lines, bvol_body, bvol_end, box_child_ind, 2)
                    insert_after = _last_code_line_index(lines, bvol_body, bvol_end, bvol_hdr)
                    lines.insert(insert_after + 1, f"{' ' * list_ind}- {target_spec}")
                    changed = True

    # 2. 处理顶层 volumes -> <volume_name> -> external: true
    top_vol_blk = _find_block_range(lines, 0, len(lines), 0, "volumes")
    if top_vol_blk is None:
        if lines and lines[-1].strip():
            lines.append("")
        lines.extend(
            [
                "volumes:",
                f"  {volume_name}:",
                "    external: true",
            ]
        )
        changed = True
    else:
        tv_hdr, tv_body, tv_end = top_vol_blk
        tv_child_ind = _detect_child_indent(lines, tv_body, tv_end, 0, 2)
        vol_item = _find_block_range(lines, tv_body, tv_end, tv_child_ind, volume_name)
        if vol_item is None:
            insert_after = _last_code_line_index(lines, tv_body, tv_end, tv_hdr)
            p1 = " " * tv_child_ind
            p2 = " " * (tv_child_ind + 2)
            lines[insert_after + 1 : insert_after + 1] = [
                f"{p1}{volume_name}:",
                f"{p2}external: true",
            ]
            changed = True

    rendered = "\n".join(lines).rstrip("\n") + "\n"
    return rendered, ("merged" if changed else "unchanged")


def _detect_project_title(root: Path) -> str:
    mp = root / "ai_docs" / ".kit-manifest.json"
    if mp.is_file():
        try:
            m = json.loads(mp.read_text(encoding="utf-8-sig"))
            proj = m.get("project") if isinstance(m, dict) else None
            if isinstance(proj, dict):
                title = str(proj.get("title") or proj.get("name") or "").strip()
                if title:
                    return title
        except Exception:
            pass
    return root.name


def merge_devcontainer_json(existing_text: str | None, project_title: str) -> tuple[str, str]:
    """生成或安全更新 .devcontainer/devcontainer.json（保留全部扩展与自定义字段），返回 (text, 'created'|'unchanged'|'updated')。"""
    compose_base = "../.docker/compose.yml"
    compose_override = "../.docker/compose.override.yml"
    if existing_text is None or not existing_text.strip():
        payload = {
            "name": project_title,
            "dockerComposeFile": [compose_base, compose_override],
            "service": "box",
            "workspaceFolder": "/workspace",
            "overrideCommand": False,
            "shutdownAction": "none",
            "customizations": {
                "vscode": {
                    "settings": {
                        "python.defaultInterpreterPath": "/usr/local/bin/python",
                    }
                }
            },
        }
        return json.dumps(payload, ensure_ascii=False, indent=2) + "\n", "created"

    try:
        data = json.loads(existing_text.lstrip("\ufeff"))
    except json.JSONDecodeError as exc:
        raise SetupError(
            f".devcontainer/devcontainer.json 不是标准 JSON（可能含注释或语法错误：{exc}），"
            f"已跳过修改；请手动在 dockerComposeFile 中加入 {compose_override!r}。"
        ) from exc
    if not isinstance(data, dict):
        raise SetupError(".devcontainer/devcontainer.json 根节点必须为 JSON 对象。")

    dcf = data.get("dockerComposeFile")
    changed = False
    if dcf is None:
        data["dockerComposeFile"] = [compose_base, compose_override]
        changed = True
    elif isinstance(dcf, str):
        norm = dcf.strip().replace("\\", "/")
        if norm != compose_override:
            data["dockerComposeFile"] = [dcf.strip(), compose_override]
            changed = True
    elif isinstance(dcf, list):
        norm_items = [str(x).strip().replace("\\", "/") for x in dcf if isinstance(x, str)]
        if compose_override not in norm_items:
            dcf.append(compose_override)
            changed = True
    else:
        raise SetupError(".devcontainer/devcontainer.json 中 dockerComposeFile 字段类型非法。")

    if not changed:
        return existing_text, "unchanged"
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n", "updated"


def _validate_compose_override(root: Path, docker_bin: str | None, candidate_text: str) -> None:
    """使用 docker compose config -q 对候选覆写文件执行无副作用校验，失败抛 SetupError。"""
    if not docker_bin:
        return
    tmp_path = root / ".docker" / ".compose.override.validate.tmp.yml"
    try:
        tmp_path.write_text(candidate_text, encoding="utf-8", newline="\n")
        res = subprocess.run(
            [docker_bin, "compose", "-f", COMPOSE_REL, "-f", ".docker/.compose.override.validate.tmp.yml", "config", "-q"],
            cwd=str(root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            check=False,
        )
        if res.returncode != 0:
            err_msg = (res.stderr or res.stdout or "").strip()
            raise SetupError(
                f"合并后的 .docker/compose.override.yml 未通过 docker compose config 校验，已中止写入：\n{err_msg}"
            )
    finally:
        tmp_path.unlink(missing_ok=True)


def _discover_local_helper_images(root: Path) -> list[str]:
    """从当前项目配置按优先级返回可用作 chown 的本机底座镜像候选列表（零外网拉取）。"""
    candidates: list[str] = []
    ai_src = root / "ai_src"
    if (ai_src / "lint_checks" / "_plugin_runtime.py").is_file():
        if str(ai_src) not in sys.path:
            sys.path.insert(0, str(ai_src))
        try:
            from lint_checks import resolve_docker_bootstrap_plan  # type: ignore

            plan = resolve_docker_bootstrap_plan(root)
            for img in (plan.get("box_base_image"), plan.get("default_base_image")):
                if isinstance(img, str) and img.strip() and img.strip() not in candidates:
                    candidates.append(img.strip())
        except Exception:
            pass
    if "common-ai-base:1" not in candidates:
        candidates.append("common-ai-base:1")
    return candidates


def _docker_image_exists(docker_bin: str, image: str) -> bool:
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
        return False


def _docker_volume_exists(docker_bin: str, volume_name: str) -> tuple[bool, str]:
    try:
        res = subprocess.run(
            [docker_bin, "volume", "inspect", volume_name],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            check=False,
        )
    except Exception as exc:
        return False, str(exc)
    if res.returncode == 0:
        return True, ""
    err = (res.stderr or res.stdout or "").strip()
    low = err.lower()
    if any(
        tok in low
        for tok in (
            "permission denied",
            "cannot connect",
            "is the docker daemon running",
            "error during connect",
            "pipe/docker_engine",
        )
    ):
        return False, err.splitlines()[0] if err else "无法连接 Docker 守护进程"
    return False, ""


def _pick_helper_image(root: Path, docker_bin: str, explicit_helper: str | None) -> str | None:
    if explicit_helper and explicit_helper.strip():
        img = explicit_helper.strip()
        if _docker_image_exists(docker_bin, img):
            return img
        raise SetupError(f"指定的 --helper-image 本机不存在: {img}")
    for cand in _discover_local_helper_images(root):
        if _docker_image_exists(docker_bin, cand):
            return cand
    return None


def _run_check(
    root: Path,
    *,
    volume_name: str,
    uid: int,
    gid: int,
    skip_devcontainer: bool,
    as_json: bool,
) -> int:
    issues: list[str] = []
    override_path = root / COMPOSE_OVERRIDE_REL
    devc_path = root / DEVCONTAINER_REL
    docker_bin = shutil.which("docker")

    vol_ok = False
    vol_err = ""
    if docker_bin:
        vol_ok, vol_err = _docker_volume_exists(docker_bin, volume_name)
        if vol_err:
            issues.append(f"无法检查 Docker 卷 {volume_name}: {vol_err}")
        elif not vol_ok:
            issues.append(f"缺少共享 Docker 卷: {volume_name}")
    else:
        issues.append("本机未检测到 docker 命令")

    override_ok = False
    if not override_path.is_file():
        issues.append(f"缺少本机覆写文件: {COMPOSE_OVERRIDE_REL}")
    else:
        txt = override_path.read_text(encoding="utf-8-sig")
        if f"{volume_name}:{MOUNT_TARGET}" in txt:
            override_ok = True
        else:
            issues.append(f"{COMPOSE_OVERRIDE_REL} 未挂载 {volume_name}:{MOUNT_TARGET}")

    devc_ok = True
    if not skip_devcontainer:
        if not devc_path.is_file():
            devc_ok = False
            issues.append(f"缺少 {DEVCONTAINER_REL}")
        else:
            try:
                _, st = merge_devcontainer_json(devc_path.read_text(encoding="utf-8-sig"), _detect_project_title(root))
                if st != "unchanged":
                    devc_ok = False
                    issues.append(f"{DEVCONTAINER_REL} 尚未在 dockerComposeFile 中引用 ../{COMPOSE_OVERRIDE_REL}")
            except SetupError as exc:
                devc_ok = False
                issues.append(str(exc))

    payload = {
        "ok": not issues,
        "root": str(root),
        "volume_name": volume_name,
        "uid": uid,
        "gid": gid,
        "volume_exists": vol_ok,
        "override_ready": override_ok,
        "devcontainer_ready": devc_ok,
        "issues": issues,
    }
    if as_json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0 if payload["ok"] else 1

    if payload["ok"]:
        print(f"[OK] VS Code Dev Containers 本机环境已就绪（volume={volume_name}, uid:gid={uid}:{gid}）。")
        return 0
    print(f"[WARN] VS Code Dev Containers 本机环境未就绪（volume={volume_name}）：")
    for iss in issues:
        print(f"  - {iss}")
    print("请运行：python ai_plugins/vscode-devcontainer/scripts/setup_devcontainer.py")
    return 1


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", type=Path, default=None, help="目标项目根目录（默认自动定位）")
    ap.add_argument("--volume-name", default=None, help="覆写共享 Docker 卷名（默认非 root 为 awkit_vscode_server_<uid>，root/Windows 为 awkit_vscode_server）")
    ap.add_argument("--helper-image", default=None, help="Linux/macOS 执行卷 chown 时的本机辅助镜像（默认自动选用已有底座镜像）")
    ap.add_argument("--skip-devcontainer", action="store_true", help="仅初始化共享卷与 .docker/compose.override.yml，不改动 .devcontainer/devcontainer.json")
    ap.add_argument("--no-chown", action="store_true", help="跳过 Linux/macOS 非 root 卷属主修正")
    ap.add_argument("--check", action="store_true", help="只读检查当前机器初始化状态（就绪返回 0，否则返回 1）")
    ap.add_argument("--dry-run", action="store_true", help="仅预演将执行的操作与合并预览，不改动 Docker 或磁盘文件")
    ap.add_argument("--json", action="store_true", help="以 JSON 格式输出结果")
    return ap


def main(argv: list[str] | None = None) -> int:
    _configure_stdio()
    args = build_parser().parse_args(argv)
    root = (args.root or _infer_project_root()).resolve()

    if not (root / COMPOSE_REL).is_file():
        msg = f"未检测到 {COMPOSE_REL}（当前项目可能处于 --no-docker 本机模式或路径错误）: {root}"
        if args.json:
            print(json.dumps({"ok": False, "error": msg}, ensure_ascii=False, indent=2))
        else:
            print(f"[FAIL] {msg}", file=sys.stderr)
        return 1

    try:
        uid, gid = resolve_uid_gid(root)
        volume_name = resolve_default_volume_name(uid, args.volume_name)
    except SetupError as exc:
        if args.json:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False, indent=2))
        else:
            print(f"[FAIL] {exc}", file=sys.stderr)
        return 1

    if args.check:
        return _run_check(
            root,
            volume_name=volume_name,
            uid=uid,
            gid=gid,
            skip_devcontainer=args.skip_devcontainer,
            as_json=args.json,
        )

    override_path = root / COMPOSE_OVERRIDE_REL
    devc_path = root / DEVCONTAINER_REL
    existing_override = override_path.read_text(encoding="utf-8-sig") if override_path.is_file() else None
    existing_devc = devc_path.read_text(encoding="utf-8-sig") if devc_path.is_file() else None

    try:
        new_override, override_status = merge_compose_override_text(existing_override, volume_name)
    except SetupError as exc:
        snippet = render_override_snippet(volume_name)
        if args.json:
            print(json.dumps({"ok": False, "error": str(exc), "manual_snippet": snippet}, ensure_ascii=False, indent=2))
        else:
            print(f"[FAIL] {exc}\n\n建议手动合并以下片段至 {COMPOSE_OVERRIDE_REL}：\n{snippet}", file=sys.stderr)
        return 1

    devc_status = "skipped"
    new_devc = ""
    if not args.skip_devcontainer:
        try:
            new_devc, devc_status = merge_devcontainer_json(existing_devc, _detect_project_title(root))
        except SetupError as exc:
            if args.json:
                print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False, indent=2))
            else:
                print(f"[FAIL] {exc}", file=sys.stderr)
            return 1

    needs_chown = (uid > 0) and (not args.no_chown)
    docker_bin = shutil.which("docker")
    actions: list[str] = []
    warnings: list[str] = []

    if args.dry_run:
        actions.append(f"docker volume create {volume_name}（若尚不存在）")
        if needs_chown:
            helper_preview = args.helper_image or (_discover_local_helper_images(root)[0])
            actions.append(
                f"docker run --rm -u 0 -v {volume_name}:/target {helper_preview} chown -R {uid}:{gid} /target"
            )
        actions.append(f"{COMPOSE_OVERRIDE_REL}: {override_status}")
        actions.append(f"{DEVCONTAINER_REL}: {devc_status}")
        payload = {
            "ok": True,
            "dry_run": True,
            "root": str(root),
            "volume_name": volume_name,
            "uid": uid,
            "gid": gid,
            "needs_chown": needs_chown,
            "override_status": override_status,
            "devcontainer_status": devc_status,
            "actions": actions,
        }
        if args.json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            print(f"[DRY-RUN] VS Code Dev Containers 初始化预演（volume={volume_name}, uid:gid={uid}:{gid}）：")
            for act in actions:
                print(f"  - {act}")
        return 0

    if not docker_bin:
        msg = "本机未检测到 docker 命令，无法创建共享 Docker 卷。"
        if args.json:
            print(json.dumps({"ok": False, "error": msg}, ensure_ascii=False, indent=2))
        else:
            print(f"[FAIL] {msg}", file=sys.stderr)
        return 1

    # 1. 校验并写入 .docker/compose.override.yml（先验后写，保证不写坏配置）
    if override_status in ("created", "merged"):
        try:
            _validate_compose_override(root, docker_bin, new_override)
        except SetupError as exc:
            snippet = render_override_snippet(volume_name)
            if args.json:
                print(json.dumps({"ok": False, "error": str(exc), "manual_snippet": snippet}, ensure_ascii=False, indent=2))
            else:
                print(f"[FAIL] {exc}\n\n建议手动合并以下片段至 {COMPOSE_OVERRIDE_REL}：\n{snippet}", file=sys.stderr)
            return 1
        override_path.parent.mkdir(parents=True, exist_ok=True)
        override_path.write_text(new_override, encoding="utf-8", newline="\n")
    actions.append(f"{COMPOSE_OVERRIDE_REL}: {override_status}")

    # 2. 创建或更新 .devcontainer/devcontainer.json
    if devc_status in ("created", "updated"):
        devc_path.parent.mkdir(parents=True, exist_ok=True)
        devc_path.write_text(new_devc, encoding="utf-8", newline="\n")
    actions.append(f"{DEVCONTAINER_REL}: {devc_status}")

    # 3. 确保共享 Docker 卷存在
    vol_exists, vol_err = _docker_volume_exists(docker_bin, volume_name)
    if vol_err:
        msg = f"无法连接 Docker 守护进程（{vol_err}）；配置文件已更新，请确认 Docker 已启动（Linux 可加 sudo 或加入 docker 组）后重试。"
        if args.json:
            print(json.dumps({"ok": False, "error": msg, "actions": actions}, ensure_ascii=False, indent=2))
        else:
            print(f"[FAIL] {msg}", file=sys.stderr)
        return 1
    if not vol_exists:
        c_res = subprocess.run(
            [docker_bin, "volume", "create", volume_name],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            check=False,
        )
        if c_res.returncode != 0:
            msg = f"创建 Docker 卷 {volume_name} 失败: {(c_res.stderr or c_res.stdout).strip()}"
            if args.json:
                print(json.dumps({"ok": False, "error": msg, "actions": actions}, ensure_ascii=False, indent=2))
            else:
                print(f"[FAIL] {msg}", file=sys.stderr)
            return 1
        actions.append(f"volume {volume_name}: created")
    else:
        actions.append(f"volume {volume_name}: exists")

    # 4. Linux / macOS 非 root 卷权限修正（复用本机已有底座镜像，零外网拉取）
    chown_status = "skipped_root"
    if needs_chown:
        try:
            helper_img = _pick_helper_image(root, docker_bin, args.helper_image)
        except SetupError as exc:
            if args.json:
                print(json.dumps({"ok": False, "error": str(exc), "actions": actions}, ensure_ascii=False, indent=2))
            else:
                print(f"[FAIL] {exc}", file=sys.stderr)
            return 1
        if helper_img is None:
            chown_status = "deferred_no_base_image"
            warnings.append(
                f"本机尚未构建底座镜像，暂未对共享卷 {volume_name} 执行 chown -R {uid}:{gid}；"
                "请先运行 `python3 ai_src/lint.py --sync-plugins` 按提示建完底座镜像后，再重新执行本脚本完成权限修正。"
            )
        else:
            ch_res = subprocess.run(
                [
                    docker_bin,
                    "run",
                    "--rm",
                    "-u",
                    "0",
                    "-v",
                    f"{volume_name}:/target",
                    helper_img,
                    "chown",
                    "-R",
                    f"{uid}:{gid}",
                    "/target",
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
                check=False,
            )
            if ch_res.returncode != 0:
                msg = f"修正共享卷 {volume_name} 属主 ({uid}:{gid}) 失败: {(ch_res.stderr or ch_res.stdout).strip()}"
                if args.json:
                    print(json.dumps({"ok": False, "error": msg, "actions": actions}, ensure_ascii=False, indent=2))
                else:
                    print(f"[FAIL] {msg}", file=sys.stderr)
                return 1
            chown_status = f"chowned({uid}:{gid} via {helper_img})"
            actions.append(f"volume {volume_name}: {chown_status}")

    payload = {
        "ok": True,
        "root": str(root),
        "volume_name": volume_name,
        "uid": uid,
        "gid": gid,
        "override_status": override_status,
        "devcontainer_status": devc_status,
        "chown_status": chown_status,
        "actions": actions,
        "warnings": warnings,
    }
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    print(f"[OK] VS Code Dev Containers 本机初始化完成（volume={volume_name}, uid:gid={uid}:{gid}）：")
    for act in actions:
        print(f"  - {act}")
    for w in warnings:
        print(f"[WARN] {w}")
    print("后续在 VS Code 点击左下角 >< -> Reopen in Container 即可挂载共享插件卷进入容器。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
