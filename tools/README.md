# tools — Python CLI 工具集

命令行工具与内部组件。全部通过 `python tools/<脚本>.py` 调用，工作目录为仓库根。

## 常用入口

| 脚本 | 作用 |
|---|---|
| `getUrl_Id.py` | 按学校名查询 `school_id` 与接口地址，可 `--write` 直接写入 `config.ini` |
| `Login.py` | 纯登录，成功后把 token 写回配置 |
| `history.py` | 查询历史跑步记录（学期列表 → 记录详情） |
| `generate_route.py` | 离线生成合成轨迹，输出 GeoJSON，不发请求 |
| `multi_run.py` | 多账户并行调度，每账户独立配置 / 轨迹 / 日志 |
| `auto_rotate.py` | 按名单轮换跑，记录存在 `_run/rotation.json` |
| `live_probe.py` | 只读准入探测：查人脸状态与区域要求，不创建记录 |
| `grab_device.py` | 从 ADB 连接的手机读取设备指纹与登录态 |
| `detect_face.py` | 用项目内模型标注人脸框与关键点 |
| `fuse_track.py` | 把现有轨迹按圈随机重组成新轨迹 |
| `bootstrap.py` | 环境引导：创建 `.venv` 并按 requirements 安装 |
| `calibrate_motion.py` | 运动参数标定辅助 |
| `drift.py` | 老式刚性平移（已弃用，仅历史兼容） |

## 其他内容

- `decrypt.jar` / `decrypt_java.jar` — 抓包解密工具（需 Java）
- `EasyAutoRunServer/` — 旧的外部 INI + cron 启动壳，仍调用 `main.py`，不是 WebUI 的替代
- `__init__.py` — 使本目录可作为包导入

## 注意

`auto_rotate.py` 里的 `DEFAULT_ORDER` 是轮换名单，**首次使用前改成自己的学号**。
