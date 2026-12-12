"""Unprivileged bounded client; optional native metadata never blocks playback."""
from collections import OrderedDict
from contextlib import contextmanager
from pathlib import Path
import copy,json,re,socket,threading,time,uuid
from native_rating_queue import MAX_MESSAGE,MAX_REPLY,encode,fingerprint,normalize,program,session
from native_rating_worker import address,peer_uid,receive


class Disconnected(OSError):pass


def exchange(root,lease,message,timeout):
    deadline=time.monotonic()+timeout
    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as connection:
        connection.settimeout(timeout)
        try:connection.connect(address(root,lease))
        except OSError as error:raise Disconnected('Native rating worker unavailable') from error
        if peer_uid(connection)!=0:raise Disconnected('Native rating worker is not root')
        raw=encode(message)+b'\n'
        if len(raw)>MAX_MESSAGE:raise ValueError('request size')
        connection.settimeout(max(.001,deadline-time.monotonic()))
        connection.sendall(raw)
        return receive(connection,MAX_REPLY,deadline)


def metadata(item):
    if item.get('_metadata_only') or item.get('Type') not in ('Movie','Episode'):raise ValueError('playable item')
    result={key:item[key] for key in ('Type','Id','Name','SeriesId','SeriesName','Overview','ProductionYear') if item.get(key) is not None}
    ids=item.get('ProviderIds') or {};valid={}
    if isinstance(ids,dict):
        imdb=str(ids.get('Imdb') or '').strip().lower();tmdb=str(ids.get('Tmdb') or '').strip()
        if re.fullmatch(r'tt[0-9]{4,12}',imdb):valid['Imdb']=imdb
        if re.fullmatch(r'[1-9][0-9]{0,11}',tmdb):valid['Tmdb']=tmdb
    if valid:result['ProviderIds']=valid
    return result


def provider_scope(item):
    provider=item.get('_server')
    if isinstance(provider,str) and re.fullmatch(r'[A-Za-z0-9_.-]{1,80}',provider):return provider
    if item.get('_pc_device'):return 'desktop.'+uuid.uuid5(uuid.NAMESPACE_URL,str(item['_pc_device'])).hex
    return 'jellyfin'


class RatingClient:
    def __init__(self,root,*,transport=exchange,clock=time.monotonic):
        self.root=Path(root).resolve();self.transport=transport;self.clock=clock;self.lock=threading.RLock()
        self.lease=None;self.pending={};self.cache=OrderedDict();self.offline_until=0

    @contextmanager
    def bounded_lock(self,budget):
        acquired=self.lock.acquire(timeout=budget)
        try:yield acquired
        finally:
            if acquired:self.lock.release()

    def current(self,lease):
        session(lease);view=json.loads((self.root/'viewer-session.json').read_text())
        if not view.get('running') or view.get('session_id')!=lease:raise ValueError('runtime session changed')
        if self.lease!=lease:self.lease=lease;self.pending.clear();self.cache.clear();self.offline_until=0

    def program(self,item,provider,lease,wait=.75):
        item,provider=normalize(item,provider);identity,payload=fingerprint(item,provider)
        peek=wait is None
        if not peek and (not isinstance(wait,(int,float)) or not 0<=wait<=2):raise ValueError('bounded wait')
        budget=.05 if peek else wait;started=self.clock()
        with self.bounded_lock(budget) as acquired:
            if not acquired:return None
            self.current(lease)
            if peek and payload not in self.cache:return None
            if self.clock()<self.offline_until:return None
            if identity not in self.pending and len(self.pending)>=256:return None
            deadline=started+budget
            first=True
            while first or self.clock()<deadline:
                first=False;self.current(lease)
                ticket=self.pending.get(identity)
                if ticket is None:
                    cached=self.cache.get(payload)
                    if cached:ticket={'id':cached['id'],'payload':payload,'submitted':True,'complete_known':True}
                    elif peek:return None
                    else:ticket={'id':uuid.uuid4().hex,'payload':payload,'submitted':False}
                    self.pending[identity]=ticket
                submitted=ticket['submitted'];expected=ticket['payload']
                message={'op':'status' if submitted else 'submit','session':lease,'id':ticket['id']}
                if not submitted:message.update(item=item,provider=provider)
                ticket['submitted']=True
                try:reply=self.transport(self.root,lease,message,min(.15,max(.01,deadline-self.clock())))
                except Disconnected:
                    # A failed connect proves only a NEW submit was not sent;
                    # retain an already accepted ticket until its outcome is known.
                    if not submitted:self.pending.pop(identity,None)
                    self.offline_until=self.clock()+2;return None
                except (OSError,TimeoutError,ValueError,KeyError):return None # retain the uncertain ticket; status only next time
                self.current(lease)
                if not isinstance(reply,dict) or reply.get('session')!=lease:return None
                identifier=reply.get('id')
                if not isinstance(identifier,str) or not re.fullmatch(r'[0-9a-f]{32}',identifier):return None
                if reply.get('payload') not in (None,expected):return None
                ticket['id']=identifier;state=reply.get('state')
                if state=='complete':
                    revision=reply.get('revision')
                    if not isinstance(revision,str) or not 0<len(revision)<=128:return None
                    result=program(reply['program']);self.pending.pop(identity,None)
                    if expected!=payload:
                        # Metadata may become fuller after details prefetch.
                        # Resolve the old task before submitting the new version.
                        if self.clock()>=deadline:return None
                        continue
                    self.cache[payload]={'program':copy.deepcopy(result),'id':identifier,'revision':revision}
                    self.cache.move_to_end(payload)
                    while len(self.cache)>256:self.cache.popitem(last=False)
                    return copy.deepcopy(result)
                if state=='stale' or state=='unknown' and ticket.get('complete_known'):
                    # A completed native query is safe to refresh. An unknown
                    # in-flight task below remains blocked and is never replayed.
                    self.pending.pop(identity,None);self.cache.pop(expected,None)
                    if peek or self.clock()>=deadline:return None
                    continue
                if state in ('busy','refused','expired'):
                    self.pending.pop(identity,None);return None
                if state in ('uncertain','unknown'):return None # never submit another operation for this unresolved identity
                if state not in ('pending','running'):return None
                if peek:return None
                remaining=deadline-self.clock()
                if remaining<=0:return None
                time.sleep(min(.025,remaining))
            return None


_clients={};_clients_lock=threading.Lock()


def _client(root):
    key=str(Path(root).resolve())
    with _clients_lock:
        client=_clients.get(key)
        if client is None and len(_clients)<4:client=_clients[key]=RatingClient(root)
        return client


def prefetch_program(item):
    """Submit one already resolved details item; never wait for native work."""
    try:
        from setup_linux_translation import data_root
        root=data_root();view=json.loads((root/'viewer-session.json').read_text())
        client=_client(root)
        if client is not None:
            client.program(metadata(item),provider_scope(item),view['session_id'],wait=0)
    except (OSError,ValueError,KeyError,TypeError,RuntimeError,AttributeError):pass


def enrich_program(original,item,root,lease,*,wait=.75):
    """Keep every existing DTO field; add only genuine native rating identity."""
    if original.get('.type')!='TvDbProgram' or original.get('objectName'):return original
    try:
        item_metadata=metadata(item);provider=provider_scope(item)
        client=_client(root)
        if client is None:return original
        native=client.program(item_metadata,provider,lease,wait=wait)
        if native is None:return original
        # An existing real Series must retain its identity. Current callers
        # supply no Series; preserve a future caller's fields conservatively.
        existing=original.get('series') or {}
        if existing.get('objectName') and existing['objectName']!=native['series']['objectName']:return original
        series=dict(native['series']);series.update(existing)
        for field in ('objectName','serverId','vThumbData'):series[field]=copy.deepcopy(native['series'][field])
        result=dict(original);result.update(objectName=native['objectName'],series=series)
        return result
    except (OSError,ValueError,KeyError,TypeError,RuntimeError,AttributeError):return original
