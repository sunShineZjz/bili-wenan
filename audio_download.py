"""音频下载：直连 B 站 playurl 接口（多 CDN 线路择优），yt-dlp 兜底。"""
from __future__ import annotations

import os
import time
from typing import Callable, Optional

import requests

from bilibili_client import USER_AGENT, BiliClient, VideoInfo, parse_cookie
from ytdlp_util import download_audio_ytdlp

MIN_SPEED_BPS = 40 * 1024   # 探测期平均速度低于该值则换线路
PROBE_SECONDS = 6.0         # 探测期时长
STALL_TIMEOUT = 12.0        # 连续多久收不到数据就换线路

HEADERS = {"User-Agent": USER_AGENT, "Referer": "https://www.bilibili.com/"}


class _SlowLine(Exception):
    pass


def _extract_audio_urls(data: dict) -> list[str]:
    """从 playurl 响应中取出一条音频流的全部候选地址（主地址 + 备用线路）。"""
    dash = (data or {}).get("dash") or {}
    audios = dash.get("audio") or []
    candidates = []
    for item in audios:
        base = item.get("baseUrl") or item.get("base_url")
        if not base:
            continue
        codecs = item.get("codecs") or ""
        urls = [base] + list(item.get("backupUrl") or item.get("backup_url") or [])
        # 优先 mp4a（m4a 容器），其次按带宽从高到低
        candidates.append((0 if "mp4a" in codecs else 1, -(item.get("bandwidth") or 0), urls))
    if not candidates:
        return []
    candidates.sort(key=lambda c: (c[0], c[1]))
    return candidates[0][2]


def _download_one(url: str, dest: str, report: Callable[[float], None]) -> None:
    """下载单条线路；速度过慢或数据不完整时抛异常，由上层换下一条线路。"""
    with requests.get(url, headers=HEADERS, stream=True, timeout=(8, STALL_TIMEOUT)) as resp:
        resp.raise_for_status()
        total = int(resp.headers.get("Content-Length") or 0)
        start = time.time()
        got = 0
        with open(dest, "wb") as fh:
            for chunk in resp.iter_content(64 * 1024):
                if not chunk:
                    continue
                fh.write(chunk)
                got += len(chunk)
                elapsed = time.time() - start
                if total > 0:
                    report(min(got / total, 1.0))
                if elapsed > PROBE_SECONDS and got / elapsed < MIN_SPEED_BPS:
                    if not total or got < total:
                        raise _SlowLine()
        if total > 0 and got < total:
            raise IOError(f"下载不完整：{got}/{total}")


def _download_with_fallback(urls: list[str], dest: str, progress_cb) -> bool:
    """按线路依次尝试；进度对外按最大值单调递增，避免换线路时回跳。"""
    best = 0.0

    def report(frac: float) -> None:
        nonlocal best
        if frac > best:
            best = frac
            if progress_cb:
                progress_cb(best)

    for url in urls:
        try:
            _download_one(url, dest, report)
            return True
        except Exception:
            try:
                if os.path.exists(dest):
                    os.remove(dest)
            except OSError:
                pass
    return False


def download_audio(
    client: BiliClient,
    info: VideoInfo,
    workdir: str,
    cookie_str: str = "",
    progress_cb: Optional[Callable[[float], None]] = None,
) -> str:
    """下载音频文件，返回本地路径。优先直连 CDN（多线路择优），失败回退 yt-dlp。"""
    urls: list[str] = []
    try:
        data = client.get_json(
            "https://api.bilibili.com/x/player/wbi/playurl",
            {"bvid": info.bvid, "cid": info.cid, "fnval": 16, "qn": 64},
            use_wbi=True,
        )
        urls = _extract_audio_urls(data)
    except Exception:
        urls = []

    outdir = os.path.join(workdir, "audio")
    os.makedirs(outdir, exist_ok=True)
    dest = os.path.join(outdir, "audio.m4a")
    if urls and _download_with_fallback(urls, dest, progress_cb):
        return dest

    # 兜底：yt-dlp 下载
    return download_audio_ytdlp(info.url, workdir, parse_cookie(cookie_str), progress_cb)
