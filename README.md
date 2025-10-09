# Desklet

面向 Windows 的独立桌面浮窗助手：从任意应用唤起浮窗，用剪贴板内容提问，隐藏后继续接收回答，并在重启后用原服务追问。

## 功能

- 快捷键唤起浮窗（冲突时降级到托盘入口并可改键），`Esc` 隐藏，托盘「退出」结束应用。
- 剪贴板文本作为可移除预览；空剪贴板也可直接提问。
- 单任务：同一时刻只允许一个生成请求；隐藏后生成继续。
- 流式显示、停止（保留已收文字）、手动重试（沿用原问题与原服务）。
- 本地历史（SQLite，长期保留，手动整段删除）与重启恢复。
- 多服务：每个对话绑定创建时的服务配置；改变接口地址生成新配置，旧配置保留并禁用。
- 密钥只存 Windows 凭据管理器，配置只保存凭据索引。
- 诊断日志只记录事件、匿名请求编号、耗时与错误类别。

## 开发

```bash
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.lock
.venv/bin/pip install -e .
.venv/bin/python -m pytest -q
.venv/bin/ruff check src tests
```

启动（开发期）：`.venv/bin/python -m desklet.app`。非 Windows 平台下快捷键不可用，使用托盘入口；凭据从环境变量 `DESKLET_<凭据索引>` 读取。

Windows 打包：在 Windows 上执行 `pyside6-deploy -c packaging/desklet.spec`（详见 `docs/release-checklist.md`）。

## 文档

- `docs/first-run-setup.md` — 首次配置与使用
- `docs/demo-script.md` — 操作演示脚本
- `docs/troubleshooting.md` — 故障恢复与排障
- `docs/dependencies-and-licenses.md` — 依赖、版本与许可证
- `docs/release-checklist.md` — 发布清单
- `docs/known-limitations.md` — 已知限制
- `docs/acceptance-v*.md` — 各版本验收记录

## 许可

第三方组件许可证见 `docs/dependencies-and-licenses.md`。
