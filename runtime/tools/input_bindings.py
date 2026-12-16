"""User-selected TiVo bindings, separate from connection credentials."""
import json,os,time
from pathlib import Path
from tivo_remote import KEYS

def root():return Path(os.environ.get('OPENTE3_TRANSLATION_DATA','/var/lib/opente3'))
def read(strict=False):
    """Saved bindings. strict: an existing file that cannot be read raises
    instead of reading as empty, so a save never replaces it with one kind."""
    path=root()/'input-bindings.json'
    if strict and path.exists():
        value=json.loads(path.read_text(encoding='utf-8'))
        if not isinstance(value,dict):raise ValueError('Invalid input bindings')
    try:
        value=json.loads(path.read_text(encoding='utf-8'))
        if not isinstance(value,dict):return {}
        keyboard=value.get('keyboard') or {};ir=value.get('ir') or {}
        if not isinstance(keyboard,dict):keyboard={}
        if not isinstance(ir,dict):ir={}
        return dict(keyboard={str(k):v for k,v in keyboard.items() if isinstance(v,str) and v in KEYS},
            ir={str(receiver):{str(k):v for k,v in codes.items() if isinstance(v,str) and v in KEYS}
                for receiver,codes in ir.items() if isinstance(codes,dict)})
    except (OSError,ValueError):return {}
def save(value):
    path=root()/'input-bindings.json';temporary=path.with_suffix('.new')
    # The viewer, the hardware service and the settings service all read this
    # file; keep its existing owner/mode so a save by one cannot hide it from
    # the others (which then read it as empty).
    try:previous=path.stat()
    except FileNotFoundError:previous=None
    temporary.write_text(json.dumps(value),encoding='utf-8')
    temporary.chmod(previous.st_mode&0o777 if previous else 0o644)
    if previous and getattr(os,'geteuid',lambda:-1)()==0:
        try:os.chown(temporary,previous.st_uid,previous.st_gid)
        except OSError:pass
    temporary.replace(path)
def set_binding(kind,code,button,receiver=None):
    if button not in KEYS or kind not in ('keyboard','ir'):raise ValueError('Invalid TiVo binding')
    if len(str(code))>120:raise ValueError('Invalid input code')
    value=read();mapping=value.setdefault(kind,{})
    if kind=='ir':
        if not receiver or len(receiver)>100:raise ValueError('Invalid receiver')
        mapping=mapping.setdefault(receiver,{})
    # One physical button has one meaning; rebinding it replaces that meaning.
    mapping[str(code)]=button;save(value)
def learning():
    try:
        path=root()/'input-learning.json'
        state=json.loads(path.read_text())
        if not isinstance(state,dict):return None
        # The setup screen renews this two-second lease. Its monotonic expiry
        # alone can become valid again after reboot, so require a fresh file too.
        age=time.time()-path.stat().st_mtime
        return state if 0<=age<=3 and state.get('expires',0)>time.monotonic() else None
    except (OSError,ValueError,TypeError):return None
