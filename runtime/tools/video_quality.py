"""Observed live-video dimensions for the firmware's existing HD indicators."""
import json
import os
import time
import uuid

HD = 1048576
UHD = 134217728


def read():
    from setup_linux_translation import data_root
    try:
        rows=json.loads((data_root()/'live-video-quality.json').read_text())
        return {key:value for key,value in rows.items()
                if 0 <= time.time()-value.get('checked_at',0) < 86400}
    except (OSError,ValueError,TypeError,AttributeError):return {}


def bits(width,height):
    if not (16<=width<=16384 and 16<=height<=16384):raise ValueError('Invalid video size')
    return (HD|UHD) if width>=3840 or height>=2160 else HD if width>=1280 or height>=720 else 0


def observe(identity,width,height):
    """No title/name guessing. Called only for the authorized live source."""
    from setup_linux_translation import data_root
    width,height=int(width),int(height);flags=bits(width,height);identity=uuid.UUID(identity).hex
    import fcntl
    folder=data_root()
    with (folder/'live-video-quality.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        rows=read();rows[identity]=dict(width=width,height=height,bits=flags,checked_at=time.time())
        path=folder/'live-video-quality.json';pending=path.with_suffix('.'+str(os.getpid())+'.tmp')
        pending.write_text(json.dumps(rows));pending.chmod(0o600);pending.replace(path)


def observe_source(identity,source):
    try:
        video=next(s for s in source.get('MediaStreams',[]) if s.get('Type')=='Video' and s.get('Width') and s.get('Height'))
        observe(identity,video['Width'],video['Height'])
    except (StopIteration,OSError,ValueError,TypeError,AttributeError):pass


def sync(data,session,mapping,applied):
    """Publish observed quality for the native presentation adapter.

    HD is a derived NPK flag, not a writable user channel preference.
    """
    rows=read();lines=[]
    for identity,value in rows.items():
        if identity not in mapping:continue
        major,minor=mapping[identity];flags=value['bits']
        lines.append(f'{int(major)} {int(minor)} {int(flags)}\n')
    path=session/'etc/opente3-video-quality.tsv';text=''.join(sorted(lines))
    if not path.exists() or path.read_text()!=text:
        pending=path.with_suffix('.pending');pending.write_text(text);pending.chmod(0o644);pending.replace(path)
