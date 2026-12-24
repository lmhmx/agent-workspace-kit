#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""模板派生与升级共用的公共引擎（纯标准库，Level 1 最底层原语，禁止依赖同包其他模块）。"""
from __future__ import annotations

import getpass
import importlib.metadata
import json
import os
import platform
import re
import subprocess
import sys
import tomllib
from datetime import timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

DIST_NAME = "agent-workspace-kit"


def _resolve_kit_roots(pkg_dir: Path | None = None) -> tuple[Path, Path, Path]:
    """解析模板根路径：优先源码仓库（含可编辑安装），否则回退已安装 wheel 内置 _bundled/。"""
    base = (pkg_dir or Path(__file__).resolve().parent).resolve()
    repo_candidate = base.parent
    if (repo_candidate / "template").is_dir() and (repo_candidate / "plugins").is_dir():
        return repo_candidate, repo_candidate / "template", repo_candidate / "plugins"
    bundled_root = base / "_bundled"
    if (bundled_root / "template").is_dir() and (bundled_root / "plugins").is_dir():
        return bundled_root, bundled_root / "template", bundled_root / "plugins"
    return repo_candidate, repo_candidate / "template", repo_candidate / "plugins"


REPO_ROOT, TEMPLATE_DIR, PLUGINS_DIR = _resolve_kit_roots()
DOCKER_BASE_DIR = Path(__file__).resolve().parent / "docker_base"
DOCKER_PROJECT_TEMPLATE_DIR = DOCKER_BASE_DIR / "project_template"

AWKIT_DIR_REL = ".awkit"
CONFIG_REL = ".awkit/config.json"
PLUGINS_DOC_REL = ".awkit/PLUGINS.md"
PROJECT_PLUGINS_REL = ".awkit/plugins"
TMP_DIR_REL = ".awkit/tmp"
DECISIONS_REL = "docs/dev/decisions.md"
DEVCONTAINER_REL = ".devcontainer/devcontainer.json"

STANDARD_DIRS = (
    "src",
    "docs",
    "docs/dev",
    ".awkit/tmp",
)
GITKEEP_DIRS = ("src", "docs")


BRIDGE_SPECS: dict[str, tuple[str, str]] = {
    "claude": (
        "CLAUDE.md",
        "<!-- AUTO-GENERATED pointer; keep <= 3 lines -->\n@AGENTS.md\n",
    ),
    "gemini": (
        "GEMINI.md",
        "<!-- AUTO-GENERATED pointer; keep <= 3 lines -->\n@AGENTS.md\n",
    ),
    "copilot": (
        ".github/copilot-instructions.md",
        "<!-- AUTO-GENERATED pointer; keep <= 3 lines -->\n请先完整阅读根目录 `AGENTS.md` 并严格遵守其中的全部规范。\n",
    ),
}

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
DIR_NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]*$")
LEFTOVER_RE = re.compile(r"\{\{(?:PROJECT_NAME|PROJECT_TITLE|PROJECT_DESC|INIT_DATE|KIT_VERSION)\}\}")

COMPOSE_REL = ".docker/compose.yml"
DOCKER_ENV_REL = ".docker/.env"
DOCKER_ENV_AUTO_MARKER = "# --- 脚本自动维护区（由 awkit plugin sync 自动探测写入） ---"
DOCKER_ENV_TEMPLATE = (
    "# 本机私有容器环境配置（已 .gitignore，严禁提交 IP/密码/密钥；AI 禁止直接读写本文件）\n"
    "# 权责分工：人类维护下方「人类配置区」的宿主机自定义变量（如栈名与镜像源）；脚本仅在「脚本自动维护区」就地合并宿主机探测项，保留全部注释与自定义键。\n"
    "# 支持变量说明：\n"
    "#   COMPOSE_PROJECT_NAME 可选：覆写 Docker Compose 栈名（默认取 .docker/compose.yml 中的项目名）\n"
    "#   APT_MIRROR           可选：构建基础镜像时的 Debian APT 镜像源（置空则回退官方源）\n"
    "#   PIP_INDEX_URL        可选：容器构建时的 PyPI 镜像源（置空则回退官方源）\n"
    "#   HOST_USER            可选：容器交互式 bash 提示符显示的用户名（默认自动探测当前宿主机用户名）\n"
    "\n"
    "# --- 人类配置区（取消注释并按本机需要填写；插件同步与容器重建严格保留） ---\n"
    "# COMPOSE_PROJECT_NAME=\n"
    "# APT_MIRROR=mirrors.tuna.tsinghua.edu.cn\n"
    "# PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple\n"
    "\n"
    f"{DOCKER_ENV_AUTO_MARKER}\n"
)
_ENV_ASSIGN_LINE_RE = re.compile(r"^(\s*)([A-Za-z_][A-Za-z0-9_]*)(\s*=)(.*)$")


def detect_host_fonts_dir(
    system: str | None = None,
    env: Mapping[str, str] | None = None,
    exists_fn: Callable[[str], bool] | None = None,
) -> str:
    """自动探测宿主机字体目录；未命中时返回空串（由插件编排回退内置空字体目录）。"""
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
    return ""


def detect_host_uid_gid(system: str | None = None) -> tuple[int, int]:
    """在 Linux / macOS 宿主机探测当前 UID/GID，避免容器产物变成 root 属主；Windows 返回 (0, 0)。"""
    sys_name = system or platform.system()
    if sys_name in ("Linux", "Darwin") and hasattr(os, "getuid") and hasattr(os, "getgid"):
        return int(os.getuid()), int(os.getgid())
    return 0, 0


def _sanitize_host_user(raw: str) -> str:
    """清洗宿主机用户名，剥离 Windows 域前缀并限制为安全字符集，便于写入 .env 与 bash PS1。"""
    cleaned = raw.strip()
    if "\\" in cleaned:
        cleaned = cleaned.rsplit("\\", 1)[-1]
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "", cleaned)
    return cleaned[:64]


def detect_host_user(env: Mapping[str, str] | None = None) -> str:
    """探测当前宿主机启动者用户名（用于容器交互式 bash 提示符显示）。"""
    if env is not None:
        raw = str(env.get("USER") or env.get("USERNAME") or env.get("LOGNAME") or "")
        return _sanitize_host_user(raw)
    raw = ""
    try:
        raw = getpass.getuser() or ""
    except Exception:
        raw = ""
    if not raw:
        raw = os.environ.get("USER") or os.environ.get("USERNAME") or ""
    return _sanitize_host_user(raw)


def parse_env_text(text: str) -> dict[str, str]:
    """解析 .env 文本中的键值对（兼容 UTF-8 BOM 并剥离成对外层引号）。"""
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
    """读取项目 .docker/.env 中的键值对（兼容 UTF-8 BOM 并剥离成对外层引号）。"""
    env_path = root / DOCKER_ENV_REL
    if not env_path.is_file():
        return {}
    try:
        return parse_env_text(env_path.read_text(encoding="utf-8-sig"))
    except OSError:
        return {}


def render_docker_env_text(
    existing_text: str | None,
    *,
    fonts_dir: str | None = None,
    uid_gid: tuple[int, int] | None = None,
    host_user: str | None = None,
) -> str:
    """按就地更新策略生成 .docker/.env 文本，完整保留全部注释、空行、示例与用户自定义键。"""
    existing_keys = set(parse_env_text(existing_text or "").keys())
    updates: dict[str, str] = {}
    removals: set[str] = set()

    if fonts_dir is not None:
        if fonts_dir:
            updates["HOST_FONTS_DIR"] = fonts_dir
        else:
            removals.add("HOST_FONTS_DIR")

    if uid_gid is not None:
        if uid_gid != (0, 0) or "HOST_UID" in existing_keys:
            updates["HOST_UID"] = str(uid_gid[0])
        if uid_gid != (0, 0) or "HOST_GID" in existing_keys:
            updates["HOST_GID"] = str(uid_gid[1])

    if host_user is not None:
        cleaned_user = _sanitize_host_user(host_user)
        if cleaned_user:
            updates["HOST_USER"] = cleaned_user
        else:
            removals.add("HOST_USER")

    if existing_text is None:
        src_lines = DOCKER_ENV_TEMPLATE.splitlines()
    else:
        src_lines = existing_text.lstrip("\ufeff").replace("\r\n", "\n").splitlines()

    new_lines: list[str] = []
    seen_updated: set[str] = set()
    for line in src_lines:
        m = _ENV_ASSIGN_LINE_RE.match(line)
        if m:
            key = m.group(2)
            if key in removals:
                continue
            if key in updates:
                if key not in seen_updated:
                    new_lines.append(f"{key}={updates[key]}")
                    seen_updated.add(key)
                continue
        new_lines.append(line)

    missing_entries = [f"{k}={v}" for k, v in updates.items() if k not in seen_updated]
    if missing_entries:
        marker_idx = next(
            (idx for idx, ln in enumerate(new_lines) if ln.strip() == DOCKER_ENV_AUTO_MARKER),
            None,
        )
        if marker_idx is not None:
            insert_at = marker_idx + 1
            while (
                insert_at < len(new_lines)
                and new_lines[insert_at].strip()
                and not new_lines[insert_at].lstrip().startswith("#")
            ):
                insert_at += 1
            new_lines[insert_at:insert_at] = missing_entries
        else:
            if new_lines and new_lines[-1].strip():
                new_lines.append("")
            new_lines.append(DOCKER_ENV_AUTO_MARKER)
            new_lines.extend(missing_entries)

    return "\n".join(new_lines) + "\n"


def write_docker_env(
    root: Path,
    fonts_dir: str | None = None,
    uid_gid: tuple[int, int] | None = None,
    host_user: str | None = None,
) -> Path:
    """创建或就地更新项目 .docker/.env（保留全部人类注释与自定义键，绝不因移除单个变量而删除文件）。"""
    env_path = root / DOCKER_ENV_REL
    env_path.parent.mkdir(parents=True, exist_ok=True)
    existing = env_path.read_text(encoding="utf-8-sig") if env_path.is_file() else None
    rendered = render_docker_env_text(
        existing,
        fonts_dir=fonts_dir,
        uid_gid=uid_gid,
        host_user=host_user,
    )
    if existing is None or existing.replace("\r\n", "\n") != rendered:
        env_path.write_text(rendered, encoding="utf-8", newline="\n")
    return env_path


def parse_default_base_image_from_compose(compose_text: str) -> str:
    m = re.search(r"^\s*BASE_IMAGE:\s*(\S+)", compose_text, re.MULTILINE)
    if m and m.group(1).strip():
        return m.group(1).strip()
    return "common-ai-base:1"


def infer_project_name(dest: Path) -> str:
    """将目录名规整为合法的项目/Compose 栈名（匹配 NAME_RE）。"""
    cleaned = re.sub(r"[^a-z0-9_-]+", "-", dest.name.lower())
    cleaned = re.sub(r"^[^a-z0-9]+", "", cleaned).strip("-_")
    if not cleaned or not NAME_RE.match(cleaned):
        return "workspace"
    return cleaned


def resolve_default_dest(explicit_dest: Path | None = None) -> Path:
    """解析默认目标项目根目录：显式传参取原路径，未传时从当前工作目录向上定位最近的 .awkit/ 根目录。"""
    if explicit_dest is not None:
        return Path(explicit_dest).resolve()
    cwd = Path.cwd().resolve()
    for cur in (cwd, *cwd.parents):
        if (cur / AWKIT_DIR_REL).is_dir():
            return cur
    return cwd


def is_in_container() -> bool:
    """判断当前是否运行在容器环境内。"""
    return os.environ.get("AWKIT_IN_CONTAINER") == "1" or Path("/.dockerenv").exists()


def configure_stdio() -> None:
    """强制标准输出/错误流使用 UTF-8，避免 Windows GBK 控制台输出 Unicode 符号崩溃。"""
    for stream in (sys.stdout, sys.stderr):
        reconf = getattr(stream, "reconfigure", None)
        if callable(reconf):
            try:
                reconf(encoding="utf-8", errors="replace")
            except Exception:
                pass


def get_tz() -> timezone:
    return timezone(timedelta(hours=int(os.environ.get("KIT_TZ_OFFSET", "8"))))


def parse_base_image(compose_path: Path | None = None) -> str:
    """从 awkit/docker_base/project_template/compose.yml 的 BASE_IMAGE 读取默认基础镜像名，找不到时回退 common-ai-base:1。"""
    target = compose_path or (DOCKER_PROJECT_TEMPLATE_DIR / "compose.yml")
    if not target.is_file():
        return "common-ai-base:1"
    return str(parse_default_base_image_from_compose(target.read_text(encoding="utf-8-sig")))


def parse_kit_version() -> str:
    """从唯一真源 pyproject.toml 读取当前模板语义化版本号；wheel 安装态回退已安装分发包元数据。"""
    pp_path = REPO_ROOT / "pyproject.toml"
    if pp_path.is_file():
        data = tomllib.loads(pp_path.read_text(encoding="utf-8-sig"))
        raw = str((data.get("project") or {}).get("version") or "").strip()
        if not raw or _parse_semver(raw) is None:
            raise RuntimeError(f"pyproject.toml 中 project.version 缺失或非合法语义化版本: {raw!r}")
        return raw
    try:
        raw = importlib.metadata.version(DIST_NAME).strip()
    except importlib.metadata.PackageNotFoundError as exc:
        raise RuntimeError(
            f"未找到版本号唯一真源 pyproject.toml ({pp_path}) 且未检测到已安装分发包 {DIST_NAME!r}"
        ) from exc
    if not raw or _parse_semver(raw) is None:
        raise RuntimeError(f"已安装分发包 {DIST_NAME!r} 的版本号非合法语义化版本: {raw!r}")
    return raw


def read_project_config(dest: Path, *, strict: bool = True) -> dict[str, Any]:
    """读取项目 .awkit/config.json（缺失时返回空字典；strict=True 时解析失败抛 ValueError）。"""
    cfg_path = dest / CONFIG_REL
    if not cfg_path.is_file():
        return {}
    try:
        data = json.loads(cfg_path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        if strict:
            raise ValueError(f"{CONFIG_REL} 解析失败: {exc}") from exc
        return {}
    if not isinstance(data, dict):
        if strict:
            raise ValueError(f"{CONFIG_REL} 根节点必须是 JSON 对象")
        return {}
    return data


def write_project_config(dest: Path, cfg: dict[str, Any]) -> Path:
    cfg_path = dest / CONFIG_REL
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    return cfg_path


def _read_direct_url_info() -> dict:
    try:
        raw = importlib.metadata.distribution(DIST_NAME).read_text("direct_url.json")
    except Exception:
        return {}
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def get_kit_commit() -> str:
    if (REPO_ROOT / ".git").exists():
        try:
            res = subprocess.run(
                ["git", "rev-parse", "--short", "HEAD"],
                cwd=str(REPO_ROOT),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
        except OSError:
            res = None
        if res is not None and res.returncode == 0 and res.stdout.strip():
            return res.stdout.strip()
    vcs_info = _read_direct_url_info().get("vcs_info")
    if isinstance(vcs_info, dict):
        commit_id = str(vcs_info.get("commit_id") or "").strip()
        if re.match(r"^[0-9a-fA-F]{7,40}$", commit_id):
            return commit_id[:7].lower()
    return "unknown"


def _parse_semver(ver: str) -> tuple[int, int, int] | None:
    m = re.match(r"^v?(\d+)\.(\d+)\.(\d+)$", ver.strip())
    if not m:
        return None
    return int(m.group(1)), int(m.group(2)), int(m.group(3))


parse_semver = _parse_semver


def parse_bridges(raw: str) -> list[str]:
    if not raw or not raw.strip():
        return []
    tokens = [x.strip().lower() for x in raw.split(",") if x.strip()]
    if "all" in tokens:
        return list(BRIDGE_SPECS.keys())
    unknown = [t for t in tokens if t not in BRIDGE_SPECS]
    if unknown:
        raise ValueError(f"未知工具桥接选项 {unknown}（可选: all 或 {list(BRIDGE_SPECS)}）")
    return list(dict.fromkeys(tokens))


def write_bridge_files(dest: Path, bridges: list[str], *, overwrite: bool = True) -> list[str]:
    written: list[str] = []
    for key in bridges:
        rel, content = BRIDGE_SPECS[key]
        fp = dest / rel
        if not overwrite and (fp.exists() or fp.is_symlink()):
            continue
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text(content, encoding="utf-8", newline="\n")
        written.append(rel)
    return written


def build_devcontainer_json(project_title: str) -> str:
    payload = {
        "name": project_title,
        "dockerComposeFile": ["../.docker/compose.yml"],
        "service": "box",
        "workspaceFolder": "/workspace",
        "overrideCommand": False,
        "shutdownAction": "none",
    }
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def write_devcontainer_file(dest: Path, project_title: str) -> Path:
    fp = dest / DEVCONTAINER_REL
    fp.parent.mkdir(parents=True, exist_ok=True)
    fp.write_text(build_devcontainer_json(project_title), encoding="utf-8", newline="\n")
    return fp


KNOWN_CONFIG_KEYS: frozenset[str] = frozenset({"plugins", "checks"})
CHECK_NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$")


def collect_git_status(
    root: Path,
    paths: Sequence[str] | None = None,
    *,
    untracked_files: str = "all",
) -> tuple[bool, list[tuple[str, str, list[str]]]]:
    """使用 `git status --porcelain -z` 解析工作区状态，返回 (is_git, [(x, y, paths), ...])。

    注意 `-z` 模式下重命名/复制条目输出顺序为 `XY <dest>\\0<orig>\\0`，本函数将其归一化为 `[orig, dest]`。
    """
    cmd = ["git", "-c", "core.quotepath=false", "status", "--porcelain", "-z", f"-u{untracked_files}"]
    if paths:
        cmd.extend(["--", *paths])
    try:
        res = subprocess.run(
            cmd,
            cwd=str(root),
            capture_output=True,
            check=False,
        )
    except OSError:
        return False, []
    if res.returncode != 0:
        return False, []

    raw_bytes = res.stdout or b""
    tokens = raw_bytes.split(b"\x00")
    entries: list[tuple[str, str, list[str]]] = []
    idx = 0
    while idx < len(tokens):
        tok_b = tokens[idx]
        idx += 1
        if not tok_b:
            continue
        tok = tok_b.decode("utf-8", errors="replace")
        if len(tok) < 4:
            continue
        x = tok[0]
        y = tok[1]
        first_path = tok[3:].replace("\\", "/")
        if x in ("R", "C") or y in ("R", "C"):
            orig_path = ""
            if idx < len(tokens):
                orig_path = tokens[idx].decode("utf-8", errors="replace").replace("\\", "/")
                idx += 1
            norm_paths = [p for p in (orig_path, first_path) if p]
        else:
            norm_paths = [first_path] if first_path else []
        if norm_paths:
            entries.append((x, y, norm_paths))
    return True, entries


def validate_project_config(cfg: dict[str, Any]) -> tuple[list[str], list[str]]:
    """校验 `.awkit/config.json` 已知顶层字段类型与未知键，返回 (errors, warnings)。"""
    errors: list[str] = []
    warnings: list[str] = []

    unknown = sorted(k for k in cfg.keys() if k not in KNOWN_CONFIG_KEYS)
    if unknown:
        warnings.append(f"{CONFIG_REL} 包含未知顶层配置键（可能存在拼写错误）: {unknown}")

    if "plugins" in cfg and cfg["plugins"] is not None:
        val = cfg["plugins"]
        if not isinstance(val, list) or not all(isinstance(x, str) and x.strip() for x in val):
            errors.append(f"{CONFIG_REL} 的 plugins 必须是非空字符串列表")

    if "checks" in cfg and cfg["checks"] is not None:
        if not isinstance(cfg["checks"], dict):
            errors.append(f"{CONFIG_REL} 的 checks 必须是 JSON 对象")

    return errors, warnings


def list_check_specs(root: Path, *, config: dict[str, Any] | None = None) -> dict[str, dict[str, Any]]:
    """读取并校验 `.awkit/config.json` 中的可选 `checks` 映射。"""
    cfg = config if config is not None else read_project_config(root, strict=True)
    if not cfg:
        return {}

    raw_checks = cfg.get("checks")
    if raw_checks is None:
        return {}
    if not isinstance(raw_checks, dict):
        raise ValueError(f"{CONFIG_REL} 的 checks 字段必须是对象（{{name: cmd | {{cmd, desc}}}}）")

    specs: dict[str, dict[str, Any]] = {}
    for raw_name, raw_val in raw_checks.items():
        name = str(raw_name).strip()
        if not name or not CHECK_NAME_RE.match(name):
            raise ValueError(f"{CONFIG_REL} checks 名称非法: {raw_name!r}")
        if isinstance(raw_val, str):
            cmd = raw_val.strip()
            if not cmd:
                raise ValueError(f"{CONFIG_REL} checks.{name} 命令不能为空")
            specs[name] = {"name": name, "cmd": cmd, "desc": ""}
            continue
        if not isinstance(raw_val, dict):
            raise ValueError(f"{CONFIG_REL} checks.{name} 必须是命令字符串或对象")
        cmd = str(raw_val.get("cmd", "")).strip()
        if not cmd:
            raise ValueError(f"{CONFIG_REL} checks.{name}.cmd 不能为空")
        desc = str(raw_val.get("desc", "")).strip()
        specs[name] = {"name": name, "cmd": cmd, "desc": desc}
    return specs
