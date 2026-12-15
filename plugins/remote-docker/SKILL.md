---
name: remote-docker
description: "远程 Linux 服务器 Docker 原位协作工作流（首选直接登录服务器同机 local 模式，亦支持本地控制桩跨机经 SSH 原位操控 remote-ssh 模式，含长任务 ps/kill 与单向 fetch 预览及防误跑护栏）。Use when code and Docker live exclusively on a remote Linux/GPU server."
---

# 远程服务器 Docker 原位协作（remote-docker）

本插件服务于**代码、数据与 Docker 均唯一存放于远程 Linux 服务器**的场景；全局治理基线见 [AGENTS.md](../../AGENTS.md)。

## 1. 三条硬约束与 `.docker/.env` 权责

- **远程单一真源与读写边界**：
  - 项目文件仅存于远程服务器，严禁整仓复制到本地维护双副本（杜绝版本漂移）。
  - `remote-ssh` 模式下，本地目录仅作为轻薄控制桩，查看与修改远程文件须经 SSH 原位操作；仅允许使用 `fetch` 按需单向拉取单个预览图（如 PNG）或交付件至本地 `.ai-tmp/` 供视觉核验。
- **`.docker/.env` 权责与零敏感入库**：
  - 服务器 IP、密码与私钥严禁提交入库；连接别名放 `~/.ssh/config`，项目级变量存于已 `.gitignore` 的 `.docker/.env`（顶部自带格式说明；全新 clone 后运行 `python ai_src/lint.py --sync-plugins` 或 `awkit plugin sync` 即可自动生成）。
  - **人类**维护模式与连接变量，脚本原位合并宿主机探测项；**AI 严禁直接读写 `.docker/.env`**（缺配置时直接告知人类需补全的变量名）。
- **零全局 Docker 污染**：
  - 严禁执行 `docker context use` 切换本机全局上下文。
  - `DOCKER_TARGET=remote-ssh` 下，`hook_remote_guard.py` 通过 `ai_src/hook_bus.py` 自动阻断 `docker context use` 与本地误跑 `docker compose up/down/exec/run/build/start/stop/restart/rm/pull/create`。

## 2. 模式一（首选）：直接连接远程工作区同机工作（`DOCKER_TARGET=local`）

当你的 AI 会话或编辑器直接打开远程服务器目录时，会话、Git 与 Docker 已在同一台机器内，天然零副本单源且 `lint.py --brief` / `hook_bus.py` 全部原位生效。**强烈推荐优先采用此模式**，保持默认 `DOCKER_TARGET=local` 直接执行标准命令：

```bash
# 新服务器首次 git clone 后：自动生成 .docker/.env（含 HOST_UID/HOST_GID）并打印定制的一行构建与启动命令
python3 ai_src/lint.py --sync-plugins

# 底座已就绪后日常启动与执行
docker compose -f .docker/compose.yml up -d --build
docker compose -f .docker/compose.yml exec box python src/train.py
```

- **VS Code Remote-SSH + Dev Containers 两步法**（图形界面直连远程容器）：
  1. 在本机 VS Code 点击左下角 `><` → **Connect to Host...**（使用 `~/.ssh/config` 主机别名）打开远程服务器项目目录；
  2. 在远程窗口点击左下角 `><` → **Reopen in Container**（若项目使用共享插件卷，先在远程终端跑一次 `vscode-devcontainer` 初始化脚本即可避免缺 `.docker/compose.override.yml` 报错）。
- **Linux 属主**：确认 `.docker/.env` 中 `HOST_UID` / `HOST_GID` 与服务器当前用户一致，避免产物归属 `root`。
- **无头环境**：Matplotlib 统一 `matplotlib.use("Agg")`；无本机 GUI 时用逐页预览图核验产物。
- **GPU 透传**：如需启用宿主机 GPU，在已忽略的 `.docker/compose.override.yml` 中为 `box` 追加 `deploy.resources.reservations.devices`（或 `gpus: all`），不改动受管 `.docker/compose.yml`。

## 3. 模式二（无远程工作区时的控制桩桥接）：本地会话跨机经 SSH 原位操控（`DOCKER_TARGET=remote-ssh`）

仅当无法直接连入远程工作区、只能从本机 AI 会话跨机操作远程服务器时启用（本机仅留控制文件，切勿在本地再克隆一份业务代码修改）：

1. 人类在本机 `~/.ssh/config` 配置免密主机别名（如 `Host my-gpu-server`）。
2. 人类参照 `.docker/.env` 顶部格式说明取消注释并填写：
   ```dotenv
   DOCKER_TARGET=remote-ssh
   REMOTE_SSH_HOST=my-gpu-server
   REMOTE_PROJECT_DIR=/data/projects/my_proj
   REMOTE_COMPOSE_FILE=.docker/compose.yml
   ```
3. 通过 `ai_plugins/remote-docker/scripts/remote_docker.py` 原位操作远程容器（全子命令支持 `--dry-run` 预演）：
   ```bash
   # 查看远程目录与容器状态
   python ai_plugins/remote-docker/scripts/remote_docker.py status
   python ai_plugins/remote-docker/scripts/remote_docker.py status --dry-run

   # 原位运行 Compose 编排（启停/构建）
   python ai_plugins/remote-docker/scripts/remote_docker.py compose -- up -d --build

   # 原位在远程容器内同步执行短命令
   python ai_plugins/remote-docker/scripts/remote_docker.py exec -- python src/eval.py

   # 启动长耗时训练/仿真后台任务（断线不中断，落盘 .ai-tmp/remote-jobs/<job>.{log,pid,exit}）
   python ai_plugins/remote-docker/scripts/remote_docker.py run-bg --name train_v1 -- python src/train.py --epochs 50

   # 查询后台任务运行状态/退出码、查看日志或安全终止任务
   python ai_plugins/remote-docker/scripts/remote_docker.py ps
   python ai_plugins/remote-docker/scripts/remote_docker.py logs --job train_v1 --tail 80
   python ai_plugins/remote-docker/scripts/remote_docker.py kill --name train_v1

   # 按需单向拉取单个远程预览图或交付件至本地 .ai-tmp/remote-fetch/（禁止目录或整仓拉取）
   python ai_plugins/remote-docker/scripts/remote_docker.py fetch deliverables/fig1.png
   ```
