import importlib
import math
from array import array
import os
import tempfile
import time
import unittest
from unittest.mock import patch
from types import SimpleNamespace
from pathlib import Path

from fastapi.testclient import TestClient


class StudioTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        os.environ['STUDIO_DATA'] = self.temp.name
        import backend.app as module
        self.studio = importlib.reload(module)
        self.client = TestClient(self.studio.app)
        # Faster test encoding; production ratios remain at 1080p.
        self.studio.RATIOS['9:16'] = (180, 320)

    def tearDown(self):
        self.temp.cleanup()
        os.environ.pop('STUDIO_DATA', None)

    def upload(self, name, content):
        result = self.client.post('/api/assets', files={'file': (name, content)})
        self.assertEqual(result.status_code, 200, result.text)
        return result.json()

    def test_import_save_render_and_download(self):
        self.assertEqual(self.client.get('/api/project').json()['media'], [])
        image = bytes.fromhex('89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000b49444154789c636000020000050001a5f645400000000049454e44ae426082')
        project = self.upload('test.png', image)
        project = self.upload('script.txt', '你好，这是测试文案。'.encode('utf-8'))
        self.assertIn('你好', project['script'])
        item = project['media'][0]
        item['seconds'] = 1.5
        captions = [{'start': 0, 'end': 1.2, 'text': '你好世界'}]
        saved = self.client.put('/api/project', json={'ratio': '9:16', 'script': project['script'], 'media': [item], 'captions': captions})
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual(self.client.get('/api/assets/' + item['id']).status_code, 200)
        self.assertEqual(self.client.get('/api/assets/not-an-id').status_code, 404)
        self.assertEqual(self.client.get('/api/output').status_code, 404)
        job = self.client.post('/api/export')
        self.assertEqual(job.status_code, 200, job.text)
        self.assertEqual(self.client.post('/api/export').status_code, 409)
        for _ in range(100):
            status = self.client.get('/api/project').json()['job']
            if status['status'] != 'running':
                break
            time.sleep(.2)
        self.assertEqual(status['status'], 'done', status)
        output = self.client.get('/api/output')
        self.assertEqual(output.status_code, 200)
        self.assertGreater(len(output.content), 1000)
        probe = self.studio.run(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'stream=width,height', '-of', 'csv=p=0', str(Path(self.temp.name) / 'output.mp4')])
        self.assertEqual(probe.stdout.strip(), '180,320')
        self.assertEqual(self.client.delete('/api/assets/' + item['id']).status_code, 200)

    def test_two_clips_transition_and_audio(self):
        image = bytes.fromhex('89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000b49444154789c636000020000050001a5f645400000000049454e44ae426082')
        self.upload('first.png', image)
        project = self.upload('second.png', image)
        audio_path = Path(self.temp.name) / 'tone.wav'
        self.studio.run(['ffmpeg', '-y', '-loglevel', 'error', '-f', 'lavfi', '-i', 'sine=frequency=440:duration=1', str(audio_path)])
        project = self.upload('tone.wav', audio_path.read_bytes())
        for item in project['media']:
            if item['kind'] == 'image':
                item['seconds'] = 1.0
        self.assertEqual(self.client.put('/api/project', json={k: project[k] for k in ('ratio', 'script', 'media', 'captions')}).status_code, 200)
        self.assertEqual(self.client.post('/api/export').status_code, 200)
        for _ in range(100):
            status = self.client.get('/api/project').json()['job']
            if status['status'] != 'running':
                break
            time.sleep(.2)
        self.assertEqual(status['status'], 'done', status)
        output = Path(self.temp.name) / 'output.mp4'
        self.assertAlmostEqual(self.studio.duration(output), 1.6, delta=.15)
        streams = self.studio.run(['ffprobe', '-v', 'error', '-show_entries', 'stream=codec_type', '-of', 'csv=p=0', str(output)]).stdout
        self.assertIn('audio', streams)
        self.assertIn('video', streams)

    def test_multitrack_audio_and_composited_preview(self):
        image = bytes.fromhex('89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000b49444154789c636000020000050001a5f645400000000049454e44ae426082')
        project = self.upload('frame.png', image)
        for index, hz in enumerate((220, 440)):
            path = Path(self.temp.name) / f'tone-{index}.wav'
            self.studio.run(['ffmpeg', '-y', '-loglevel', 'error', '-f', 'lavfi', '-i', f'sine=frequency={hz}:duration=1.5', str(path)])
            project = self.upload(path.name, path.read_bytes())
        project['media'][0]['seconds'] = 2
        project['media'][1].update(start=.2, seconds=.8, volume=.5)
        project['media'][2].update(start=.8, seconds=1, volume=.8)
        body = {k: project[k] for k in ('ratio', 'script', 'media', 'captions')}
        self.assertEqual(self.client.put('/api/project', json=body).status_code, 200)
        bad = {**body, 'media': [*body['media'][:1], {**body['media'][1], 'volume': 3}, body['media'][2]]}
        self.assertEqual(self.client.put('/api/project', json=bad).status_code, 400)
        job = self.client.post('/api/preview')
        self.assertEqual(job.status_code, 200, job.text)
        self.assertEqual(job.json()['kind'], 'preview')
        for _ in range(100):
            state = self.client.get('/api/project').json()['job']
            if state['status'] != 'running':
                break
            time.sleep(.2)
        self.assertEqual(state['status'], 'done', state)
        self.assertEqual(self.client.get('/api/output').status_code, 404)
        self.assertEqual(self.client.get('/api/preview').status_code, 200)
        result = Path(self.temp.name) / 'preview.mp4'
        dimensions = self.studio.run(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'stream=width,height', '-of', 'csv=p=0', str(result)]).stdout.strip()
        self.assertEqual(dimensions, '90,160')
        self.assertAlmostEqual(self.studio.duration(result), 2, delta=.1)
        streams = self.studio.run(['ffprobe', '-v', 'error', '-show_entries', 'stream=codec_type', '-of', 'csv=p=0', str(result)]).stdout
        self.assertIn('audio', streams)
        body['media'][1]['start'] = .4
        self.assertEqual(self.client.put('/api/project', json=body).status_code, 200)
        self.assertEqual(self.client.get('/api/preview').status_code, 404)
        self.assertEqual(self.client.post('/api/export').status_code, 200)
        for _ in range(100):
            state = self.client.get('/api/project').json()['job']
            if state['status'] != 'running':
                break
            time.sleep(.2)
        self.assertEqual(state['status'], 'done', state)
        self.assertEqual(self.client.get('/api/output').status_code, 200)
        self.assertEqual(self.client.post('/api/preview').status_code, 200)
        self.assertEqual(self.client.get('/api/output').status_code, 200)
        for _ in range(100):
            state = self.client.get('/api/project').json()['job']
            if state['status'] != 'running':
                break
            time.sleep(.2)
        self.assertEqual(state['status'], 'done', state)
        self.assertTrue(self.client.get('/api/project').json()['has_output'])
        self.assertEqual(self.client.get('/api/output').status_code, 200)
        self.assertEqual(self.client.get('/api/preview').status_code, 200)
        self.assertEqual(self.client.get('/api/project').json()['export_ready'], True)
        body['media'][1]['start'] = .6
        self.assertEqual(self.client.put('/api/project', json=body).status_code, 200)
        self.assertEqual(self.client.get('/api/output').status_code, 404)

    def test_video_import_trim_and_square_export(self):
        source = Path(self.temp.name) / 'source.mp4'
        self.studio.run(['ffmpeg', '-y', '-loglevel', 'error', '-f', 'lavfi', '-i', 'color=c=blue:s=160x90:r=25:d=1.2', '-c:v', 'libx264', '-pix_fmt', 'yuv420p', str(source)])
        project = self.upload('source.mp4', source.read_bytes())
        item = project['media'][0]
        self.assertEqual(item['kind'], 'video')
        item['seconds'] = .7
        self.studio.RATIOS['1:1'] = (240, 240)
        result = self.client.put('/api/project', json={'ratio': '1:1', 'script': '', 'media': [item], 'captions': []})
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(self.client.post('/api/export').status_code, 200)
        for _ in range(100):
            job = self.client.get('/api/project').json()['job']
            if job['status'] != 'running':
                break
            time.sleep(.2)
        self.assertEqual(job['status'], 'done', job)
        output = Path(self.temp.name) / 'output.mp4'
        dimensions = self.studio.run(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'stream=width,height', '-of', 'csv=p=0', str(output)]).stdout.strip()
        self.assertEqual(dimensions, '240,240')
        self.assertAlmostEqual(self.studio.duration(output), .7, delta=.1)

    def test_voice_and_whisper_caption_edit(self):
        project = self.client.put('/api/project', json={'ratio': '9:16', 'script': '你好，欢迎使用映刻。', 'media': [], 'captions': []})
        self.assertEqual(project.status_code, 200)
        response = self.client.post('/api/voice')
        self.assertEqual(response.status_code, 200, response.text)
        voice = response.json()['media'][0]
        self.assertGreater(voice['seconds'], 0)
        fake = SimpleNamespace(WhisperModel=lambda *args, **kwargs: SimpleNamespace(
            transcribe=lambda *args, **kwargs: ([SimpleNamespace(start=0, end=1.5, text='你好')], None)))
        with patch.dict('sys.modules', {'faster_whisper': fake}):
            result = self.client.post('/api/transcribe', json={'id': voice['id']})
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json()['captions'], [{'start': 0.0, 'end': 1.5, 'text': '你好'}])

    def test_short_sound_effect_saves(self):
        short = Path(self.temp.name) / 'short.wav'
        self.studio.run(['ffmpeg', '-y', '-loglevel', 'error', '-f', 'lavfi', '-i', 'sine=frequency=800:duration=0.05', str(short)])
        project = self.upload('short.wav', short.read_bytes())
        self.assertAlmostEqual(project['media'][0]['seconds'], .05, delta=.01)
        response = self.client.put('/api/project', json={k: project[k] for k in ('ratio', 'script', 'media', 'captions')})
        self.assertEqual(response.status_code, 200, response.text)

    def test_muted_track_does_not_duck_active_track(self):
        image = bytes.fromhex('89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000b49444154789c636000020000050001a5f645400000000049454e44ae426082')
        project = self.upload('still.png', image)
        for index, seconds in enumerate((2, 1)):
            audio = Path(self.temp.name) / f'audio-{index}.wav'
            self.studio.run(['ffmpeg', '-y', '-loglevel', 'error', '-f', 'lavfi', '-i', f'sine=frequency={440 + index * 100}:duration={seconds}', str(audio)])
            project = self.upload(audio.name, audio.read_bytes())
        project['media'][0]['seconds'] = 2
        project['media'][2]['volume'] = 0
        self.studio.render(project, self.studio.WORK)
        # Decode PCM as bytes via subprocess; run() decodes its stdout as text.
        import subprocess
        pcm = subprocess.check_output(['ffmpeg', '-v', 'error', '-i', str(Path(self.temp.name) / 'output.mp4'), '-ac', '1', '-ar', '8000', '-f', 's16le', '-'])
        samples = array('h', pcm)
        def rms(start):
            window = samples[int(start * 8000):int((start + .2) * 8000)]
            return math.sqrt(sum(value * value for value in window) / len(window))
        self.assertGreater(rms(.4), 100)
        self.assertAlmostEqual(rms(.4) / rms(1.4), 1, delta=.15)

    def test_reject_invalid_inputs(self):
        self.assertEqual(self.client.post('/api/assets', files={'file': ('bad.exe', b'hi')}).status_code, 400)
        self.assertEqual(self.client.post('/api/assets', files={'file': ('bad.mp4', b'bad')}).status_code, 400)
        self.assertEqual(self.client.put('/api/project', json={'ratio': '4:3', 'script': '', 'media': [], 'captions': []}).status_code, 400)
        self.assertEqual(self.client.post('/api/export').status_code, 400)
        self.assertEqual(self.client.post('/api/transcribe', json={'id': 'missing'}).status_code, 404)


if __name__ == '__main__':
    unittest.main()
