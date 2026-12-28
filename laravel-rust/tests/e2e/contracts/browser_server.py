"""Provide the same disposable repository and worker to Chromium."""

import os
import signal
import subprocess
import tempfile
from pathlib import Path

from delivery import BINARY, fixture


def stop(*_):
    raise SystemExit()


signal.signal(signal.SIGTERM, stop)
os.environ.pop("KATA_TEST_POSTGRES_URL", None)
with tempfile.TemporaryDirectory() as tmp:
    env, *_ = fixture(Path(tmp))
    env.update(INERTIA_SSR="false", BROADCAST_CONNECTION="discard", MAIL_MAILER="log")
    with (
        subprocess.Popen([BINARY, "queue:work", "--sleep=1"], env=env, cwd=tmp) as worker,
        subprocess.Popen([BINARY], env=env, cwd=tmp) as server,
    ):
        try:
            raise SystemExit(server.wait())
        finally:
            server.terminate()
            worker.terminate()
