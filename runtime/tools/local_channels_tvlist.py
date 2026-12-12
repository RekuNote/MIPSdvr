"""Portable dynamic sources and authored playlists; never cached programme data."""
import base64
import copy
import hashlib
import json
from pathlib import Path
import re
import uuid
from urllib.parse import urlsplit

FORMAT='MIPSdvr.TVLIST'
VERSION=1
MAX_FILE_BYTES=32*1024*1024
MAX_PLAYLIST_BYTES=4*1024*1024
MAX_SOURCES=32
IPC_BYTES=MAX_FILE_BYTES*2
FILENAME='LocalChannels.TVLIST'


class TvListError(ValueError):pass


def _error():return TvListError('This .TVLIST file is not a supported Local Channels source list.')


def _url(value):
    if (not isinstance(value,str) or not value or len(value)>4096 or value!=value.strip() or
            any(ord(c)<32 or ord(c)==127 for c in value)):raise _error()
    try:parsed=urlsplit(value);parsed.port
    except ValueError:raise _error() from None
    if parsed.scheme not in ('http','https') or not parsed.hostname or parsed.fragment:raise _error()
    return value


def playlist(text):
    """An authored M3U contains live source URLs, never local paths or scripts."""
    if not isinstance(text,str):raise _error()
    try:raw=text.encode('utf-8')
    except UnicodeError:raise _error() from None
    if not raw or len(raw)>MAX_PLAYLIST_BYTES or '\0' in text:raise _error()
    lines=text.splitlines()
    if not lines or not lines[0].startswith('#EXTM3U'):raise _error()
    count=0
    for line in lines:
        if not line.strip():continue
        if line.startswith('#'):
            if re.search(r'(?i)(?<![\w])(?:file|smb|ftp|pipe|concat|subfile|data|javascript):',line):raise _error()
            if line.startswith('#EXT-X-'):raise _error()
            for attribute in re.finditer(r'(?i)\b(?:tvg-logo|catchup-source|x-tvg-url|url-tvg)\s*=\s*',line):
                if line[attribute.end():attribute.end()+1] not in ('"',"'"):raise _error()
            for attribute in re.finditer(r'(?i)(tvg-logo|catchup-source|x-tvg-url|url-tvg)\s*=\s*([\"\'])(.*?)\2',line):
                for url in attribute[3].split(',') if attribute[1].lower() in ('x-tvg-url','url-tvg') else (attribute[3],):
                    if url:_url(url)
            if line.startswith(('#EXTVLCOPT:','#KODIPROP:')) and not line.startswith(
                    ('#EXTVLCOPT:http-user-agent=','#EXTVLCOPT:http-referrer=','#EXTVLCOPT:http-origin=')):
                raise _error()
            continue
        _url(line);count+=1
    if not count:raise _error()
    return text


def _managed_playlist(row,root):
    if root is None:raise TvListError('A local playlist needs its managed source folder.')
    path=Path(row['url']);root=Path(root).resolve()
    if not path.is_absolute() or not path.resolve().is_relative_to(root):raise _error()
    if not path.is_file() or path.stat().st_size>MAX_PLAYLIST_BYTES:raise _error()
    try:text=path.read_bytes().decode('utf-8-sig')
    except (OSError,UnicodeError):raise _error() from None
    # Cached images travel as UUID-owned assets, never machine-specific paths.
    text=re.sub(r'(?i)\s+tvg-logo\s*=\s*([\"\'])file:[^\"\']*\1','',text)
    return playlist(text)


def _source(row,kind,root):
    value={key:row[key] for key in ('id','name','url')}
    if kind=='streams':value.update(kind=row.get('kind','auto'),channel_id=row.get('channel_id',''))
    if row.get('origin_url'):
        value['url']=_url(row['origin_url'])
    elif Path(row['url']).is_absolute() or not urlsplit(row['url']).scheme:
        if kind!='streams':
            raise TvListError('A local guide source needs its original dynamic XMLTV URL before export.')
        value.update(url='',kind='playlist',playlist=_managed_playlist(row,root))
    return value


def validate(document):
    if (not isinstance(document,dict) or not {'format','version','streams','epg'}<=set(document) or
            set(document)-{'format','version','streams','epg','assets'} or
            document.get('format')!=FORMAT or type(document.get('version')) is not int or
            document['version']!=VERSION):raise _error()
    result={'format':FORMAT,'version':VERSION}
    for kind in ('streams','epg'):
        rows=document[kind]
        if not isinstance(rows,list) or len(rows)>MAX_SOURCES:raise _error()
        result[kind]=[];ids=set()
        for row in rows:
            keys={'id','name','url'}|({'kind','channel_id'} if kind=='streams' else set())
            inline=kind=='streams' and isinstance(row,dict) and 'playlist' in row
            if inline:keys.add('playlist')
            if not isinstance(row,dict) or set(row)!=keys or not all(isinstance(row[key],str) for key in keys):raise _error()
            try:identity=uuid.UUID(row['id']).hex
            except (ValueError,AttributeError):raise _error() from None
            if identity in ids:raise _error()
            ids.add(identity)
            name=row['name']
            if not name or len(name)>80 or name!=' '.join(name.split()):raise _error()
            if inline:
                if row['url'] or row['kind']!='playlist':raise _error()
                playlist(row['playlist'])
            else:_url(row['url'])
            value={**row,'id':identity}
            if kind=='streams' and (row['kind'] not in ('auto','stream','playlist') or
                    len(row['channel_id'])>120 or any(c in row['channel_id'] for c in ('"','<','>','\r','\n','\0'))):raise _error()
            result[kind].append(value)
    if 'assets' in document:
        from tvlist_channel_assets import validate_assets
        try:result['assets']=validate_assets(document['assets'])
        except (ValueError,TypeError,KeyError):raise _error() from None
    try:encoded=json.dumps(result,ensure_ascii=False,allow_nan=False).encode('utf-8')
    except (UnicodeError,ValueError):raise _error() from None
    if len(encoded)>MAX_FILE_BYTES:raise TvListError('The .TVLIST file exceeds the 32 MiB limit.')
    return result


def loads(raw):
    if not isinstance(raw,(bytes,bytearray)) or not 0<len(raw)<=MAX_FILE_BYTES:
        raise TvListError('Choose a .TVLIST file of at most 32 MiB.')
    def pairs(items):
        result={}
        for key,value in items:
            if key in result:raise _error()
            result[key]=value
        return result
    try:document=json.loads(bytes(raw).decode('utf-8-sig'),object_pairs_hook=pairs)
    except (UnicodeError,ValueError,RecursionError):raise _error() from None
    return validate(document)


def export(values,root=None,assets=None):
    document={'format':FORMAT,'version':VERSION}
    for kind in ('streams','epg'):document[kind]=[_source(row,kind,root) for row in values[kind]]
    if assets is not None:document['assets']=assets
    return validate(document)


def dumps(document):
    raw=(json.dumps(validate(document),ensure_ascii=False,indent=2,allow_nan=False)+'\n').encode('utf-8')
    if len(raw)>MAX_FILE_BYTES:raise TvListError('The .TVLIST file exceeds the 32 MiB limit.')
    return raw


def _signature(row,kind):
    return (row.get('playlist',row['url']),row.get('kind','auto'),row.get('channel_id','')) if kind=='streams' else (row['url'],)


def _playlist_path(root,identity,text):
    if root is None:raise TvListError('A local playlist needs its managed source folder.')
    return Path(root)/'tvlist-playlists'/(identity+'-'+hashlib.sha256(text.encode('utf-8')).hexdigest()+'.m3u')


def merge(values,document,root=None):
    """Preserve source/backend identities and retain equivalent managed paths."""
    document=validate(document);result=copy.deepcopy(values)
    for kind in ('streams','epg'):
        rows=result[kind];original=list(rows);by_id={row['id']:row for row in original};claimed=set()
        if len(by_id)!=len(rows):raise TvListError('The existing Local Channels sources need attention.')
        portable={row['id']:_source(row,kind,root) for row in original}
        for incoming in document[kind]:
            old=by_id.get(incoming['id'])
            if old is None:
                matches=[row for row in original if _signature(portable[row['id']],kind)==_signature(incoming,kind) and row['id'] not in claimed]
                if len(matches)==1:old=matches[0]
            identity=old['id'] if old else incoming['id']
            updated={**(old or {}),**incoming,'id':identity};updated.pop('playlist',None)
            if old and _signature(portable[identity],kind)==_signature(incoming,kind):
                updated['url']=old['url']
            elif 'playlist' in incoming:
                updated['url']=str(_playlist_path(root,identity,incoming['playlist']));updated.pop('origin_url',None)
            else:updated.pop('origin_url',None)
            if old is None:rows.append(updated);continue
            if identity in claimed:raise TvListError('The .TVLIST file has conflicting source identities.')
            claimed.add(identity);rows[rows.index(old)]=updated
        if len(rows)>MAX_SOURCES:raise TvListError('Import would exceed the 32-source limit.')
    return result


def playlist_plan(root,document,merged):
    """Journal new immutable source files before the engine can observe them."""
    result={}
    for incoming in document['streams']:
        if 'playlist' not in incoming:continue
        text=incoming['playlist'];raw=text.encode('utf-8')
        for row in merged['streams']:
            path=_playlist_path(root,row['id'],text)
            if row['url']!=str(path):continue
            if path.is_symlink():raise _error()
            if path.exists():
                if path.read_bytes()!=raw:raise _error()
                continue
            result[path.name]=base64.b64encode(raw).decode('ascii')
    return result


def playlist_files(root,plan,restore=False):
    """Only UUID/hash-owned files are accepted; document paths never are."""
    folder=Path(root)/'tvlist-playlists'
    if folder.is_symlink():raise _error()
    for name,encoded in plan.items():
        if not re.fullmatch(r'[0-9a-f]{32}-[0-9a-f]{64}\.m3u',name):raise _error()
        raw=base64.b64decode(encoded,validate=True);text=raw.decode('utf-8');playlist(text)
        if hashlib.sha256(raw).hexdigest()!=name[33:-4]:raise _error()
        path=folder/name
        if path.is_symlink():raise _error()
        if restore:
            if path.exists() and path.read_bytes()!=raw:raise _error()
            path.unlink(missing_ok=True);continue
        folder.mkdir(mode=0o700,parents=True,exist_ok=True)
        if path.exists():
            if path.read_bytes()!=raw:raise _error()
            continue
        import os
        pending=folder/(name+'.'+uuid.uuid4().hex+'.new')
        try:
            with pending.open('xb') as output:
                os.chmod(pending,0o600);output.write(raw);output.flush();os.fsync(output.fileno())
            try:
                import pwd
                account=pwd.getpwnam('opentivo-local-channels')
                os.chown(folder,account.pw_uid,account.pw_gid);os.chown(pending,account.pw_uid,account.pw_gid)
            except ImportError:pass
            except KeyError:raise TvListError('Local Channels support needs attention.') from None
            os.replace(pending,path)
        finally:pending.unlink(missing_ok=True)
