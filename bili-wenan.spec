# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置：bili-wenan 文件夹版（onedir，无控制台窗口）。

用法：.venv\\Scripts\\python.exe -m PyInstaller bili-wenan.spec --noconfirm
产物：dist\\bili-wenan\\bili-wenan.exe（语音模型需另行复制到 dist\\bili-wenan\\models）
"""
from PyInstaller.utils.hooks import collect_all, collect_submodules

datas = [("templates", "templates")]
binaries = []
hiddenimports = []

# 带二进制/数据文件的包：完整收集（子模块 + 二进制 + 数据）
for pkg in (
    "faster_whisper",   # 含 silero VAD onnx 资源
    "ctranslate2",      # 推理引擎原生库
    "onnxruntime",      # VAD 推理
    "av",               # 音频解码（内置 FFmpeg 库）
    "tokenizers",       # 分词原生扩展
    "opencc",           # 含繁简转换字典数据
    "huggingface_hub",  # 模型下载客户端
    "hf_xet",           # HF 下载加速（可选）
):
    d, b, h = collect_all(pkg)
    datas += d
    binaries += b
    hiddenimports += h

# yt-dlp 的 extractor 全是动态导入，需收集全部子模块
hiddenimports += collect_submodules("yt_dlp")

a = Analysis(
    ["app.py"],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "playwright", "pytest"],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="bili-wenan",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="bili-wenan",
)
