# scripts — 功能包装器

给常用操作做的双击入口，内部都是调用根目录的 Python 模块，不重复实现逻辑。

| 文件 | 作用 |
|---|---|
| `setup.bat` | 只准备环境、不启动业务程序。可加参数：`setup.bat face` / `video` / `proxy` / `dev` |
| `抓取设备.bat` / `抓取设备.sh` | 通过 ADB 读取手机设备指纹与登录态；`.sh` 供 WSL 用，支持 `--pair` / `--connect` / `--bind` |
| `人脸标注.bat` | 用项目内模型给照片或视频标人脸框与关键点，输出 `.face.json` |
| `融合轨迹.bat` | 把现有任务表按圈随机重组成新轨迹 |
| `自动任务-轮换.bat` | 调用 `tools/auto_rotate.py`，可挂 Windows 计划任务定时跑 |

## 说明

- `抓取设备.sh` 优先使用 `../.venv-wsl/bin/python`，未创建时退回系统 `python3`
- 这些脚本的编码是 GBK（Windows 批处理），修改时注意不要存成 UTF-8，否则中文会乱码
- 仓库根目录另有一批 `.bat`（开跑 A/B 组、一键跑、账户管理）直接调 `main.py`，与这里的分工不同：根目录的是业务入口，`scripts/` 的是工具入口
