"""Run a program for local development: restart it when code changes, and also when it crashes.

Kubernetes restarts a crashed program only if the container ends, and here the container goes on.
Use: python -m apps.reload <folder or file> ... -- <command>
"""

import signal
import subprocess
import sys
import time

from watchfiles import PythonFilter, watch

LONGEST_PAUSE = 30.0


def stop(program: subprocess.Popen[bytes]) -> None:
    program.terminate()
    try:
        program.wait(timeout=10)
    except subprocess.TimeoutExpired:
        program.kill()
        program.wait()


def run(watched: list[str], command: list[str], first_pause: float = 1.0) -> None:
    pause = first_pause
    program = subprocess.Popen(command)  # noqa: S603 - our own chart names it
    ended: float | None = None
    try:
        for changes in watch(
            *watched, watch_filter=PythonFilter(), rust_timeout=500, yield_on_timeout=True
        ):
            if changes:
                print("code changed, restarting", flush=True)
                stop(program)
                pause = first_pause
            elif program.poll() is None:
                continue
            elif ended is None:
                ended = time.monotonic()
                print(f"program ended, trying again in {pause:.0f} s", flush=True)
                continue
            elif time.monotonic() < ended + pause:
                continue
            else:
                pause = min(pause * 2, LONGEST_PAUSE)
            program, ended = subprocess.Popen(command), None  # noqa: S603
    finally:
        stop(program)


def main() -> None:
    # The first program in a container ignores this signal unless it says what to do.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    split = sys.argv.index("--")
    try:
        run(sys.argv[1:split], sys.argv[split + 1 :])
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
