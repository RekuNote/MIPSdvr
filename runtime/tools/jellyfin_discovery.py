"""Artwork-ready notifications for the original client's UI-thread timer."""
import os,re,threading,zlib
from pathlib import Path
from setup_linux_translation import data_root

def session():
    sessions=data_root()/'linuxfs/sessions'
    try:
        candidates=[p for p in sessions.iterdir() if re.fullmatch(r'\d{8}-\d{6}-\d+',p.name)
                    and p.is_dir() and not p.is_symlink()]
        if not candidates:return None
        current=max(candidates,key=lambda p:p.name)
        etc=(current/'etc').resolve()
        if etc.parent.parent!=sessions.resolve():return None
        if not (etc/'opente3-discovery-timer-capability').is_file():return None
        return etc
    except OSError:return None

def capable():
    return session() is not None

def notify(reply):
    directory=session()
    if directory is None:return False
    revision=(zlib.crc32(str(reply.get('cacheKey') or '').encode())&0x7fffffff) or 1
    path=directory/'opente3-discovery-art-ready'
    text=str(revision)+'\n'
    try:
        if path.is_file() and path.read_text()==text:return True
        temporary=path.with_name('.discovery-ready.'+str(os.getpid())+'.'+str(threading.get_ident()))
        temporary.write_text(text);temporary.chmod(0o644);temporary.replace(path)
        return True
    except OSError:return False
