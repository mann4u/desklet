[app]
title = Desklet
project_dir = ..
input_file = src/desklet/app.py
exec_directory = build/windows
project_file =
icon =

[python]
packages = Nuitka==4.1.1

[qt]
qml_files =
excluded_qml_plugins =
modules = QtCore, QtGui, QtWidgets
plugins = platforms, styles, imageformats

[nuitka]
mode = standalone
extra_args = --quiet --noinclude-qt-translations
macos.permissions =

[buildozer]
mode = debug
recipe_dir =
jars_dir =
ndk_path =
sdk_path =
local_libs =
arch =
