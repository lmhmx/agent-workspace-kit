---
name: vscode-devcontainer
description: "跨平台初始化 VS Code Dev Containers 共享插件卷（非 root 按 HOST_UID 隔离并自动 chown）、安全合并 .docker/compose.override.yml 与 .devcontainer/devcontainer.json，并检测新机器缺失本机覆写文件。Use when setting up or troubleshooting VS Code Dev Containers (Reopen in Container), shared extension volumes, Linux volume ownership, or missing .docker/compose.override.yml."
---

# VS Code Dev Containers 共享插件卷与初始化（vscode-devcontainer）

本插件解决使用 VS Code **Dev Containers（Reopen in Container）** 时的 3 个常见跨机痛点，且严格遵守洁净根目录与纯标准库约束：

1. **插件持久化与跨项目复用**：把容器内 `/tmp/.vscode-server` 挂到宿主机持久化 Docker 卷，避免每次 `docker compose down`、重建镜像或切换项目都重新下载 VS Code Server 与扩展。
2. **Linux / macOS 非 root 卷权限与多用户隔离**：非 root 宿主机（`HOST_UID != 0`）默认按 UID 命名共享卷 `awkit_vscode_server_<HOST_UID>`（防止多用户服务器互相 `chown` 踩权限），并优先复用本机已有底座镜像执行 `chown -R <UID>:<GID>`（零外网 `alpine` 拉取依赖）；Windows（`HOST_UID=0`）默认使用 `awkit_vscode_server` 并自动跳过 `chown`。
3. **新机器防漏跑闭环**：安全创建或合并本机已 `.gitignore` 的 `.docker/compose.override.yml`（保留 GPU 透传/网络等自定义项，合并后经 `docker compose config -q` 校验失败即回滚）；若 `.devcontainer/devcontainer.json` 引用了缺失的覆写文件，`python ai_src/lint.py` 自动告警并给出修复命令。

## 1. 快速初始化（首次配置或新机器 `git clone` 后）

在项目根目录执行（确保已先完成基础镜像构建，Linux/macOS 可先跑 `python3 ai_src/lint.py --sync-plugins`）：

```bash
# 1. 一键初始化共享插件卷、Linux/macOS 非 root 卷权限、.docker/compose.override.yml 与 .devcontainer/devcontainer.json
python ai_plugins/vscode-devcontainer/scripts/setup_devcontainer.py

# 2. 仅预演不改动（推荐在已有自定义 compose.override.yml 时先看一眼）
python ai_plugins/vscode-devcontainer/scripts/setup_devcontainer.py --dry-run

# 3. 只读检查当前机器是否已就绪
python ai_plugins/vscode-devcontainer/scripts/setup_devcontainer.py --check
```

## 2. 常用参数

| 参数 | 说明 |
|---|---|
| `--volume-name <name>` | 显式指定共享卷名（默认：Windows `awkit_vscode_server`；Linux/macOS 非 root `awkit_vscode_server_<HOST_UID>`） |
| `--skip-devcontainer` | 仅创建/修正共享卷与 `.docker/compose.override.yml`，不创建或改动 `.devcontainer/devcontainer.json`（适合新机器仅补本机配置） |
| `--helper-image <img_name>` | Linux/macOS 执行卷 `chown` 时指定本机辅助镜像（默认自动选用已存在的项目底座镜像） |
| `--no-chown` | 跳过非 root 卷属主修正 |
| `--check` | 只读检查共享卷、覆写文件与 `devcontainer.json` 状态（就绪返回 `0`，缺失返回 `1`） |
| `--dry-run` | 仅打印计划执行的操作与合并预览，不触碰 Docker 与磁盘文件 |
| `--json` | 以结构化 JSON 输出执行或检查结果 |

## 3. 行为边界与安全策略

- **不强写根目录**：安装本插件不会自动写入 `.devcontainer/`；仅在显式运行 `setup_devcontainer.py` 时按需生成或更新。
- **保留全部人工定制**：
  - 若 `.devcontainer/devcontainer.json` 已存在，完整保留原有扩展列表、设置与自定义字段，仅确保 `dockerComposeFile` 包含 `../.docker/compose.override.yml`；
  - 若 `.docker/compose.override.yml` 已存在，保留原有 GPU/端口/网络配置并做块级安全合并，若遇到不支持的流式 YAML 或 `docker compose config -q` 校验不通过，自动回滚并打印手动合并片段。
- **本机无容器模式（`--no-docker`）**：项目未启用 `.docker/compose.yml` 时脚本直接报错退出，不做任何写入。

## 4. 常见排坑

- **Windows + Docker Desktop 报 `stat /run/guest-services/distro-services/ubuntu.sock: no such file or directory`**：
  - 原因是未开启 Docker Desktop 的 Ubuntu WSL Integration 而 VS Code 默认尝试挂载 Wayland socket。
  - 在 VS Code 本机用户设置（`settings.json`）加入：
    ```json
    "dev.containers.mountWaylandSocket": false
    ```
- **远程 Linux 服务器（VS Code Remote-SSH + Dev Containers）**：
  1. 先在远程服务器项目目录依次执行 `python3 ai_src/lint.py --sync-plugins`、底座构建命令与 `python3 ai_plugins/vscode-devcontainer/scripts/setup_devcontainer.py`；
  2. 本机 VS Code 通过 Remote-SSH 打开远程目录后，点击左下角 `><` → **Reopen in Container**。
