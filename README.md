# B站文案提取工具（bili-wenan）

本地运行的 Web 工具：粘贴 B 站视频链接 / BV 号，一键提取视频口播文案。

- **字幕优先**：视频有 CC 字幕或 AI 字幕时，直接抓取字幕（秒级完成）
- **语音识别兜底**：无字幕视频自动下载音频，用本地 faster-whisper 模型转写
- **多种输出**：纯文本 / 带时间戳 Markdown / SRT 字幕，支持复制与下载
- **支持多P视频**：链接带 `?p=N` 即可提取指定分P（默认 P1）

## 快速开始

环境要求：Python 3.10+（Windows / macOS / Linux 均可）

```bash
# 进入项目目录
cd bili-wenan

# 创建并启用虚拟环境（Windows PowerShell）
python -m venv .venv
.venv\Scripts\activate

# 安装依赖
pip install -r requirements.txt

# 启动服务（会自动打开浏览器 http://127.0.0.1:5000）
python app.py
```

macOS / Linux 下启用虚拟环境用 `source .venv/bin/activate`。

启动后浏览器打开 <http://127.0.0.1:5000>，粘贴链接点击「提取文案」即可。

## 使用方法

1. 在输入框粘贴以下任意一种：
   - 完整链接：`https://www.bilibili.com/video/BV1xx411c7mD`
   - 带分P：`https://www.bilibili.com/video/BV1xx411c7mD?p=2`
   - 短链：`https://b23.tv/xxxxx`
   - 裸 BV 号：`BV1xx411c7mD`
2. 点击「提取文案」，等待进度条走完
3. 在结果区切换「纯文本 / 带时间戳 / SRT」视图，复制或下载

### 关于 Cookie（可选）

遇到「触发 B 站风控」或想提高字幕命中率时，可在「高级选项」中填写 B 站 Cookie：

- 浏览器登录 bilibili.com → F12 打开开发者工具 → Application（应用）→ Cookies → `https://www.bilibili.com`
- 找到 `SESSDATA`，把它的值粘贴进去即可（也可以粘贴完整 Cookie 串 `SESSDATA=xxx; bili_jct=xxx`）
- Cookie 只在本次提取请求中使用，不会被保存到磁盘

### 关于语音识别模型

仅无字幕视频会用到 ASR。首次使用会自动下载模型到 `models/` 目录：

| 模型 | 大小 | 说明 |
|---|---|---|
| `small`（默认推荐） | 约 460MB | CPU 转写约 0.3~0.5× 视频时长，速度和准确度平衡 |
| `medium` | 约 1.5GB | 准确度更高，CPU 约 1× 视频时长 |
| `large-v3` | 约 3GB | 准确度最高，建议有 NVIDIA 显卡时使用 |

- 模型默认从镜像 `hf-mirror.com` 下载（国内可访问）；如需官方源可设置环境变量 `HF_ENDPOINT=https://huggingface.co`
- 有 NVIDIA 显卡时会自动使用 GPU 加速
- 识别语言默认为中文（`transcriber.py` 中 `ASR_LANGUAGE`，英文视频可改为 `"en"`，自动检测用 `None`）

## 提取流程

```
输入链接 → 解析 BV 号 → 获取视频信息（标题 / cid / 分P）
  → 通道1：匿名字幕接口 /x/v2/dm/view（免登录，可直接拿 AI 字幕）
  → 通道2：WBI 签名接口 /x/player/wbi/v2（填写 Cookie 时优先）
  → 通道3：yt-dlp 自动字幕
  → 任一命中 → 解析字幕为纯文本 → 完成
  → 全部未命中 → 下载音频（playurl 接口多 CDN 线路择优，yt-dlp 兜底）
      → faster-whisper 转写 → 完成
```

## 常见问题

**Q：提示「触发 B 站风控」怎么办？**
B 站对匿名请求有限制。在高级选项中填写 Cookie 后重试；程序本身已做请求限速与退避重试。

**Q：为什么有的视频提取很快，有的很慢？**
有字幕的视频走字幕通道，几秒完成；无字幕视频需要下载音频并跑语音模型，耗时与视频时长成正比，进度条会实时显示。

**Q：提取的文案没有标点？**
AI 字幕原文通常不带标点，工具已按停顿间隔自动分段。语音识别（Whisper）生成的文案自带标点。

**Q：首次语音识别卡在「加载语音模型」？**
首次使用需要下载模型文件（约 460MB 起），取决于网速，请耐心等待；下载完成后后续使用无需重复下载。

**Q：启动时端口被占用？**
程序会自动顺延尝试后续端口（5001、5002…）并打开对应地址；也可以设置环境变量 `PORT` 指定起始端口（PowerShell：`$env:PORT=5001; python app.py`）。

## 打包为 exe（Windows）

项目已提供 PyInstaller 打包配置，可生成不依赖 Python 环境的独立程序（文件夹版）：

```bat
build_exe.bat
```

或手动执行：

```bat
.venv\Scripts\python.exe build_exe.py
```

- 产物在 `dist\bili-wenan\`，双击 `bili-wenan.exe` 即可使用（无命令行窗口，自动打开浏览器）
- 构建脚本会自动把已下载的语音模型复制到 exe 同级的 `models\<模型名>\` 目录（自包含结构、离线可用）；未找到模型时程序首次语音识别会自动下载
- 整个 `bili-wenan` 文件夹就是完整程序，压缩成 zip 即可分发给他人（对方无需安装 Python）
- Windows Defender / SmartScreen 可能对未签名 exe 提示风险，选择「仍要运行」即可

## 项目结构

```
bili-wenan/
├── app.py                 # Flask 入口 + 任务队列
├── bilibili_client.py     # B站接口客户端（BV解析、WBI签名、Cookie）
├── subtitle.py            # 字幕多通道获取、解析与文案格式化
├── audio_download.py      # 音频下载（playurl 多 CDN 线路择优 + yt-dlp 兜底）
├── ytdlp_util.py          # yt-dlp 字幕/音频下载
├── transcriber.py         # faster-whisper 语音识别
├── templates/index.html   # 网页界面
├── bili-wenan.spec        # PyInstaller 打包配置
├── build_exe.py           # 打包脚本（PyInstaller 构建 + 复制模型）
├── build_exe.bat          # 双击打包入口（Windows）
├── requirements.txt
└── models/                # 语音模型缓存目录（随 exe 一起打包）
```

## 声明

本工具仅供个人学习与素材整理使用，请尊重原作者版权，勿将提取内容用于商业用途或二次分发。
