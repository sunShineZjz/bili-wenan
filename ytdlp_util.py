"""yt-dlp 辅助：Cookie 文件生成、字幕下载（通道3）、音频下载。"""
from __future__ import annotations

import os
import shutil
from typing import Callable, Optional


class YtdlpError(Exception):
    pass


def write_cookiefile(cookie_dict: dict[str, str], path: str) -> str:
    """把 Cookie 字典写成 yt-dlp 可识别的 Netscape 格式文件。"""
    lines = ["# Netscape HTTP Cookie File", ""]
    for key, value in cookie_dict.items():
        lines.append("\t".join([".bilibili.com", "TRUE", "/", "TRUE", "0", key, value]))
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(lines) + "\n")
    return path


def _base_opts(cookie_dict: Optional[dict], workdir: str) -> dict:
    opts: dict = {
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "noplaylist": True,
        "socket_timeout": 20,
        "retries": 2,
    }
    if cookie_dict:
        cf = os.path.join(workdir, "cookies.txt")
        write_cookiefile(cookie_dict, cf)
        opts["cookiefile"] = cf
    return opts


def _short_error(exc: Exception) -> str:
    text = str(exc).strip().splitlines()
    return text[0][:200] if text else type(exc).__name__


def fetch_subtitles_ytdlp(url: str, workdir: str, cookie_dict: Optional[dict] = None) -> list[dict]:
    """通道3：用 yt-dlp 下载字幕文件并解析为 segments。失败抛 YtdlpError。"""
    import yt_dlp
    from subtitle import parse_subtitle_file  # 延迟导入，避免循环依赖

    outdir = os.path.join(workdir, "ytdlp_subs")
    if os.path.isdir(outdir):
        shutil.rmtree(outdir, ignore_errors=True)
    os.makedirs(outdir, exist_ok=True)

    opts = _base_opts(cookie_dict, workdir)
    opts.update(
        {
            "skip_download": True,
            "writesubtitles": True,
            "writeautomaticsub": True,
            "subtitleslangs": ["all"],
            "subtitlesformat": "json/vtt/srt/best",
            "outtmpl": {"default": os.path.join(outdir, "%(id)s.%(ext)s")},
        }
    )
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            ydl.extract_info(url, download=True)
    except Exception as exc:
        raise YtdlpError(f"yt-dlp 获取字幕失败：{_short_error(exc)}") from exc

    files: list[str] = []
    for name in os.listdir(outdir):
        path = os.path.join(outdir, name)
        lower = name.lower()
        if os.path.isfile(path) and lower.endswith((".json", ".vtt", ".srt")):
            files.append(path)
    if not files:
        return []

    def score(path: str) -> tuple:
        name = os.path.basename(path).lower()
        is_cn = "zh" in name or "ai-" in name or "中文" in name
        ext_rank = 0 if name.endswith(".json") else (1 if name.endswith(".vtt") else 2)
        return (0 if is_cn else 1, ext_rank)

    files.sort(key=score)
    for path in files:
        try:
            segs = parse_subtitle_file(path)
            if segs:
                return segs
        except Exception:
            continue
    return []


def download_audio_ytdlp(
    url: str,
    workdir: str,
    cookie_dict: Optional[dict] = None,
    progress_cb: Optional[Callable[[float], None]] = None,
) -> str:
    """用 yt-dlp 下载纯音频流，返回音频文件路径。失败抛 YtdlpError。"""
    import yt_dlp

    outdir = os.path.join(workdir, "ytdlp_audio")
    if os.path.isdir(outdir):
        shutil.rmtree(outdir, ignore_errors=True)
    os.makedirs(outdir, exist_ok=True)

    opts = _base_opts(cookie_dict, workdir)
    opts.update(
        {
            "format": "bestaudio[ext=m4a]/bestaudio/best",
            "outtmpl": {"default": os.path.join(outdir, "audio.%(ext)s")},
            "socket_timeout": 30,
            "retries": 3,
            "overwrites": True,
        }
    )
    if progress_cb:
        def hook(d: dict) -> None:
            try:
                if d.get("status") == "downloading":
                    total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                    done = d.get("downloaded_bytes") or 0
                    if total and total > 0:
                        progress_cb(min(done / total, 1.0))
                elif d.get("status") == "finished":
                    progress_cb(1.0)
            except Exception:
                pass

        opts["progress_hooks"] = [hook]

    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            ydl.extract_info(url, download=True)
    except Exception as exc:
        raise YtdlpError(f"音频下载失败：{_short_error(exc)}") from exc

    for name in sorted(os.listdir(outdir)):
        path = os.path.join(outdir, name)
        if os.path.isfile(path) and not name.endswith((".part", ".ytdl")):
            return path
    raise YtdlpError("音频下载完成但未找到音频文件")
