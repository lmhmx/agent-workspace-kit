#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""声明式基础镜像检查、内容哈希校验、宿主机字体探测、UID/GID 映射与 Docker Compose 多片段编排助手（零第三方依赖）。

用法示例（在项目根目录执行）：
    python ai_src/docker_ctl.py up
    python ai_src/docker_ctl.py up --build
    python ai_src/docker_ctl.py build-base
    python ai_src/docker_ctl.py add-pkg scikit-learn
    python ai_src/docker_ctl.py add-pkg --apt graphviz
    python ai_src/docker_ctl.py down
    python ai_src/docker_ctl.py status
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import platform
import re
import subprocess
import sys
from pathlib import Path
from typing import Callable, Mapping

ROOT = Path(__file__).resolve().parent.parent


def _configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconf = getattr(stream, "reconfigure", None)
        if callable(reconf):
            try:
                reconf(encoding="utf-8", errors="replace")
            except Exception:
                pass


def detect_host_fonts_dir(
    system: str | None = None,
    env: Mapping[str, str] | None = None,
    exists_fn: Callable[[str], bool] | None = None,
) -> str:
    """自动探测宿主机字体目录；未命中时安全回退至 ./empty_fonts。"""
    sys_name = system or platform.system()
    env_map = env if env is not None else os.environ
    exists = exists_fn or (lambda p: Path(p).is_dir())

    candidates: list[str] = []
    if sys_name == "Windows":
        win_dir = env_map.get("WINDIR", "C:/Windows").replace("\\", "/").rstrip("/")
        candidates.extend([f"{win_dir}/Fonts", "C:/Windows/Fonts"])
    elif sys_name == "Darwin":
        candidates.extend(["/Library/Fonts", "/System/Library/Fonts"])
    elif sys_name == "Linux":
        candidates.extend(["/mnt/c/Windows/Fonts", "/usr/share/fonts", "/usr/local/share/fonts"])

    seen: set[str] = set()
    for cand in candidates:
        if cand in seen:
            continue
        seen.add(cand)
        if exists(cand):
            return cand
    return "./empty_fonts"


def detect_host_uid_gid(system: str | None = None) -> tuple[int, int]:
    """在 Linux / macOS 宿主机探测当前 UID/GID，避免容器产物变成 root 属主；Windows 返回 (0, 0)。"""
    sys_name = system or platform.system()
    if sys_name in ("Linux", "Darwin") and hasattr(os, "getuid") and hasattr(os, "getgid"):
        return int(os.getuid()), int(os.getgid())
    return 0, 0


def read_docker_env(root: Path) -> dict[str, str]:
    """读取 .docker/.env 中的键值对（忽略注释与空行）。"""
    env_path = root / ".docker" / ".env"
    result: dict[str, str] = {}
    if not env_path.is_file():
        return result
    for raw in env_path.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k, v = k.strip(), v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in ('"', "'"):
            v = v[1:-1]
        result[k] = v
    return result


def detect_worktree_suffix(root: Path) -> str | None:
    """若当前处于 linked git worktree（.git 为文件而非目录），返回规范化且防碰撞的短后缀用于隔离容器与镜像。"""
    git_entry = root / ".git"
    if not git_entry.is_file():
        return None
    digest = hashlib.sha256(str(root.resolve()).encode("utf-8")).hexdigest()[:6]
    raw = re.sub(r"[^a-z0-9_-]+", "-", root.name.lower()).strip("-_")
    prefix = f"{raw[:14]}-" if raw else ""
    return f"wt_{prefix}{digest}"


def _read_base_compose_names(root: Path) -> tuple[str | None, str | None]:
    compose_path = root / ".docker" / "docker-compose.yml"
    if not compose_path.is_file():
        return None, None
    txt = compose_path.read_text(encoding="utf-8")
    m_proj = re.search(r"^name:\s*(\S+)", txt, re.MULTILINE)
    m_cnt = re.search(r"^\s*container_name:\s*(\S+)", txt, re.MULTILINE)
    proj_name = m_proj.group(1).strip() if m_proj else None
    cnt_name = m_cnt.group(1).strip() if m_cnt else None
    if cnt_name:
        m_default = re.match(r"^\$\{CONTAINER_NAME:-(.+)\}$", cnt_name)
        if m_default:
            cnt_name = m_default.group(1).strip()
    return proj_name, cnt_name


def resolve_container_name(root: Path) -> str | None:
    """解析当前有效容器名（优先 .docker/.env 的 CONTAINER_NAME，否则回退 docker-compose.yml）。"""
    env_data = read_docker_env(root)
    if env_data.get("CONTAINER_NAME"):
        return env_data["CONTAINER_NAME"]
    _, base_cnt = _read_base_compose_names(root)
    suffix = detect_worktree_suffix(root)
    if base_cnt and suffix:
        return f"{base_cnt}_{suffix}"
    return base_cnt


def resolve_project_image(root: Path) -> str | None:
    env_data = read_docker_env(root)
    if env_data.get("PROJECT_IMAGE"):
        return env_data["PROJECT_IMAGE"]
    compose_path = root / ".docker" / "docker-compose.yml"
    if not compose_path.is_file():
        return None
    m_img = re.search(r"^\s*image:\s*(\S+)", compose_path.read_text(encoding="utf-8"), re.MULTILINE)
    if not m_img:
        return None
    img = m_img.group(1).strip()
    m_def = re.match(r"^\$\{PROJECT_IMAGE:-([^}]+)\}$", img)
    if m_def:
        img = m_def.group(1).strip()
    suffix = detect_worktree_suffix(root)
    if suffix:
        repo_part = img.rsplit(":", 1)[0] if ":" in img else img
        return f"{repo_part}:{suffix}"
    return img


def _resolve_active_track_for_root(root: Path, env_map: Mapping[str, str]) -> str:
    env_track = env_map.get("AI_TRACK", "").strip()
    if env_track:
        return env_track
    task_ctl_path = root / "ai_src" / "task_ctl.py"
    if not task_ctl_path.is_file():
        return ""
    try:
        spec = importlib.util.spec_from_file_location("_task_ctl_dctl", task_ctl_path)
        if spec and spec.loader:
            tmod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(tmod)
            active = tmod._collect_all_active(root, tmod._shared_state_dir(root))
            return tmod._resolve_worktree_track(root, active)
    except Exception:
        return ""
    return ""


def build_exec_cmd(
    root: Path,
    cmd_args: list[str],
    env: Mapping[str, str] | None = None,
    interactive: bool = False,
) -> list[str]:
    cname = resolve_container_name(root)
    if not cname:
        raise RuntimeError(f"无法从 {root / '.docker' / 'docker-compose.yml'} 解析容器名")
    env_map = env if env is not None else os.environ
    cmd = ["docker", "exec"]
    if interactive:
        cmd.append("-it")
    track = _resolve_active_track_for_root(root, env_map)
    if track:
        cmd.extend(["-e", f"AI_TRACK={track}"])
    tz_off = env_map.get("KIT_TZ_OFFSET", "").strip()
    if tz_off:
        cmd.extend(["-e", f"KIT_TZ_OFFSET={tz_off}"])
    cmd.append(cname)
    cmd.extend(cmd_args)
    return cmd


def write_docker_env(
    root: Path,
    fonts_dir: str | None = None,
    uid_gid: tuple[int, int] | None = None,
    container_name: str | None = None,
    project_image: str | None = None,
) -> Path:
    """将自动探测变量合并写入 .docker/.env，保留用户手动配置的 APT_MIRROR / PIP_INDEX_URL 等变量。"""
    env_path = root / ".docker" / ".env"
    env_path.parent.mkdir(parents=True, exist_ok=True)
    data = read_docker_env(root)
    if fonts_dir is not None:
        data["HOST_FONTS_DIR"] = fonts_dir
    if uid_gid is not None:
        data["HOST_UID"] = str(uid_gid[0])
        data["HOST_GID"] = str(uid_gid[1])
    if container_name:
        data["CONTAINER_NAME"] = container_name
    if project_image:
        data["PROJECT_IMAGE"] = project_image
    lines = ["# AUTO-GENERATED/UPDATED by docker_ctl.py / create_project.py (machine-local, gitignored)"]
    for k, v in data.items():
        lines.append(f"{k}={v}")
    env_path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    return env_path


def discover_compose_files(root: Path) -> list[Path]:
    """按基础层 -> 能力包片段（按 kit_manifest 顺序） -> compose.local.yml 顺序发现 Compose 文件。"""
    docker_dir = root / ".docker"
    files: list[Path] = []
    main_compose = docker_dir / "docker-compose.yml"
    if main_compose.is_file():
        files.append(main_compose)

    pack_order: list[str] = []
    manifest_path = root / "ai_docs" / "kit_manifest.json"
    if manifest_path.is_file():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
            pack_order = list(manifest.get("packs", {}).keys())
        except Exception:
            pack_order = []

    seen: set[Path] = set()
    for pname in pack_order:
        frag = docker_dir / f"compose.{pname}.yml"
        if frag.is_file() and frag not in seen:
            files.append(frag)
            seen.add(frag)

    for frag in sorted(docker_dir.glob("compose.*.yml")):
        if frag.name == "compose.local.yml" or frag in seen:
            continue
        files.append(frag)
        seen.add(frag)

    local_compose = docker_dir / "compose.local.yml"
    if local_compose.is_file():
        files.append(local_compose)
    return files


def compose_needs_host_fonts(root: Path) -> bool:
    for cp in discover_compose_files(root):
        if "HOST_FONTS_DIR" in cp.read_text(encoding="utf-8"):
            return True
    return False


def load_base_stack(root: Path) -> list[dict]:
    stack_path = root / ".docker" / "base" / "stack.json"
    if not stack_path.is_file():
        return []
    data = json.loads(stack_path.read_text(encoding="utf-8-sig"))
    return list(data.get("layers", []))


def lock_filename_for_layer(layer: dict) -> str:
    df_name = Path(str(layer.get("dockerfile", "Dockerfile.base"))).name
    stem = df_name.split(".", 1)[-1] if "." in df_name else df_name
    return f"requirements.{stem}.lock"


def compute_layer_hash(base_dir: Path, layer: dict, parent_hash: str = "") -> str:
    """计算基础镜像层的规范化内容 SHA-256（前 8 位），级联父层哈希以检测上游依赖漂移。"""
    h = hashlib.sha256()
    if parent_hash:
        h.update(b"parent:" + parent_hash.encode("utf-8") + b"\0")
    rel_files: list[str] = []
    if layer.get("dockerfile"):
        rel_files.append(str(layer["dockerfile"]))
    for extra in layer.get("extra_files", []):
        rel_files.append(Path(str(extra)).name)
    lock_name = lock_filename_for_layer(layer)
    if (base_dir / lock_name).is_file() and lock_name not in rel_files:
        rel_files.append(lock_name)

    for fname in sorted(dict.fromkeys(rel_files)):
        fp = base_dir / fname
        h.update(fname.encode("utf-8"))
        h.update(b"\0")
        if fp.is_file():
            normalized = fp.read_text(encoding="utf-8").replace("\r\n", "\n")
            h.update(normalized.encode("utf-8"))
        h.update(b"\0")
    return h.hexdigest()[:8]


def _build_arg_flags(root: Path) -> list[str]:
    env_data = read_docker_env(root)
    flags: list[str] = []
    for key in ("APT_MIRROR", "PIP_INDEX_URL"):
        if key in env_data:
            flags.extend(["--build-arg", f"{key}={env_data[key]}"])
        elif key in os.environ:
            flags.extend(["--build-arg", f"{key}={os.environ[key]}"])
    return flags


def ensure_base_images_with_state(root: Path, force_rebuild: bool = False) -> tuple[int, bool]:
    layers = load_base_stack(root)
    base_dir = root / ".docker" / "base"
    build_args = _build_arg_flags(root)
    parent_hash = ""
    rebuilt_any = False
    for idx, layer in enumerate(layers):
        image = layer["image"]
        dockerfile = base_dir / layer["dockerfile"]
        if idx > 0 and dockerfile.is_file():
            m_from = re.search(r"^\s*FROM\s+(\S+)", dockerfile.read_text(encoding="utf-8-sig"), re.MULTILINE)
            if m_from and m_from.group(1) != layers[idx - 1]["image"]:
                print(
                    f"[WARN] {dockerfile.name} FROM {m_from.group(1)} 与 stack.json 上层 {layers[idx - 1]['image']} 不一致",
                    file=sys.stderr,
                )
        expected_hash = compute_layer_hash(base_dir, layer, parent_hash=parent_hash)
        parent_hash = expected_hash
        if not force_rebuild:
            chk = subprocess.run(
                ["docker", "image", "inspect", "--format", '{{index .Config.Labels "template.content_hash"}}', image],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
            if chk.returncode == 0:
                actual_hash = chk.stdout.strip()
                if actual_hash == expected_hash:
                    print(f"[INFO] 共用基础镜像已就绪: {image} (hash={expected_hash})")
                    continue
                print(
                    f"[WARN] 共用基础镜像 {image} 内容哈希不一致"
                    f"（现存={actual_hash or '无'}，预期={expected_hash}），将自动重建..."
                )
        if not dockerfile.is_file():
            print(f"[FAIL] 缺少基础镜像 Dockerfile: {dockerfile}", file=sys.stderr)
            return 1, rebuilt_any
        hashed_tag = f"{image}-{expected_hash}"
        print(f"[INFO] 正在构建共用基础镜像 {image} (tag={hashed_tag}, 来自 {dockerfile.name})...")
        cmd = [
            "docker", "build",
            "-f", str(dockerfile),
            "-t", image,
            "-t", hashed_tag,
            "--label", f"template.content_hash={expected_hash}",
            *build_args,
            str(base_dir),
        ]
        res = subprocess.run(cmd, cwd=str(root), check=False)
        if res.returncode != 0:
            return res.returncode, rebuilt_any
        rebuilt_any = True
    return 0, rebuilt_any


def ensure_base_images(root: Path, force_rebuild: bool = False) -> int:
    rc, _ = ensure_base_images_with_state(root, force_rebuild=force_rebuild)
    return rc


def _compose_cmd(root: Path, *extra: str) -> list[str]:
    cmd = ["docker", "compose"]
    suffix = detect_worktree_suffix(root)
    if suffix:
        proj_name, _ = _read_base_compose_names(root)
        if proj_name:
            cmd.extend(["-p", f"{proj_name}-{suffix}"])
    compose_files = discover_compose_files(root)
    if not compose_files:
        compose_files = [root / ".docker" / "docker-compose.yml"]
    for cf in compose_files:
        cmd.extend(["-f", str(cf)])
    env_path = root / ".docker" / ".env"
    if env_path.is_file():
        cmd.extend(["--env-file", str(env_path)])
    cmd.extend(extra)
    return cmd


def add_packages(root: Path, packages: list[str], is_apt: bool = False) -> tuple[Path, list[str]]:
    target = root / ".docker" / ("apt-packages.txt" if is_apt else "requirements.txt")
    existing_lines = target.read_text(encoding="utf-8").splitlines() if target.is_file() else []
    existing_pkgs = {
        line.strip()
        for line in existing_lines
        if line.strip() and not line.strip().startswith("#")
    }
    added: list[str] = []
    for raw in packages:
        pkg = raw.strip()
        if not pkg or pkg in existing_pkgs:
            continue
        existing_pkgs.add(pkg)
        existing_lines.append(pkg)
        added.append(pkg)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("\n".join(existing_lines) + "\n", encoding="utf-8", newline="\n")
    return target, added


def _cmd_detect(args: argparse.Namespace) -> int:
    root = args.root.resolve()
    fonts_dir = detect_host_fonts_dir()
    uid_gid = detect_host_uid_gid()
    print(f"HOST_FONTS_DIR={fonts_dir}")
    print(f"HOST_UID={uid_gid[0]} HOST_GID={uid_gid[1]}")
    if args.write_env:
        env_path = write_docker_env(root, fonts_dir=fonts_dir, uid_gid=uid_gid)
        print(f"[OK] 已写入 {env_path}")
    return 0


def _cmd_build_base(args: argparse.Namespace) -> int:
    return ensure_base_images(args.root.resolve(), force_rebuild=True)


def _cmd_freeze_base(args: argparse.Namespace) -> int:
    root = args.root.resolve()
    layers = load_base_stack(root)
    if not layers:
        print("[FAIL] .docker/base/stack.json 未定义任何基础镜像层", file=sys.stderr)
        return 1
    target_layers = layers if args.all else [layers[-1]]
    base_dir = root / ".docker" / "base"
    for layer in target_layers:
        image = layer["image"]
        lock_path = base_dir / lock_filename_for_layer(layer)
        res = subprocess.run(
            ["docker", "run", "--rm", image, "pip", "freeze"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        if res.returncode != 0:
            print(f"[FAIL] 无法从镜像 {image} 导出 pip freeze: {res.stderr.strip()}", file=sys.stderr)
            return res.returncode or 1
        lines = [
            f"# AUTO-GENERATED by docker_ctl.py freeze-base from {image}",
            *[l.strip() for l in res.stdout.splitlines() if l.strip()],
        ]
        lock_path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
        print(f"[OK] 已导出依赖锁文件: {lock_path.relative_to(root)}")
    return 0


def _cmd_up(args: argparse.Namespace) -> int:
    root = args.root.resolve()
    rc, base_rebuilt = ensure_base_images_with_state(root, force_rebuild=False)
    if rc != 0:
        return rc
    fonts_dir = detect_host_fonts_dir() if compose_needs_host_fonts(root) else None
    uid_gid = detect_host_uid_gid()
    isolated_cnt: str | None = None
    isolated_img: str | None = None
    suffix = detect_worktree_suffix(root)
    if suffix:
        _, base_cnt = _read_base_compose_names(root)
        if base_cnt:
            isolated_cnt = f"{base_cnt}_{suffix}"
        isolated_img = resolve_project_image(root)
    env_path = write_docker_env(
        root,
        fonts_dir=fonts_dir,
        uid_gid=uid_gid,
        container_name=isolated_cnt,
        project_image=isolated_img,
    )
    if isolated_cnt:
        print(f"[INFO] 检测到 git worktree，已自动隔离容器名: {isolated_cnt} (镜像: {isolated_img or 'default'})")
    if fonts_dir:
        print(f"[INFO] 探测字体目录: {fonts_dir} -> {env_path}")

    if args.build or base_rebuilt:
        build_cmd = _compose_cmd(root, "build", *_build_arg_flags(root))
        b_res = subprocess.run(build_cmd, cwd=str(root), check=False)
        if b_res.returncode != 0:
            return b_res.returncode
    return subprocess.run(_compose_cmd(root, "up", "-d"), cwd=str(root), check=False).returncode


def _cmd_add_pkg(args: argparse.Namespace) -> int:
    root = args.root.resolve()
    target, added = add_packages(root, args.packages, is_apt=args.apt)
    if added:
        print(f"[OK] 已写入 {target.relative_to(root)}: {added}")
        if not args.apt and (root / ".docker" / "requirements.lock").is_file():
            print("[WARN] 检测到 .docker/requirements.lock 已存在；容器重建后请运行 python ai_src/docker_ctl.py freeze 刷新锁文件。")
    else:
        print(f"[INFO] 所传包均已存在于 {target.relative_to(root)}")
    if args.no_build:
        return 0
    up_args = argparse.Namespace(root=root, build=True)
    return _cmd_up(up_args)


def _cmd_down(args: argparse.Namespace) -> int:
    root = args.root.resolve()
    return subprocess.run(_compose_cmd(root, "down"), cwd=str(root), check=False).returncode


def _cmd_status(args: argparse.Namespace) -> int:
    root = args.root.resolve()
    return subprocess.run(_compose_cmd(root, "ps"), cwd=str(root), check=False).returncode


def _cmd_exec(args: argparse.Namespace) -> int:
    root = args.root.resolve()
    cmd_args = list(args.cmd_args)
    if cmd_args and cmd_args[0] == "--":
        cmd_args = cmd_args[1:]
    if not cmd_args:
        print("[FAIL] 请在 exec 后传入要在容器内执行的命令（如: python ai_src/docker_ctl.py exec -- python /workspace/ai_src/lint.py）", file=sys.stderr)
        return 1
    cname = resolve_container_name(root)
    if not cname:
        print("[FAIL] 未配置容器名，无法执行 exec", file=sys.stderr)
        return 1
    chk = subprocess.run(
        ["docker", "inspect", "-f", "{{.State.Running}}", cname],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if chk.returncode != 0 or chk.stdout.strip().lower() != "true":
        if args.auto_up:
            rc = _cmd_up(argparse.Namespace(root=root, build=False))
            if rc != 0:
                return rc
        else:
            print(f"[FAIL] 容器 {cname} 未运行；请先执行 `python ai_src/docker_ctl.py up` 或附加 `--auto-up`。", file=sys.stderr)
            return 1
    interactive = (not args.no_tty) and sys.stdin.isatty() and sys.stdout.isatty()
    exec_cmd = build_exec_cmd(root, cmd_args, interactive=interactive)
    return subprocess.run(exec_cmd, cwd=str(root), check=False).returncode


def _cmd_freeze(args: argparse.Namespace) -> int:
    root = args.root.resolve()
    image = resolve_project_image(root)
    if not image:
        print("[FAIL] 无法从 .docker/docker-compose.yml 解析项目镜像名", file=sys.stderr)
        return 1
    res = subprocess.run(
        ["docker", "run", "--rm", image, "pip", "freeze"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if res.returncode != 0:
        print(f"[FAIL] 无法从项目镜像 {image} 导出 pip freeze: {res.stderr.strip()}", file=sys.stderr)
        return res.returncode or 1
    lock_path = root / ".docker" / "requirements.lock"
    lines = [
        f"# AUTO-GENERATED by docker_ctl.py freeze from {image}",
        *[l.strip() for l in res.stdout.splitlines() if l.strip()],
    ]
    lock_path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    print(f"[OK] 已导出项目级依赖锁文件: {lock_path.relative_to(root)}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", type=Path, default=ROOT, help="项目根目录（默认当前仓库根目录）")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_det = sub.add_parser("detect-fonts", help="探测宿主机字体目录与 UID/GID")
    p_det.add_argument("--write-env", action="store_true", help="将结果写入 .docker/.env")
    p_det.set_defaults(func=_cmd_detect)

    sub.add_parser("build-base", help="显式强制重建 .docker/base/stack.json 中的共用基础镜像").set_defaults(func=_cmd_build_base)

    p_frz = sub.add_parser("freeze-base", help="从已构建基础镜像导出 pip freeze 锁文件至 .docker/base/")
    p_frz.add_argument("--all", action="store_true", help="导出 stack.json 中的全部基础镜像层（默认仅顶层）")
    p_frz.set_defaults(func=_cmd_freeze_base)

    p_up = sub.add_parser("up", help="确保基础镜像就绪并启动本项目容器")
    p_up.add_argument("--build", action="store_true", help="增量重建本项目镜像后启动")
    p_up.set_defaults(func=_cmd_up)

    p_add = sub.add_parser("add-pkg", help="追加项目增量依赖并重建本项目容器")
    p_add.add_argument("packages", nargs="+", help="待追加的 Python 包名或 APT 软件名")
    p_add.add_argument("--apt", action="store_true", help="写入 .docker/apt-packages.txt（默认写入 requirements.txt）")
    p_add.add_argument("--no-build", action="store_true", help="仅写入清单，暂不重建容器")
    p_add.set_defaults(func=_cmd_add_pkg)

    sub.add_parser("down", help="停止并移除容器").set_defaults(func=_cmd_down)
    sub.add_parser("status", help="查看容器状态").set_defaults(func=_cmd_status)

    p_exec = sub.add_parser("exec", help="在当前 worktree 对应的隔离容器内执行命令（自动透传 AI_TRACK）")
    p_exec.add_argument("--auto-up", action="store_true", help="若容器未运行则先自动拉起")
    p_exec.add_argument("--no-tty", action="store_true", help="禁用 -it 交互终端分配")
    p_exec.add_argument("cmd_args", nargs=argparse.REMAINDER, help="要在容器内执行的命令（建议前置 --）")
    p_exec.set_defaults(func=_cmd_exec)

    sub.add_parser("freeze", help="从项目镜像导出 pip freeze 锁文件至 .docker/requirements.lock").set_defaults(func=_cmd_freeze)
    return ap


def main() -> int:
    _configure_stdio()
    ap = build_parser()
    args = ap.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
