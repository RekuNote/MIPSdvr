"""One bounded saved-series count worker, using the existing episode-page API."""
from collections import OrderedDict
import json,os,threading,time,uuid

_service=None
_lock=threading.Lock()

def saved_number(catalog,series):
    bookmarks=getattr(catalog,'bookmarks',{})
    if not isinstance(bookmarks,dict) or len(bookmarks)>512:return None
    matches=[]
    for key,record in list(bookmarks.items())[:512]:
        try:
            number=int(key);item=getattr(catalog,'items',{}).get(number,{})
            if (0x20000000<=number<0x40000000 and isinstance(record,dict) and
                    record.get('collectionId')==f'tivo:cl.{number}' and item.get('Type')=='Series' and
                    uuid.UUID(item['Id']).hex==series):matches.append(number)
        except (ValueError,KeyError,TypeError,AttributeError):continue
    return matches[0] if len(matches)==1 else None

def provider_for(catalog,item):
    source=getattr(catalog,'source',None);series=uuid.UUID(item['Id']).hex
    sources=getattr(source,'sources',None)
    if sources is None:return source,getattr(source,'provider_section','jellyfin')
    owner=getattr(source,'owner',{}).get(series)
    section=item.get('_server')
    pairs=[(key,provider) for key,provider in sources if provider is owner] if owner is not None else []
    if section:pairs=[pair for pair in pairs if pair[0]==section]
    return (pairs[0][1],pairs[0][0]) if len(pairs)==1 else (None,None)

def request(catalog,item):
    global _service
    from jellyfin_library_cache import account_key
    series=uuid.UUID(item['Id']).hex;number=saved_number(catalog,series)
    provider,section=provider_for(catalog,item)
    if number is None or provider is None or not callable(getattr(provider,'episode_page',None)):return None
    signature=getattr(provider,'library_signature',lambda:())()
    if signature==('pending',):return (-1,-1)
    key=(account_key(provider.client),series,tuple(signature))
    with _lock:
        if _service is None:_service=Service()
        service=_service
    return service.get(key,catalog,dict(item,_server=section),number,provider,section)

class Service:
    def __init__(self,*,deadline=30,retry=60,ttl=120,pause=.1,clock=time.monotonic,publish=None,attempts=3,lease=240):
        self.deadline,self.retry,self.ttl,self.pause=deadline,retry,ttl,pause;self.clock=clock
        self.publish=publish or self._publish;self.lock=threading.Lock();self.stop=threading.Event();self.wake=threading.Event()
        self.pending=OrderedDict();self.states=OrderedDict();self.progress=OrderedDict();self.requests=OrderedDict()
        self.attempts,self.lease=attempts,lease;self.active=None;self.thread=None

    def get(self,key,catalog,item,number,provider,section):
        now=self.clock()
        with self.lock:
            self.requests[key]=now;self.requests.move_to_end(key)
            while len(self.requests)>64:self.requests.popitem(last=False)
            state=self.states.get(key)
            if state and state['result'] is not None and now-state['at']<self.ttl:return state['result']
            if (state and now<state['retry'] or key in self.pending or self.active==key or len(self.pending)>=8):return (-1,-1)
            if state and now-state.get('cycle',now)>=300:state['attempts']=0;state['cycle']=now
            if state and state.get('attempts',0)>=self.attempts:return (-1,-1)
            self.pending[key]=(catalog,item,number,provider,section);self.wake.set()
            if self.thread is None:
                self.thread=threading.Thread(target=self.work,daemon=True,name='Saved series counts');self.thread.start()
        return (-1,-1)

    def valid(self,catalog,item,number,provider,section):
        current,owner_section=provider_for(catalog,item)
        return saved_number(catalog,uuid.UUID(item['Id']).hex)==number and current is provider and owner_section==section

    def scan(self,catalog,item,number,provider,section,key=None):
        from native_preview_counts import episode_media_state
        from myshows_metadata import _hd
        started=self.clock();facts=OrderedDict();total=None;pages=0;at=started
        if key is not None:
            prior=self.progress.get(key)
            if prior and started-prior['at']<300:
                facts=OrderedDict(prior['facts']);total=prior['total'];pages=prior['pages'];at=prior['at']
            elif prior:self.progress.pop(key,None)
        def finish(result,reason):
            if key is not None:
                if reason=='deadline' and facts:
                    self.progress[key]=dict(facts=facts,total=total,pages=pages,at=at)
                    self.progress.move_to_end(key)
                    while len(self.progress)>8:self.progress.popitem(last=False)
                else:self.progress.pop(key,None)
            return result,reason,len(facts),total,pages
        while len(facts)<2000:
            if self.stop.is_set() or not self.valid(catalog,item,number,provider,section):return finish(None,'cancelled')
            if self.clock()-started>=self.deadline:return finish(None,'deadline')
            page=provider.episode_page(item['Id'],len(facts),min(200,2000-len(facts)))
            if self.clock()-started>=self.deadline:return finish(None,'deadline')
            if not isinstance(page,dict) or not isinstance(page.get('Items'),list):return finish(None,'invalid_page')
            count=page.get('TotalRecordCount')
            if type(count) is not int or count<0 or count>2000:return finish(None,'count_bound')
            if page.get('Pending'):
                self.stop.wait(self.pause);continue
            if total is not None and count!=total:return finish(None,'total_changed')
            total=count
            chunk=page['Items']
            if len(chunk)>200 or len(facts)+len(chunk)>total:return finish(None,'invalid_page')
            batch=[]
            for row in chunk:
                if not isinstance(row,dict):return finish(None,'invalid_row')
                identity=uuid.UUID(row['Id']).hex
                if identity in facts or any(identity==value[0] for value in batch):return finish(None,'repeated_page')
                if row.get('SeriesId') and uuid.UUID(row['SeriesId']).hex!=uuid.UUID(item['Id']).hex:return finish(None,'wrong_parent')
                if row.get('_server') not in (None,section):return finish(None,'wrong_owner')
                row=dict(row,SeriesId=item['Id'],_server=section)
                playable=bool(catalog.episode_guide_availability(row))
                if not playable and episode_media_state(row)!='blocked':return finish(None,'media_unknown')
                batch.append((identity,(playable,_hd(row) if playable else None)))
            facts.update(batch)
            pages+=1
            if len(facts)==total:
                hd=[value for playable,value in facts.values() if playable]
                return finish((len(hd),sum(value is True for value in hd) if all(type(value) is bool for value in hd) else -1),'complete')
            if not chunk:return finish(None,'incomplete')
        return finish(None,'count_bound')

    def _publish(self,number,result,reason,rows,total,pages):
        from native_preview_counts import write_counts
        if result is not None:write_counts(number,(0,*result))
        # Application-generated bounded numeric facts, never a DTO/URL/token.
        from setup_linux_translation import data_root
        root=data_root()/'jellyfin/native-myshows-previews';root.mkdir(parents=True,exist_ok=True,mode=0o700)
        target=root/f'{number}.count-state.json'
        if target.is_symlink():return
        temporary=target.with_suffix(f'.{os.getpid()}.tmp')
        try:
            temporary.write_text(json.dumps(dict(reason=reason,rows=rows,total=total,pages=pages,available=result[0] if result else -1,at=int(time.time())),separators=(',',':')))
            temporary.chmod(0o600);temporary.replace(target)
        finally:temporary.unlink(missing_ok=True)

    def work(self):
        while not self.stop.is_set():
            self.wake.wait(.5);self.wake.clear()
            with self.lock:
                now=self.clock()
                for retry_key,state in self.states.items():
                    job=state.get('again')
                    if not job:continue
                    if (now-self.requests.get(retry_key,-1e9)>self.lease or now-state['cycle']>=300 or
                            state['attempts']>=self.attempts or not self.valid(*job)):
                        state['again']=None;continue
                    if now>=state['retry'] and retry_key not in self.pending and len(self.pending)<8:self.pending[retry_key]=job
                if not self.pending:continue
                key,job=self.pending.popitem(last=False);self.active=key
            result=None;reason='failed';rows=pages=0;total=None
            try:
                result,reason,rows,total,pages=self.scan(*job,key=key)
                if self.valid(*job) and not self.stop.is_set():self.publish(job[2],result,reason,rows,total,pages)
                else:result=None;reason='cancelled'
            except (OSError,ValueError,KeyError,TypeError,AttributeError):
                result=None;self.progress.pop(key,None)
            finally:
                with self.lock:
                    prior=self.states.get(key)
                    self.states[key]=dict(result=result if result is not None else prior['result'] if prior else None,
                        at=self.clock() if result is not None else prior['at'] if prior else 0,retry=self.clock()+self.retry,
                        cycle=prior.get('cycle',self.requests.get(key,self.clock())) if prior else self.requests.get(key,self.clock()),
                        attempts=(prior.get('attempts',0) if prior else 0)+1,again=job if reason=='deadline' else None)
                    self.states.move_to_end(key)
                    while len(self.states)>64:self.states.popitem(last=False)
                    self.active=None
                    if self.pending:self.wake.set()
        with self.lock:self.pending.clear();self.progress.clear();self.requests.clear()

    def close(self):self.stop.set();self.wake.set()
