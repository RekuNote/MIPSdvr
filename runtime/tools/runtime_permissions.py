"""Repair an older updater's private mode on the public MIPS helper folder."""
import os,stat,struct
from pathlib import Path


def prepare(data):
    if os.geteuid()!=0:raise RuntimeError('Runtime permission preparation requires root')
    base=Path(data)/'toolchain'
    flags=os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC
    try:parent=os.open(base,flags)
    except FileNotFoundError:return False
    folder=None;binary=None
    try:
        try:folder=os.open('mips',flags,dir_fd=parent)
        except FileNotFoundError:return False
        info=os.fstat(folder)
        if info.st_uid!=0 or stat.S_IMODE(info.st_mode)&0o005==0o005:return False
        binary=os.open('mind-forward',os.O_RDONLY|os.O_NOFOLLOW|os.O_CLOEXEC,dir_fd=folder)
        mode=os.fstat(binary)
        header=os.read(binary,52)
        if (not stat.S_ISREG(mode.st_mode) or mode.st_uid!=0 or mode.st_mode&0o005!=0o005 or
                len(header)!=52 or header[:7]!=b'\x7fELF\x01\x02\x01' or struct.unpack_from('>H',header,18)[0]!=8):
            raise RuntimeError('Unexpected public MIPS helper ownership or executable')
        # Only this fixed public-code directory changes. Staging, account,
        # configuration, recording and browser permissions are untouched.
        os.fchmod(folder,0o755);os.fsync(folder)
        return True
    finally:
        if binary is not None:os.close(binary)
        if folder is not None:os.close(folder)
        os.close(parent)
