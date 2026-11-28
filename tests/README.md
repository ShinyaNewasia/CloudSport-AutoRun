# tests — 离线测试

全部测试为离线运行：不登录、不发真实请求、不创建服务端记录。

```bash
.venv/bin/python -m pytest tests
```

## 内容

| 项目 | 说明 |
|---|---|
| `test_yun_http.py` | 协议层：SM2/SM4 信封、签名、三形态解码 |
| `test_yun_route.py` | 轨迹引擎：形变基准复现、来源等价、种子可复现、参数越界拒绝 |
| `test_yun_face.py` | 人脸：内容哈希绑定、取景门、窗口状态机 |
| `test_main_phase_a.py` / `test_phase_a_fixes.py` | 主流程分阶段用例 |
| `test_account_isolation.py` | 多账户隔离 |
| `test_wire_alignment.py` | 线上载荷字段对齐 |
| `test_rework_final.py` | 收尾链路 |
| `test_live_probe.py` | 准入探测的退出码分支 |
| `sm2_ref.py` | SM2 参考实现（纯 Python，用于交叉验证） |
| `conftest.py` | pytest 夹具与路径配置 |
| `fixtures/` | 测试夹具：配置、轨迹、任务表 |
| `browser_redesign.py` | 浏览器验收脚本，需 Playwright + Chromium，截图写入 `work_dir/accounts-qa/` |

## 注意

`fixtures/test_config.ini` 是**测试用假配置**，不含真实账号。真实配置在根目录 `config.ini`，已被 `.gitignore` 排除。
