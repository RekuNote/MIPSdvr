"""Small public update status; no mount paths or executable commands in UI."""
import json,secrets,time,threading
from pathlib import Path

ROOT=Path('/run/opentivo-update')
ACTIVE={'downloading','validating','copying','preparing','installing','finalizing','restarting'}
UPDATE_MIX='tivo:mx.2147482990'
_confirmation_lock=threading.Lock()
_room_tickets={}


def support_installing():
    try:
        from local_channels import status
        return bool(status().get('busy'))
    except (OSError,ValueError):return False


def read(root=ROOT):
    try:
        path=Path(root)/'state.json'
        if path.stat().st_size>16384:return {}
        value=json.loads(path.read_text())
        return value if isinstance(value,dict) else {}
    except (OSError,ValueError):return {}


def active(state=None):
    return (read() if state is None else state).get('phase') in ACTIVE


def available(state=None):
    state=read() if state is None else state
    return state.get('available') if not active(state) else None


def display_version(candidate):
    sequence=candidate.get('release_sequence')
    return str(candidate['version'])+(f' (R{sequence})' if type(sequence) is int and sequence>0 else '')


def gold_star():
    candidate=available()
    if not candidate:
        # The same notice asks whether another box may browse My Shows.
        from setup_linux_translation import data_root
        from multiroom import question
        asked=None if active() else question(data_root())
        if not asked:return []
        return [{'type':'uiElement','uiElementId':'tivo:ue.2147482990','displayName':asked[1],'displayRank':0,
            'displayArea':'tivoCentralGoldStar','buttonType':'simpleRotatingAd','action':{'type':'mixUiAction','mixId':UPDATE_MIX}}]
    return [{'type':'uiElement','uiElementId':'tivo:ue.2147482990',
        'displayName':('WiFi' if candidate.get('source')=='wifi' else 'USB')+' Update: OpenTiVo '+display_version(candidate),'displayRank':0,
        'displayArea':'tivoCentralGoldStar','buttonType':'simpleRotatingAd',
        'action':{'type':'mixUiAction','mixId':UPDATE_MIX}}]


def prepare_room(data):
    from multiroom import question,prompt
    asked=None if active() else question(data)
    if not asked:return False
    nonce=secrets.token_hex(16);folder=Path(data)/'system-info'
    with _confirmation_lock:
        _room_tickets.clear();_room_tickets[nonce]=(asked[0],time.time()+300)
        path=folder/'update-confirmation.tsv';temporary=path.with_suffix('.new')
        temporary.write_text('\n'.join((nonce,*prompt(asked)))+'\n',encoding='utf-8');temporary.replace(path)
    return True


def decide_room(data,nonce,allow):
    """True or False once a room question was answered, None for an update."""
    with _confirmation_lock:
        ticket=_room_tickets.pop(nonce,None)
        if ticket is None:return None
        (Path(data)/'system-info/update-confirmation.tsv').unlink(missing_ok=True)
    if ticket[1]<time.time():return False
    from multiroom import local
    try:return bool(local('/decide',{'key':ticket[0],'status':'allowed' if allow else 'declined'}).get('ok'))
    except (OSError,ValueError):return False


def prepare_confirmation(data):
    """Prepare a short-lived native prompt, never an update request."""
    state=read();candidate=available(state)
    if not candidate:return prepare_room(data)
    if support_installing():return False
    identity=candidate.get('release_id','')
    if len(identity)!=64 or any(c not in '0123456789abcdef' for c in identity):return False
    nonce=secrets.token_hex(16)
    message=('You can keep browsing while the update is prepared. OpenTiVo will restart '
             'to finish. Live TV will pause. Local downloads may pause and resume. '
             'Any recording relying on this device may be interrupted; recordings '
             'on a separate Jellyfin server normally continue.')
    wifi=candidate.get('source')=='wifi'
    if wifi:message='The update will download over your network connection and be verified before installation. '+message
    if state.get('phase')=='failed' and isinstance(state.get('message'),str):message=state['message'][:260]+' '+message
    folder=Path(data)/'system-info';folder.mkdir(parents=True,exist_ok=True)
    with _confirmation_lock:
        pending=Path(data)/'usb-update-confirmation.json'
        temporary=pending.with_suffix('.new')
        temporary.write_text(json.dumps({'release_id':identity,'nonce':nonce,'expires':time.time()+300}))
        temporary.chmod(0o600);temporary.replace(pending)
        prompt=folder/'update-confirmation.tsv';temporary=prompt.with_suffix('.new')
        title=('WiFi update OpenTiVo ' if wifi else 'Update OpenTiVo ')+display_version(candidate)+'?'
        lines=(nonce,title,message,'Install using WiFi','Cancel') if wifi else (nonce,title,message)
        temporary.write_text('\n'.join(lines)+'\n',encoding='utf-8')
        temporary.replace(prompt)
    return True


def cancel_confirmation(data,nonce):
    answered=decide_room(data,nonce,False)
    if answered is not None:return answered
    with _confirmation_lock:
        pending=Path(data)/'usb-update-confirmation.json'
        try:ticket=json.loads(pending.read_text())
        except (OSError,ValueError):return False
        if not secrets.compare_digest(str(ticket.get('nonce','')),nonce):return False
        pending.unlink(missing_ok=True)
        (Path(data)/'system-info/update-confirmation.tsv').unlink(missing_ok=True)
        return True


def request_start(data,nonce=None):
    # Only the confirmation button may create this marker. The ticket binds
    # consent to the exact release that was shown, not a subsequently inserted USB.
    if not nonce:return False
    answered=decide_room(data,nonce,True)
    if answered is not None:return answered
    if support_installing():return False
    with _confirmation_lock:
        pending=Path(data)/'usb-update-confirmation.json'
        try:ticket=json.loads(pending.read_text())
        except (OSError,ValueError):return False
        candidate=available()
        if (not candidate or ticket.get('expires',0)<time.time() or
            not secrets.compare_digest(str(ticket.get('nonce','')),nonce) or
            ticket.get('release_id')!=candidate.get('release_id')):return False
        identity=ticket['release_id']
        pending.unlink()
        (Path(data)/'system-info/update-confirmation.tsv').unlink(missing_ok=True)
        marker=Path(data)/'usb-update-request'
        temporary=marker.with_suffix('.new');temporary.write_text(identity+'\n');temporary.replace(marker)
    return True
