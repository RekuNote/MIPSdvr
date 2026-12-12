"""Fence native preference DTOs with actual UserDb file-change notifications.

No database is opened. Watch the shared guest /db directory used by the leased
UI process; a write/replacement invalidates an older native DTO regardless of age.
"""
import ctypes,errno,os,re,struct,threading,uuid
from pathlib import Path

_USERDB=re.compile(r'^UserDb(?:_[0-9]+)?\.sqlite(?:-wal|-journal)?$')
_BASE=re.compile(r'^UserDb(?:_[0-9]+)?\.sqlite$')
_MODIFY=0x2;_ATTRIB=0x4;_MOVED_FROM=0x40;_MOVED_TO=0x80;_CREATE=0x100;_DELETE=0x200
_DELETE_SELF=0x400;_MOVE_SELF=0x800;_UNMOUNT=0x2000;_OVERFLOW=0x4000;_IGNORED=0x8000
_MASK=_MODIFY|_ATTRIB|_MOVED_FROM|_MOVED_TO|_CREATE|_DELETE|_DELETE_SELF|_MOVE_SELF|_UNMOUNT


class PreferenceRevision:
    def __init__(self,directory):
        self.directory=Path(directory).resolve(strict=True);self.lock=threading.Lock()
        self.epoch=uuid.uuid4().hex;self.counter=0;self.valid=True;self.fd=-1
        libc=ctypes.CDLL(None,use_errno=True)
        init=libc.inotify_init1;init.argtypes=[ctypes.c_int];init.restype=ctypes.c_int
        add=libc.inotify_add_watch;add.argtypes=[ctypes.c_int,ctypes.c_char_p,ctypes.c_uint32];add.restype=ctypes.c_int
        self.fd=init(os.O_NONBLOCK|os.O_CLOEXEC)
        if self.fd<0:raise OSError(ctypes.get_errno(),'native preference watch initialization')
        try:
            if add(self.fd,os.fsencode(self.directory),_MASK)<0:
                raise OSError(ctypes.get_errno(),'native preference directory watch')
            if not any(_BASE.fullmatch(p.name) and p.is_file() for p in self.directory.iterdir()):
                raise RuntimeError('Native UserDb files are not ready')
        except BaseException:self.close();raise

    def events(self,raw):
        """Parse complete kernel inotify records; never trust an overflow."""
        offset=0
        while offset<len(raw):
            if len(raw)-offset<16:self.valid=False;return
            _,mask,_,length=struct.unpack_from('iIII',raw,offset);offset+=16
            if length>len(raw)-offset:self.valid=False;return
            name=os.fsdecode(raw[offset:offset+length].split(b'\0',1)[0]);offset+=length
            if mask&(_DELETE_SELF|_MOVE_SELF|_UNMOUNT|_OVERFLOW|_IGNORED):self.valid=False
            if _USERDB.fullmatch(name):self.counter+=1

    def token(self):
        with self.lock:
            if not self.valid or self.fd<0:return None
            for _ in range(16):
                try:raw=os.read(self.fd,65536)
                except OSError as error:
                    if error.errno in (errno.EAGAIN,errno.EWOULDBLOCK):break
                    self.valid=False;return None
                if not raw:self.valid=False;return None
                self.events(raw)
            else:self.valid=False;return None
            return self.epoch+':'+str(self.counter) if self.valid else None

    def close(self):
        if self.fd>=0:os.close(self.fd);self.fd=-1
        self.valid=False
