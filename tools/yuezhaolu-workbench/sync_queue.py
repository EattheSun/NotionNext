"""官网同步任务与业务写操作共用 SQLite 事务，接收端由本机显式启用。"""
from contextlib import closing
import fcntl
import os
from pathlib import Path
import re
import sqlite3
import threading
import time
from typing import NamedTuple
from urllib.parse import urlsplit

import public_sync

SYNC_LOCK_FILE = '.官网隔离同步.lock'


def initialize(db):
    db.execute("""CREATE TABLE IF NOT EXISTS public_sync_queue(
        singleton INTEGER PRIMARY KEY CHECK(singleton=1), generation INTEGER NOT NULL DEFAULT 0,
        verified INTEGER NOT NULL DEFAULT 0, phase TEXT NOT NULL DEFAULT 'idle',
        release_id TEXT, prepared INTEGER, previous_receipt TEXT, error TEXT,
        retry_at REAL DEFAULT 0, failures INTEGER DEFAULT 0, verified_at TEXT)""")
    db.execute('INSERT OR IGNORE INTO public_sync_queue(singleton) VALUES(1)')
    db.execute("""CREATE TABLE IF NOT EXISTS public_sync_production_delivery(
        singleton INTEGER PRIMARY KEY CHECK(singleton=1),
        base_release TEXT, base_generation INTEGER NOT NULL,
        attempted_release TEXT NOT NULL, attempted_generation INTEGER NOT NULL)""")
    increment = """UPDATE public_sync_queue SET generation=generation+1,phase='pending',
                   error=NULL,retry_at=0,failures=0 WHERE singleton=1;"""
    def live(ref):
        return f"""(SELECT status FROM publication_events WHERE id={ref}.id
            AND rule_version IN (2,3) AND sequence=(SELECT MAX(sequence) FROM publication_events WHERE id={ref}.id))='live'"""
    for table, events, condition in [
        ('articles', ['INSERT', 'UPDATE'], live('NEW')),
        ('article_cover_versions', ['INSERT'], live('NEW')),
        ('article_metadata_versions', ['INSERT'], live('NEW')),
        ('article_order', ['INSERT','UPDATE'], live('NEW')),
        ('publication_events', ['INSERT'], """NEW.status='live' OR
             (SELECT status FROM publication_events WHERE id=NEW.id AND sequence<NEW.sequence
              ORDER BY sequence DESC LIMIT 1)='live'"""),
        ('restricted_articles', ['INSERT'], live('NEW')),
        ('restricted_articles', ['DELETE'], live('OLD')),
        ('site_settings_versions', ['INSERT'], '1'),
        ('site_navigation_versions', ['INSERT'], '1'),
    ]:
        for event in events:
            db.execute(f"""CREATE TRIGGER IF NOT EXISTS sync_{table}_{event} AFTER {event} ON {table}
                WHEN {condition} BEGIN {increment} END""")


class ReceiverChanged(ValueError):
    pass


class SyncTarget(NamedTuple):
    endpoint: str
    token: str
    name: str


def configuration():
    targets = []
    for name, kind in (('isolated', 'ISOLATED'), ('production', 'PRODUCTION')):
        endpoint = os.getenv(f'YUEZHAOLU_{kind}_SYNC_URL', '')
        token = os.getenv(f'YUEZHAOLU_{kind}_SYNC_TOKEN', '')
        if endpoint or token:
            targets.append(SyncTarget(endpoint, token, name))
    if len(targets) != 1:
        return None
    target, = targets
    try:
        url = urlsplit(target.endpoint)
        port = url.port
        valid = (url.scheme == 'http' and url.hostname == '127.0.0.1' and (port is None or port > 0)
                 and not url.username and not url.password and url.path in ('', '/')
                 and not url.query and not url.fragment)
    except ValueError:
        return None
    return target if valid and target.token else None


def status(db, target):
    row = db.execute('SELECT * FROM public_sync_queue WHERE singleton=1').fetchone()
    return dict(state=row['phase'], target=target.name if target else None, generation=row['generation'],
                verifiedGeneration=row['verified'], releaseId=row['previous_receipt'], error=row['error'], verifiedAt=row['verified_at'])


def matches_receipt(receipt, release, generation):
    return (isinstance(receipt, dict) and receipt.get('verified') is True
            and receipt.get('releaseId') == release and receipt.get('generation') == generation)


def record_production_attempt(db, receipt, release, generation):
    """保存发送前的已知基线，处理接收成功后公网尚未更新时的重试与新编辑。"""
    db.execute('BEGIN IMMEDIATE')
    queue = db.execute('SELECT verified,previous_receipt FROM public_sync_queue WHERE singleton=1').fetchone()
    last = db.execute('SELECT * FROM public_sync_production_delivery WHERE singleton=1').fetchone()
    if not matches_receipt(receipt, release, generation):
        if not isinstance(receipt, dict) or receipt.get('generationGuard') != public_sync.GENERATION_GUARD:
            raise ReceiverChanged('正式接收端尚不能核对前序同步序号')
        sequence = receipt.get('generation')
        if type(sequence) is not int or not queue['verified'] <= sequence < generation:
            raise ReceiverChanged('正式接收端同步序号与待发版本冲突')
        known = [(queue['previous_receipt'], queue['verified'])]
        if last:
            known.extend(((last['base_release'], last['base_generation']),
                          (last['attempted_release'], last['attempted_generation'])))
        empty = (sequence == 0 and receipt.get('releaseId') is None and receipt.get('verified') is False)
        if not ((empty and (None, 0) in known)
                or any(version is not None and matches_receipt(receipt, version, seq) for version, seq in known)):
            raise ReceiverChanged('正式接收端与工作台上次确认的版本不一致')
    db.execute("""INSERT OR REPLACE INTO public_sync_production_delivery
        (singleton,base_release,base_generation,attempted_release,attempted_generation) VALUES (1,?,?,?,?)""",
        (receipt['releaseId'], receipt['generation'], release, generation))


def record_aligned_production_base(db, release, generation):
    db.execute("""UPDATE public_sync_queue SET generation=?,verified=?,phase='verified',
        release_id=?,prepared=?,previous_receipt=?,verified_at=CURRENT_TIMESTAMP,
        error=NULL,retry_at=0,failures=0 WHERE singleton=1""",
        (generation, generation, release, generation, release))
    db.execute("""INSERT OR REPLACE INTO public_sync_production_delivery
        (singleton,base_release,base_generation,attempted_release,attempted_generation) VALUES (1,?,?,?,?)""",
        (release, generation, release, generation))


def confirm_reader(result, target):
    if not target or result['state'] != 'verified':
        return result
    try:
        receipt = public_sync.status(target.endpoint, target.token, timeout=4)
        if not isinstance(receipt, dict):
            raise ValueError('接收端回执格式无效')
        if not matches_receipt(receipt, result['releaseId'], result['verifiedGeneration']):
            return dict(result, state='changed')
        if target.name == 'production' and not public_sync.public_release_matches(result['releaseId'], paths=('/',)):
            return dict(result, state='changed')
    except (OSError, ValueError):
        return dict(result, state='unreachable')
    return result


def process(database, build, send):
    with closing(database()) as db, db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT * FROM public_sync_queue WHERE singleton=1').fetchone()
        generation = row['generation']
        if generation == row['verified'] or row['retry_at'] > time.time():
            return False
        try:
            if row['prepared'] != generation:
                db.execute('SAVEPOINT prepare_release')
                release = build(db)
                if not re.fullmatch('[a-f0-9]{64}', release):
                    raise ValueError('发布包标识无效')
                db.execute('RELEASE prepare_release')
            else:
                release = row['release_id']
            db.execute("UPDATE public_sync_queue SET phase='syncing',prepared=?,release_id=? WHERE singleton=1",
                       (generation, release))
        except Exception as error:
            db.execute('ROLLBACK TO prepare_release')
            failure(db, generation, error)
            return True
    try:
        send(release, generation)
    except Exception as error:
        with closing(database()) as db, db:
            failure(db, generation, error)
        return True
    with closing(database()) as db, db:
        db.execute("""UPDATE public_sync_queue SET verified=?,previous_receipt=?,verified_at=CURRENT_TIMESTAMP,
            phase=CASE WHEN generation=? THEN 'verified' ELSE 'pending' END,error=NULL,retry_at=0,failures=0
            WHERE singleton=1""", (generation,release,generation))
    return True


def failure(db, generation, error):
    # 异常文本可能包含令牌、编辑内容或私有路径，仅公开失败类型。
    delay = min(300, 2 ** min(8, db.execute('SELECT failures FROM public_sync_queue').fetchone()[0]+1))
    state = 'changed' if isinstance(error, ReceiverChanged) else 'failed'
    db.execute("""UPDATE public_sync_queue SET phase=?,error=?,failures=failures+1,retry_at=?
        WHERE singleton=1 AND generation=?""", (state, type(error).__name__, time.time()+delay, generation))


def start(directory, database, build, send, synchronize):
    def worker():
        with (Path(directory)/SYNC_LOCK_FILE).open('a') as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return
            while True:
                try:
                    with closing(database()) as db, db:
                        db.execute('BEGIN IMMEDIATE')
                        synchronize(db)
                    process(database, build, send)
                except OSError:
                    pass
                except sqlite3.OperationalError:
                    pass
                time.sleep(1)
    threading.Thread(target=worker, daemon=True, name='官网隔离同步').start()
