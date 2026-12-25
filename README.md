# 映刻 · AI 短视频工作台

面向 Windows 初学者的**本地优先**中文短视频制作软件。导入素材、按顺序排列视频和图片，设置 9:16 / 16:9 / 1:1 比例、编辑字幕、生成本地配音，然后导出 1080P MP4。不需要登录、银行卡或收费 API。源码使用 Python、FastAPI、React 和 FFmpeg，语音识别使用可选的开源 faster-whisper。

## Windows 安装与一键启动

1. 在 Windows 10/11 安装 [Python 3.11](https://www.python.org/downloads/windows/)（安装时勾选 **Add Python to PATH**）、[Node.js LTS](https://nodejs.org/en/download) 和 [FFmpeg](https://ffmpeg.org/download.html#build-windows)（推荐 Gyan.dev 的 release essentials；解压后把 `bin` 文件夹加入 Windows 用户的 `Path`）。这些均有免费版本。安装后重新打开终端，输入 `py -3 --version`、`node --version`、`ffmpeg -version`、`ffprobe -version` 确认能运行。
2. 在 GitHub 仓库点 **Code → Download ZIP**，解压到自己有写入权限的目录（例如文档目录，避免 `C:\Program Files`）。
3. 双击 **`start-windows.bat`**。首次启动会自动创建 Python 虚拟环境、安装依赖、构建前端，然后打开本机浏览器。之后双击同一文件即可启动；**不要关闭命令窗口**。若浏览器没有自动打开，访问 `http://127.0.0.1:8000`。
4. Whisper 识别为**可选安装**：在软件目录打开命令提示符，运行 `.venv\Scripts\python.exe -m pip install -r backend\requirements-ai.txt`，随后重启启动脚本。首次使用会从 Hugging Face 下载开源 `small` 模型（约数百 MB）；配置环境变量 `STUDIO_WHISPER_MODEL=tiny` 可改用更小但准确度较低的模型；下载完成后可离线运行。首次下载需联网，不会调用收费 API。没有模型时其余功能仍可使用。
5. 语音配音使用 Windows 内置 SAPI 语音。要配中文配音，请在 **设置 → 时间和语言 → 语言和区域/语音** 安装中文语音包。若未安装，系统可能选用其他语言的默认声音。

**磁盘与性能：**建议预留数 GB 空间；1080P FFmpeg 渲染和 CPU 语音识别会占用较多内存与时间，短视频/少量素材优先。文件上限 500 MB/个；单片段最长 600 秒。全部项目素材、临时数据和成片保存在软件目录的 `data/` 下，不会上传到第三方。删除 `data/` 会永久删除项目；备份时复制该目录即可。启动服务仅监听本机 `127.0.0.1`。

## 使用流程

1. 拖入图片、视频、音频或 UTF-8 `.txt` 文案；图片默认 4 秒，视频默认完整时长（可缩短）。每条音频有独立轨道，选中后可设置入点、时长和音量（0–2 倍），导出时自动混音；用视频轨片段右下角的箭头调整画面顺序。
2. 选择画面比例，在右侧输入文案。点击“生成 AI 配音”调用系统本地语音引擎；选中音频或视频后点击“语音识别字幕”识别该素材（未选中时使用列表中的第一条音频或视频）（安装 Whisper 扩展后可用）。也可在“字幕编辑”手动添加、调整时间和内容。
3. 点击“合成预览”生成半分辨率的拼接预览；满意后点“导出 1080P”。所有视觉片段会缩放并加黑边适配比例，片段之间使用淡化转场，字幕烧录到画面，音频按各自位置与音量混音。完成后在预览器播放或下载 MP4。未生成合成预览/成片时，预览器显示选中的单个素材。

> 基础版限制：单项目、本地单用户；视频画面原声不保留（可另行导入原声音频）；不支持逐帧拖拽剪辑、字幕样式控制、自动分镜或音轨自动降噪。Whisper 模型首次下载依赖网络。后续阶段可增加逐帧时间线、自动文案分镜、多音轨混音、离线模型安装包和 Windows 原生安装器。

## 开发与验证（Linux / macOS）

要求 Python 3.10+、Node.js 18+、FFmpeg（含 ffprobe、libx264、libass）、系统语音引擎（Linux 可用 espeak）。

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r backend/requirements-dev.txt
cd frontend && npm ci && npm run build && cd ..
.venv/bin/python -m uvicorn backend.app:app --host 127.0.0.1 --port 8000
```

开发界面可在 `frontend/` 执行 `npm run dev`，Vite 自动代理 API 到 8000 端口。自动化检查：`.venv/bin/python -m unittest discover -s tests` 与 `npm run build --prefix frontend`。可设置 `STUDIO_DATA` 指向独立数据目录。代码基于开源技术，不包含付费服务、遥测或远程账户。
