#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""模板派生与升级共用的公共引擎（纯标准库，直接复用 awkit.plugin_runtime）。"""
from __future__ import annotations

import hashlib
import importlib.metadata
import json
import os
import re
import subprocess
import sys
import tomllib
import urllib.parse
from datetime import timedelta, timezone
from pathlib import Path
from typing import Any

from . import plugin_runtime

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
PROJECT_PLUGINS_REL = ".awkit/plugins"
PROJECT_TASKS_REL = "docs/dev/tasks"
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
_SCP_REMOTE_RE = re.compile(
    r"^(?P<user>[^/@:\s]+)(?::(?P<password>[^/@\s]*))?@(?P<host>[A-Za-z0-9._-]+):(?P<path>[^\s]+)$"
)

COMPOSE_REL: str = plugin_runtime.COMPOSE_REL
DOCKER_ENV_REL: str = plugin_runtime.DOCKER_ENV_REL
DOCKER_ENV_AUTO_MARKER: str = plugin_runtime.DOCKER_ENV_AUTO_MARKER
DOCKER_ENV_TEMPLATE: str = plugin_runtime.DOCKER_ENV_TEMPLATE

detect_host_fonts_dir = plugin_runtime.detect_host_fonts_dir
detect_host_uid_gid = plugin_runtime.detect_host_uid_gid
parse_env_text = plugin_runtime.parse_env_text
read_docker_env = plugin_runtime.read_docker_env
render_docker_env_text = plugin_runtime.render_docker_env_text
write_docker_env = plugin_runtime.write_docker_env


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
    return str(plugin_runtime.parse_default_base_image_from_compose(target.read_text(encoding="utf-8-sig")))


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


def read_project_config(dest: Path) -> dict[str, Any]:
    """读取项目 .awkit/config.json（缺失时返回空字典）。"""
    cfg_path = dest / CONFIG_REL
    if not cfg_path.is_file():
        return {}
    try:
        data = json.loads(cfg_path.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def read_plugin_config(dest: Path, plugin_id: str) -> dict[str, Any]:
    """读取项目 .awkit/config.json 中 plugins.<plugin_id> 的项目级默认配置。"""
    cfg = read_project_config(dest)
    plugins_cfg = cfg.get("plugins")
    if isinstance(plugins_cfg, dict):
        pcfg = plugins_cfg.get(plugin_id)
        if isinstance(pcfg, dict):
            return dict(pcfg)
    return {}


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


def sanitize_git_remote(url: str) -> str:
    raw = (url or "").strip()
    if not raw:
        return ""
    if "://" in raw:
        parsed = urllib.parse.urlsplit(raw)
        scheme = parsed.scheme.lower()
        if scheme not in ("http", "https", "ssh", "git"):
            return ""
        host = parsed.hostname
        if not host:
            return ""
        hostport = f"[{host}]" if ":" in host else host
        try:
            port = parsed.port
        except ValueError:
            return ""
        if port is not None:
            hostport = f"{hostport}:{port}"
        return urllib.parse.urlunsplit((scheme, hostport, parsed.path, "", ""))

    m_scp = _SCP_REMOTE_RE.match(raw)
    if m_scp:
        host = m_scp.group("host")
        path = m_scp.group("path")
        if len(host) <= 1 or "\\" in path:
            return ""
        if m_scp.group("password") is not None:
            return f"{host}:{path}"
        return f"{m_scp.group('user')}@{host}:{path}"

    return ""


def get_kit_source(repo_root: Path | None = None) -> str:
    root = repo_root or REPO_ROOT
    if (root / ".git").exists():
        try:
            res = subprocess.run(
                ["git", "-C", str(root), "remote", "get-url", "origin"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
        except OSError:
            res = None
        if res is not None and res.returncode == 0 and res.stdout.strip():
            return sanitize_git_remote(res.stdout.strip())
    if repo_root is None:
        raw_url = _read_direct_url_info().get("url")
        if isinstance(raw_url, str) and raw_url.strip():
            return sanitize_git_remote(raw_url)
    return ""


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.replace("\r\n", "\n").encode("utf-8")).hexdigest()


def sha256_file(path: Path) -> str:
    try:
        return sha256_text(path.read_text(encoding="utf-8"))
    except UnicodeDecodeError:
        return hashlib.sha256(path.read_bytes()).hexdigest()


def _parse_semver(ver: str) -> tuple[int, int, int] | None:
    m = re.match(r"^(\d+)\.(\d+)\.(\d+)", ver.strip().lstrip("v"))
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


def write_bridge_files(dest: Path, bridges: list[str]) -> list[str]:
    written: list[str] = []
    for key in bridges:
        rel, content = BRIDGE_SPECS[key]
        fp = dest / rel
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


def append_lines(path: Path, lines: list[str]) -> list[str]:
    if not lines:
        return []
    old = path.read_text(encoding="utf-8-sig") if path.is_file() else ""
    existing_set = {l.strip() for l in old.splitlines() if l.strip()}
    to_add = [l for l in lines if not l.strip() or l.strip() not in existing_set]
    if not any(l.strip() for l in to_add):
        return []
    sep = "\n" if old and not old.endswith("\n") else ""
    extra = ("\n" if old.strip() else "") + "\n".join(to_add) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(old + sep + extra, encoding="utf-8", newline="\n")
    return to_add
