from pathlib import Path
from types import SimpleNamespace
import subprocess

import pytest
from opencover.adapters import voice as backends


@pytest.mark.parametrize('traceback', [False, True])
def test_index_uses_ascii_basename_when_temp_directory_is_chinese(tmp_path, monkeypatch, traceback):
    root = tmp_path / '项目' / 'external_backends' / 'rvc'
    original = tmp_path / '初华.index'
    original.write_bytes(b'index')
    temp = tmp_path / '项目' / '临时目录'
    monkeypatch.setattr(backends.tempfile, 'gettempdir', lambda: str(temp))
    adapter = backends.RVCAdapter(root)
    monkeypatch.setattr(adapter, 'status', lambda: SimpleNamespace(runnable=True))
    monkeypatch.setattr(adapter, '_environment', lambda: {})
    output = tmp_path / '输出.wav'

    def fake_run(args, cwd, **kwargs):
        index_arg = args[args.index('-if') + 1]
        assert index_arg.isascii() and Path(index_arg).name == index_arg
        assert (cwd / index_arg).read_bytes() == b'index'
        assert str(cwd).startswith(str(temp))
        for flag in ('-i', '-o'):
            assert Path(args[args.index(flag) + 1]).is_absolute()
        output.write_bytes(b'RIFF' + bytes(2048))
        return subprocess.CompletedProcess(args, 0, '', 'Traceback (most recent call last)' if traceback else '')

    monkeypatch.setattr(backends, 'run_checked', fake_run)
    if traceback:
        with pytest.raises(RuntimeError, match='索引推理异常'):
            adapter.convert(tmp_path/'输入.wav', output, tmp_path/'model.pth', 0, original)
    else:
        assert adapter.convert(tmp_path/'输入.wav', output, tmp_path/'model.pth', 0, original) == output
