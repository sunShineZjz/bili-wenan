"""字幕获取（多通道）与解析、文案格式化。"""
from __future__ import annotations

import json
import re
from typing import Any, Optional

from bilibili_client import BiliClient, VideoInfo, parse_cookie
from ytdlp_util import fetch_subtitles_ytdlp


class NoSubtitleError(Exception):
    """所有通道均未获取到可用字幕。"""


# ---------- 字幕轨道排序 ----------

PREFERRED_LANGS = ["zh-Hans", "zh-CN", "zh-Hant", "zh-TW", "zh-HK", "zh", "ai-zh"]


def _lang_rank(lan: str) -> int:
    lan = (lan or "").lower()
    for i, pref in enumerate(PREFERRED_LANGS):
        if lan == pref.lower():
            return i
    if "zh" in lan:
        return 7 if "ai" in lan else 5
    return 100  # 非中文轨道排最后


def rank_tracks(tracks: Optional[list[dict]]) -> list[dict]:
    """过滤无效轨道并按中文优先排序。"""
    valid = []
    for track in tracks or []:
        if not isinstance(track, dict):
            continue
        if not (track.get("subtitle_url") or ""):
            continue
        lan = (track.get("lan") or "").lower()
        ai_status = track.get("ai_status")
        if lan.startswith("ai-") and ai_status not in (None, 2):
            continue  # AI 字幕尚未生成完成
        valid.append(track)
    return sorted(valid, key=lambda t: _lang_rank(t.get("lan") or ""))


# ---------- 字幕解析 ----------

def _clean_text(text: Any) -> str:
    text = str(text or "")
    text = text.replace("\u200b", "").replace("\ufeff", "")
    return " ".join(text.split())


def parse_subtitle_json(data: Any) -> list[dict]:
    """解析 B 站字幕 JSON：{body:[{from,to,content}]} 或直接是列表。"""
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except ValueError:
            return parse_subtitle_vtt(data)
    body = None
    if isinstance(data, dict):
        body = data.get("body")
        if body is None:
            body = data.get("subtitles") or data.get("data")
    elif isinstance(data, list):
        body = data
    if not isinstance(body, list):
        return []
    segments: list[dict] = []
    for item in body:
        if not isinstance(item, dict):
            continue
        start = item.get("from", item.get("start"))
        end = item.get("to", item.get("end"))
        content = item.get("content", item.get("text"))
        if start is None or content is None:
            continue
        text = _clean_text(content)
        if not text:
            continue
        try:
            start = float(start)
            end = float(end if end is not None else start)
        except (TypeError, ValueError):
            continue
        if end < start:
            end = start
        segments.append({"start": round(start, 3), "end": round(end, 3), "text": text})
    return segments


_TS_RE = re.compile(r"(?:(\d{1,2}):)?(\d{1,2}):(\d{2})[.,](\d{1,3})")
_INLINE_TAG_RE = re.compile(r"<[^>]+>")


def _parse_ts(match: re.Match) -> float:
    h = int(match.group(1) or 0)
    m = int(match.group(2))
    s = int(match.group(3))
    ms = int(match.group(4).ljust(3, "0"))
    return h * 3600 + m * 60 + s + ms / 1000.0


def parse_subtitle_vtt(text: str) -> list[dict]:
    """解析 VTT / SRT 文本为 segments。"""
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    lines = text.split("\n")
    segments: list[dict] = []
    i, n = 0, len(lines)
    while i < n:
        line = lines[i]
        if "-->" in line:
            left, _, right = line.partition("-->")
            lm = _TS_RE.search(left)
            rm = _TS_RE.search(right)
            start = _parse_ts(lm) if lm else None
            end = _parse_ts(rm) if rm else None
            i += 1
            content_lines = []
            while i < n and lines[i].strip():
                content_lines.append(lines[i].strip())
                i += 1
            content = _clean_text(_INLINE_TAG_RE.sub("", " ".join(content_lines)))
            if content and start is not None:
                if end is None or end < start:
                    end = start
                segments.append(
                    {"start": round(start, 3), "end": round(end, 3), "text": content}
                )
        else:
            i += 1
    return _dedupe_segments(segments)


def _dedupe_segments(segments: list[dict]) -> list[dict]:
    """去掉重复/滚动式字幕产生的冗余。"""
    out: list[dict] = []
    for seg in segments:
        if out and seg["text"] == out[-1]["text"]:
            continue
        if out and seg["text"].startswith(out[-1]["text"]) and len(seg["text"]) > len(out[-1]["text"]):
            rest = seg["text"][len(out[-1]["text"]):].strip()
            if not rest:
                continue
            seg = dict(seg, text=rest)
        out.append(seg)
    return out


def parse_subtitle_content(data: Any) -> list[dict]:
    """自动识别 JSON / VTT / SRT 内容并解析。"""
    if isinstance(data, (dict, list)):
        return parse_subtitle_json(data)
    text = str(data or "")
    stripped = text.lstrip()
    if stripped.startswith(("{", "[")):
        try:
            return parse_subtitle_json(json.loads(stripped))
        except ValueError:
            pass
    return parse_subtitle_vtt(text)


def parse_subtitle_file(path: str) -> list[dict]:
    with open(path, "r", encoding="utf-8", errors="ignore") as fh:
        return parse_subtitle_content(fh.read())


# ---------- 多通道获取 ----------

def fetch_subtitles(
    client: BiliClient, info: VideoInfo, cookie_str: str, workdir: str
) -> tuple[list[dict], str]:
    """依次尝试各通道获取字幕。返回 (segments, 来源描述)，全部失败抛 NoSubtitleError。"""
    errors: list[str] = []

    def try_tracks(tracks: list[dict], source: str) -> Optional[tuple[list[dict], str]]:
        for track in rank_tracks(tracks):
            try:
                data = client.fetch_subtitle_json(track["subtitle_url"])
                segs = parse_subtitle_content(data)
            except Exception as exc:
                errors.append(f"{source} 字幕下载失败：{exc}")
                continue
            if segs:
                label = track.get("lan_doc") or track.get("lan") or "字幕"
                return segs, f"{label}"
        return None

    channels: list[tuple[str, Any]] = []
    if client.cookies:
        # 有 Cookie 时 player/wbi/v2 最稳
        channels.append(
            ("player", lambda: client.get_subtitles_player(info.bvid, info.aid, info.cid))
        )
        channels.append(("dm", lambda: client.get_subtitles_dm(info.aid, info.cid)))
    else:
        # 匿名时 player/wbi/v2 通常返回空，直接用匿名通道
        channels.append(("dm", lambda: client.get_subtitles_dm(info.aid, info.cid)))

    for name, fetch in channels:
        try:
            tracks = fetch()
        except Exception as exc:
            errors.append(str(exc))
            continue
        if not tracks:
            continue
        got = try_tracks(tracks, name)
        if got:
            return got

    # 通道3：yt-dlp 兜底
    try:
        segs = fetch_subtitles_ytdlp(info.url, workdir, parse_cookie(cookie_str))
        if segs:
            return segs, "yt-dlp 自动字幕"
        errors.append("yt-dlp：未找到字幕")
    except Exception as exc:
        errors.append(str(exc))

    detail = "；".join(e for e in errors[:3] if e)
    raise NoSubtitleError(detail or "未找到可用字幕")


# ---------- 文案格式化 ----------

CJK_RE = re.compile(r"[\u2e80-\u9fff\uf900-\ufaff\uff00-\uffef\u3000-\u303f]")


def _is_cjk(ch: str) -> bool:
    return bool(CJK_RE.match(ch))


def _join_piece(acc: str, piece: str) -> str:
    if not acc:
        return piece
    if not piece:
        return acc
    if _is_cjk(acc[-1]) or _is_cjk(piece[0]):
        return acc + piece
    return acc + " " + piece


def group_paragraphs(segments: list[dict], gap: float = 2.5) -> list[tuple[float, str]]:
    """按停顿间隔把字幕片段合并为自然段落，返回 [(起始秒, 段落文本)]。"""
    paras: list[tuple[float, str]] = []
    cur_text = ""
    cur_start: Optional[float] = None
    prev_end: Optional[float] = None
    for seg in segments:
        text = (seg.get("text") or "").strip()
        if not text:
            continue
        start = float(seg.get("start") or 0)
        end = float(seg.get("end") if seg.get("end") is not None else start)
        if cur_text and prev_end is not None and start - prev_end > gap:
            paras.append((cur_start or 0.0, cur_text))
            cur_text = ""
            cur_start = None
        if not cur_text:
            cur_start = start
        cur_text = _join_piece(cur_text, text)
        prev_end = end
    if cur_text:
        paras.append((cur_start or 0.0, cur_text))
    return paras


def fmt_clock(seconds: float) -> str:
    total = int(seconds or 0)
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


def fmt_srt_time(seconds: float) -> str:
    ms_total = int(round(max(float(seconds or 0), 0) * 1000))
    h, rem = divmod(ms_total, 3600000)
    m, rem = divmod(rem, 60000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def segments_to_plain(segments: list[dict], title: str = "") -> str:
    body = "\n\n".join(text for _, text in group_paragraphs(segments))
    if title:
        return f"{title}\n\n{body}" if body else title
    return body


def segments_to_markdown(
    segments: list[dict], info: VideoInfo, method_label: str, detail: str
) -> str:
    lines = [f"# {info.title}", ""]
    author = info.owner or "未知"
    lines.append(f"> 作者：{author} ｜ 时长：{fmt_clock(info.duration)} ｜ 视频：{info.url}")
    lines.append(f"> 提取方式：{method_label}（{detail}）")
    lines.append("")
    for start, text in group_paragraphs(segments):
        lines.append(f"**{fmt_clock(start)}** {text}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def segments_to_srt(segments: list[dict]) -> str:
    blocks: list[str] = []
    idx = 1
    for seg in segments:
        text = (seg.get("text") or "").strip()
        if not text:
            continue
        start = max(float(seg.get("start") or 0), 0.0)
        end = max(float(seg.get("end") or 0), start + 0.001)
        blocks.append(f"{idx}\n{fmt_srt_time(start)} --> {fmt_srt_time(end)}\n{text}\n")
        idx += 1
    return "\n".join(blocks)
