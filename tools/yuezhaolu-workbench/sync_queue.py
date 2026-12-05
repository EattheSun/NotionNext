"""官网同步任务与业务写操作共用 SQLite 事务，隔离接收端由本机显式启用。"""
from contextlib import closing
import fcntl
import os
from pathlib import Path
import re
import sqlite3
import threading
import time
from urllib.parse import urlsplit

import public_sync


def initialize(db):
    db.execute("""CREATE TABLE IF NOT EXISTS public_sync_queue(
        singleton INTEGER PRIMARY KEY CHECK(singleton=1), generation INTEGER NOT NULL DEFAULT 0,
        verified INTEGER NOT NULL DEFAULT 0, phase TEXT NOT NULL DEFAULT 'idle',
        release_id TEXT, prepared INTEGER, previous_receipt TEXT, error TEXT,
        retry_at REAL DEFAULT 0, failures INTEGER DEFAULT 0, verified_at TEXT)""")
    db.execute('INSERT OR IGNORE INTO public_sync_queue(singleton) VALUES(1)')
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


def configuration():
    endpoint = os.getenv('YUEZHAOLU_ISOLATED_SYNC_URL', '')
    token = os.getenv('YUEZHAOLU_ISOLATED_SYNC_TOKEN', '')
    url = urlsplit(endpoint)
    if url.scheme == 'http' and url.hostname in ('127.0.0.1','::1') and not url.username and not url.password and token:
        return endpoint, token
    return None


def status(db, configured):
    row = db.execute('SELECT * FROM public_sync_queue WHERE singleton=1').fetchone()
    return dict(state=row['phase'], target='isolated' if configured else None, generation=row['generation'],
                verifiedGeneration=row['verified'], releaseId=row['previous_receipt'], error=row['error'], verifiedAt=row['verified_at'])


def confirm_reader(result, config):
    if not config or result['state'] != 'verified':
        return result
    try:
        receipt = public_sync.status(*config, timeout=4)
        if not isinstance(receipt, dict):
            raise ValueError('接收端回执格式无效')
    except (OSError, ValueError):
        return dict(result, state='unreachable')
    if (receipt.get('verified') is not True or receipt.get('releaseId') != result['releaseId']
            or receipt.get('generation') != result['verifiedGeneration']):
        return dict(result, state='changed')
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
    db.execute("""UPDATE public_sync_queue SET phase='failed',error=?,failures=failures+1,retry_at=?
        WHERE singleton=1 AND generation=?""", (type(error).__name__, time.time()+delay, generation))


def start(directory, database, build, send, synchronize):
    def worker():
        with (Path(directory)/'.官网隔离同步.lock').open('a') as lock:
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
