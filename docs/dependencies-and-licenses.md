# 依赖、版本与许可证记录（v0.1）

> 记录日期：2025-02-27。首版目标平台为 Windows，本机开发环境为 macOS（仅用于单元与集成测试）。

## 运行环境

| 项 | 值 |
|---|---|
| 开发机 | macOS（Darwin 27.4.0，arm64） |
| Python | 3.12.15（项目要求 >= 3.11） |
| 测试平台 | 离屏 Qt（`QT_QPA_PLATFORM=offscreen`） |
| 目标平台 | Windows 10/11 x64（v0.1 尚未在 Windows 实机验证，见「已知限制」） |

## 直接依赖

| 包 | 版本 | 用途 | 许可证 |
|---|---|---|---|
| PySide6 | 6.12.1 | 浮窗界面、剪贴板、跨线程信号 | LGPL-3.0（Qt for Python 另有商业许可） |
| openai | 3.74.1 | OpenAI 兼容接口异步流式客户端 | Apache-2.0 |
| pytest | 9.2.0 | 测试运行器（开发依赖） | MIT |
| pytest-asyncio | 1.5.0 | 异步测试支持（开发依赖） | Apache-2.0 |

### 传递依赖（许可证来源）

| 包 | 版本 | 许可证 |
|---|---|---|
| shiboken6 | 6.12.1 | LGPL-3.0 |
| PySide6_Essentials / Addons / Pdf / WebEngine | 6.12.1 | LGPL-3.0 |
| pydantic | 2.14.4 | MIT |
| pydantic-core | 2.50.5 | MIT |
| httpx2 | 2.18.1 | BSD-3-Clause |
| httpcore2 | 2.18.1 | BSD-3-Clause |
| anyio | 4.16.0 | MIT |
| h11 | 0.16.0 | MIT |
| jiter | 0.21.0 | MIT |
| typing-extensions | 4.16.0 | PSF-2.0 |
| annotated-types | 0.8.0 | MIT |
| typing-inspection | 0.4.5 | MIT |
| idna | 3.22 | BSD-3-Clause |
| sniffio | 1.3.1 | MIT / Apache-2.0 |
| truststore | 0.10.5 | MIT |
| certifi | 2026.7.22 | MPL-2.0 |
| packaging / pluggy / iniconfig / pygments | 26.4 / 1.7.0 / 2.3.1 / 2.21.0 | BSD-2-Clause / MIT / MIT / BSD-2-Clause |

> 说明：`openai` 3.x 的 HTTP 传输层依赖为 `httpx2`（本机安装的包名）。许可证与来源在 v1.0 打包前复核一次。

## 上游组件能力与 Desklet 自有逻辑

| 来源 | 能力 | Desklet 自有部分 |
|---|---|---|
| PySide6 / Qt | 窗口、剪贴板、线程间信号 | 浮窗布局、草稿与预览、事件渲染、按钮状态机 |
| openai Python SDK | Chat Completions 异步流式请求 | 关闭自动重试、错误归类、请求归属与终态幂等 |
| Python 标准库 | asyncio、sqlite3（v0.3 起） | 后台线程循环、协调器状态机 |
| Windows 凭据管理器 | 系统级密钥存取 | 只存凭据索引、写入失败提示重新配置 |

## 已知限制（v0.1）

- 托盘、全局快捷键、单实例、剪贴板预览的焦点恢复属 v0.2，尚未实现；T01 未执行。
- 本地历史（SQLite）与服务配置管理属 v0.3，v0.1 只在内存中保留对话。
- 尚未在真实 Windows 机器上运行；`WindowsCredentialStore` 的 Win32 绑定未实机验证。
- 仅支持文本对话；未实现多服务隔离与重启恢复。
