ARG BASE_IMAGE=common-ai-base:0.6
FROM ${BASE_IMAGE}

ARG PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple

# 1. 自动汇总本项目（.docker/apt-packages.txt）与已安装插件（ai_plugins/*/apt-packages.txt）的系统软件；空清单自动跳过并兼容 CRLF
RUN --mount=type=bind,target=/tmp/kit-ctx \
    --mount=type=cache,target=/var/cache/apt,sharing=locked \
    --mount=type=cache,target=/var/lib/apt/lists,sharing=locked \
    set -eu; \
    : > /tmp/all-apt.txt; \
    for f in /tmp/kit-ctx/.docker/apt-packages.txt /tmp/kit-ctx/ai_plugins/*/apt-packages.txt; do \
      if [ -f "$f" ]; then \
        tr -d '\r' < "$f" >> /tmp/all-apt.txt; \
        printf '\n' >> /tmp/all-apt.txt; \
      fi; \
    done; \
    pkgs=$(sed 's/#.*//' /tmp/all-apt.txt | grep -vE '^\s*$' || true); \
    if [ -n "$pkgs" ]; then \
      apt-get update && apt-get install -y --no-install-recommends $pkgs; \
    fi; \
    rm -f /tmp/all-apt.txt

# 2. 自动汇总本项目（.docker/requirements.txt）与已安装插件（ai_plugins/*/requirements.txt）的 Python 依赖；
#    存在 .docker/requirements.lock 时以其为版本约束并补装新增依赖，空清单自动跳过并兼容 CRLF
RUN --mount=type=bind,target=/tmp/kit-ctx \
    --mount=type=cache,target=/root/.cache/pip \
    set -eu; \
    PIP_EXTRA_ARGS=""; \
    if [ -n "${PIP_INDEX_URL}" ]; then PIP_EXTRA_ARGS="-i ${PIP_INDEX_URL}"; fi; \
    : > /tmp/all-requirements.txt; \
    for f in /tmp/kit-ctx/.docker/requirements.txt /tmp/kit-ctx/ai_plugins/*/requirements.txt; do \
      if [ -f "$f" ]; then \
        tr -d '\r' < "$f" >> /tmp/all-requirements.txt; \
        printf '\n' >> /tmp/all-requirements.txt; \
      fi; \
    done; \
    txt_pkgs=$(grep -vE '^\s*(#|$)' /tmp/all-requirements.txt || true); \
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
    rm -f /tmp/all-requirements.txt /tmp/requirements.lock.clean

# === 项目自定义安装区（特殊软件可在此追加 RUN 指令，仅影响本项目镜像） ===

WORKDIR /workspace
