# EJ 笔记本 / 平板型号参数（只读数据）

供 `coverage-api` 的品类型号表（`GET /api/v1/coverage-module/model-asset-table?category=laptop|tablet`）
在“缺图颜色”后追加参数列。数据由 EJ 参数工作簿按型号名称匹配到 Gaia 型号，生产数据库不写入。

## 来源

- 笔记本：`EJ202612031151402485581-1.xlsx`，31,372 行 / 6,782 个 EJ 型号，类别“笔记本”。
- 平板：`EJ202612031151402485581-2.xlsx`，21,824 行 / 1,104 个 EJ 型号，类别“平板电脑”。
- 匹配目标：`deploy/gaia-category-pools/20261201/gaia_model_pool_{laptop,tablet}.json`
  （Gaia 快照 2026-11-30）。
- 生成脚本：`tools/gaia/build_category_params.py`。
- 生成时间：2026-12-03。

## 匹配口径

1. 型号名称 NFKC 归一化、去掉空白和标点后完全一致；
2. 品牌中英文别名（苹果/Apple、联想/Lenovo 等）一致；
3. 去掉末尾“系列”后一致。

同一名称对应多个 Gaia ID 时，参数同时挂到这些同名变体；同一名称对应多个 EJ 型号时取参数最多的一条。
**匹配不上就不生成参数，不做模糊拼接、不猜。**

## 结果

| 品类 | EJ 型号 | Gaia 型号 | 匹配到参数 | 参数列 |
| --- | ---: | ---: | ---: | --- |
| 笔记本 | 6,782 | 2,689 | 2,534（其中 478 个不止“产品类型”） | 产品类型、屏幕尺寸、屏幕分辨率、屏幕刷新率、屏幕类型、电池容量、重量、厚度、操作系统、触控屏、外壳是否金属 |
| 平板 | 1,104 | 628 | 475 | 产品定位、屏幕尺寸、屏幕分辨率、屏幕刷新率、处理器型号、电池容量、有线充电、产品重量、操作系统、移动网络、存储扩展 |

笔记本工作簿里大量型号只有“产品类型”一项（5,348 个 EJ 型号只有 1 个参数），所以笔记本表格里
“产品类型”覆盖较好，其他规格列只有约 400 个型号有值；这是源数据本身的覆盖，不是匹配漏掉。
未匹配的 Gaia 型号（笔记本 155、平板 153）在表格中参数列为空。

## 文件与校验

| 文件 | 大小 | SHA-256 |
| --- | ---: | --- |
| `model_params_laptop.json` | 542 KB | `c81c898a2c62c560928183e7362ad05d65074e07d05292b7c945399832860bad` |
| `model_params_tablet.json` | 189 KB | `d38600d4af3ef9275a2eaa085ca5d6ac9f12590e9866746f767fca7911d99f86` |

格式：`{"models": {"<gaia_model_id>": {"model_name","ej_id","ej_model_name","mapping_method","params":[[name,value]]}}, "param_fields": [...]}`。

## 部署

生产 `coverage-api` 已把宿主机 `/opt/gallery-mvp/app/gaia_runtime` 只读挂载到 `/app/gaia_runtime`：

```bash
scp deploy/gaia-category-params/20261203/model_params_*.json \
  gallery-target:/opt/gallery-mvp/app/gaia_runtime/
```

后端按文件 mtime 缓存，替换文件后下一个请求自动重新加载，**不需要重启容器**。
回滚：恢复上一份文件；本次为首版，删除新增文件即回到“表格无参数列”的状态。
