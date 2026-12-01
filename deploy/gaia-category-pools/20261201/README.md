# Gaia 平板 / 手表 / 笔记本型号池（只读数据）

供 `coverage-api` 的 `GET /api/v1/coverage-module/model-asset-table?category=tablet|watch|laptop`
读取；与手机型号池 `gaia_model_pool.json` 并列，不改生产数据库。

## 来源

- 原始快照：2026-11-30 从 Gaia 价格规则货品分页接口拉取
  （`work/tablet_watch_governance_20261130/gaia_{tablet,watch,laptop}_fresh.json`，仅本机）。
- 生成脚本：`tools/gaia/build_category_pools.py`。
- 口径：保留 Gaia 型号 ID、品牌、型号、颜色；存在「是否双维成色=是」行时，
  读取端只用 `colors_dual_yes`，否则用全部 `colors`（与手机池一致）。

## 文件

| 文件 | 型号数 | 有效颜色组合 | 生成时间 | SHA-256 |
| --- | ---: | ---: | --- | --- |
| `gaia_model_pool_tablet.json` | 628 | 1,148 | 2026-11-30T18:12:32+08:00 | `be612e9410746f3c514770be31a8a959cb0fe4e7f0de9245c3ad88b2d6bb9a89` |
| `gaia_model_pool_watch.json` | 687 | 1,009 | 2026-11-30T18:13:06+08:00 | `93be5bbb169a77a62c990b6e42d612d5d0d88d67a5da4c57a0850189d048e4b1` |
| `gaia_model_pool_laptop.json` | 2,689 | 3,004 | 2026-11-30T18:16:42+08:00 | `53a8759d3ab19efcab59c1a44ae72b5975ed14b938d492cc027feb97e54eb98e` |

## 部署

生产机 `47.95.20.94` 的 `coverage-api` 容器已把宿主机
`/opt/gallery-mvp/app/gaia_runtime` 只读挂载到 `/app/gaia_runtime`：

```bash
scp deploy/gaia-category-pools/20261201/gaia_model_pool_*.json \
  gallery-target:/opt/gallery-mvp/app/gaia_runtime/
```

文件被每个请求实时读取，替换后无需重启容器。回滚只需恢复上一份文件
（本次为首版，无旧文件；删除新增文件即回到“品类表不可用”状态）。

## 更新

Gaia 快照更新后重新运行生成脚本，输出到新日期目录，再替换生产文件。
