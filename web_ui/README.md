# web_ui — WebUI 前端资源

纯静态资源，由根目录的 `web.py` 提供，不经过任何打包服务器的运行时。

| 文件 | 作用 |
|---|---|
| `index.html` | 页面静态结构（六个工作区的 DOM 骨架） |
| `app.js` | 主逻辑：路线预览、执行控制、多账户队列、请求调度 |
| `dashboard.js` | 总览页的状态块、路线图、进度条 |
| `history-accounts.js` | 历史查询与账户管理 |
| `refresh.js` | 全局自动刷新调度器（开关、间隔、手动刷新） |
| `theme.js` | 浅色 / 深色 / 跟随系统三态切换与持久化 |
| `styles.css` | Tailwind 源文件，用 `@apply` 定义可复用组件类 |
| `app.css` | **构建产物**，已提交到仓库。普通用户启动 WebUI 不需要 Node.js |

## 构建

修改 `styles.css` 或 `index.html` 的类名后需要重新生成 `app.css`：

```bash
npm run build:css      # 单次构建
npm run watch:css      # 开发时自动编译
```

在仓库根目录执行（`package.json` 所在位置）。Tailwind CSS 版本锁定为 4.3.5，不加载 CDN。

## 设计规范

配色、字号、间距、断点、交互状态的完整约定见 [docs/UI_DESIGN.md](../docs/UI_DESIGN.md)。
