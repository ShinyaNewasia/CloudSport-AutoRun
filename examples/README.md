# examples — 配置示例与夹具

| 子目录 | 内容 |
|---|---|
| `routes/` | 合成轨迹配置（`.json`）。每份配置读一条来源轨迹当底子，按参数形变后现场生成新轨迹 |
| `profiles/` | 设备画像样例（含 SM2 公钥等协议字段），用于离线演练 |
| `source/` | 干净种子轨迹，供合成时当来源使用 |

## routes 配置要点

| 键 | 含义 |
|---|---|
| `source_json` | 形变来源（必填）：任务表 / GeoJSON / 裸坐标列表 |
| `distance_m` | 钉死目标里程 |
| `pace_offset_pct` / `cadence_offset_pct` / `length_offset_pct` | 三个参数各自 ±N% 抽签，默认 0.10 |
| `seed` | `"auto"` 每次新种子；给整数则固定可复现 |
| `deform_profile` | 覆盖形变参数（`spacing_m` / `lane_sigma_m` / `jump_sigma_m` 等） |

完整键表见 [docs/ROUTE_GENERATION.md](../docs/ROUTE_GENERATION.md)。

## 注意

`routes/` 目录下的 `.json` 会被 WebUI 的路线菜单列出。**不要往这里放非 `.json` 文件**，否则菜单可能显示异常。
