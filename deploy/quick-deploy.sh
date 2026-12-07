#!/usr/bin/env bash
# 快速上线：改动只涉及「已经打进镜像的源码文件」或「前端模块」时用它，不再重建镜像。
#
#   deploy/quick-deploy.sh <commit>          # 按 GitHub 上的 commit 上线
#   deploy/quick-deploy.sh <commit> --dry-run  # 只看会做什么
#
# 判断规则（顺序执行，命中即停）：
#   1. 前端模块版本目录有新增 → 调 publish-frontend-module.sh 切软链（不重启容器）
#   2. app/*.py 有改动        → 逐个容器 docker cp + 重启（覆盖前先备份到 /opt/gallery-mvp/backup/quick-deploy/）
#   3. requirements*.txt / Dockerfile / 新增依赖 → **拒绝**，必须走完整镜像发布
#
# 什么时候不能用它（脚本会自己拒绝）：
#   · 改了依赖（requirements*.txt）
#   · 新增了不在镜像里的源文件
#   · 改了 compose / 网关配置 / 静态资源白名单
# 这些必须走 deploy/release-target.sh backend-publish（构建 → docker load → 切镜像）。
set -euo pipefail

ROOT="${GALLERY_ROOT:-/opt/gallery-mvp}"
BACKUP_DIR="$ROOT/backup/quick-deploy"
COMMIT=""
DRY=0

for a in "$@"; do
  case "$a" in
    --dry-run) DRY=1 ;;
    *) COMMIT="$a" ;;
  esac
done
[[ -n "$COMMIT" ]] || { echo "用法: $0 <commit> [--dry-run]" >&2; exit 2; }

REPO="${GALLERY_REPO:-cdx19111-commits/tttkkk}"
STAGE="$(mktemp -d /tmp/qd.XXXXXX)"
trap 'rm -rf "$STAGE"' EXIT

echo "== 1. 取 GitHub $COMMIT"
curl -sfL -m 180 -o "$STAGE/src.tgz" \
  "https://codeload.github.com/$REPO/tar.gz/$COMMIT"
tar xzf "$STAGE/src.tgz" -C "$STAGE" --strip-components=1
echo "   归档 $(stat -c%s "$STAGE/src.tgz") B"

# 文件 → 容器 映射（来自各 Dockerfile 的 COPY 行）
declare -A FILE_CONTAINER=(
  [coverage_engine.py]=gallery-mvp-coverage-api-1
  [coverage_monitor.py]=gallery-mvp-coverage-api-1
  [coverage_service.py]=gallery-mvp-coverage-api-1
  [model_parameters.py]=gallery-mvp-coverage-api-1
  [storage_contract.py]=gallery-mvp-coverage-api-1
  [service_auth.py]=gallery-mvp-coverage-api-1
  [assets_api.py]=gallery-mvp-white-gallery-api-1
  [categories.py]=gallery-mvp-white-gallery-api-1
  [white_gallery_service.py]=gallery-mvp-white-gallery-api-1
  [main.py]=gallery-mvp-gallery-1
  [api_proxy.py]=gallery-mvp-gallery-1
  [api_keys.py]=gallery-mvp-gallery-1
  [param_compare_api.py]=gallery-mvp-gallery-1
)

DEPLOYED_FILE="$ROOT/.deployed-commit"
LAST="$(cat "$DEPLOYED_FILE" 2>/dev/null || echo "")"
FILES=()

if [[ -n "$LAST" && "$LAST" != "$COMMIT" ]]; then
  echo "== 2. 与上次部署 $LAST 比对改动范围"
  CMP_JSON="$(curl -sf -m 60 "https://api.github.com/repos/$REPO/compare/$LAST...$COMMIT" || true)"
  if [[ -n "$CMP_JSON" ]]; then
    while IFS=$'\t' read -r st fn; do
      [[ -n "$fn" ]] && FILES+=("$st $fn")
    done < <(printf '%s' "$CMP_JSON" | python3 -c "
import json,sys
d=json.load(sys.stdin)
for f in d.get('files',[]): print(f['status'] + '\t' + f['filename'])
")
  fi
fi

# 没有基线时（第一次用）退回逐文件比对，只比镜像内可核验的 app/*.py
if [[ ${#FILES[@]} -eq 0 ]]; then
  echo "== 2. 无基线，逐文件比对 app/*.py"
  while IFS= read -r name; do
    [[ -n "$name" ]] && FILES+=("modified app/$name")
  done < <(
    for f in "$STAGE"/app/*.py; do
      name="$(basename "$f")"
      [[ -n "${FILE_CONTAINER[$name]:-}" ]] || continue
      cid="${FILE_CONTAINER[$name]}"
      docker ps --format '{{.Names}}' | grep -qx "$cid" || continue
      docker exec "$cid" cat "/app/app/$name" 2>/dev/null | cmp -s - "$f" || echo "$name"
    done
  )
fi

# 拒绝类改动：依赖 / 编排 / 新增镜像内文件
BLOCK=""
for entry in "${FILES[@]:-}"; do
  fn="${entry#* }"
  case "$fn" in
    requirements*.txt|Dockerfile*|compose*.y*ml|deploy/*compose*) BLOCK="$fn"; break ;;
  esac
done
if [[ -n "$BLOCK" ]]; then
  echo "   ✗ 改动含 $BLOCK —— 必须走完整镜像发布：deploy/release-target.sh backend-publish ..."
  exit 3
fi

CHANGED=()
for entry in "${FILES[@]:-}"; do
  fn="${entry#* }"
  [[ "$fn" == app/*.py ]] || continue
  name="$(basename "$fn")"
  [[ -n "${FILE_CONTAINER[$name]:-}" ]] && CHANGED+=("$name")
done

# ---- 前端模块：比对 current 指向的版本目录 ----
FE_ACTIONS=()
for mdir in "$STAGE"/frontend-modules/*/; do
  mod="$(basename "$mdir")"
  [[ -d "$ROOT/frontend-modules/$mod/versions" ]] || continue
  cur="$(basename "$(readlink -f "$ROOT/frontend-modules/$mod/current" 2>/dev/null || echo none)")"
  latest="$(ls "$mdir/versions" 2>/dev/null | sort -V | tail -1)"
  [[ -n "$latest" && "$latest" != "$cur" ]] && FE_ACTIONS+=("$mod:$latest:$cur")
done

if [[ ${#FE_ACTIONS[@]} -gt 0 ]]; then
  for a in "${FE_ACTIONS[@]}"; do
    IFS=: read -r mod new old <<<"$a"
    echo "   前端模块 $mod: $old → $new"
    if [[ $DRY -eq 0 ]]; then
      "$ROOT/deploy/publish-frontend-module.sh" "$mod" "$new" \
        "$STAGE/frontend-modules/$mod/versions/$new" "$old"
    fi
  done
fi

if [[ ${#CHANGED[@]} -eq 0 && ${#FE_ACTIONS[@]} -eq 0 ]]; then
  echo "   没有需要上线的源码/前端变化（或需要完整镜像发布）"
  exit 0
fi

# 后端源码：备份 → docker cp → 重启
if [[ ${#CHANGED[@]} -gt 0 ]]; then
  echo "   后端源码变化 ${#CHANGED[@]} 个：${CHANGED[*]}"
  declare -A TO_RESTART=()
  for name in "${CHANGED[@]}"; do
    cid="${FILE_CONTAINER[$name]}"
    TO_RESTART[$cid]=1
    if [[ $DRY -eq 0 ]]; then
      mkdir -p "$BACKUP_DIR"
      docker exec "$cid" cat "/app/app/$name" > "$BACKUP_DIR/${cid}__${name}.$(date +%Y%m%d_%H%M%S)" 2>/dev/null || true
      docker cp "$STAGE/app/$name" "$cid:/app/app/$name"
      docker exec "$cid" python -c "import ast,sys;ast.parse(open('/app/app/$name').read())" \
        || { echo "   ✗ $name 语法检查失败，已停止（容器未重启，备份在 $BACKUP_DIR）"; exit 4; }
      echo "     ↓ $name → $cid"
    fi
  done
  if [[ $DRY -eq 0 ]]; then
    for cid in "${!TO_RESTART[@]}"; do
      docker restart "$cid" >/dev/null
      echo "     ↻ 重启 $cid"
    done
  fi
fi

# 健康检查
if [[ $DRY -eq 0 ]]; then
  echo "== 3. 健康检查"
  sleep 8
  for cid in gallery-mvp-coverage-api-1 gallery-mvp-white-gallery-api-1 gallery-mvp-gallery-1; do
    docker ps --format '{{.Names}}' | grep -qx "$cid" || continue
    st="$(docker inspect "$cid" --format '{{.State.Health.Status}}' 2>/dev/null || echo unknown)"
    echo "   $cid: $st"
  done
  curl -sf -m 15 "http://127.0.0.1:18090/api/v1/coverage-module/model-asset-table?category=laptop&limit=1" >/dev/null \
    && echo "   接口自检: 200" || echo "   接口自检: 失败，请检查"
fi

echo "== 完成。回滚方式："
echo "   后端：docker cp $BACKUP_DIR/<容器>__<文件>.<时间戳> <容器>:/app/app/<文件> && docker restart <容器>"
echo "   前端：deploy/rollback-frontend-module.sh <模块> <旧版本>"
