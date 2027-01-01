"""B站 API 客户端：链接解析、视频信息、WBI 签名、Cookie 处理。"""
from __future__ import annotations

import hashlib
import random
import re
import time
import urllib.parse
from dataclasses import dataclass
from typing import Any, Optional

import requests

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)

BASE_HEADERS = {
    "User-Agent": USER_AGENT,
    "Referer": "https://www.bilibili.com/",
    "Origin": "https://www.bilibili.com",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "zh-CN,zh;q=0.9",
}

SHORT_LINK_HOSTS = ("b23.tv", "bili2233.cn", "bili22.cn", "bili33.cn")

BV_RE = re.compile(r"BV[0-9A-Za-z]{10}")

# WBI 签名固定乱序表
MIXIN_KEY_ENC_TAB = [
    46, 47, 18, 2, 53, 8, 23, 32, 15, 50, 10, 31, 58, 3, 45, 35, 27, 43, 5, 49,
    33, 9, 42, 19, 29, 28, 14, 39, 12, 38, 41, 13, 37, 48, 7, 16, 24, 55, 40,
    61, 26, 17, 0, 1, 60, 51, 30, 4, 22, 25, 54, 21, 56, 59, 6, 63, 57, 62, 11,
    36, 20, 34, 44, 52,
]

CODE_MESSAGES = {
    -400: "请求错误",
    -403: "访问权限不足（可能需要登录 Cookie）",
    -404: "视频不存在或已被删除",
    -412: "触发 B 站风控，请稍后再试，或填写 Cookie",
    -352: "触发 B 站风控，请稍后再试，或填写 Cookie",
    -509: "请求过于频繁，请稍后再试",
    -799: "请求过于频繁，请稍后再试",
    -104: "账号未登录或 Cookie 无效",
}

# 视为风控、可重试的业务码
RISK_CODES = {-352, -412, -509, -799}


class BiliApiError(Exception):
    """B站接口返回业务错误。"""

    def __init__(self, message: str, code: Optional[int] = None):
        super().__init__(message)
        self.code = code


def _code_message(code: Any, fallback: str = "") -> str:
    if code in CODE_MESSAGES:
        return CODE_MESSAGES[code]
    extra = f"，{fallback}" if fallback else ""
    return f"接口返回错误（code={code}{extra}）"


@dataclass
class VideoRef:
    bvid: Optional[str]
    aid: Optional[int]
    page: int = 1


@dataclass
class VideoInfo:
    bvid: str
    aid: int
    cid: int
    title: str
    owner: str
    duration: int
    page: int
    pages: int
    part_title: str
    url: str


def parse_cookie(cookie_str: str) -> dict[str, str]:
    """把用户粘贴的 Cookie 字符串解析为字典。

    支持完整 Cookie 串（SESSDATA=xx; bili_jct=yy）或单独一段 SESSDATA 值。
    """
    cookie_str = (cookie_str or "").strip()
    if not cookie_str:
        return {}
    if "=" not in cookie_str:
        return {"SESSDATA": cookie_str}
    result: dict[str, str] = {}
    for part in cookie_str.split(";"):
        part = part.strip()
        if not part or "=" not in part:
            continue
        key, _, value = part.partition("=")
        key = key.strip()
        if key:
            result[key] = value.strip()
    return result


def _get_mixin_key(orig: str) -> str:
    return "".join(orig[i] for i in MIXIN_KEY_ENC_TAB)[:32]


def sign_wbi(params: dict, img_key: str, sub_key: str) -> dict:
    """对请求参数做 WBI 签名，返回带 wts / w_rid 的新参数。"""
    mixin_key = _get_mixin_key(img_key + sub_key)
    signed = {k: v for k, v in params.items() if v is not None}
    signed["wts"] = int(time.time())
    cleaned = {
        k: "".join(c for c in str(v) if c not in "!'()*")
        for k, v in sorted(signed.items())
    }
    query = urllib.parse.urlencode(cleaned)
    cleaned["w_rid"] = hashlib.md5((query + mixin_key).encode("utf-8")).hexdigest()
    return cleaned


def _resolve_short_link(url: str) -> str:
    """解析 b23.tv 等短链，返回最终跳转地址。"""
    for _ in range(4):
        try:
            resp = requests.get(
                url,
                allow_redirects=False,
                timeout=10,
                headers={"User-Agent": USER_AGENT},
            )
        except requests.RequestException as exc:
            raise BiliApiError(f"短链接解析失败：{exc}") from exc
        location = resp.headers.get("Location")
        if not location:
            return url
        if location.startswith("/"):
            return urllib.parse.urljoin(url, location)
        url = location
        if "bilibili.com/video/" in url:
            return url
    return url


def parse_video_ref(text: str) -> VideoRef:
    """从用户输入中解析出 BV 号 / av 号 / 分P。"""
    raw = (text or "").strip()
    if not raw:
        raise ValueError("无法识别的链接：请输入 B 站视频链接或 BV 号")

    page = 1
    pm = re.search(r"[?&]p=(\d+)", raw)
    if pm:
        page = max(1, int(pm.group(1)))

    m = BV_RE.search(raw)
    if m:
        return VideoRef(bvid=m.group(0), aid=None, page=page)

    if any(host in raw for host in SHORT_LINK_HOSTS):
        if not raw.startswith("http"):
            raw = "https://" + raw
        final = _resolve_short_link(raw)
        pm = re.search(r"[?&]p=(\d+)", final)
        if pm:
            page = max(1, int(pm.group(1)))
        m = BV_RE.search(final)
        if m:
            return VideoRef(bvid=m.group(0), aid=None, page=page)
        am = re.search(r"/video/av(\d+)", final, re.I)
        if am:
            return VideoRef(bvid=None, aid=int(am.group(1)), page=page)
        raise ValueError("短链接解析失败，请直接粘贴视频页面的完整链接")

    am = re.search(r"/video/av(\d+)", raw, re.I) or re.search(r"[?&]aid=(\d+)", raw)
    if am:
        return VideoRef(bvid=None, aid=int(am.group(1)), page=page)

    raise ValueError("无法识别的链接：请输入 B 站视频链接或 BV 号")


class BiliClient:
    """带限速、风控重试、WBI 签名的 B 站接口客户端。"""

    def __init__(self, cookie_str: str = "", min_interval: float = 1.0):
        self.session = requests.Session()
        self.session.headers.update(BASE_HEADERS)
        self.cookies = parse_cookie(cookie_str)
        if self.cookies:
            self.session.cookies.update(self.cookies)
        self.min_interval = min_interval
        self._last_req = 0.0
        self._buvid_loaded = False
        self._wbi_keys: Optional[tuple[str, str]] = None
        self._wbi_ts = 0.0

    # ---------- 内部辅助 ----------

    def _throttle(self) -> None:
        """请求限速：间隔至少 min_interval 秒并带随机抖动。"""
        wait = self.min_interval + random.uniform(0, 0.4) - (time.time() - self._last_req)
        if wait > 0:
            time.sleep(wait)
        self._last_req = time.time()

    def _ensure_buvid(self) -> None:
        """匿名请求前尝试获取 buvid3，降低被风控概率。失败不致命。"""
        if self._buvid_loaded or self.cookies:
            return
        self._buvid_loaded = True
        try:
            self._throttle()
            resp = self.session.get(
                "https://api.bilibili.com/x/frontend/finger/spi", timeout=10
            )
            data = (resp.json() or {}).get("data") or {}
            if data.get("b_3"):
                self.session.cookies.set("buvid3", data["b_3"], domain=".bilibili.com")
            if data.get("b_4"):
                self.session.cookies.set("buvid4", data["b_4"], domain=".bilibili.com")
        except Exception:
            pass

    def _get_wbi_keys(self) -> tuple[str, str]:
        if self._wbi_keys and time.time() - self._wbi_ts < 3600:
            return self._wbi_keys
        self._ensure_buvid()
        self._throttle()
        try:
            resp = self.session.get(
                "https://api.bilibili.com/x/web-interface/nav", timeout=15
            )
            payload = resp.json()
        except Exception as exc:
            raise BiliApiError(f"获取 WBI 签名密钥失败：{exc}") from exc
        data = payload.get("data") or {}
        wbi = data.get("wbi_img") or {}
        img_key = (wbi.get("img_url") or "").rsplit("/", 1)[-1].split(".")[0]
        sub_key = (wbi.get("sub_url") or "").rsplit("/", 1)[-1].split(".")[0]
        if not img_key or not sub_key:
            raise BiliApiError("获取 WBI 签名密钥失败（接口未返回 wbi_img）")
        self._wbi_keys = (img_key, sub_key)
        self._wbi_ts = time.time()
        return self._wbi_keys

    def _sign(self, params: dict) -> dict:
        img_key, sub_key = self._get_wbi_keys()
        return sign_wbi(params, img_key, sub_key)

    def get_json(
        self,
        url: str,
        params: Optional[dict] = None,
        use_wbi: bool = False,
        retries: int = 2,
        timeout: int = 15,
    ) -> Any:
        """GET 请求并返回 data 字段；业务错误抛 BiliApiError，风控自动退避重试。"""
        self._ensure_buvid()
        last_exc: Optional[Exception] = None
        for attempt in range(retries + 1):
            self._throttle()
            try:
                req_params = self._sign(params or {}) if use_wbi else params
                resp = self.session.get(url, params=req_params, timeout=timeout)
            except requests.RequestException as exc:
                last_exc = BiliApiError(f"网络请求失败：{exc}")
                time.sleep(1.5 * (attempt + 1))
                continue
            except BiliApiError:
                raise
            if resp.status_code in (412, 429):
                last_exc = BiliApiError(
                    f"触发 B 站风控（HTTP {resp.status_code}），请稍后再试或填写 Cookie",
                    resp.status_code,
                )
                time.sleep(1.5 * (attempt + 1))
                continue
            try:
                payload = resp.json()
            except ValueError:
                last_exc = BiliApiError(f"接口返回非 JSON 内容（HTTP {resp.status_code}）")
                time.sleep(1.0)
                continue
            code = payload.get("code")
            if code == 0:
                return payload.get("data") or {}
            if code in RISK_CODES:
                last_exc = BiliApiError(_code_message(code), code)
                time.sleep(2.0 * (attempt + 1))
                continue
            raise BiliApiError(_code_message(code, payload.get("message") or ""), code)
        raise last_exc or BiliApiError("请求失败，请稍后重试")

    # ---------- 业务接口 ----------

    def get_video_info(self, ref: VideoRef) -> VideoInfo:
        params = {"bvid": ref.bvid} if ref.bvid else {"aid": ref.aid}
        data = self.get_json("https://api.bilibili.com/x/web-interface/view", params)
        if not data.get("bvid") or not data.get("cid"):
            raise BiliApiError("视频信息不完整，可能视频不可见或需要登录")
        title = data.get("title") or "未命名视频"
        owner = (data.get("owner") or {}).get("name") or ""
        pages = data.get("pages") or [
            {"cid": data["cid"], "part": title, "duration": data.get("duration") or 0}
        ]
        page_idx = min(max(ref.page, 1), len(pages))
        selected = pages[page_idx - 1]
        part_title = selected.get("part") or title
        if len(pages) > 1 and part_title and part_title != title:
            title = f"{title} - P{page_idx} {part_title}"
        duration = int(selected.get("duration") or data.get("duration") or 0)
        page = page_idx
        url = f"https://www.bilibili.com/video/{data['bvid']}"
        if page > 1:
            url += f"?p={page}"
        return VideoInfo(
            bvid=data["bvid"],
            aid=int(data["aid"]),
            cid=int(selected.get("cid") or data["cid"]),
            title=title,
            owner=owner,
            duration=duration,
            page=page,
            pages=len(pages),
            part_title=part_title,
            url=url,
        )

    def get_subtitles_dm(self, aid: int, cid: int) -> list[dict]:
        """通道1：匿名弹幕/字幕元数据接口，无需登录。"""
        data = self.get_json(
            "https://api.bilibili.com/x/v2/dm/view",
            {"aid": aid, "oid": cid, "type": 1},
        )
        subtitle = data.get("subtitle") or {}
        return subtitle.get("subtitles") or []

    def get_subtitles_player(self, bvid: str, aid: int, cid: int) -> list[dict]:
        """通道2：player/wbi/v2 接口（WBI 签名，带上 Cookie 成功率最高）。"""
        data = self.get_json(
            "https://api.bilibili.com/x/player/wbi/v2",
            {"bvid": bvid, "aid": aid, "cid": cid},
            use_wbi=True,
        )
        subtitle = data.get("subtitle") or {}
        return subtitle.get("subtitles") or []

    def fetch_subtitle_json(self, subtitle_url: str) -> Any:
        """下载字幕 CDN 上的 JSON 内容。"""
        url = subtitle_url
        if url.startswith("//"):
            url = "https:" + url
        elif url.startswith("http://"):
            url = "https://" + url[len("http://"):]
        resp = self.session.get(url, timeout=20)
        resp.raise_for_status()
        try:
            return resp.json()
        except ValueError:
            return resp.text
