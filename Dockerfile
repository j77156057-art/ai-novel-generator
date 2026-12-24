# syntax=docker/dockerfile:1
#
# AI 小说生成器 · 单镜像（前端产物由后端同源托管）
#
#   docker build -t ai-novel-generator:1.0.0 \
#     --build-arg BUILD_ID=$(git rev-parse --short HEAD) .
#
# 为什么两阶段：Node 只在**构建期**需要（vite build 出一坨静态文件），运行期完全用不上。
# 把 Node 留在最终镜像里等于白送几百 MB 攻击面。
#
# ⚠️ 构建上下文按层缓存排序：先 COPY requirements.txt 再装依赖，最后才 COPY 源码。
# 只改 Python 代码时依赖层复用，重建 10 秒级而不是重新编译一遍 wheel。

# ---------------------------------------------------------------------------
# 阶段 1：构建前端
# ---------------------------------------------------------------------------
FROM node:22-alpine AS frontend
WORKDIR /web

# 先只要两份清单：package*.json 没变就不重跑 npm ci（这是最慢的一层）。
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci

# 再拷源码并构建（产物在 /web/dist，vite 默认 outDir）
COPY frontend/ ./
RUN npm run build

# ---------------------------------------------------------------------------
# 阶段 2：运行时（只装 Python 依赖，不带 Node）
# ---------------------------------------------------------------------------
FROM python:3.12-slim AS runtime

# 构建标识写进镜像：/healthz 的 build_id 就是它（容器里的文件 mtime 是构建时间，
# 老的 started_at >= build_time 判据在镜像里说明不了「跑的是不是当前代码」）。
# 不传时默认 dev，绝不能是 "unknown"——"unknown" 会让 /healthz 的 ok 变 false。
ARG BUILD_ID=dev

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONPATH=/app/backend \
    STATIC_DIR=/app/frontend/dist \
    DATABASE_URL=sqlite:////data/novel.db \
    BACKUP_DIR=/data/backups \
    SEED_DIR=/app/data/seed \
    BUILD_ID=${BUILD_ID}

WORKDIR /app

# 依赖层独立：只有 requirements.txt 变了才重装
COPY backend/requirements.txt /app/backend/requirements.txt
RUN pip install --no-cache-dir -r /app/backend/requirements.txt

# 源码层
COPY backend /app/backend
COPY data/seed /app/data/seed
# `VERSION` 必须在镜像里：`app/version.py` 读 `<仓库根>/VERSION`，而镜像里仓库根
# 就是 `/app`（config.REPO_ROOT = parents[2] → /app）。不拷它 → `read_version()`
# 回落 `"0.0.0"`，`/healthz.version` 与实际版本静默不一致（探针还不会红，因为
# `ok` 只看 build_id）。见 docs/DEPLOY.md §1 的字段表。
COPY VERSION /app/VERSION
COPY --from=frontend /web/dist /app/frontend/dist

# 非 root 运行（数据卷要能写，所以先建目录再 chown，最后才 VOLUME）
RUN useradd --create-home --uid 10001 --shell /usr/sbin/nologin novel \
    && mkdir -p /data/backups \
    && chown -R novel:novel /app /data
USER novel

# 数据卷：库文件 + 备份。`docker run -v novel-data:/data` 后容器可随时重建。
VOLUME /data
EXPOSE 8000

# 健康检查用镜像内的 python 打 /healthz（不 apt 装 curl：多一层镜像体积与 CVE）。
# /healthz 在门锁白名单里，设了 APP_PASSWORD 也能匿名探活。
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD ["python", "-c", "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=4).status == 200 else 1)"]

# 单 worker：会话存在进程内（见 docs/DEPLOY.md 已知边界），多 worker 前别急着改这里。
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
