# 可选容器环境（`.docker`）

本目录提供可选的统一单容器 `box` 编排（仅在启用 Docker 模式时存在）；进入容器后直接运行 [README.md](../README.md) 中的逻辑命令即可。

## 常用命令（宿主机项目根目录执行）

```bash
# 1. 新克隆后探测宿主机环境并生成/更新 .docker/.env，同时同步插件编排区块
awkit plugin sync

# 2. 首次构建共享基础镜像（本机仅需一次）
docker compose -f .docker/compose.yml --profile base build base-image

# 3. 构建并启动容器（自动汇总 .docker/ 与 .awkit/plugins/*/{requirements.txt,apt-packages.txt}）
docker compose -f .docker/compose.yml up -d --build

# 4. 如需从宿主机直接向容器内执行命令
docker compose -f .docker/compose.yml exec box python src/<script>.py

# 5. 增补依赖（修改 .docker/requirements.txt 或 .docker/apt-packages.txt 后重建）并在容器内锁版本
docker compose -f .docker/compose.yml exec -T box sh -c "pip freeze > /workspace/.docker/requirements.lock"

# 6. 关闭容器 / 清理悬空旧镜像
docker compose -f .docker/compose.yml down
docker image prune -f
```

## 说明
- **本机私有配置**：`.docker/.env`（已 `.gitignore`）顶部自带格式说明；需直连官方源时将 `APT_MIRROR=` 与 `PIP_INDEX_URL=` 置空。
- **容器内 `awkit`**：构建时安装至独立 `/opt/awkit`（不污染 `pip freeze`）；容器内仅建议运行 `brief` / `tools` / `lint`，升级项目请仍在宿主机执行 `awkit upgrade`（宿主机升版后重建容器即可同步）。
- **挂载与覆写**：项目根目录映射至 `/workspace`；局部覆写可放 `.docker/compose.override.yml`（不入库）。如需只读挂载 `reference/`，可在 `.docker/compose.yml` 中取消对应注释。
