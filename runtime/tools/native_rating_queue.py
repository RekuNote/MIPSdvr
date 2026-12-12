"""Bounded structured metadata queue shared by the unprivileged client/root worker."""
import hashlib,json,os,queue,re,stat,threading,time,uuid
from pathlib import Path

MAX_MESSAGE=32768
MAX_REPLY=131072
MAX_PENDING=8
MAX_TICKETS=256


def session(value):
    if not isinstance(value,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,80}',value):raise ValueError('session')
    return value


def normalize(item,provider):
    if not isinstance(provider,str) or not re.fullmatch(r'[A-Za-z0-9_.-]{1,80}',provider):raise ValueError('provider')
    if not isinstance(item,dict) or item.get('Type') not in ('Movie','Episode'):raise ValueError('item')
    allowed={'Type','Id','Name','SeriesId','SeriesName','Overview','ProductionYear','ProviderIds'}
    if set(item)-allowed:raise ValueError('unexpected metadata')
    result={'Type':item['Type'],'Id':uuid.UUID(item['Id']).hex}
    for key,limit in (('Name',1000),('SeriesName',1000),('Overview',4000)):
        if key not in item:continue
        value=item[key]
        if not isinstance(value,str) or len(value)>limit or '\0' in value:raise ValueError('bounded text')
        result[key]=value
    if not result.get('Name','').strip():raise ValueError('title')
    if 'SeriesId' in item:result['SeriesId']=uuid.UUID(item['SeriesId']).hex
    if 'ProductionYear' in item:
        year=item['ProductionYear']
        if type(year) is not int or not 1000<=year<=9999:raise ValueError('year')
        result['ProductionYear']=year
    if 'ProviderIds' in item:
        ids=item['ProviderIds']
        if not isinstance(ids,dict) or set(ids)-{'Imdb','Tmdb'}:raise ValueError('movie provider IDs')
        ids=dict(ids)
        if 'Imdb' in ids and (not isinstance(ids['Imdb'],str) or not re.fullmatch(r'tt[0-9]{4,12}',ids['Imdb'])):raise ValueError('IMDb')
        if 'Tmdb' in ids and (not isinstance(ids['Tmdb'],str) or not re.fullmatch(r'[1-9][0-9]{0,11}',ids['Tmdb'])):raise ValueError('TMDb')
        result['ProviderIds']=ids
    if len(encode({'item':result,'provider':provider}))>MAX_MESSAGE-512:raise ValueError('metadata size')
    return result,provider


def encode(value):return json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode('utf-8')


def fingerprint(item,provider):
    identity=hashlib.sha256(encode([provider,item['Type'],item['Id']])).hexdigest()
    payload=hashlib.sha256(encode([provider,item])).hexdigest()
    return identity,payload


def program(value):
    if not isinstance(value,dict) or value.get('.type')!='TvDbProgram':raise ValueError('native program')
    def object_id(value):
        if not isinstance(value,str) or not re.fullmatch(r'[1-9][0-9]{0,9}',value):raise ValueError('native object')
        number=int(value)
        if number>=2**31:raise ValueError('native object range')
        return number
    pid=object_id(value.get('objectName'));series=value.get('series')
    if not isinstance(series,dict) or series.get('.type')!='TvDbSeries':raise ValueError('native series')
    name=series.get('objectName')
    if not isinstance(name,str) or not name.startswith('0/'):raise ValueError('native SQL series object')
    sid=object_id(name[2:])
    if sid==pid or series.get('serverId')!=str(sid):raise ValueError('native server ID')
    thumbs=series.get('vThumbData')
    if not isinstance(thumbs,list) or len(thumbs)>8:raise ValueError('native thumbs')
    for thumb in thumbs:
        if (not isinstance(thumb,dict) or thumb.get('.type')!='TvDbThumbsInfo' or thumb.get('type') not in (0,1,2,3)
                or type(thumb.get('nThumb')) is not int or not -3<=thumb['nThumb']<=3):raise ValueError('native thumb value')
    if len(encode(value))>MAX_REPLY-1024:raise ValueError('native result size')
    return value


class TicketStore:
    def __init__(self,path,*,check_owner=True):
        self.path=Path(path);self.check_owner=check_owner
        for directory in (self.path.parent,self.path):
            if directory.is_symlink():raise RuntimeError('worker journal symlink')
            directory.mkdir(mode=0o700,parents=False,exist_ok=True)
            info=directory.lstat()
            if not stat.S_ISDIR(info.st_mode):raise RuntimeError('worker journal directory')
            if check_owner and (info.st_uid!=0 or info.st_mode&0o077):raise RuntimeError('worker journal ownership')

    def write(self,value):
        raw=encode(value)
        if len(raw)>MAX_REPLY+MAX_MESSAGE+2048:raise ValueError('journal size')
        temporary=self.path/('.'+uuid.uuid4().hex+'.tmp');target=self.path/(value['id']+'.json')
        descriptor=os.open(temporary,os.O_WRONLY|os.O_CREAT|os.O_EXCL|getattr(os,'O_NOFOLLOW',0),0o600)
        try:
            with os.fdopen(descriptor,'wb') as stream:stream.write(raw);stream.flush();os.fsync(stream.fileno())
            os.replace(temporary,target)
        finally:temporary.unlink(missing_ok=True)

    def load(self):
        rows=[]
        for path in self.path.glob('*.json'):
            if len(rows)>=MAX_TICKETS:raise RuntimeError('worker journal capacity')
            if not re.fullmatch(r'[0-9a-f]{32}\.json',path.name):raise RuntimeError('worker journal filename')
            info=path.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1 or info.st_size>MAX_REPLY+MAX_MESSAGE+2048:raise RuntimeError('worker journal file')
            if self.check_owner and (info.st_uid!=0 or info.st_mode&0o077):raise RuntimeError('worker journal ownership')
            value=json.loads(path.read_text())
            if value.get('id')!=path.stem:raise RuntimeError('worker journal identity')
            rows.append(value)
        return rows

    def remove(self,identifier):(self.path/(identifier+'.json')).unlink(missing_ok=True)


class RatingQueue:
    def __init__(self,lease,processor,check_lease,store,*,clock=time.time,revision=None):
        self.lease=session(lease);self.processor=processor;self.check_lease=check_lease;self.store=store;self.clock=clock
        # Generic/synthetic queues have no preference database. The native
        # worker always supplies its kernel-backed revision callback.
        epoch=uuid.uuid4().hex
        self.revision=revision if revision is not None else lambda:epoch
        self.lock=threading.RLock();self.jobs=queue.Queue(MAX_PENDING);self.tickets={};self.active={};self.blocked=set();self.stop=threading.Event()
        for value in store.load():
            if value.get('session')!=lease:raise RuntimeError('worker journal lease')
            item,provider=normalize(value['item'],value['provider']);identity,payload=fingerprint(item,provider)
            if value.get('identity')!=identity or value.get('payload')!=payload:raise RuntimeError('worker journal fingerprint')
            if value.get('state') in ('pending','running','uncertain'):
                value['state']='uncertain';value.pop('program',None);self.blocked.add(identity);store.write(value)
            elif value.get('state')=='complete':program(value['program'])
            elif value.get('state') not in ('refused','expired'):raise RuntimeError('worker journal state')
            self.tickets[value['id']]=value
        self.thread=threading.Thread(target=self.run,name='Native rating metadata writer',daemon=True);self.thread.start()

    def reply(self,value):
        result={'session':self.lease,'id':value['id'],'state':value['state'],'payload':value['payload']}
        if value['state']=='complete':
            revision=self.read_revision()
            if revision is None or value.get('read_revision')!=revision:result['state']='stale'
            else:result.update(program=value['program'],completed=value.get('completed',value['created']),revision=revision)
        return result

    def read_revision(self):
        try:value=self.revision()
        except (OSError,RuntimeError,ValueError):return None
        return value if isinstance(value,str) and 0<len(value)<=128 else None

    def handle(self,message):
        if not isinstance(message,dict) or message.get('session')!=self.lease:return {'state':'refused','session':self.lease}
        self.check_lease(self.lease)
        identifier=message.get('id')
        if not isinstance(identifier,str) or not re.fullmatch(r'[0-9a-f]{32}',identifier):raise ValueError('ticket')
        with self.lock:
            for key,value in list(self.tickets.items()):
                if value['state'] in ('complete','refused','expired') and self.clock()-value['created']>600:
                    self.store.remove(key);del self.tickets[key]
            value=self.tickets.get(identifier)
            if message.get('op')=='status':
                if set(message)!={'op','session','id'}:raise ValueError('status fields')
                return self.reply(value) if value else {'session':self.lease,'id':identifier,'state':'unknown'}
            if message.get('op')!='submit' or set(message)!={'op','session','id','item','provider'}:raise ValueError('submit fields')
            item,provider=normalize(message['item'],message['provider']);identity,payload=fingerprint(item,provider)
            if value:
                if value['payload']!=payload:raise ValueError('ticket reused')
                return self.reply(value)
            if identity in self.blocked:return {'session':self.lease,'id':identifier,'state':'uncertain','payload':payload}
            if identity in self.active:
                existing=self.tickets[self.active[identity]]
                return self.reply(existing) if existing['payload']==payload else {'session':self.lease,'id':identifier,'state':'busy','payload':payload}
            if self.stop.is_set() or len(self.active)>=MAX_PENDING or self.jobs.full() or len(self.tickets)>=MAX_TICKETS:
                return {'session':self.lease,'id':identifier,'state':'busy','payload':payload}
            value=dict(id=identifier,session=self.lease,state='pending',identity=identity,payload=payload,
                       item=item,provider=provider,created=self.clock())
            self.store.write(value);self.tickets[identifier]=value;self.active[identity]=identifier;self.jobs.put_nowait(identifier)
            return self.reply(value)

    def run(self):
        while not self.stop.is_set() or not self.jobs.empty():
            try:identifier=self.jobs.get(timeout=.1)
            except queue.Empty:continue
            with self.lock:
                value=self.tickets[identifier]
                if self.stop.is_set() or self.clock()-value['created']>15:value['state']='expired'
                else:value['state']='running'
                self.store.write(value)
            if value['state']=='running':
                try:
                    self.check_lease(self.lease)
                    before=self.read_revision()
                    result=program(self.processor(value['item'],value['provider'],self.lease))
                    self.check_lease(self.lease)
                    after=self.read_revision()
                    value['read_revision']=after if before is not None and before==after else None
                    value['program']=result;value['completed']=self.clock();value['state']='complete'
                except Exception:
                    # A worker/process/transport failure cannot prove the native
                    # task finished. Persist uncertainty and never replay it.
                    value.pop('program',None);value['state']='uncertain';self.blocked.add(value['identity'])
            with self.lock:
                self.store.write(value);self.active.pop(value['identity'],None)
            self.jobs.task_done()

    def close(self):self.stop.set();self.thread.join(timeout=35)
