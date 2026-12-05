"""Actual provider requests and refresh scheduling, without URLs or secrets."""
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import time
from contextlib import closing


def identity(url, token):
    return hashlib.sha256(json.dumps([url.rstrip('/'),token]).encode()).hexdigest()


def path():
    from setup_linux_translation import data_root
    return Path(os.environ.get('OPENTE3_CONNECTION_STATS') or data_root()/'jellyfin/connection-stats.sqlite3')


def connect():
    target=path();target.parent.mkdir(parents=True,mode=0o700,exist_ok=True)
    db=sqlite3.connect(target,timeout=.025)
    db.execute('''CREATE TABLE IF NOT EXISTS providers (
      identity TEXT PRIMARY KEY, last_attempt REAL, last_success REAL,
      last_failure REAL, failure TEXT, indexing INTEGER NOT NULL DEFAULT 0,
      last_index REAL, next_check REAL, index_seen REAL)''')
    if 'index_seen' not in {row[1] for row in db.execute('PRAGMA table_info(providers)')}:
        db.execute('ALTER TABLE providers ADD COLUMN index_seen REAL')
    target.chmod(0o600)
    if hasattr(os,'geteuid') and os.geteuid()==0:
        from linux_host import runtime_account
        account=runtime_account();os.chown(target,account.pw_uid,account.pw_gid)
        os.chown(target.parent,account.pw_uid,account.pw_gid)
    return db


def record(key,event,detail='',now=None):
    if not key or os.environ.get('OPENTE3_TELEMETRY_DISABLED')=='1':return
    now=time.time() if now is None else now
    try:
        with closing(connect()) as db, db:
            db.execute('INSERT OR IGNORE INTO providers(identity) VALUES (?)',(key,))
            if event=='attempt':db.execute('UPDATE providers SET last_attempt=max(coalesce(last_attempt,0),?) WHERE identity=?',(now,key))
            elif event=='success':db.execute('UPDATE providers SET last_success=max(coalesce(last_success,0),?) WHERE identity=?',(now,key))
            elif event=='failure':db.execute('UPDATE providers SET last_failure=max(coalesce(last_failure,0),?),failure=? WHERE identity=?',(now,str(detail)[:40],key))
            elif event in ('index-start','index-heartbeat'):db.execute('UPDATE providers SET indexing=1,index_seen=? WHERE identity=?',(now,key))
            elif event=='index-finished':db.execute('UPDATE providers SET indexing=0,last_index=? WHERE identity=?',(now,key))
            elif event=='index-stopped':db.execute('UPDATE providers SET indexing=0 WHERE identity=?',(key,))
            elif event=='next-check':db.execute('UPDATE providers SET next_check=? WHERE identity=?',(float(detail),key))
    except (OSError,sqlite3.Error,ValueError):
        pass  # A metrics failure must never fail or delay a menu request.


def read(key):
    try:
        target=path()
        if not target.is_file():return {}
        with closing(sqlite3.connect(target.resolve().as_uri()+'?mode=ro',uri=True,timeout=.025)) as db:
            db.row_factory=sqlite3.Row
            row=db.execute('SELECT * FROM providers WHERE identity=?',(key,)).fetchone()
            return dict(row) if row else {}
    except (OSError,sqlite3.Error):return {}
