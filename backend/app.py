"""Local-first video workstation API. No external paid services."""
import json
import os
import shutil
import subprocess
import threading
import uuid
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

ROOT = Path(__file__).resolve().parents[1]
DATA = Path(os.environ.get('STUDIO_DATA', ROOT / 'data')).resolve()
DATA.mkdir(parents=True, exist_ok=True)
ASSETS = DATA / 'assets'
ASSETS.mkdir(exist_ok=True)
WORK = DATA / 'work'
WORK.mkdir(exist_ok=True)
STATE = DATA / 'project.json'
LOCK = threading.RLock()
EXPORT_LOCK = threading.Lock()
RATIOS = {'9:16': (1080, 1920), '16:9': (1920, 1080), '1:1': (1080, 1080)}
KINDS = {'.jpg': 'image', '.jpeg': 'image', '.png': 'image', '.webp': 'image',
         '.mp4': 'video', '.mov': 'video', '.mkv': 'video', '.webm': 'video',
         '.mp3': 'audio', '.wav': 'audio', '.m4a': 'audio', '.aac': 'audio',
         '.txt': 'text'}
DEFAULT = {'ratio': '9:16', 'script': '', 'media': [], 'captions': [], 'job': None}
app = FastAPI(title='映刻 · 本地 AI 视频工作台')


def load():
    if not STATE.exists():
        return json.loads(json.dumps(DEFAULT))
    return json.loads(STATE.read_text(encoding='utf-8'))


def output_ready(project):
    job = project.get('job') or {}
    return bool((project.get('export_ready') or
                 (job.get('kind', 'export') == 'export' and job.get('status') == 'done'))
                and (DATA / 'output.mp4').is_file())


def save(project):
    if project.get('job') is None:
        project['export_ready'] = False
        (DATA / 'output.mp4').unlink(missing_ok=True)
        (DATA / 'preview.mp4').unlink(missing_ok=True)
    temp = STATE.with_suffix('.tmp')
    temp.write_text(json.dumps(project, ensure_ascii=False, indent=2), encoding='utf-8')
    temp.replace(STATE)


def run(args, cwd=None):
    result = subprocess.run(args, cwd=cwd, capture_output=True, text=True, encoding='utf-8', errors='replace')
    if result.returncode:
        raise RuntimeError(result.stderr[-1800:] or f'命令失败：{args[0]}')
    return result


def duration(path):
    result = run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'default=noprint_wrappers=1:nokey=1', str(path)])
    return float(result.stdout.strip())


def asset_path(item):
    return ASSETS / f"{item['id']}{item['ext']}"


class Caption(BaseModel):
    start: float = Field(ge=0)
    end: float = Field(gt=0)
    text: str = Field(max_length=300)


class Update(BaseModel):
    ratio: str
    script: str = Field(max_length=50000)
    captions: list[Caption]
    media: list[dict]


class Transcribe(BaseModel):
    id: str


@app.get('/api/project')
def get_project():
    with LOCK:
        project = load()
        project['has_output'] = output_ready(project)
        return project


@app.put('/api/project')
def update_project(body: Update):
    if body.ratio not in RATIOS:
        raise HTTPException(400, '不支持的画面比例')
    if any(c.end <= c.start for c in body.captions):
        raise HTTPException(400, '字幕结束时间必须晚于开始时间')
    with LOCK:
        project = load()
        old = {item['id']: item for item in project['media']}
        if len(body.media) != len(old) or {item.get('id') for item in body.media} != set(old):
            raise HTTPException(400, '素材列表只能调整顺序和时长')
        media = []
        for item in body.media:
            source = old[item['id']].copy()
            seconds = item.get('seconds', source['seconds'])
            maximum = 600 if source['kind'] == 'image' else source.get('source_seconds') or source['seconds']
            if isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or not (0.01 if source['kind'] == 'audio' else 0.1) <= seconds <= maximum:
                raise HTTPException(400, '片段时长超出素材范围')
            source['seconds'] = round(float(seconds), 3) if source['kind'] == 'audio' else round(float(seconds), 2)
            if source['kind'] == 'audio':
                start = item.get('start', source.get('start', 0))
                volume = item.get('volume', source.get('volume', 1))
                if (isinstance(start, bool) or not isinstance(start, (int, float)) or not 0 <= start <= 3600
                        or isinstance(volume, bool) or not isinstance(volume, (int, float)) or not 0 <= volume <= 2):
                    raise HTTPException(400, '音频位置或音量超出范围')
                source.update(start=round(float(start), 2), volume=round(float(volume), 2))
            media.append(source)
        changes = dict(ratio=body.ratio, script=body.script, captions=[c.model_dump() for c in body.captions], media=media)
        if any(project[key] != value for key, value in changes.items()):
            project['job'] = None
        project.update(changes)
        save(project)
        return project


@app.post('/api/assets')
async def upload(file: UploadFile = File(...)):
    ext = Path(file.filename or '').suffix.lower()
    if ext not in KINDS:
        raise HTTPException(400, '仅支持常见图片、视频、音频及 TXT 文案')
    identifier = uuid.uuid4().hex
    path = ASSETS / f'{identifier}{ext}'
    total = 0
    try:
        with path.open('wb') as output:
            while chunk := await file.read(1024 * 1024):
                total += len(chunk)
                if total > 500 * 1024 * 1024:
                    raise HTTPException(413, '单个文件不可超过 500 MB')
                output.write(chunk)
        if not total:
            raise HTTPException(400, '文件为空')
        kind = KINDS[ext]
        if kind == 'text':
            try:
                script = path.read_text(encoding='utf-8-sig')
            except UnicodeDecodeError:
                raise HTTPException(400, '文案请保存为 UTF-8 编码的 TXT 文件')
            with LOCK:
                project = load()
                project['script'] = script[:50000]
                project['job'] = None
                save(project)
            path.unlink()
            return project
        try:
            stream_kind = 'v' if kind in ('image', 'video') else 'a'
            probe = run(['ffprobe', '-v', 'error', '-select_streams', f'{stream_kind}:0', '-show_entries', 'stream=codec_name', '-of', 'csv=p=0', str(path)])
            if not probe.stdout.strip():
                raise ValueError('无有效媒体流')
            seconds = round(min(duration(path), 600), 3) if kind != 'image' else 4.0
            if seconds < (0.01 if kind == 'audio' else 0.04):
                raise ValueError('媒体时长无效')
        except (RuntimeError, ValueError):
            raise HTTPException(400, '文件不是有效的媒体文件')
        item = {'id': identifier, 'name': Path(file.filename).name[:120], 'ext': ext,
                'kind': kind, 'seconds': seconds, 'source_seconds': seconds if kind in ('video', 'audio') else None}
        if kind == 'audio':
            item.update(start=0.0, volume=1.0)
        with LOCK:
            project = load()
            project['media'].append(item)
            project['job'] = None
            save(project)
        return project
    except Exception:
        path.unlink(missing_ok=True)
        raise
    finally:
        await file.close()


@app.delete('/api/assets/{identifier}')
def delete_asset(identifier: str):
    with LOCK:
        project = load()
        matching = [item for item in project['media'] if item['id'] == identifier]
        if not matching:
            raise HTTPException(404, '素材不存在')
        project['media'] = [item for item in project['media'] if item['id'] != identifier]
        project['job'] = None
        save(project)
        asset_path(matching[0]).unlink(missing_ok=True)
        return project


@app.get('/api/assets/{identifier}')
def read_asset(identifier: str):
    with LOCK:
        matching = [item for item in load()['media'] if item['id'] == identifier]
    if not matching:
        raise HTTPException(404, '素材不存在')
    return FileResponse(asset_path(matching[0]))


def srt_time(value):
    ms = round(value * 1000)
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f'{h:02}:{m:02}:{s:02},{ms:03}'


def make_srt(captions, path):
    path.write_text(''.join(f'{i}\n{srt_time(c["start"])} --> {srt_time(c["end"])}\n{c["text"].replace(chr(10), " ")}\n\n'
                            for i, c in enumerate(captions, 1)), encoding='utf-8')


def render(project, folder, preview=False, output_path=None):
    clips = [item for item in project['media'] if item['kind'] in ('video', 'image')]
    if not clips:
        raise ValueError('请先导入图片或视频')
    width, height = RATIOS[project['ratio']]
    if preview:
        width, height = max(2, width // 4 * 2), max(2, height // 4 * 2)
    # Preserve whole frame and letterbox when aspect ratios differ.
    vf = f'scale={width}:{height}:force_original_aspect_ratio=decrease,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=25,format=yuv420p'
    for index, item in enumerate(clips):
        source = asset_path(item)
        seconds = item['seconds']
        cmd = ['ffmpeg', '-y', '-loglevel', 'error']
        if item['kind'] == 'image':
            cmd += ['-loop', '1', '-framerate', '25', '-i', str(source)]
        else:
            cmd += ['-i', str(source)]
        cmd += ['-t', str(seconds), '-vf', vf, '-an', '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '23', '-pix_fmt', 'yuv420p', str(folder / f'{index}.mp4')]
        run(cmd)
    transition = min(0.4, min(item['seconds'] for item in clips) / 3) if len(clips) > 1 else 0
    inputs = sum((['-i', f'{i}.mp4'] for i in range(len(clips))), [])
    if len(clips) == 1:
        video_cmd = ['ffmpeg', '-y', '-loglevel', 'error', '-i', '0.mp4', '-c', 'copy', 'joined.mp4']
    else:
        filters = []
        elapsed = clips[0]['seconds']
        previous = '[0:v]'
        for i in range(1, len(clips)):
            output = f'[v{i}]'
            offset = max(0, elapsed - transition)
            filters.append(f'{previous}[{i}:v]xfade=transition=fade:duration={transition:.3f}:offset={offset:.3f}{output}')
            previous = output
            elapsed = offset + clips[i]['seconds']
        video_cmd = ['ffmpeg', '-y', '-loglevel', 'error', *inputs, '-filter_complex', ';'.join(filters), '-map', previous,
                     '-an', '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '23', 'joined.mp4']
    run(video_cmd, cwd=folder)
    total = sum(c['seconds'] for c in clips) - transition * (len(clips) - 1)
    audio_tracks = [item for item in project['media'] if item['kind'] == 'audio' and item.get('start', 0) < total]
    cmd = ['ffmpeg', '-y', '-loglevel', 'error', '-i', 'joined.mp4']
    for item in audio_tracks:
        cmd += ['-i', str(asset_path(item))]
    captions = [c for c in project['captions'] if c['text'].strip() and c['start'] < total]
    if captions:
        make_srt(captions, folder / 'captions.srt')
        cmd += ['-vf', 'subtitles=captions.srt:force_style=FontSize=22\\,Alignment=2\\,MarginV=36']
    cmd += ['-map', '0:v', '-c:v', 'libx264' if captions else 'copy']
    if captions:
        cmd += ['-preset', 'veryfast', '-crf', '23']
    if audio_tracks:
        filters = []
        for index, item in enumerate(audio_tracks, 1):
            delay = round(item.get('start', 0) * 1000)
            filters.append(f'[{index}:a:0]atrim=0:{item["seconds"]},asetpts=PTS-STARTPTS,'
                           f'volume={item.get("volume", 1)},adelay={delay}:all=1[a{index}]')
        filters.append(''.join(f'[a{i}]' for i in range(1, len(audio_tracks) + 1)) +
                       f'amix=inputs={len(audio_tracks)}:duration=longest:dropout_transition=0:normalize=0,'
                       'alimiter=limit=0.95[mix]')
        cmd += ['-filter_complex', ';'.join(filters), '-map', '[mix]', '-c:a', 'aac', '-b:a', '192k']
    output_path = output_path or DATA / ('preview.mp4' if preview else 'output.mp4')
    cmd += ['-t', str(total), '-movflags', '+faststart', str(output_path)]
    run(cmd, cwd=folder)


def export_worker(project, job_id, preview=False):
    folder = WORK / job_id
    folder.mkdir(exist_ok=True)
    try:
        render(project, folder, preview=preview, output_path=folder / 'rendered.mp4')
        with LOCK:
            current = load()
            if (current.get('job') or {}).get('id') == job_id:
                (folder / 'rendered.mp4').replace(DATA / ('preview.mp4' if preview else 'output.mp4'))
                current['job'] = {'id': job_id, 'status': 'done', 'kind': 'preview' if preview else 'export'}
                if not preview:
                    current['export_ready'] = True
                save(current)
    except Exception as exc:
        with LOCK:
            current = load()
            if (current.get('job') or {}).get('id') == job_id:
                current['job'] = {'id': job_id, 'status': 'error', 'kind': 'preview' if preview else 'export', 'message': str(exc)[-1000:]}
                save(current)
    finally:
        shutil.rmtree(folder, ignore_errors=True)
        EXPORT_LOCK.release()


@app.post('/api/export')
def export(preview: bool = False):
    with LOCK:
        project = load()
        if (project.get('job') or {}).get('status') == 'running':
            raise HTTPException(409, '已有导出任务进行中')
        if not any(i['kind'] in ('image', 'video') for i in project['media']):
            raise HTTPException(400, '请先导入图片或视频')
        if not EXPORT_LOCK.acquire(blocking=False):
            raise HTTPException(409, '已有导出任务进行中')
        job_id = uuid.uuid4().hex
        if output_ready(project):
            project['export_ready'] = True
        project['job'] = {'id': job_id, 'status': 'running', 'kind': 'preview' if preview else 'export'}
        save(project)
        threading.Thread(target=export_worker, args=(project, job_id, preview), daemon=True).start()
        return project['job']


@app.post('/api/preview')
def preview():
    return export(preview=True)


@app.get('/api/output')
def output():
    with LOCK:
        ready = output_ready(load())
    if not ready:
        raise HTTPException(404, '尚无可用视频')
    return FileResponse(DATA / 'output.mp4', media_type='video/mp4')


@app.get('/api/preview')
def preview_video():
    job = load().get('job')
    if not job or job['status'] != 'done' or job.get('kind') != 'preview' or not (DATA / 'preview.mp4').exists():
        raise HTTPException(404, '尚无可用预览')
    return FileResponse(DATA / 'preview.mp4', media_type='video/mp4')


@app.post('/api/transcribe')
def transcribe(body: Transcribe):
    with LOCK:
        project = load()
        source = next((i for i in project['media'] if i['id'] == body.id and i['kind'] in ('audio', 'video')), None)
    if not source:
        raise HTTPException(404, '请选择音频或视频素材')
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        raise HTTPException(503, '请按安装说明安装 faster-whisper 后使用识别功能')
    try:
        model = WhisperModel(os.environ.get('STUDIO_WHISPER_MODEL', 'small'), device='cpu', compute_type='int8')
        segments, _ = model.transcribe(str(asset_path(source)), language='zh', vad_filter=True)
        offset = source.get('start', 0) if source['kind'] == 'audio' else 0
        if source['kind'] == 'video':
            visuals = [i for i in project['media'] if i['kind'] in ('image', 'video')]
            index = next(n for n, item in enumerate(visuals) if item['id'] == source['id'])
            transition = min(.4, min(i['seconds'] for i in visuals) / 3) if len(visuals) > 1 else 0
            offset = sum(i['seconds'] for i in visuals[:index]) - transition * index
        captions = [{'start': round(s.start + offset, 2), 'end': round(s.end + offset, 2), 'text': s.text.strip()}
                    for s in segments if s.start < source['seconds']]
    except Exception as exc:
        raise HTTPException(500, f'语音识别失败：{exc}')
    with LOCK:
        project = load()
        project['captions'] = captions
        project['job'] = None
        save(project)
        return project


@app.post('/api/voice')
def voice():
    with LOCK:
        script = load()['script'].strip()
    if not script:
        raise HTTPException(400, '请先输入配音文案')
    try:
        import pyttsx3
        engine = pyttsx3.init()
        voices = engine.getProperty('voices')
        chinese = next((v for v in voices if 'zh' in str(v.languages).lower() or 'chinese' in v.name.lower()), None)
        if chinese:
            engine.setProperty('voice', chinese.id)
        path = ASSETS / f'{uuid.uuid4().hex}.wav'
        engine.save_to_file(script, str(path))
        engine.runAndWait()
        seconds = round(duration(path), 2)
        if seconds <= 0:
            raise ValueError('语音文件为空')
    except Exception as exc:
        raise HTTPException(500, f'本地配音失败，请确认已安装系统语音引擎：{exc}')
    item = {'id': path.stem, 'name': '本地配音.wav', 'ext': '.wav', 'kind': 'audio', 'seconds': seconds,
            'source_seconds': seconds, 'start': 0.0, 'volume': 1.0}
    with LOCK:
        project = load()
        project['media'].insert(0, item)
        project['job'] = None
        save(project)
        return project


DIST = ROOT / 'frontend' / 'dist'
if DIST.exists():
    app.mount('/', StaticFiles(directory=DIST, html=True), name='frontend')
