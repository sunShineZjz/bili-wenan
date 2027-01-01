"""语音识别兜底：faster-whisper 本地转写。"""
from __future__ import annotations

import os
import re
import sys
import threading
from typing import Callable, Optional

# 国内网络访问 HuggingFace 较慢，默认走镜像（可用环境变量 HF_ENDPOINT 覆盖）
os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")

DEFAULT_MODEL = "small"
MODEL_CHOICES = ["small", "medium", "large-v3"]
MODEL_SIZES = {"small": "约 460MB", "medium": "约 1.5GB", "large-v3": "约 3GB"}

# HuggingFace 仓库名（faster-whisper 生态的标准模型命名）
MODEL_REPOS = {
    "small": "Systran/faster-whisper-small",
    "medium": "Systran/faster-whisper-medium",
    "large-v3": "Systran/faster-whisper-large-v3",
}

# 识别语言：B 站视频以中文为主；英文视频可改为 "en"，自动检测用 None
ASR_LANGUAGE = "zh"

def _data_dir() -> str:
    """模型存放目录：打包后与 exe 同级，源码运行时为项目目录。"""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


MODEL_DIR = os.path.join(_data_dir(), "models")


class TranscriberError(Exception):
    pass


_models: dict[str, object] = {}
_lock = threading.Lock()

# ---------- 中文后处理（繁转简 + 半角标点转全角） ----------

_cc = None
_PUNCT_MAP = {",": "，", "?": "？", "!": "！", ":": "：", ";": "；"}
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")


def _to_simplified(text: str) -> str:
    global _cc
    if _cc is None:
        try:
            import opencc

            _cc = opencc.OpenCC("t2s")
        except Exception:
            _cc = False
    if _cc:
        try:
            return _cc.convert(text)
        except Exception:
            pass
    return text


def _fix_zh_punct(text: str) -> str:
    """把紧跟在汉字后面的半角 , ? ! : ; 转为全角。"""
    chars = list(text)
    for i in range(1, len(chars)):
        ch = chars[i]
        if ch in _PUNCT_MAP and _CJK_RE.match(chars[i - 1]):
            chars[i] = _PUNCT_MAP[ch]
    return "".join(chars)


def postprocess_zh(text: str) -> str:
    return _fix_zh_punct(_to_simplified(text))


def local_model_dir(model_name: str) -> Optional[str]:
    """打包或手动放置的本地模型目录（models/<name>/model.bin），存在则直接加载、不联网。"""
    folder = os.path.join(MODEL_DIR, model_name)
    if os.path.isfile(os.path.join(folder, "model.bin")):
        return folder
    return None


def model_is_downloaded(model_name: str) -> bool:
    if local_model_dir(model_name):
        return True
    repo = MODEL_REPOS.get(model_name, model_name)
    folder = "models--" + repo.replace("/", "--")
    snapshots = os.path.join(MODEL_DIR, folder, "snapshots")
    try:
        return os.path.isdir(snapshots) and bool(os.listdir(snapshots))
    except OSError:
        return False


def _load_model(model_name: str):
    with _lock:
        if model_name in _models:
            return _models[model_name]
        try:
            from faster_whisper import WhisperModel
        except Exception as exc:  # pragma: no cover
            raise TranscriberError(f"faster-whisper 导入失败：{exc}") from exc
        os.makedirs(MODEL_DIR, exist_ok=True)
        source = local_model_dir(model_name) or model_name
        try:
            model = WhisperModel(
                source, device="cuda", compute_type="float16", download_root=MODEL_DIR
            )
        except Exception:
            try:
                model = WhisperModel(
                    source, device="cpu", compute_type="int8", download_root=MODEL_DIR
                )
            except Exception as exc:
                raise TranscriberError(f"语音模型加载失败：{exc}") from exc
        _models[model_name] = model
        return model


def transcribe(
    audio_path: str,
    model_name: str = DEFAULT_MODEL,
    progress_cb: Optional[Callable[[float], None]] = None,
) -> list[dict]:
    """转写音频为带时间戳的片段列表 [{start, end, text}]。"""
    model = _load_model(model_name)
    kwargs: dict = {
        "language": ASR_LANGUAGE,
        "beam_size": 5,
        "vad_filter": True,
        "vad_parameters": {"min_silence_duration_ms": 500},
    }
    if ASR_LANGUAGE == "zh":
        kwargs["initial_prompt"] = "以下是普通话的句子，请输出简体中文并加上标点符号。"
    try:
        segments_iter, info = model.transcribe(audio_path, **kwargs)
    except Exception as exc:
        raise TranscriberError(f"语音识别启动失败：{exc}") from exc

    total = float(getattr(info, "duration", 0) or 0)
    segments: list[dict] = []
    try:
        for seg in segments_iter:
            text = (seg.text or "").strip()
            if text:
                text = postprocess_zh(text)
                segments.append(
                    {
                        "start": round(float(seg.start), 3),
                        "end": round(float(seg.end), 3),
                        "text": text,
                    }
                )
            if progress_cb and total > 0:
                progress_cb(min(float(seg.end) / total, 0.99))
    except Exception as exc:
        raise TranscriberError(f"语音识别过程中出错：{exc}") from exc
    if progress_cb:
        progress_cb(1.0)
    return segments
