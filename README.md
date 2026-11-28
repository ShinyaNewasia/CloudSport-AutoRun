# 云运动 · 本地运动工作台

本地运行的校园跑步轨迹工作台，带完整 Web 界面。账户、路线、执行、日志和成绩查询全部在 `127.0.0.1` 本地完成，界面不依赖外部 CDN。

<p align="center">
  <img src="./image/ui-dashboard.png" alt="运行总览：2×2 状态块、任务路线地图与跑步进度条" width="980"><br>
  <em>运行总览 — 已保存账户 / 本地会话 / 运行中 / 等待执行四项状态，路线图与实时进度条</em>
</p>

<p align="center">
  <img src="./image/ui-route-preview.png" alt="路线预览：来源与参数对照、指标与交互地图" width="980"><br>
  <em>路线预览 — 左侧来源与参数，中间指标，右侧本地轨迹图（无网络也能看）</em>
</p>

---

## 1. 它是什么

一个跑在本机的运动轨迹工作台。核心流程是：

```
账户与配置  →  路线预览  →  执行  →  运行与日志  →  历史查询
```

- **纯本地**：WebUI 只监听 `127.0.0.1`，页面由本地静态资源提供，Tailwind CSS 4.3.5 已锁在仓库里，不加载 CDN 或远程字体。
- **离线可验证**：路线预览是纯几何计算，不联网；`--dry-run` 走完整的假传输流程，构造全部请求体但不发出。
- **两种轨迹来源**：打表回放已有任务表，或用形变引擎现场合成新轨迹。

---

## 2. 界面

六个工作区，桌面固定侧栏、手机两行导航，支持 hash 书签（如 `#routes`）与浏览器前进后退。

| 工作区 | 能做什么 |
|---|---|
| **总览** | 2×2 状态块（已保存账户 / 本地会话 / 运行中 / 等待执行）、任务路线图、跑步进程进度条与队列状态 |
| **路线预览** | 选任务表或合成配置 → 对照参考与即将发送的里程 / 配速 / 步频 → 地图上直接看形状 → 一键给出执行命令 |
| **运行与日志** | 模式与执行控制、停止、完整命令（可展开）、实时日志与下载 |
| **多账户任务** | 无地图的调度检查区、账户勾选与可排序队列（顺序 / 并发 / 上移 / 下移 / 移除 / 打乱）、固定分配计划、各账户独立状态与日志 |
| **历史查询** | 按账户与学期筛选、记录列表、详情、路线展示与 JSON 导出 |
| **账户与配置** | 多账户列表（搜索、会话筛选、跨筛选勾选、批量刷新资料、加入队列）、本地运行设置 |

### 主题与刷新

- 浅色 / 深色 / 跟随系统三态，右上角切换，偏好刷新后保留。
- 全局自动刷新：**1 / 3 / 5 / 10 / 30 秒**可选，默认开启、每 3 秒；侧栏底部显示项目版本号和后端连接状态。
- 页面隐藏时暂停轮询，重新可见且开关开启时恢复。关掉自动刷新不会停止后台任务，可用「立即刷新」拉最新状态。

---

## 3. 快速开始

### Windows

双击 **`WebUI-Start.bat`**。启动器会：

1. 寻找本机可用的 Python（3.10+）
2. 检查项目 `.venv`，缺失则创建，失效则保留为 `.venv.backup-时间戳` 后重建
3. 首次联网安装依赖，之后清单未变就不再调用 pip
4. 环境就绪后启动网页工作台，默认打开 `http://127.0.0.1:8080/`（端口被占则向后找）

### Linux / WSL

```bash
bash WebUI-Start.sh
```

或手动：

```bash
python3 app/tools/bootstrap.py        # 在仓库根目录建 .venv 并装依赖
cd app
../.venv/bin/python web.py --no-browser --port 8080
```

### 首次使用顺序

1. 「账户与配置」→ 添加账户（填学号密码，或抓包的 token + 设备指纹）
2. 登录成功后会拉取姓名、院系、班级并存进本地 `accounts.json`
3. 「路线预览」选一条轨迹看一眼形状
4. 「运行与日志」或「多账户任务」执行
5. 跑完去「历史查询」核对成绩

> `.venv` 不能跨电脑复用。打包或复制项目时排除 `.venv` 和 `.venv.backup-*`。

---

## 4. 配置

所有本机配置在 `app/config.ini`（模板见仓库根的 `config.ini.example`）：

| 段 | 说明 |
|---|---|
| `[Yun]` | 学校服务端三要素 `school_host` / `school_id` / `school_login_url`，以及 `app_edition`。`md5key` / `publickey` / `cipherkey*` 是公共协议密钥，**勿改** |
| `[User]` | token、device_id、uuid、机型等。登录后自动写入，也可留空 |
| `[Run]` | 里程、配速 / 步频偏移、步幅、上传批量等执行默认值 |
| `[Login]` | 学号与密码。留空则运行时询问 |

**`config.ini` 和 `accounts.json` 已被 `.gitignore` 排除** —— 里面是明文密码和 token，只在本机。

查询学校地址（不需要猜端口）：

```bash
cd app
../.venv/bin/python tools/getUrl_Id.py --list
../.venv/bin/python tools/getUrl_Id.py --school "你的学校全称" --write --config config.ini
```

---

## 5. 轨迹

### 5.1 打表回放

从 `tasks_else/` 随机抽一张任务表原样上传。

```bash
cd app
../.venv/bin/python main.py -a -t tasks_else
```

> 同一张表别天天反复用 —— 服务端有近似重复检测。轮换不同文件，或改用合成轨迹。

### 5.2 合成轨迹（deform 引擎）

读一条来源轨迹当底子，做几何形变后现场生成新轨迹。

```bash
../.venv/bin/python main.py --route-config examples/routes/deform_suzhou.json
```

算法：**5.5 m 等弧长重采样 → 法向 OU 游走 → 二维相关漂移 → 稀疏衰减跳变 → 长度校准**，再对**总里程 / 配速 / 步频**三个参数各自 ±10% 抽签。

采样采用「等时间间隔 + 等里程增量」，因此：

- 每一点的配速都等于总体配速
- `runMileage` / `runTime` 严格等差
- 发送间隔、里程、配速三者互相算得出来（舍入误差 < 1 个采样间隔）

完整键表见 [docs/ROUTE_GENERATION.md](docs/ROUTE_GENERATION.md)。

### 5.3 预览与执行的一致性

「路线预览」给出的执行命令由当前预览自动生成，**不可编辑**。打表方案会把所选表复制进独占目录 `work_dir/web_send/task_pick/` 并逐字节校验；合成方案落盘 `route_cfg.json` 后还会用 CLI 同一入口复算一遍逐点比对，不一致就拒绝给命令。预览失败会清空地图并撤销命令。

---

## 6. 人脸

部分学校启用跑中人脸核验。脚本的处理原则是**不伪造身份材料**：

| 场景 | 行为 |
|---|---|
| 跑前 `runFaceStatus=N` | 正常跑 |
| 跑前 `runFaceStatus=Y`，未提供照片 | 抛错停止，不创建记录 |
| 跑中窗口触发，未提供照片 | 停在该点，服务端留一条未完成记录 |
| 提供照片 + 标注 | 尝试上传，能否通过由服务端判定 |

给了照片才走这条路：

```bash
# 1. 自动标注（用项目内模型，纯本地）
双击 人脸标注.bat  →  拖入照片回车

# 2. 执行时带上
../.venv/bin/python main.py --face-photo 自拍.jpg --face-detection 自拍.face.json
```

模型默认在 `models/retinaface_mv1_0.25.onnx`，可用 `CLOUDSPORT_FACE_MODEL` 覆盖。

---

## 7. 多账户

```bash
# 先看计划，不联网不建记录
../.venv/bin/python tools/multi_run.py --dry-run

# 真跑：默认并发 3、错开 60 秒
../.venv/bin/python tools/multi_run.py

# 指定账户与节奏
../.venv/bin/python tools/multi_run.py --accounts 学号1,学号2 --concurrency 2 --stagger 120
```

每个账户独立三件套，不是简单并发开窗口：

| 隔离项 | 为什么必须 |
|---|---|
| 独立配置 `_run/<时间戳>/<学号>.ini` | 带上各自真机指纹，混用等于告诉服务端"这些学号是同一台手机" |
| 不同轨迹 `tasks_<学号>/` | 同一张表多账户同时跑是批量代跑最显眼的特征。**轨迹条数不足会直接拒绝启动**，不会偷偷复用 |
| 独立日志 `<学号>.log` | 一个账户失败不牵连别人，最后按学号出汇总表 |

WebUI 的「多账户任务」提供同样的调度，加上可视化队列（顺序 / 并发 / 上移 / 下移 / 移除 / 打乱）和逐账户日志。

### 自动轮换

```bash
../.venv/bin/python tools/auto_rotate.py --status    # 下一个轮到谁
../.venv/bin/python tools/auto_rotate.py --dry-run   # 这次会挑谁 / 用什么轨迹
../.venv/bin/python tools/auto_rotate.py             # 真跑
```

轮换名单在 `tools/auto_rotate.py` 的 `DEFAULT_ORDER`，**首次使用前改成自己的学号**。指针与历史存在 `_run/rotation.json`，今天已跑过的账户会自动跳过。

---

## 8. 目录结构

```
CloudSport/
├── WebUI-Start.bat / WebUI-Start.sh      网页工作台启动器
├── config.ini.example / accounts.example.json   脱敏配置模板
└── app/
    ├── main.py                            CLI 入口 + 会话编排 + dry-run
    ├── web.py                             本地网页工作台（纯标准库）
    ├── accounts.py                        账户库与切换
    ├── yun_http.py                        协议边界：SM2/SM4 信封、每请求 sign/uuid、三形态解码
    ├── yun_route.py                       轨迹合成：deform 形变引擎 + 任务表构造
    ├── yun_face.py                        人脸：内容哈希绑定、取景门、窗口状态机
    ├── web_ui/                            前端资源（index.html / app.js / app.css）
    ├── scripts/                           环境安装、ADB 抓设备、轨迹融合、人脸标注
    ├── tools/                             登录、路线生成、历史查询、多账户调度
    ├── tasks_else/                        当前任务表
    ├── examples/routes/                   合成轨迹配置
    ├── tests/                             离线测试
    ├── models/  image/                    人脸模型、文档图片
    └── docs/                              使用、架构、UI 规范、历史参考
```

---

## 9. 更新日志

### v1.0.0 · 2026-11-09

**WebUI 整体重写为 Tailwind 设计语言**

- 锁定 Tailwind CSS 4.3.5，样式全部本地构建，不加载 CDN、远程字体或组件库
- 六个工作区重新组织，桌面固定侧栏、手机两行导航，全部支持 hash 书签与前进后退
- 浅色 / 深色 / 跟随系统三态主题，偏好持久化
- 全局自动刷新调度器：顶部统一开关、1/3/5/10/30 秒间隔、上次刷新时间、立即刷新；页面隐藏暂停轮询
- 侧栏显示项目版本与后端连接状态

**总览重构**

- 四项运行概况改为 2×2 带间距状态块
- 空闲时「当前运行账户」仅显示 ` - `，不暴露当前配置账户的身份和设备
- 进度条读取跑步子进程实际处理的轨迹点数；未收到数据不估算，结束链完成前最多 99%
- 移除总览、路线、运行页三个右上角跳转按钮与单账户日志摘要，日志集中到「运行与日志」

**账户与配置**

- 默认多账户管理列表：按姓名 / 学号 / 学校 / 院系 / 班级 / 设备搜索，筛选全部 / 已保存会话 / 待登录
- 跨筛选勾选保留，支持批量刷新所选资料、加入运行队列
- 添加 / 编辑 / 登录使用原生弹窗，支持 Escape 关闭与焦点返回
- 新账户独立生成 Device ID；删除只移除本地记录

**多账户任务**

- 新增可排序队列：顺序 / 并发、上移 / 下移 / 移除 / 打乱
- 固定分配计划，合成方案按账户使用独立种子
- 修改设置后旧计划自动失效

**路线预览**

- 来源、参数、指标组成检查区，右侧本地轨迹图；切换轨迹 JSON 自动预览，请求串行合并为最后一次选择
- 执行命令由预览自动生成且不可编辑，打表锁表、合成锁 cfg
- 预览失败清空地图并撤销命令

**验收**

- `npm run build:css`、JS 语法检查、Git 空白检查通过；既有 DOM ID 全部保留，后端 API 契约未变
- 浏览器完整流程验证：账户增改切换、登录取消 / 失败 / 成功、配置保存、三种路线方案、缩放、离线执行 / 停止 / 日志下载、历史详情 / 导出、批次计划 / 执行 / 停止
- **62 张截图**覆盖六个工作区、双主题、初始与有数据状态、错误状态和完整滚动；320 / 390 / 900 / 1440 px 四宽度布局，键盘导航、焦点返回、主题持久化、系统主题、减少动态效果均通过
- 无页面 JavaScript 异常与外部请求

### 2026-10-08

- `main.py` 交互式模式升级，一步步选择即可使用合成配置
- 新增 `web.py` 前端界面，可在地图上预览即将发送的轨迹
- 合成引擎简化：形状与原轨迹显著不同，同源换种子结果也显著不同；里程 / 步频 / 配速按 ±10% 随机偏移

### 2026-09-23

- 路线生成与打表播放模式改进：支持保留节奏变化、自动种子、可跑区域校验
- 按任务里程上限截断，依据客户端规则确定上传批次

### 2026-09-12

- 重构协议层：每请求新鲜签名、splitPoint 载荷保真、结束前状态检查、dry-run 离线演练

### 2025-12-09

- 解决 SM2 验签问题（`04` 头 hex → Base64），支持随机密钥

---

## 10. 技术要点

### 协议层

- SM2 包 SM4 信封，密钥每请求随机；`cipherKey` 只加密不解密
- 每请求随机大写 UUID + 新鲜 `utc` + 重算 `sign`
- `code≠200 → BusinessException` 传播即停，后续 split/finish 一律不发
- 明文 / SM4 / SM4+gzip 三形态统一解码

### 结束链

```
/run/isStandard 状态检查 → 必要尾批 → finish
```

| 检查结果 | 处理 |
|---|---|
| HTTP / 解码 / code 失败 | 停止，不发尾批与 finish |
| `isCheat=Y`（即使 `isStandard=Y`） | 显示服务端标记并停止 |
| `isStandard=Y` 且无 `isCheat=Y` | 发送尾批，确认后 finish |
| `isStandard` 非 Y / 缺失 / 未知 | 停止，保留现场 |

### 离线验证

```bash
cd app
../.venv/bin/python main.py --dry-run -f config.ini --dry-home dry_run_home.json -t tasks_else
../.venv/bin/python -m pytest tests
```

`--dry-run` 构造全部请求体但不发出，可完整走通 start → 分批 → 状态检查 → 尾批 → finish 的链路。

---

## 11. 边界与免责

1. **这是第三方脚本，不是官方客户端。** 用它意味着绕过学校的跑步核验机制。后果（成绩作废、纪律处理）由使用者自负。
2. **人脸不伪造。** 没有照片就停下，不会代你生成人脸材料。如果学校启用了服务端比对与反欺骗，静态照片大概率过不了 —— 最稳的方式是真人跑那一次。
3. **轨迹不保证通过人工审查。** 合成轨迹解决了"同一条轨迹重复上传"的问题，但同源同种子结果完全相同；反复使用同一来源仍可能保留可识别相似性。
4. **登录会顶掉手机 App 的会话。** 这是服务端单一会话机制决定的，绕不开，手机上重新登录即可。
5. **批量代跑有强特征。** 多账户在同一 IP、同一时段、同一块场地同时产生轨迹本身就是异常信号。真要跑，错开时间、分批上、每账户用自己的真机指纹。

仅供学习交流。请遵守所在学校的规定。

---

## 12. 相关文档

| 文档 | 内容 |
|---|---|
| [docs/WEB_UI.md](docs/WEB_UI.md) | 网页工作台完整操作流程 |
| [docs/UI_DESIGN.md](docs/UI_DESIGN.md) | Tailwind 界面规范与验收记录 |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | 分层结构、线上载荷投影、偏差清单 |
| [docs/ROUTE_GENERATION.md](docs/ROUTE_GENERATION.md) | 合成配置完整键表与参数范围 |
| [docs/USAGE.md](docs/USAGE.md) | 逐条 CLI 与失败分支表 |
| [docs/PROJECT_LAYOUT.md](docs/PROJECT_LAYOUT.md) | 目录与功能对应、WebUI 与 CLI 功能映射 |
| [docs/SCHOOL_DIRECTORY_20260913.md](docs/SCHOOL_DIRECTORY_20260913.md) | 学校目录对照表 |
| [docs/questions.md](docs/questions.md) | 常见问答 |

协议层的早期实现参考了 [yunForNewVersion](https://github.com/Zirconium233/yunForNewVersion) 的公开工作，本项目的协议重构、轨迹引擎与本地工作台均为独立实现。