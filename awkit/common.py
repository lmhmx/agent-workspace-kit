#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""模板派生与升级共用的公共引擎（纯标准库，单源复用 _plugin_runtime.py）。"""
from __future__ import annotations

import hashlib
import importlib.metadata
import importlib.util
import json
import os
import re
import subprocess
import sys
import tomllib
import urllib.parse
from datetime import timedelta, timezone
from pathlib import Path
from types import ModuleType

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
WORKSPACE_REL = "ai_docs/WORKSPACE.md"
DEVCONTAINER_REL = ".devcontainer/devcontainer.json"

BASE_MANAGED_FILES: tuple[str, ...] = (
    "ai_docs/WORKSPACE.md",
    "ai_src/lint.py",
    "ai_src/hook_bus.py",
    "ai_src/hook_utils.py",
    "ai_src/lint_checks/__init__.py",
    "ai_src/lint_checks/_plugin_runtime.py",
    "ai_src/lint_checks/check_governance.py",
    ".docker/compose.yml",
    ".docker/Dockerfile.dockerignore",
    ".docker/base/Dockerfile.base",
    ".docker/base/requirements.base.txt",
)

DOCKER_SEED_FILES: tuple[str, ...] = (
    ".docker/Dockerfile",
    ".docker/requirements.txt",
    ".docker/apt-packages.txt",
)


def managed_files_for_project(docker_enabled: bool = True) -> tuple[str, ...]:
    """返回指定运行模式下的受管文件清单（docker_enabled=False 时排除 .docker/*）。"""
    if docker_enabled:
        return BASE_MANAGED_FILES
    return tuple(p for p in BASE_MANAGED_FILES if not p.startswith(".docker/"))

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
LEFTOVER_RE = re.compile(r"\{\{(?:PROJECT_NAME|PROJECT_TITLE|PROJECT_DESC|INIT_DATE|KIT_VERSION)\}\}")
PART_A_RE = re.compile(r"(<!--\s*KIT:PART-A BEGIN[^>]*-->.*?<!--\s*KIT:PART-A END\s*-->)", re.DOTALL)
TOOLS_MANAGED_RE = re.compile(
    r"(<!--\s*KIT:TOOLS-MANAGED BEGIN\s*-->.*?<!--\s*KIT:TOOLS-MANAGED END\s*-->)",
    re.DOTALL,
)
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


# 直接委托单源 _plugin_runtime.py 的路径常量与 .docker/.env 就地读写工具（零重复实现）
_plugin_runtime: ModuleType = get_plugin_runtime()

COMPOSE_REL: str = _plugin_runtime.COMPOSE_REL
DOCKER_ENV_REL: str = _plugin_runtime.DOCKER_ENV_REL
DOCKER_ENV_AUTO_MARKER: str = _plugin_runtime.DOCKER_ENV_AUTO_MARKER
DOCKER_ENV_TEMPLATE: str = _plugin_runtime.DOCKER_ENV_TEMPLATE
PLUGINS_INCLUDE_BEGIN: str = _plugin_runtime.PLUGINS_INCLUDE_BEGIN
PLUGINS_INCLUDE_END: str = _plugin_runtime.PLUGINS_INCLUDE_END

detect_host_fonts_dir = _plugin_runtime.detect_host_fonts_dir
detect_host_uid_gid = _plugin_runtime.detect_host_uid_gid
parse_env_text = _plugin_runtime.parse_env_text
read_docker_env = _plugin_runtime.read_docker_env
render_docker_env_text = _plugin_runtime.render_docker_env_text
write_docker_env = _plugin_runtime.write_docker_env

read_root_env = read_docker_env
write_root_env = write_docker_env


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
    """从 template/.docker/compose.yml 的 base-image 服务读取基础镜像名，找不到时回退 common-ai-base:1。"""
    target = compose_path or (TEMPLATE_DIR / COMPOSE_REL)
    if not target.is_file():
        return "common-ai-base:1"
    return str(get_plugin_runtime().parse_default_base_image_from_compose(target.read_text(encoding="utf-8-sig")))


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


def _read_direct_url_info() -> dict:
    """读取 PEP 610 安装元数据 direct_url.json（供 pip install git+... wheel 态解析 commit 与来源 URL）。"""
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
    """读取模板仓库 origin 远端 URL（已剥离凭证；wheel 态回退 PEP 610 direct_url.json；无远端或本地路径返回空串）。"""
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


def normalize_compose_for_hash(text: str) -> str:
    """将 .docker/compose.yml 中的插件受管区块（# KIT:PLUGINS-INCLUDE / # KIT:BOX-BASE-IMAGE / # KIT:BOX-VOLUMES）归一为空标记（委托单源 _plugin_runtime）。"""
    return str(get_plugin_runtime().normalize_compose_for_hash(text))


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.replace("\r\n", "\n").encode("utf-8")).hexdigest()


def sha256_file(path: Path) -> str:
    try:
        return sha256_text(path.read_text(encoding="utf-8"))
    except UnicodeDecodeError:
        return hashlib.sha256(path.read_bytes()).hexdigest()


def sha256_managed_file(path: Path, rel: str) -> str:
    """计算受管文件哈希（对 .docker/compose.yml 归一 # KIT:PLUGINS-INCLUDE / # KIT:BOX-BASE-IMAGE / # KIT:BOX-VOLUMES 区块）。"""
    if rel == COMPOSE_REL:
        return sha256_text(normalize_compose_for_hash(path.read_text(encoding="utf-8-sig")))
    return sha256_file(path)


def sha256_dir(plugin_dir: Path) -> str:
    """对插件目录计算确定性 SHA-256（委托单源 _plugin_runtime）。"""
    return str(get_plugin_runtime().sha256_dir(plugin_dir))


def extract_part_a(agents_text: str) -> tuple[str, int, int] | None:
    m = PART_A_RE.search(agents_text)
    if not m:
        return None
    return m.group(1), m.start(1), m.end(1)


def find_sec0_end(agents_text: str) -> int:
    """定位 `0. 阅读须知` 的结束偏移（兼容 Part A 在前或 Part B 在前两种布局）。"""
    candidates: list[int] = []
    m = PART_A_RE.search(agents_text)
    if m:
        candidates.append(m.start(1))
    m_pa = re.search(r"^# Part A\b", agents_text, re.MULTILINE)
    if m_pa:
        candidates.append(m_pa.start())
    m_pb = re.search(r"^# Part B\b", agents_text, re.MULTILINE)
    if m_pb:
        candidates.append(m_pb.start())
    return min(candidates) if candidates else len(agents_text)


def extract_sec0_normalized(agents_text: str) -> str:
    head = agents_text[: find_sec0_end(agents_text)]
    head = re.sub(r"^> \*\*模板基线\*\*.*$", "> **模板基线**", head, count=1, flags=re.MULTILINE)
    return head.replace("\r\n", "\n").strip()


def splice_agents_managed(
    cur_agents: str,
    new_agents: str,
    new_pa: tuple[str, int, int],
    cur_pa: tuple[str, int, int],
) -> str:
    """在保留用户 Part B 的前提下，更新 AGENTS.md 的 `0. 阅读须知` 与 `Part A`（兼容前后顺序）。"""
    new_sec0_end = find_sec0_end(new_agents)
    cur_sec0_end = find_sec0_end(cur_agents)
    if cur_pa[1] < cur_sec0_end:
        return new_agents[: new_pa[2]] + cur_agents[cur_pa[2] :]
    return new_agents[:new_sec0_end] + cur_agents[cur_sec0_end : cur_pa[1]] + new_pa[0] + cur_agents[cur_pa[2] :]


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
    docker: bool = True,
) -> dict:
    agents_txt = (dest / "AGENTS.md").read_text(encoding="utf-8-sig")
    pa = extract_part_a(agents_txt)
    part_a_hash = sha256_text(pa[0]) if pa else ""
    sec0_hash = sha256_text(extract_sec0_normalized(agents_txt))

    docker_enabled = bool(docker)
    managed_hashes: dict[str, str] = {}
    for rel in managed_files_for_project(docker_enabled):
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
            "docker": docker_enabled,
            "project": {
                "name": project_name,
                "title": project_title,
                "desc": project_desc,
                "base_image": base_image if docker_enabled else "",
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
