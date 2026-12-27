"""Behavioral regressions for the twelve issues identified in the local review."""
import json
import subprocess
import os
import sys
from pathlib import Path
from types import SimpleNamespace as NS

import numpy as np
import pytest
import soundfile as sf
from PIL import Image
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox

from opencover.adapters import backends
from opencover.config import Settings
from opencover.core.job_manager import JobManager, ManagerAlreadyRunning
from opencover.core.worker_protocol import WorkerEvent
from opencover.models.importer import ModelImporter
from opencover.models.registry import ModelRegistry
from opencover.models.schema import VoiceModel
from opencover.paths import AppPaths
from opencover.pipelines.lyric_cover import LyricCoverPipeline, LyricCoverRequest
from opencover.lyrics.processing import LyricSegment
from opencover.storage.database import Database
from opencover.ui import main_window as ui
from opencover.workers import preview_worker


def paths_for(root):
    paths = AppPaths(root, root/'workspace', root/'weights', root/'assets',
                     root/'config', root/'external_backends', root/'ffmpeg')
    paths.ensure()
    return paths


def job(db, identity='active', kind='original', status='running'):
    db.create_job(dict(id=identity, kind=kind, input_path='song.wav',
                       engine='rvc', model_id='voice'))
    db.update_job(identity, status=status)


def wave_file(path, silent=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    t = np.arange(44100)/44100
    sf.write(path, np.zeros_like(t) if silent else .1*np.sin(2*np.pi*440*t),
             44100, subtype='FLOAT')


def voice_for(root, engine='rvc'):
    voice = VoiceModel(id='voice', display_name='Review', engine=engine,
                       model_files=['model.pth'], index_rate=.35,
                       protect=.2, rms_mix_rate=.9, f0_method='harvest')
    directory = voice.directory(root/'weights')
    directory.mkdir(parents=True)
    (directory/'model.pth').write_bytes(b'dummy weight; never loaded')
    (directory/'model.json').write_text(voice.model_dump_json(), encoding='utf-8')
    return voice


def test_01_change_voice_submits_selected_model(qapp, monkeypatch, tmp_path):
    paths = paths_for(tmp_path)
    db = Database(paths.workspace/'test.db')
    job(db, status='completed')
    voice = voice_for(tmp_path)
    page = ui.HistoryPage(db, paths, ModelRegistry(paths.weights))
    page.table.setCurrentCell(0, 0)
    monkeypatch.setattr(ui.QInputDialog, 'getItem', lambda *args: (f'{voice.display_name}  ·  {voice.id}', True))
    submissions = []
    page.rerun_requested.connect(submissions.append)
    page._change_voice()
    assert submissions[0]['model_id'] == voice.id
    page.deleteLater()


def test_02_gui_accepts_uvr_only_installation(monkeypatch, tmp_path):
    import opencover.pipelines.original_cover as pipeline
    warnings, submissions = [], []
    monkeypatch.setattr(backends.UVR5Adapter, 'status', lambda self: NS(runnable=True))
    monkeypatch.setattr(ui.MSSTAdapter, 'status', lambda self: NS(runnable=False, detail='MSST absent'))
    monkeypatch.setattr(ui.RVCAdapter, 'status', lambda self: NS(runnable=True))
    monkeypatch.setattr(ui.QMessageBox, 'warning', lambda *args: warnings.append(args[2]))
    monkeypatch.setattr(ui.QMessageBox, 'information', lambda *args: None)
    monkeypatch.setattr(pipeline, 'ffmpeg_path', lambda _: Path('ffmpeg'))
    voice = voice_for(tmp_path)
    source = tmp_path/'song.wav'
    wave_file(source)
    def submit(payload):
        submissions.append(payload)
        return 'new_job'
    fake = NS(registry=NS(get=lambda _: voice), paths=paths_for(tmp_path),
              jobs=NS(submit_original=submit), navigate=lambda _: None)
    ui.MainWindow.start_job(fake, dict(model_id='voice', engine='rvc', input_path=str(source)))
    assert not warnings and len(submissions) == 1


@pytest.mark.parametrize('traceback', [False, True])
def test_03_batch_protects_unicode_index_and_rejects_failure(monkeypatch, tmp_path, traceback):
    adapter = backends.RVCAdapter(tmp_path/'external_backends/rvc')
    monkeypatch.setattr(adapter, 'status', lambda: NS(runnable=True))
    monkeypatch.setattr(adapter, '_environment', lambda: {})
    index = tmp_path/'中文索引/model.index'
    index.parent.mkdir()
    index.write_bytes(b'index')
    monkeypatch.setattr('opencover.adapters.voice.tempfile.gettempdir', lambda: str(tmp_path/'中文临时目录'))
    runner = tmp_path/'runner.py'
    runner.write_text('# no execution', encoding='utf-8')
    request = tmp_path/'request.json'
    request.write_text(json.dumps(dict(index=str(index), index_rate=.35,
                                      model=str(tmp_path/'model.pth'), items=[])), encoding='utf-8')
    original_request = request.read_bytes()
    seen = []
    def fake_run(args, cwd, callback, **kwargs):
        value = json.loads(Path(args[-1]).read_text(encoding='utf-8'))['index']
        assert value.isascii() and Path(value).name == value
        assert (cwd/value).read_bytes() == b'index'
        seen.append(value)
        return subprocess.CompletedProcess(args, 0, '', 'Traceback (most recent call last): FAISS read_index failed' if traceback else '')
    monkeypatch.setattr('opencover.adapters.voice.run_checked_streaming', fake_run)
    if traceback:
        with pytest.raises(RuntimeError, match='索引推理异常'):
            adapter.convert_batch(request, runner)
    else:
        adapter.convert_batch(request, runner)
    assert len(seen) == 1 and request.read_bytes() == original_request
    assert not list(tmp_path.glob('.request.*.json'))


@pytest.mark.parametrize('engine', ['rvc', 'ddsp'])
def test_04_preview_uses_voice_settings(monkeypatch, tmp_path, engine):
    voice = voice_for(tmp_path, engine)
    source = tmp_path/'assets/preview_sources/neutral_melody.wav'
    wave_file(source)
    request = tmp_path/'request.json'
    request.write_text(json.dumps(dict(root=str(tmp_path), model_id=voice.id,
                                       input_path=str(source))), encoding='utf-8')
    seen = []
    def fake_convert(self, source, target, *args, **kwargs):
        seen.append(kwargs)
        t = np.arange(44100) / 44100
        sf.write(target, .1 * np.sin(2 * np.pi * 530 * t), 44100, subtype="FLOAT")
    monkeypatch.setattr(preview_worker.RVCAdapter if engine == 'rvc' else preview_worker.DDSPAdapter, 'convert', fake_convert)
    monkeypatch.setattr(preview_worker, 'emit', lambda *args, **kwargs: None)
    assert preview_worker.main(str(request)) == 0
    assert seen == [voice.rvc_options() if engine == 'rvc' else voice.ddsp_options()]
    assert voice.index_rate == .35 and voice.f0_method == 'harvest'


def test_05_rvc_lyric_oom_retries_are_bounded(monkeypatch, tmp_path):
    voice = voice_for(tmp_path)
    pipe = LyricCoverPipeline(tmp_path)
    source = tmp_path/'combined.wav'
    wave_file(source)
    runner = tmp_path/'runner.py'
    runner.write_text('# review', encoding='utf-8')
    monkeypatch.setattr(pipe, '_rvc_batch_runner', lambda: runner)
    calls = []
    def fail(*args, **kwargs):
        calls.append(1)
        raise RuntimeError('CUDA out of memory')
    monkeypatch.setattr(pipe.rvc, 'convert_batch', fail)
    request = LyricCoverRequest(source, 'rvc', voice, '原', '新', memory_profile='极低')
    with pytest.raises(RuntimeError, match='out of memory'):
        pipe._convert(request, [{'output': str(source)}], [LyricSegment(0, 1, '原', '新')],
                      1, tmp_path/'job', lambda *args: None, reference_vocal=source)
    assert len(calls) == 3
    assert (tmp_path/'job/conversion/oom_retry_15s/request.json').is_file()
    assert (tmp_path/'job/conversion/oom_retry_8s/request.json').is_file()


@pytest.mark.parametrize('status', ['pending', 'running'])
def test_06_clear_cache_preserves_active_task_inputs(qapp, monkeypatch, tmp_path, status):
    paths = paths_for(tmp_path)
    db = Database(paths.workspace/'test.db')
    job(db, status=status)
    source = paths.workspace/'cache/separation/active/vocals.wav'
    wave_file(source)
    page = ui.HistoryPage(db, paths, ModelRegistry(paths.weights))
    monkeypatch.setattr(ui.QMessageBox, 'question', lambda *args: QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(ui.QMessageBox, 'information', lambda *args: None)
    monkeypatch.setattr(ui.QMessageBox, 'warning', lambda *args: None)
    page._clear_cache()
    assert db.get_job('active')['status'] == status and source.exists()
    page.deleteLater()


def test_07_second_manager_cannot_change_first_managers_jobs(qapp, tmp_path):
    db = Database(tmp_path/'test.db')
    manager_one = JobManager(db, tmp_path)
    job(db)
    with pytest.raises(ManagerAlreadyRunning):
        JobManager(db, tmp_path)
    assert db.get_job('active')['status'] == 'running'
    manager_one.deleteLater()


def test_08_invalid_asset_update_preserves_previous_files(tmp_path):
    source = tmp_path/'source.pth'
    source.write_bytes(b'dummy model' * 200)
    old_preview = tmp_path/'old.wav'
    wave_file(old_preview)
    values, rate = sf.read(old_preview)
    sf.write(old_preview, values, rate, subtype='PCM_16')
    importer = ModelImporter(tmp_path/'weights')
    voice = importer.import_model(engine='rvc', weight=source, display_name='Review', preview=old_preview)
    directory = voice.directory(tmp_path/'weights')
    avatar = tmp_path/'new.png'
    Image.new('RGB', (32, 32), 'red').save(avatar)
    bad_preview = tmp_path/'bad.wav'
    bad_preview.write_bytes(b'not a valid WAV')
    old_metadata = (directory/'model.json').read_bytes()
    old_files = {p.name: p.read_bytes() for p in directory.iterdir() if p.is_file()}
    with pytest.raises(ValueError):
        importer.update_model(voice.id, display_name='Updated', description='',
                              recommended_pitch=0, languages=[], avatar=avatar,
                              preview=bad_preview, remove_preview=True)
    assert (directory/'model.json').read_bytes() == old_metadata
    assert {p.name: p.read_bytes() for p in directory.iterdir() if p.is_file()} == old_files


@pytest.mark.parametrize('change', ['source', 'original', 'new', 'none'])
def test_09_recognition_respects_current_input_and_edits(qapp, monkeypatch, tmp_path, change):
    paths = paths_for(tmp_path)
    page = ui.LyricPage(ModelRegistry(paths.weights), paths, Settings())
    page.drop.path = tmp_path/'song.wav'
    page.original.setPlainText('原先歌词')
    page.begin_recognition('active', str(page.drop.path))
    if change == 'source':
        page.drop.path = tmp_path/'different_song.wav'
    elif change == 'original':
        page.original.setPlainText('用户刚校对的新歌曲歌词')
    elif change == 'new':
        page.new.setPlainText('用户刚修改的歌词')
    before = page.original.toPlainText()
    result = tmp_path/'previous_song.txt'
    result.write_text('上一首歌的识别结果', encoding='utf-8')
    db = Database(paths.workspace/'test.db')
    job(db, kind='lyric_recognition', status='completed')
    fake = NS(database=db, pages={'改词翻唱 Beta': page}, navigate=lambda _: None,
              tray=NS(setToolTip=lambda _: None), tray_status_action=NS(setText=lambda _: None))
    monkeypatch.setattr(ui.QMessageBox, 'information', lambda *args: None)
    ui.MainWindow._job_event(fake, 'active', WorkerEvent(type='result', path=str(result)))
    assert page.original.toPlainText() == ('上一首歌的识别结果' if change == 'none' else before)
    if change == 'new':
        assert page.new.toPlainText() == '用户刚修改的歌词'
    page.deleteLater()


def test_10_split_utf8_preserves_result_path(qapp, tmp_path):
    db = Database(tmp_path/'test.db')
    manager = JobManager(db, tmp_path)
    job(db)
    wanted = str(tmp_path/'中文输出.wav')
    packet = (json.dumps(dict(type='result', path=wanted), ensure_ascii=False)+'\n').encode('utf-8')
    split = packet.index('中'.encode('utf-8')) + 1
    chunks = iter([packet[:split], packet[split:]])
    manager.processes['active'] = NS(readAllStandardOutput=lambda: next(chunks, b""),
                                     readAllStandardError=lambda: b"", deleteLater=lambda: None)
    manager.buffers['active'] = b''
    manager._read('active')
    manager._read('active')
    # A valid UTF-8 result must stay provisional until its worker exits.
    assert db.get_job('active')['status'] == 'running'
    manager._done('active', 0)
    row = db.get_job('active')
    assert row['status'] == 'completed' and row['output_path'] == wanted
    manager.processes.clear()
    manager.deleteLater()


def test_11_history_can_load_older_than_100(qapp, tmp_path):
    paths = paths_for(tmp_path)
    db = Database(paths.workspace/'test.db')
    for index in range(101):
        job(db, identity=str(index), status='completed')
    page = ui.HistoryPage(db, paths, ModelRegistry(paths.weights))
    visible = {page.table.item(row, 0).data(Qt.ItemDataRole.UserRole) for row in range(page.table.rowCount())}
    assert page.table.rowCount() == 100 and '0' not in visible
    assert db.get_job('0') is not None
    page.load_more.click()
    visible = {page.table.item(row, 0).data(Qt.ItemDataRole.UserRole) for row in range(page.table.rowCount())}
    assert page.table.rowCount() == 101 and '0' in visible
    page.deleteLater()


@pytest.mark.parametrize('invalid', ['silence', 'duration', 'nan'])
def test_12_ddsp_invalid_conversion_is_not_cached(monkeypatch, tmp_path, invalid):
    import opencover.pipelines.lyric_cover as module
    voice = voice_for(tmp_path, engine='ddsp')
    pipe = LyricCoverPipeline(tmp_path)
    source = tmp_path/'combined.wav'
    wave_file(source)
    runner = tmp_path/'runner.py'
    runner.write_text('# review', encoding='utf-8')
    monkeypatch.setattr(pipe, '_rvc_batch_runner', lambda: runner)
    monkeypatch.setattr(pipe, '_stitch', lambda *args: source)
    def zero_convert(source, target, *args, **kwargs):
        wave_file(target, silent=invalid == 'silence')
        if invalid == 'duration':
            values, rate = sf.read(target)
            sf.write(target, values[:rate//2], rate)
        elif invalid == 'nan':
            sf.write(target, np.full(44100, np.nan), 44100, subtype='FLOAT')
    monkeypatch.setattr(pipe.ddsp, 'convert', zero_convert)
    def copy_audio(source, target, *args, **kwargs):
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(source.read_bytes())
    monkeypatch.setattr(module, 'normalize_input', copy_audio)
    monkeypatch.setattr(module, 'restore_vocal_detail',
                        lambda source, reference, target, *args, **kwargs: copy_audio(source, target))
    request = LyricCoverRequest(source, 'ddsp', voice, '原', '新')
    with pytest.raises(RuntimeError):
        pipe._convert(request, [{'output': str(source)}], [LyricSegment(0, 1, '原', '新')],
                      1, tmp_path/'job', lambda *args: None, reference_vocal=source)
    assert not list((tmp_path/'workspace/cache/voice_conversion').rglob('complete.json'))


def test_asset_commit_failure_rolls_back_every_file(monkeypatch, tmp_path):
    import opencover.models.importer as module
    voice = voice_for(tmp_path)
    directory = voice.directory(tmp_path/'weights')
    (directory/'avatar.webp').write_bytes(b'old avatar')
    before = {p.name: p.read_bytes() for p in directory.iterdir() if p.is_file()}
    avatar = tmp_path/'new.png'
    Image.new('RGB', (32, 32), 'red').save(avatar)
    real_replace = module.os.replace
    def fail_metadata(source, destination):
        if Path(destination).name == 'model.json':
            raise OSError('simulated metadata commit failure')
        return real_replace(source, destination)
    monkeypatch.setattr(module.os, 'replace', fail_metadata)
    with pytest.raises(OSError, match='commit failure'):
        ModelImporter(tmp_path/'weights').update_model(voice.id, display_name='Changed',
            description='', recommended_pitch=0, languages=[], avatar=avatar)
    assert {p.name: p.read_bytes() for p in directory.iterdir() if p.is_file()} == before
    assert not list(directory.glob('.asset-update-*'))


def test_batch_oom_fallback_preserves_audio_and_loads_once_per_attempt(tmp_path):
    from opencover.core.retry_policy import convert_batch_with_oom_retry
    rate = 8000
    source = tmp_path/'source.wav'
    output = tmp_path/'output.wav'
    values = .2*np.sin(np.arange(42000)*.12)
    stereo = np.column_stack((values, -values))
    sf.write(source, stereo, rate, subtype='PCM_24')
    request = tmp_path/'request.json'
    request.write_text(json.dumps(dict(pitch=3, index_rate=.35,
                                       items=[dict(input=str(source), output=str(output))])), encoding='utf-8')
    calls = []
    def converter(path):
        data = json.loads(path.read_text(encoding='utf-8'))
        calls.append(len(data['items']))
        assert data['pitch'] == 3 and data['index_rate'] == .35
        if len(calls) == 1:
            raise RuntimeError('CUDA out of memory')
        for item in data['items']:
            audio, sr = sf.read(item['input'], always_2d=True)
            sf.write(item['output'], audio*.5, sr, subtype='PCM_24')
    convert_batch_with_oom_retry(request, converter, chunk_sizes=(2,))
    audio, sr = sf.read(output, always_2d=True)
    assert calls == [1, 3] and sr == rate and audio.shape == stereo.shape
    np.testing.assert_allclose(audio, stereo*.5, atol=3e-7)


def test_non_oom_batch_failure_does_not_retry(tmp_path):
    from opencover.core.retry_policy import convert_batch_with_oom_retry
    request = tmp_path/'request.json'
    request.write_text('{"items":[]}', encoding='utf-8')
    calls = []
    def fail(path):
        calls.append(path)
        raise RuntimeError('index is corrupt')
    with pytest.raises(RuntimeError, match='index is corrupt'):
        convert_batch_with_oom_retry(request, fail)
    assert calls == [request]


def test_manager_lock_excludes_another_process(qapp, tmp_path):
    db = Database(tmp_path/'shared.sqlite')
    manager = JobManager(db, tmp_path)
    job(db)
    code = '''
import sys
from pathlib import Path
from PySide6.QtCore import QCoreApplication
from opencover.storage.database import Database
from opencover.core.job_manager import JobManager, ManagerAlreadyRunning
app = QCoreApplication([])
try:
    manager = JobManager(Database(Path(sys.argv[1])), Path(sys.argv[1]).parent)
except ManagerAlreadyRunning:
    print('LOCKED')
else:
    raise SystemExit('second manager was allowed')
'''
    result = subprocess.run([sys.executable, '-c', code, str(db.path)],
                            capture_output=True, text=True, timeout=30, env=os.environ.copy(),
                            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    assert result.returncode == 0 and result.stdout.strip() == 'LOCKED', result.stderr
    assert db.get_job('active')['status'] == 'running'
    manager.deleteLater()
