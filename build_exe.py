"""一键打包脚本：PyInstaller 构建 + 修复 MSVC 运行库 + 复制语音模型。

用法（在项目目录下）：.venv\\Scripts\\python.exe build_exe.py
产物：dist\\bili-wenan\\bili-wenan.exe

背景：PyInstaller 会按 PATH 搜索依赖 DLL，本机 PATH 中的 JDK / Graphviz 等目录
携带旧版 msvcp140.dll（14.31），与 ctranslate2 4.9.5 不兼容，会导致语音模型加载时
进程崩溃。本脚本做两层保障：
  1. 构建前净化 PATH，剔除携带旧版运行库的第三方目录；
  2. 构建后校验 dist 中的 MSVC 运行库版本，低于系统版本时自动替换。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys

from transcriber import MODEL_CHOICES, MODEL_REPOS

ROOT = os.path.dirname(os.path.abspath(__file__))
DIST = os.path.join(ROOT, "dist", "bili-wenan")
MODEL_DEST = os.path.join(DIST, "models")

MSVC_RUNTIMES = ("msvcp140.dll", "vcruntime140.dll", "vcruntime140_1.dll", "MSVCP140_1.dll")


def _system32() -> str:
    return os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")


def _clean_path_for_build() -> None:
    """构建前净化 PATH：剔除携带旧版 MSVC 运行库的第三方目录，System32 置顶。"""
    sys32 = _system32()
    entries = os.environ.get("PATH", "").split(os.pathsep)
    kept = []
    for entry in entries:
        entry = entry.strip().strip('"')
        if not entry or os.path.normcase(entry) == os.path.normcase(sys32):
            continue
        if os.path.isfile(os.path.join(entry, "msvcp140.dll")):
            print(f"    构建时忽略目录（含可能过旧的运行库）: {entry}")
            continue
        kept.append(entry)
    os.environ["PATH"] = os.pathsep.join([sys32] + kept)


def _file_version_tuple(path: str):
    """读取 Windows DLL 的文件版本号元组，失败返回 None。"""
    try:
        import ctypes
        from ctypes import wintypes

        class VS_FIXEDFILEINFO(ctypes.Structure):
            _fields_ = [
                ("dwSignature", wintypes.DWORD),
                ("dwStrucVersion", wintypes.DWORD),
                ("dwFileVersionMS", wintypes.DWORD),
                ("dwFileVersionLS", wintypes.DWORD),
                ("dwProductVersionMS", wintypes.DWORD),
                ("dwProductVersionLS", wintypes.DWORD),
                ("dwFileFlagsMask", wintypes.DWORD),
                ("dwFileFlags", wintypes.DWORD),
                ("dwFileOS", wintypes.DWORD),
                ("dwFileType", wintypes.DWORD),
                ("dwFileSubtype", wintypes.DWORD),
                ("dwFileDateMS", wintypes.DWORD),
                ("dwFileDateLS", wintypes.DWORD),
            ]

        size = ctypes.windll.version.GetFileVersionInfoSizeW(path, None)
        if not size:
            return None
        buf = ctypes.create_string_buffer(size)
        if not ctypes.windll.version.GetFileVersionInfoW(path, 0, size, buf):
            return None
        ptr = ctypes.c_void_p()
        length = wintypes.UINT()
        if not ctypes.windll.version.VerQueryValueW(buf, "\\", ctypes.byref(ptr), ctypes.byref(length)):
            return None
        info = ctypes.cast(ptr, ctypes.POINTER(VS_FIXEDFILEINFO)).contents
        return (
            info.dwFileVersionMS >> 16,
            info.dwFileVersionMS & 0xFFFF,
            info.dwFileVersionLS >> 16,
            info.dwFileVersionLS & 0xFFFF,
        )
    except Exception:
        return None


def build() -> None:
    print("[1/3] PyInstaller 打包中…")
    _clean_path_for_build()
    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        os.path.join(ROOT, "bili-wenan.spec"),
        "--noconfirm",
    ]
    subprocess.run(cmd, cwd=ROOT, check=True)


def fix_msvc_runtimes() -> None:
    """构建后校验：dist 中版本低于 System32 的 MSVC 运行库替换为系统版本。"""
    internal = os.path.join(DIST, "_internal")
    sys32 = _system32()
    fixed = []
    for name in MSVC_RUNTIMES:
        target = os.path.join(internal, name)
        source = os.path.join(sys32, name)
        if not (os.path.isfile(target) and os.path.isfile(source)):
            continue
        tv, sv = _file_version_tuple(target), _file_version_tuple(source)
        if tv is None or sv is None:
            continue
        if sv > tv:
            try:
                shutil.copy2(source, target)
                fixed.append(f"{name} {'.'.join(map(str, tv))} -> {'.'.join(map(str, sv))}")
            except OSError as exc:
                print(f"    警告：替换 {name} 失败：{exc}")
    if fixed:
        print("    已修正 MSVC 运行库版本:", ", ".join(fixed))


def _copy_local_model(name: str) -> bool:
    """models/<name>/model.bin 已是自包含目录，直接复制。"""
    src = os.path.join(ROOT, "models", name)
    if os.path.isfile(os.path.join(src, "model.bin")):
        shutil.copytree(src, os.path.join(MODEL_DEST, name), dirs_exist_ok=True)
        return True
    return False


def _copy_hf_cache_model(name: str) -> bool:
    """从 HuggingFace 缓存布局中取快照，解引用符号链接复制为自包含目录。"""
    repo = MODEL_REPOS.get(name, name)
    snapshots = os.path.join(ROOT, "models", "models--" + repo.replace("/", "--"), "snapshots")
    if not os.path.isdir(snapshots):
        return False
    for rev in os.listdir(snapshots):
        src = os.path.join(snapshots, rev)
        if os.path.isfile(os.path.join(src, "model.bin")):
            shutil.copytree(
                src, os.path.join(MODEL_DEST, name), dirs_exist_ok=True, symlinks=False
            )
            return True
    return False


def copy_models() -> None:
    print("[3/3] 复制语音模型…")
    if os.path.isdir(MODEL_DEST):
        shutil.rmtree(MODEL_DEST)
    os.makedirs(MODEL_DEST, exist_ok=True)
    copied = []
    for name in MODEL_CHOICES:
        if _copy_local_model(name) or _copy_hf_cache_model(name):
            copied.append(name)
    if copied:
        print("    已复制模型:", ", ".join(copied))
    else:
        print("    未找到已下载的模型，程序首次语音识别时将自动下载")


if __name__ == "__main__":
    build()
    fix_msvc_runtimes()
    copy_models()
    print("打包完成，输出目录：", DIST)
