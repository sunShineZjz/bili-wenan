"""bili-wenan：B站视频文案提取工具 Web 服务入口。"""
from __future__ import annotations

import os
import shutil
import tempfile
import threading
import time
import uuid
import webbrowser

from flask import Flask, jsonify, render_template, request

from audio_download import download_audio
from bilibili_client import BiliClient, parse_video_ref
from subtitle import (
    NoSubtitleError,
    fetch_subtitles,
    segments_to_markdown,
    segments_to_plain,
    segments_to_srt,
)
from transcriber import (
    DEFAULT_MODEL,
    MODEL_CHOICES,
    MODEL_SIZES,
    TranscriberError,
    model_is_downloaded,
    transcribe,
)

WORK_ROOT = os.path.join(tempfile.gettempdir(), "bili_wenan_work")
MAX_TASKS = 30

app = Flask(__name__)
app.json.ensure_ascii = False

_tasks: dict[str, dict] = {}
_tasks_lock = threading.Lock()


# ---------- 任务管理 ----------

def _new_task() -> dict:
    task = {
        "id": uuid.uuid4().hex[:12],
        "status": "queued",
        "stage": "排队中",
        "progress": 0,
        "message": "",
        "result": None,
        "error": None,
        "created_at": time.time(),
    }
    with _tasks_lock:
        finished = [t for t in _tasks.values() if t["status"] in ("done", "error")]
        if len(_tasks) >= MAX_TASKS and finished:
            finished.sort(key=lambda t: t["created_at"])
            for t in finished[: len(_tasks) - MAX_TASKS + 1]:
                _tasks.pop(t["id"], None)
        _tasks[task["id"]] = task
    return task


def _update(task: dict, **fields) -> None:
    with _tasks_lock:
        task.update(fields)


def _friendly_error(exc: Exception) -> str:
    msg = str(exc).strip()
    return msg or type(exc).__name__


def build_result(info, segments: list[dict], method: str, detail: str) -> dict:
    method_label = "字幕提取" if method == "subtitle" else "语音识别"
    plain = segments_to_plain(segments, title=info.title)
    markdown = segments_to_markdown(segments, info, method_label, detail)
    srt = segments_to_srt(segments)
    return {
        "title": info.title,
        "bvid": info.bvid,
        "aid": info.aid,
        "cid": info.cid,
        "owner": info.owner,
        "duration": info.duration,
        "page": info.page,
        "pages": info.pages,
        "url": info.url,
        "method": method,
        "method_label": method_label,
        "detail": detail,
        "chars": len("".join(plain.split())),
        "segment_count": len(segments),
        "segments": segments,
        "text": plain,
        "markdown": markdown,
        "srt": srt,
    }


def run_task(task: dict, url: str, cookie_str: str, model_name: str) -> None:
    workdir = os.path.join(WORK_ROOT, task["id"])
    os.makedirs(workdir, exist_ok=True)
    try:
        _update(task, status="running", stage="解析链接", progress=2)
        try:
            ref = parse_video_ref(url)
        except ValueError as exc:
            raise RuntimeError(str(exc)) from exc

        client = BiliClient(cookie_str)
        _update(
            task,
            stage="获取视频信息",
            progress=6,
            message="正在请求 B 站接口（有自动限速，请稍候）…",
        )
        info = client.get_video_info(ref)

        _update(task, stage="查找字幕", progress=14, message=f"《{info.title}》")
        subtitle_error = ""
        segments = None
        detail = ""
        try:
            segments, detail = fetch_subtitles(client, info, cookie_str, workdir)
        except NoSubtitleError as exc:
            subtitle_error = str(exc)

        method = "subtitle"
        if segments is None:
            method = "asr"
            try:
                _update(
                    task,
                    stage="下载音频",
                    progress=24,
                    message="未找到字幕，改用语音识别（先下载音频）…",
                )

                def on_download(frac: float) -> None:
                    _update(task, progress=int(24 + frac * 22))

                audio_path = download_audio(client, info, workdir, cookie_str, on_download)

                if model_is_downloaded(model_name):
                    model_msg = f"使用语音模型 {model_name}"
                else:
                    model_msg = (
                        f"首次使用需下载语音模型 {model_name}"
                        f"（{MODEL_SIZES.get(model_name, '')}），请耐心等待…"
                    )
                _update(task, stage="加载语音模型", progress=48, message=model_msg)

                def on_transcribe(frac: float) -> None:
                    _update(
                        task,
                        stage="语音识别",
                        progress=int(48 + frac * 50),
                        message=f"语音识别中（{model_name} 模型）…",
                    )

                segments = transcribe(audio_path, model_name, on_transcribe)
                if not segments:
                    raise TranscriberError("语音识别结果为空，音频中可能没有人声")
                detail = f"faster-whisper {model_name}"
            except Exception as exc:
                raise RuntimeError(
                    f"未找到字幕（{subtitle_error}），语音识别也失败：{_friendly_error(exc)}"
                ) from exc

        _update(task, stage="生成文案", progress=99, message="")
        result = build_result(info, segments, method, detail)
        _update(task, status="done", stage="完成", progress=100, message="", result=result)
    except Exception as exc:
        _update(task, status="error", stage="失败", error=_friendly_error(exc))
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


# ---------- 路由 ----------

@app.route("/")
def index():
    return render_template(
        "index.html",
        default_model=DEFAULT_MODEL,
        model_choices=MODEL_CHOICES,
        model_sizes=MODEL_SIZES,
    )


@app.post("/api/extract")
def api_extract():
    data = request.get_json(silent=True) or {}
    url = str(data.get("url") or "").strip()
    cookie = str(data.get("cookie") or "").strip()
    model_name = str(data.get("model") or DEFAULT_MODEL).strip()
    if model_name not in MODEL_CHOICES:
        model_name = DEFAULT_MODEL
    if not url:
        return jsonify({"error": "请输入 B 站视频链接或 BV 号"}), 400
    if len(url) > 2000 or len(cookie) > 8000:
        return jsonify({"error": "输入内容过长"}), 400
    task = _new_task()
    threading.Thread(
        target=run_task, args=(task, url, cookie, model_name), daemon=True
    ).start()
    return jsonify({"task_id": task["id"]})


@app.get("/api/task/<task_id>")
def api_task(task_id: str):
    with _tasks_lock:
        task = _tasks.get(task_id)
        if task is None:
            return jsonify({"error": "任务不存在或已过期"}), 404
        snapshot = dict(task)
    return jsonify(snapshot)


def main() -> None:
    port = int(os.environ.get("PORT", "5000"))
    url = f"http://127.0.0.1:{port}"
    print(f" * B站文案提取工具已启动：{url}")
    print(" * 按 Ctrl+C 退出")
    if not os.environ.get("BILI_WENAN_NO_BROWSER"):
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    app.run(host="127.0.0.1", port=port, debug=False, threaded=True)


if __name__ == "__main__":
    main()
