#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""模板派生与升级共用的公共引擎（v0.6.0，纯标准库，单源复用 _plugin_runtime.py）。"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import platform
import re
import subprocess
import sys
import urllib.parse
from datetime import timedelta, timezone
from pathlib import Path
from types import ModuleType
from typing import Callable, Mapping

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
TEMPLATE_DIR = REPO_ROOT / "template"
PLUGINS_DIR = REPO_ROOT / "plugins"

STANDARD_DIRS = (
    "src",
    "docs",
    "reference",
    "deliverables",
    "ai_docs/topics",
    "ai_plugins",
    ".ai-tmp",
)
GITKEEP_DIRS = tuple(d for d in STANDARD_DIRS if d != ".ai-tmp")

MANIFEST_REL = "ai_docs/.kit-manifest.json"
DEVCONTAINER_REL = ".devcontainer/devcontainer.json"
COMPOSE_REL = ".docker/compose.yml"
DOCKER_ENV_REL = ".docker/.env"

BASE_MANAGED_FILES: tuple[str, ...] = (
    "ai_src/lint.py",
    "ai_src/hook_bus.py",
    "ai_src/lint_checks/__init__.py",
    "ai_src/lint_checks/_plugin_runtime.py",
    "ai_src/lint_checks/check_governance.py",
    ".docker/compose.yml",
    ".docker/Dockerfile.dockerignore",
    ".docker/base/Dockerfile.base",
    ".docker/base/requirements.base.txt",
)

# 现代 Cursor/Codex/Antigravity/Copilot/Claude Code(>=2.1.277) 均原生读取 AGENTS.md；
# 工具桥接默认关闭：claude/gemini 供旧版客户端或串联 CLAUDE.local.md 使用，copilot 仅作旧版兼容。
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
LEFTOVER_RE = re.compile(r"\{\{(?:PROJECT_NAME|PROJECT_TITLE|PROJECT_DESC|INIT_DATE)\}\}")
PART_A_RE = re.compile(r"(<!--\s*KIT:PART-A BEGIN[^>]*-->.*?<!--\s*KIT:PART-A END\s*-->)", re.DOTALL)
TOOLS_MANAGED_RE = re.compile(
    r"(<!--\s*KIT:TOOLS-MANAGED BEGIN\s*-->.*?<!--\s*KIT:TOOLS-MANAGED END\s*-->)",
    re.DOTALL,
)
PLUGINS_INCLUDE_BEGIN = "# KIT:PLUGINS-INCLUDE BEGIN"
PLUGINS_INCLUDE_END = "# KIT:PLUGINS-INCLUDE END"
_SCP_REMOTE_RE = re.compile(
    r"^(?P<user>[^/@:\s]+)(?::(?P<password>[^/@\s]*))?@(?P<host>[A-Za-z0-9._-]+):(?P<path>[^\s]+)$"
)

_PLUGIN_RUNTIME_CACHE: tuple[Path, ModuleType] | None = None


def get_plugin_runtime() -> ModuleType:
    """动态加载 template/ai_src/lint_checks/_plugin_runtime.py（单一真源，避免双份实现）。"""
    global _PLUGIN_RUNTIME_CACHE
    runtime_path = (TEMPLATE_DIR / "ai_src" / "lint_checks" / "_plugin_runtime.py").resolve()
    if _PLUGIN_RUNTIME_CACHE is not None and _PLUGIN_RUNTIME_CACHE[0] == runtime_path:
        return _PLUGIN_RUNTIME_CACHE[1]
    if not runtime_path.is_file():
        raise FileNotFoundError(f"未找到单源插件运行时模块: {runtime_path}")
    mod_name = "_awkit_plugin_runtime"
    spec = importlib.util.spec_from_file_location(mod_name, runtime_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"无法为 {runtime_path} 创建模块加载器")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[mod_name] = mod
    spec.loader.exec_module(mod)
    _PLUGIN_RUNTIME_CACHE = (runtime_path, mod)
    return mod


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
    """从 template/.docker/compose.yml 的 base-image 服务读取基础镜像名，找不到时回退 common-ai-base:0.6。"""
    target = compose_path or (TEMPLATE_DIR / COMPOSE_REL)
    if not target.is_file():
        return "common-ai-base:0.6"
    lines = target.read_text(encoding="utf-8").splitlines()
    in_base = False
    base_indent = 0
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(line) - len(line.lstrip(" "))
        if not in_base:
            if re.match(r"^\s*base-image:\s*(?:#.*)?$", line):
                in_base = True
                base_indent = indent
            continue
        if indent <= base_indent:
            break
        m_img = re.match(r"^\s*image:\s*(\S+)", line)
        if m_img:
            img = m_img.group(1).strip().strip("'\"")
            if img:
                return img
    return "common-ai-base:0.6"


def detect_host_fonts_dir(
    system: str | None = None,
    env: Mapping[str, str] | None = None,
    exists_fn: Callable[[str], bool] | None = None,
) -> str:
    """自动探测宿主机字体目录；未命中时返回空串（由 compose.plugin.yml 回退内置空字体目录）。"""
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
        result[k] = v
    return result


def read_docker_env(root: Path) -> dict[str, str]:
    """读取项目 .docker/.env 中的键值对（兼容 UTF-8 BOM 并剥离成对外层引号）。"""
    env_path = root / DOCKER_ENV_REL
    if not env_path.is_file():
        return {}
    return parse_env_text(env_path.read_text(encoding="utf-8-sig"))


def write_docker_env(
    root: Path,
    fonts_dir: str | None = None,
    uid_gid: tuple[int, int] | None = None,
) -> Path:
    """将自动探测变量合并写入项目 .docker/.env，保留用户手动配置的已有键。"""
    env_path = root / DOCKER_ENV_REL
    env_path.parent.mkdir(parents=True, exist_ok=True)
    data = read_docker_env(root)
    if fonts_dir is not None:
        if fonts_dir:
            data["HOST_FONTS_DIR"] = fonts_dir
        else:
            data.pop("HOST_FONTS_DIR", None)
    if uid_gid is not None:
        data["HOST_UID"] = str(uid_gid[0])
        data["HOST_GID"] = str(uid_gid[1])
    lines = ["# AUTO-GENERATED/UPDATED by awkit (machine-local, gitignored)"]
    for k, v in data.items():
        lines.append(f"{k}={v}")
    env_path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    return env_path


read_root_env = read_docker_env
write_root_env = write_docker_env


def parse_kit_version() -> str:
    txt = (TEMPLATE_DIR / "AGENTS.md").read_text(encoding="utf-8")
    m = re.search(r"\*\*模板基线\*\*[^`]*`v(\d+\.\d+\.\d+)`", txt)
    if not m:
        raise RuntimeError("无法从 template/AGENTS.md 文首解析模板基线版本号")
    return m.group(1)


def get_kit_commit() -> str:
    if not (REPO_ROOT / ".git").exists():
        return "unknown"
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
        return "unknown"
    if res.returncode == 0 and res.stdout.strip():
        return res.stdout.strip()
    return "unknown"


def sanitize_git_remote(url: str) -> str:
    """清理 Git 远端 URL：剥离 user:pass@ 凭证与查询参数，拒绝任何本地文件系统路径。"""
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
    """读取模板仓库 origin 远端 URL（已剥离凭证；无远端或本地路径返回空串）。"""
    root = repo_root or REPO_ROOT
    if not (root / ".git").exists():
        return ""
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
        return ""
    if res.returncode != 0 or not res.stdout.strip():
        return ""
    return sanitize_git_remote(res.stdout.strip())


def normalize_compose_for_hash(text: str) -> str:
    """将 .docker/compose.yml 中的 # KIT:PLUGINS-INCLUDE 区块归一为空标记（委托单源 _plugin_runtime）。"""
    return str(get_plugin_runtime().normalize_compose_for_hash(text))


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.replace("\r\n", "\n").encode("utf-8")).hexdigest()


def sha256_file(path: Path) -> str:
    try:
        return sha256_text(path.read_text(encoding="utf-8"))
    except UnicodeDecodeError:
        return hashlib.sha256(path.read_bytes()).hexdigest()


def sha256_managed_file(path: Path, rel: str) -> str:
    """计算受管文件哈希（对 .docker/compose.yml 归一 # KIT:PLUGINS-INCLUDE 区块）。"""
    if rel == COMPOSE_REL:
        return sha256_text(normalize_compose_for_hash(path.read_text(encoding="utf-8")))
    return sha256_file(path)


def sha256_dir(plugin_dir: Path) -> str:
    """对插件目录计算确定性 SHA-256（委托单源 _plugin_runtime）。"""
    return str(get_plugin_runtime().sha256_dir(plugin_dir))


def extract_part_a(agents_text: str) -> tuple[str, int, int] | None:
    m = PART_A_RE.search(agents_text)
    if not m:
        return None
    return m.group(1), m.start(1), m.end(1)


def extract_sec0_normalized(agents_text: str) -> str:
    m = PART_A_RE.search(agents_text)
    if m:
        head = agents_text[: m.start(1)]
    else:
        m_pa = re.search(r"^# Part A\b", agents_text, re.MULTILINE)
        head = agents_text[: m_pa.start()] if m_pa else agents_text
    head = re.sub(r"^> \*\*模板基线\*\*.*$", "> **模板基线**", head, count=1, flags=re.MULTILINE)
    return head.replace("\r\n", "\n").strip()


def extract_tools_managed(tools_text: str) -> tuple[str, int, int] | None:
    m = TOOLS_MANAGED_RE.search(tools_text)
    if not m:
        return None
    return m.group(1), m.start(1), m.end(1)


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
    old = path.read_text(encoding="utf-8") if path.is_file() else ""
    existing_set = {l.strip() for l in old.splitlines() if l.strip()}
    to_add = [l for l in lines if not l.strip() or l.strip() not in existing_set]
    if not any(l.strip() for l in to_add):
        return []
    sep = "\n" if old and not old.endswith("\n") else ""
    extra = ("\n" if old.strip() else "") + "\n".join(to_add) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(old + sep + extra, encoding="utf-8", newline="\n")
    return to_add


def build_manifest(
    dest: Path,
    kit_version: str,
    kit_commit: str,
    project_name: str,
    project_title: str,
    project_desc: str,
    base_image: str,
    plugins_meta: dict[str, dict[str, str]] | None = None,
    bridges: list[str] | None = None,
    part_a_override: str | None = None,
    resolved_conflicts: dict[str, dict] | None = None,
    devcontainer: bool = False,
    applied_migrations: list[str] | None = None,
    kit_source: str | None = None,
) -> dict:
    agents_txt = (dest / "AGENTS.md").read_text(encoding="utf-8")
    pa = extract_part_a(agents_txt)
    part_a_hash = sha256_text(pa[0]) if pa else ""
    sec0_hash = sha256_text(extract_sec0_normalized(agents_txt))

    managed_hashes: dict[str, str] = {}
    for rel in BASE_MANAGED_FILES:
        fp = dest / rel
        if fp.is_file():
            managed_hashes[rel] = sha256_managed_file(fp, rel)

    manifest: dict = {
        "schema_version": 2,
        "kit_version": kit_version,
        "kit_commit": kit_commit,
    }
    clean_source = sanitize_git_remote(kit_source or "")
    if clean_source:
        manifest["kit_source"] = clean_source

    normalized_plugins: dict[str, dict[str, str]] = {}
    for pid in sorted(plugins_meta or {}):
        entry = (plugins_meta or {})[pid]
        normalized_plugins[pid] = {
            "version": str(entry.get("version", "1.0.0")),
            "source": str(entry.get("source", "local")),
            "digest": str(entry.get("digest", "")),
        }

    manifest.update(
        {
            "project": {
                "name": project_name,
                "title": project_title,
                "desc": project_desc,
                "base_image": base_image,
            },
            "plugins": normalized_plugins,
            "bridges": list(bridges or []),
            "devcontainer": bool(devcontainer),
            "applied_migrations": list(dict.fromkeys(applied_migrations or [])),
            "part_a": {
                "sha256": part_a_hash,
                "sec0_sha256": sec0_hash,
                "override": part_a_override,
            },
            "managed": managed_hashes,
            "upgrade_status": "complete",
            "pending_conflicts": [],
            "resolved_conflicts": dict(resolved_conflicts or {}),
        }
    )
    return manifest


def resolve_manifest_path(dest: Path) -> Path | None:
    cur = dest / MANIFEST_REL
    return cur if cur.is_file() else None


def write_manifest(dest: Path, manifest: dict) -> Path:
    mp = dest / MANIFEST_REL
    mp.parent.mkdir(parents=True, exist_ok=True)
    mp.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    return mp
