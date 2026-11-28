# 项目目录与功能对应

仓库根目录只保留两个网页工作台启动器；应用代码、配置、账户数据、任务表、依赖清单和运行期文件都在 `app/`。启动器从仓库根目录启动应用。手动执行 CLI 或前端开发命令时，先进入 `app/`，应用内路径均相对于该目录解析。维护时使用仓库根目录虚拟环境：Linux/WSL/macOS 可运行 `../.venv/bin/python`，Windows 可运行 `..\.venv\Scripts\python.exe`；根目录 Windows 启动器会自动准备环境。

## 目录

```text
CloudSport/
├── WebUI-Start.bat / WebUI-Start.sh       网页工作台启动器
└── app/
    ├── main.py、accounts.py、web*.py、yun*.py  核心 CLI、账户、WebUI、协议与路线实现
    ├── scripts/、tools/                     功能包装器、Python CLI 与环境引导
    ├── tasks_else/、examples/                当前任务表与路线配置示例
    ├── tests/、models/、image/                离线测试、模型与文档图片
    ├── docs/                                 使用、架构、布局及历史参考
    ├── config.ini、accounts.json             本机配置与账户库
    ├── _run/、work_dir/                      运行状态和运行期文件
    ├── archive/local-scratch/_tmp/            临时实验文件存档
    └── requirements.txt、package.json         Python 与前端依赖清单
```

| 应用路径（相对 `app/`） | 用途 |
|---|---|
| `main.py`、`accounts.py`、`web*.py`、`yun*.py` | 核心 CLI、账户与网页工作台、协议和路线实现。 |
| `scripts/` | Windows/WSL 独立功能包装器：环境安装、ADB 设备抓取、轨迹融合、人脸标注和自动轮换。 |
| `tools/` | Python CLI 与内部组件；含登录、路线生成、历史查询、设备工具、多账户调度和环境引导。`python_env.bat` 是 Windows 启动引导的内部组件。 |
| `tools/EasyAutoRunServer/run.sh` | 旧的外部 INI/cron 启动壳，仍调用 `main.py`；不是网页工作台的完整替代。 |
| `tasks_else/`、`examples/` | 当前任务表与路线配置示例。 |
| `config.ini`、`accounts.json` | 本机运行配置与账户库；属于本地数据，不应提交个人凭证。 |
| `_run/`、`work_dir/` | 运行状态、轮换信息和运行期副本；路径仍供现有代码使用。 |
| `archive/local-scratch/_tmp/` | 临时实验文件存档，不是当前入口或受支持的运行目录。 |
| `docs/` | 当前说明、项目布局和归档的学校操作指南；`docs/legacy/` 存放历史参考材料。 |
| `tests/`、`models/`、`image/` | 离线测试、项目模型和文档图片。 |
| `dry_run_home.json` | dry-run 离线夹具。 |
| `web_ui/` | WebUI 前端资源；npm 与 CSS 命令在 `app/`（`package.json` 所在目录）执行。 |

## WebUI 与命令行功能对应

以下 CLI 命令均以 `app/` 为当前工作目录；`python` 指已激活的根目录虚拟环境解释器。

| WebUI 功能 | 当前对应实现 | 对应范围与差异 |
|---|---|---|
| 账户管理、登录与资料刷新 | 共用 `accounts.write_account_conf` 与 `tools/Login.py` 登录路径 | 同一账户配置与登录实现。网页提供交互式编辑、确认和资料刷新界面。 |
| 路线预览与计划 | `web.py` 预览/计划接口；批量计划也可用 `python tools/multi_run.py --dry-run` 打印 | 二者都可生成/展示计划信息，但 CLI `--dry-run` 只打印计划而不启动子进程；WebUI 的“生成计划”会准备批次工作目录。 |
| 单账户真实执行 | 方法 2 使用 `main.py -a --route-config` 执行固定预览快照；方法 1 使用 `-a -t` 执行单张复制任务表 | 都进入 `main.py` 的任务执行和收尾流程。网页会锁定预览所用配置/表格快照，避免预览后路线漂移。 |
| 单账户离线演练 | UI 的 dry-run 选项调用 `main.py --dry-run` 和本地假传输夹具 | 这是实际本地假传输流程，不等同于批次计划阶段的 CLI `tools/multi_run.py --dry-run`；后者仅列计划，不启动子进程。 |
| 多账户计划及执行 | WebUI 批量工作流；CLI `python tools/multi_run.py` | UI 默认并发为 3，与 CLI 当前默认值一致；UI 可设置错峰与超时并在页面查看单账户日志。CLI 保留独立的账户筛选和调度入口。WebUI 当前批量路线选择是任务表；`multi_run.py --route-config` 仍可通过 Python CLI 使用合成路线。 |
| 历史查询 | WebUI 历史 API 与 `tools/history.py` | 共用所选账户会话查询。列表缺字段/占位值为 0 时，详情加载后以详情数据更新摘要；较大的记录 ID 保留原值。 |

WebUI 的默认离线勾选、跳过命令行确认和锁定预览快照属于界面流程与准入差异；共同的 `main.py` 执行仍包含 start、分批上传、结束前状态检查、尾批与 finish。批量计划 dry-run 与单账户离线演练不可混称为同一运行模式。

## 保留的独立包装器与 CLI

在 `app/` 工作目录中，`scripts/抓取设备.*`、`scripts/融合轨迹.bat`、`scripts/人脸标注.bat`、`scripts/自动任务-轮换.bat` 和 `scripts/setup.bat` 提供 WebUI 未覆盖的设备捕获、轨迹融合、本地人脸标注、轮换状态流程和依赖安装入口。对应的 Python CLI 位于 `tools/`。`tools/EasyAutoRunServer/run.sh` 面向现有外部 INI/cron 使用方式。

## 历史参考

- [宿州职院操作说明](宿州职院-操作说明.md) 是保留的操作记录；其中仍有历史验证结果和旧版章节，当前入口以本文及 [使用文档](USAGE.md)、[WebUI 说明](WEB_UI.md) 为准。
- [解密教程 notebook](legacy/decrypt_task_tutorial.ipynb) 是历史参考，不是当前安装、解密或运行入口。
