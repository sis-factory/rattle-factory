import signal
import subprocess
import sys
import time

import pytest


@pytest.fixture
def started(tmp_path):
    """A program that notes every start, and crashes while a file named 'crash' exists."""
    code, log = tmp_path / "code", tmp_path / "log"
    code.mkdir()
    log.touch()
    (code / "program.py").write_text(
        "import os, pathlib, sys, time\n"
        f"with open({str(log)!r}, 'a') as f: f.write(f'{{os.getpid()}}\\n')\n"
        f"sys.exit(1) if pathlib.Path({str(tmp_path / 'crash')!r}).exists() else time.sleep(60)\n"
    )
    (tmp_path / "crash").touch()
    command = [sys.executable, "-m", "apps.reload", str(code), "--"]
    runner = subprocess.Popen([*command, sys.executable, str(code / "program.py")])

    def starts(at_least):
        until = time.monotonic() + 20
        while len(log.read_text().splitlines()) < at_least:
            assert time.monotonic() < until, "not started again"
            time.sleep(0.05)
        return log.read_text().splitlines()

    yield tmp_path, runner, starts
    runner.kill()
    runner.wait()


def test_restarts_after_a_crash_and_after_a_change(started):
    folder, runner, starts = started
    starts(2)  # crashed, and started again without any change
    (folder / "crash").unlink()
    before = len(starts(3))
    time.sleep(1.5)
    assert len(starts(before)) <= before + 1  # it runs now, so it is left alone
    running = starts(before)
    program = folder / "code" / "program.py"
    program.write_text(program.read_text() + "# changed\n")
    last = starts(len(running) + 1)[-1]

    runner.send_signal(signal.SIGTERM)
    assert runner.wait(timeout=15) == 0
    assert subprocess.run(["ps", "-p", last], capture_output=True).returncode != 0  # none left over
