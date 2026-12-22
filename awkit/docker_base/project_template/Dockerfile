ARG BASE_IMAGE=common-ai-base:1
FROM ${BASE_IMAGE}

ARG PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple

# 1. 安装本项目系统软件（.docker/apt-packages.txt 含插件受管区块）；空清单自动跳过并兼容 CRLF
RUN --mount=type=bind,target=/tmp/kit-ctx \
    --mount=type=cache,target=/var/cache/apt,sharing=locked \
    --mount=type=cache,target=/var/lib/apt/lists,sharing=locked \
    set -eu; \
    if [ -f /tmp/kit-ctx/.docker/apt-packages.txt ]; then \
      tr -d '\r' < /tmp/kit-ctx/.docker/apt-packages.txt > /tmp/all-apt.txt; \
      pkgs=$(sed 's/#.*//' /tmp/all-apt.txt | grep -vE '^\s*$' || true); \
      if [ -n "$pkgs" ]; then \
        apt-get update && apt-get install -y --no-install-recommends $pkgs; \
      fi; \
      rm -f /tmp/all-apt.txt; \
    fi

# 2. 安装本项目 Python 依赖（自动合并根目录 requirements.txt 与 .docker/requirements.txt）；
#    存在 .docker/requirements.lock 时以其为版本约束并补装新增依赖，空清单自动跳过并兼容 CRLF
RUN --mount=type=bind,target=/tmp/kit-ctx \
    --mount=type=cache,target=/root/.cache/pip \
    set -eu; \
    PIP_EXTRA_ARGS=""; \
    if [ -n "${PIP_INDEX_URL}" ]; then PIP_EXTRA_ARGS="-i ${PIP_INDEX_URL}"; fi; \
    txt_pkgs=""; \
    : > /tmp/all-requirements.raw; \
    if [ -f /tmp/kit-ctx/requirements.txt ]; then \
      tr -d '\r' < /tmp/kit-ctx/requirements.txt >> /tmp/all-requirements.raw; \
      printf '\n' >> /tmp/all-requirements.raw; \
    fi; \
    if [ -f /tmp/kit-ctx/.docker/requirements.txt ]; then \
      tr -d '\r' < /tmp/kit-ctx/.docker/requirements.txt >> /tmp/all-requirements.raw; \
    fi; \
    awk '!/^[[:space:]]*(#|$)/ && !seen[$0]++' /tmp/all-requirements.raw > /tmp/all-requirements.txt; \
    txt_pkgs=$(cat /tmp/all-requirements.txt); \
    if [ -f /tmp/kit-ctx/.docker/requirements.lock ]; then \
      tr -d '\r' < /tmp/kit-ctx/.docker/requirements.lock > /tmp/requirements.lock.clean; \
      lock_pkgs=$(grep -vE '^\s*(#|$)' /tmp/requirements.lock.clean || true); \
      if [ -n "$lock_pkgs" ]; then \
        pip install -r /tmp/requirements.lock.clean ${PIP_EXTRA_ARGS}; \
      fi; \
      if [ -n "$txt_pkgs" ]; then \
        pip install -r /tmp/all-requirements.txt -c /tmp/requirements.lock.clean ${PIP_EXTRA_ARGS}; \
      fi; \
    elif [ -n "$txt_pkgs" ]; then \
      pip install -r /tmp/all-requirements.txt ${PIP_EXTRA_ARGS}; \
    fi; \
    rm -f /tmp/all-requirements.raw /tmp/all-requirements.txt /tmp/requirements.lock.clean

# 3. awkit CLI 已在共享底座 common-ai-base:1 预装至独立 /opt/awkit（零 GitHub 联网依赖且与宿主机同版本）
#    宿主机升级 awkit 后如需同步容器内 CLI，在宿主机执行 `awkit docker build base --rebuild` 即可

# === 项目自定义安装区（特殊软件可在此追加 RUN 指令，仅影响本项目镜像） ===

WORKDIR /workspace
