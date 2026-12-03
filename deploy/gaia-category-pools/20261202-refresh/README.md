# Gaia 平板 / 笔记本型号池（2026-12-03 参数匹配实际快照）

本目录保存生成 `deploy/gaia-category-params/20261203/` 时实际使用的品类型号池，
避免与并行会话维护的 `20261202/`（4,518 型号版本）互相覆盖。

| 文件 | 型号数 | Gaia 数据时间 | SHA-256 |
| --- | ---: | --- | --- |
| `gaia_model_pool_laptop.json` | 4,529 | 2026-12-02T15:07:55+08:00 | `d08346248b070ecba659988fc7d4ae93213e393d1e953fcfcf77f937d6b8cfe4` |
| `gaia_model_pool_tablet.json` | 628 | 2026-11-30T18:12:32+08:00 | `be612e9410746f3c514770be31a8a959cb0fe4e7f0de9245c3ad88b2d6bb9a89` |

- 笔记本池取自生产 `/opt/gallery-mvp/app/gaia_runtime/gaia_model_pool_laptop.json`
  （12-02 15:07 刷新后的 4,529 型号版本）。
- 平板池与 `deploy/gaia-category-pools/20261201/gaia_model_pool_tablet.json` 相同（11-30 快照）。
- 复现参数数据：

```bash
python tools/gaia/build_category_params.py \
  --laptop-xlsx <EJ笔记本参数.xlsx> \
  --tablet-xlsx <EJ平板参数.xlsx> \
  --pool-dir deploy/gaia-category-pools/20261202-refresh \
  --output <输出目录>
```
