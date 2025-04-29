; Desklet v0.2 最小 Windows 打包配置（Nuitka / pyside6-deploy 前的占位说明）
; 正式发布（v1.0）会用 pyside6-deploy 生成目录式 Windows 包并压缩。
; 本文件只记录首版最小测试包的构建参数，便于提前检查目标机器的 Qt 运行依赖。

[project]
name = "desklet"
entry_point = "src/desklet/app.py"
mode = "standalone"
output_dir = "build/windows"

[qt]
plugins = ["platforms", "styles", "imageformats"]
exclude_modules = ["PySide6.QtWebEngineCore", "PySide6.QtPdf", "PySide6.QtMultimedia"]

[notes]
; 构建命令（Windows 测试机）：
;   pip install -r requirements.lock
;   pyside6-deploy src/desklet/app.py
; 验证项：无 Python/Qt 环境可启动；托盘、快捷键、浮窗可见。
