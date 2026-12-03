"""工作台公开数据变化后重新生成本机整站。"""
from pathlib import Path
import os
import signal
import sqlite3
import subprocess
import sys
import time


def fingerprint(db, root):
    version = db.execute('PRAGMA data_version').fetchone()[0]
    paths = [p for directory in ('官网编辑稿', 'assets/articles') for p in (root / directory).rglob('*') if p.is_file()]
    return version, sorted((p, p.stat().st_mtime_ns, p.stat().st_size) for p in paths)


def main(script):
    root = script.resolve().parent.parent
    db = sqlite3.connect((root / '官网文章.sqlite3').as_uri() + '?mode=ro', uri=True)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    while True:
        previous = fingerprint(db, root)
        child = subprocess.Popen(['/bin/zsh', str(script), '--snapshot'], start_new_session=True)
        try:
            while child.poll() is None:
                time.sleep(1)
                if fingerprint(db, root) != previous:
                    break
            if child.poll() is not None:
                return child.returncode
        finally:
            if child.poll() is None:
                os.killpg(child.pid, signal.SIGTERM)
                try:
                    child.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    os.killpg(child.pid, signal.SIGKILL)
                    child.wait()


if __name__ == '__main__':
    sys.exit(main(Path(sys.argv[1])))
