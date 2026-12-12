---
name: remote-docker
description: "远程 Linux 服务器 Docker 原位协作工作流（支持 Remote-SSH 直连服务器 local 模式与本地会话经 SSH 驱动远程容器 remote-ssh 模式，含长任务后台运行与防误跑护栏）。Use when code and Docker live exclusively on a remote Linux/GPU server."
---

# 远程服务器 Docker 原位协作（remote-docker）

本插件服务于**代码、数据与 Docker 均唯一存放于远程 Linux 服务器**的场景；全局治理基线见 [AGENTS.md](../../AGENTS.md)。

## 1. 三条硬约束

- **单一事实源（零文件同步）**：项目文件仅存于远程服务器，禁止在本地与服务器之间来回复制或双向同步文件，杜绝版本漂移。
- **零敏感信息入库**：服务器 IP、用户名、密码与私钥严禁写入仓库文件；连接别名放 `~/.ssh/config`，项目级变量放 gitignored 的 `.docker/.env`（模板见 `.docker/remote.env.example`）。
- **零全局 Docker 污染**：严禁执行 `docker context use` 切换本机全局上下文；`DOCKER_TARGET=remote-ssh` 下，`hook_remote_guard.py` 通过底座 `ai_src/hook_bus.py` 自动阻断 `docker context use` 与本地误跑 `docker compose up/down/exec/run/build`。

## 2. 模式一：编辑器 Remote-SSH 直连服务器（`DOCKER_TARGET=local`）

用 VS Code / Cursor / Antigravity 的 Remote-SSH 直接打开服务器项目目录时，会话与 Docker 已在同一台服务器内，**保持默认 `DOCKER_TARGET=local`**，直接执行标准命令：

```bash
docker compose -f .docker/compose.yml up -d --build
docker compose -f .docker/compose.yml exec box python src/train.py
```

- **Linux 属主**：确认 `.docker/.env` 中 `HOST_UID` / `HOST_GID` 与服务器当前用户一致，避免产物归属 `root`。
- **无头环境**：Matplotlib 统一 `matplotlib.use("Agg")`；无本机 Office/GUI 时用预览图核验产物。
- **GPU 透传**：如需启用宿主机 GPU，在 gitignored 的 `.docker/compose.override.yml` 中为 `box` 追加 `deploy.resources.reservations.devices`（或 `gpus: all`），不改动受管 `.docker/compose.yml`。

## 3. 模式二：本地会话经 SSH 原位操控服务器（`DOCKER_TARGET=remote-ssh`）

1. 在本机 `~/.ssh/config` 配置免密主机别名（如 `Host my-gpu-server`）。
2. 参考 `.docker/remote.env.example` 在本机 `.docker/.env` 填写：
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

   # 启动长耗时训练/仿真后台任务（断线不中断，日志落于 .ai-tmp/remote-jobs/<job>.log）
   python ai_plugins/remote-docker/scripts/remote_docker.py run-bg --name train_v1 -- python src/train.py --epochs 50

   # 查看容器日志或后台任务日志
   python ai_plugins/remote-docker/scripts/remote_docker.py logs --tail 100
   python ai_plugins/remote-docker/scripts/remote_docker.py logs --job train_v1 --tail 80
   ```
