"""The image service stops its own child, not another job; no GPU/models are used."""
import io
from pathlib import Path
import subprocess
import sys
import threading
import time
import types
from unittest.mock import patch

import pytest


@pytest.fixture
def image_server():
    source = Path(__file__).parents[2] / 'tools' / 'ps5-image-server'
    module = types.ModuleType('fixture_image_server')
    original_open = open
    def read(path, *args, **kwargs):
        return io.StringIO('fictional-key') if path == '/srv/llm/api-key' else original_open(path, *args, **kwargs)
    with patch('builtins.open', side_effect=read):
        exec(compile(source.read_text(), str(source), 'exec'), module.__dict__)
    return module


def test_queued_stop_never_starts_a_child(image_server, monkeypatch):
    s = image_server
    s.claim('queued')
    assert s.cancel('queued') == 'cancelled'
    monkeypatch.setattr(s.subprocess, 'Popen', lambda *a, **kw: pytest.fail('a cancelled task must not launch sd-cli'))
    with pytest.raises(s.Cancelled):
        s.run_sd(['unused'], 'queued')


def test_running_stop_waits_for_reaping_and_does_not_touch_other_jobs(image_server, monkeypatch):
    s = image_server
    entered, reaped = threading.Event(), threading.Event()
    class Process:
        returncode = None
        terminations = 0
        def poll(self): return self.returncode
        def terminate(self): self.terminations += 1
        def communicate(self, timeout=None):
            entered.set()
            assert reaped.wait(3)
            self.returncode = -15
            return None, b''
    process, other = Process(), Process()
    monkeypatch.setattr(s.subprocess, 'Popen', lambda *a, **kw: process)
    s.claim('target'); s.start('target')
    s.claim('other'); s.start('other'); s.PROCESSES['other'] = other
    def run():
        try:
            with pytest.raises(s.Cancelled): s.run_sd(['unused'], 'target')
        finally: s.finish('target', False)
    worker = threading.Thread(target=run)
    worker.start()
    assert entered.wait(3)
    assert s.cancel('target') == 'cancelling'
    assert s.task_state('target') == 'cancelling'
    assert process.terminations == 1 and other.terminations == 0
    assert s.task_state('other') == 'running'
    reaped.set(); worker.join(3)
    assert not worker.is_alive() and s.task_state('target') == 'cancelled'
    assert 'target' not in s.PROCESSES and s.PROCESSES['other'] is other


def test_stop_in_the_popen_registration_race(image_server, monkeypatch):
    s = image_server
    s.claim('race');s.start('race')
    class Process:
        returncode = None
        terminated = False
        def poll(self): return self.returncode
        def terminate(self): self.terminated = True
        def communicate(self, timeout=None): self.returncode = -15; return None, b''
    process = Process()
    def launch(*a, **kw):
        assert s.cancel('race') == 'cancelling'
        return process
    monkeypatch.setattr(s.subprocess, 'Popen', launch)
    with pytest.raises(s.Cancelled): s.run_sd(['unused'], 'race')
    s.finish('race', False)
    assert process.terminated and s.task_state('race') == 'cancelled'


def test_stop_terminates_and_reaps_a_real_owned_child(image_server):
    s = image_server
    s.claim('real-child');s.start('real-child')
    errors = []
    def run():
        try:
            s.run_sd([sys.executable, '-c', 'import time;time.sleep(30)'], 'real-child')
        except s.Cancelled:
            pass
        except BaseException as error:
            errors.append(error)
        finally:
            s.finish('real-child', False)
    worker = threading.Thread(target=run)
    worker.start()
    deadline = time.monotonic() + 3
    while 'real-child' not in s.PROCESSES and time.monotonic() < deadline: time.sleep(.01)
    process = s.PROCESSES['real-child']
    assert s.cancel('real-child') == 'cancelling'
    worker.join(3)
    assert not worker.is_alive() and not errors
    assert process.poll() is not None and s.task_state('real-child') == 'cancelled'
