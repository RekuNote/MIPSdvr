"""Opt-in, nonblocking text-crop cache; at most one low-priority OCR child.

No worker, cache directory or OCR process is created while the setting is off.
The existing image services share a nonblocking host lock and content cache.
"""
from collections import OrderedDict
from pathlib import Path
import configparser,hashlib,json,math,os,subprocess,threading,time
from host_performance import effective_cpus,low_end

SETTING='text_aware_thumbnail_cropping'
_preference=(0.0,False,0)
_preference_owner=None
_service=None
_service_lock=threading.Lock()

def preference(config=None):
    global _preference,_preference_owner
    now=time.monotonic()
    owner=os.environ.get('OPENTE3_CONFIG','');external=config is not None
    if not external and owner==_preference_owner and now-_preference[0]<.5:return _preference[1:]
    try:
        if config is None:
            from debian_config import read_settings
            config=read_settings()
        value=config.getboolean('appearance',SETTING,fallback=False)
        generation=config.getint('appearance','text_crop_generation',fallback=0)
    except (OSError,ValueError,TypeError,configparser.Error):value,generation=False,0
    if not external:_preference=(now,value,max(0,generation));_preference_owner=owner
    return value,max(0,generation)

def enabled():return preference()[0]

def set_enabled(value):
    global _preference,_preference_owner,_service
    if type(value) is not bool:raise ValueError('Expected an enabled/disabled choice')
    from debian_config import read_settings,save_settings
    config=read_settings()
    if not config.has_section('appearance'):config.add_section('appearance')
    previous=preference(config)[1]
    config.set('appearance',SETTING,'true' if value else 'false')
    config.set('appearance','text_crop_generation',str(previous+1))
    save_settings(config);_preference=(time.monotonic(),value,previous+1)
    _preference_owner=os.environ.get('OPENTE3_CONFIG','')
    if not value:
        with _service_lock:
            prior,_service=_service,None
        if prior is not None:prior.close()

def title_key(title):return ' '.join(str(title or '').casefold().split())[:300]

def version(base,title=None):
    value,generation=preference()
    if not value:return base
    service=_service;revision=service.revision(title_key(title)) if service is not None else 0
    return f'{base}:text-optin-v1-g{generation}-r{revision}'

def resources_available():
    if low_end():return False
    try:
        if os.getloadavg()[0]>max(1.0,effective_cpus()*.65):return False
    except (AttributeError,OSError):pass
    try:
        with open('/proc/meminfo') as source:
            values={line.split(':',1)[0]:int(line.split()[1]) for line in source if line.startswith(('MemAvailable:','MemTotal:'))}
        if values.get('MemAvailable',1<<30)<max(256*1024,values.get('MemTotal',0)//10):return False
    except (OSError,ValueError,IndexError):pass
    return True

def cache_root():
    from setup_linux_translation import data_root
    return data_root()/'jellyfin/text-crop-cache-v1'

class Cancelled(Exception):pass

class HostLock:
    def __init__(self,root):self.root=root;self.file=None
    def __enter__(self):
        self.root.mkdir(parents=True,exist_ok=True,mode=0o700)
        self.file=(self.root/'worker.lock').open('a+b')
        try:
            if os.name=='nt':
                import msvcrt
                if not self.file.seek(0,os.SEEK_END):self.file.write(b'0');self.file.flush()
                self.file.seek(0);msvcrt.locking(self.file.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(self.file,fcntl.LOCK_EX|fcntl.LOCK_NB)
            return True
        except OSError:self.file.close();self.file=None;return False
    def __exit__(self,*unused):
        if self.file is not None:self.file.close()

def _demote(identifier):
    if os.name=='nt':return
    try:os.sched_setscheduler(identifier,getattr(os,'SCHED_IDLE',os.SCHED_BATCH),os.sched_param(0))
    except (AttributeError,OSError):
        try:os.sched_setscheduler(identifier,os.SCHED_BATCH,os.sched_param(0))
        except (AttributeError,OSError):pass
    try:os.setpriority(os.PRIO_PROCESS,identifier,19)
    except (AttributeError,OSError):pass
    # A child must never inherit mind_bridge's real-time priority into OCR.
    try:
        if os.sched_getscheduler(identifier) in (os.SCHED_FIFO,os.SCHED_RR):raise Cancelled()
    except AttributeError:pass

def limited_run(command,*,input,timeout,env,check,stdout,stderr,cancelled,deadline):
    flags=(getattr(subprocess,'IDLE_PRIORITY_CLASS',0)|getattr(subprocess,'CREATE_NO_WINDOW',0)) if os.name=='nt' else 0
    process=subprocess.Popen(command,stdin=subprocess.PIPE,stdout=stdout,stderr=stderr,env=env,
        creationflags=flags,start_new_session=os.name!='nt')
    try:
        _demote(process.pid) # Before supplying any pixels to the child.
        end=min(deadline,time.monotonic()+timeout);payload=input
        while True:
            if cancelled() or not enabled() or not resources_available():raise Cancelled()
            remaining=end-time.monotonic()
            if remaining<=0:raise subprocess.TimeoutExpired(command,timeout)
            try:
                output,error=process.communicate(payload,timeout=min(.1,remaining));break
            except subprocess.TimeoutExpired:payload=None
        if check and process.returncode:raise subprocess.CalledProcessError(process.returncode,command)
        return subprocess.CompletedProcess(command,process.returncode,output,error)
    finally:
        if process.poll() is None:
            process.kill()
            try:process.communicate(timeout=.3)
            except (OSError,subprocess.SubprocessError):pass

class Service:
    def __init__(self,root=None):
        self.root=Path(root) if root is not None else cache_root()
        self.lock=threading.Lock();self.wake=threading.Event();self.stop=threading.Event()
        self.pending=OrderedDict();self.results=OrderedDict();self.revisions=OrderedDict();self.seen=OrderedDict()
        self.thread=None;self.active=None;self.writes=0

    def revision(self,title):
        with self.lock:return self.revisions.get(title,0)

    def get(self,image,title,content,recognize):
        title=title_key(title)
        if not title:return []
        digest=hashlib.sha256(content if content is not None else image.tobytes()).digest()
        key=hashlib.sha256(b'text-crop-v1\0'+title.encode()+b'\0'+digest).hexdigest()
        with self.lock:
            if key in self.results:
                result=self.results[key];self.results.move_to_end(key)
                return [(l*image.width,t*image.height,r*image.width,b*image.height) for l,t,r,b in result]
            if key in self.pending or self.active and self.active[0]==key or len(self.pending)>=8:return []
            from PIL import Image
            ratio=min(1,640/image.width,640/image.height)
            sample=image.resize((max(1,int(image.width*ratio)),max(1,int(image.height*ratio))),Image.Resampling.BILINEAR)
            self.pending[key]=(key,title,sample,recognize,time.monotonic());self.wake.set()
            if self.thread is None:
                self.thread=threading.Thread(target=self.work,daemon=True,name='Thumbnail text crop');self.thread.start()
        return []

    def remember(self,key,title,boxes):
        with self.lock:
            self.results[key]=boxes;self.results.move_to_end(key)
            while len(self.results)>256:self.results.popitem(last=False)
            if boxes and key not in self.seen:
                self.seen[key]=None;self.revisions[title]=self.revisions.get(title,0)+1
                while len(self.seen)>512:self.seen.popitem(last=False)
                while len(self.revisions)>256:self.revisions.popitem(last=False)

    def read(self,key):
        try:
            path=self.root/(key+'.json')
            if path.stat().st_size>16384:return None
            value=json.loads(path.read_text());boxes=value['boxes']
            if time.time()-value['at']>(30 if boxes else 7)*86400:return None
            if not isinstance(boxes,list) or len(boxes)>32:return None
            if any(not isinstance(box,list) or len(box)!=4 or any(type(n) not in (int,float) or not math.isfinite(n) or not 0<=n<=1 for n in box) or box[0]>=box[2] or box[1]>=box[3] for box in boxes):return None
            return boxes
        except (OSError,ValueError,KeyError,TypeError):return None

    def write(self,key,boxes):
        temporary=self.root/(key+'.'+str(os.getpid())+'.tmp')
        try:
            temporary.write_text(json.dumps(dict(at=time.time(),boxes=boxes),separators=(',',':')))
            temporary.chmod(0o600);temporary.replace(self.root/(key+'.json'));self.writes+=1
            if self.writes%16==0:
                old=sorted(self.root.glob('*.json'),key=lambda path:path.stat().st_mtime)
                for path in old[:-512]:path.unlink()
        except OSError:pass
        finally:temporary.unlink(missing_ok=True)

    def work(self):
        try:_demote(threading.get_native_id())
        except (Cancelled,OSError):
            self.stop.set()
            with self.lock:self.pending.clear()
            return
        while not self.stop.is_set():
            self.wake.wait(.5);self.wake.clear()
            if self.stop.is_set() or not enabled():break
            with self.lock:
                while self.pending and time.monotonic()-next(iter(self.pending.values()))[4]>20:self.pending.popitem(last=False)
                job=next(iter(self.pending.values()),None)
            if job is None:continue
            if not resources_available():continue
            worked=False
            try:
                with HostLock(self.root) as held:
                    if not held:continue
                    worked=True
                    key,title,image,recognize,created=job
                    with self.lock:self.pending.pop(key,None);self.active=job
                    result=self.read(key)
                    if result is None:
                        deadline=time.monotonic()+2
                        cancelled=lambda:self.stop.is_set()
                        run=lambda command,**kwargs:limited_run(command,**kwargs,cancelled=cancelled,deadline=deadline)
                        boxes=recognize(image,title,focus_title=True,run=run,deadline=deadline,cancelled=cancelled)
                        result=[(l/image.width,t/image.height,r/image.width,b/image.height) for l,t,r,b in boxes]
                        if self.stop.is_set() or not enabled():raise Cancelled()
                        self.write(key,result)
                    self.remember(key,title,result)
            except (Cancelled,OSError,ValueError,subprocess.SubprocessError):pass
            finally:
                with self.lock:self.active=None
                if worked and self.pending:self.wake.set()
        with self.lock:self.pending.clear()

    def close(self):self.stop.set();self.wake.set()

def boxes(image,title,*,content=None,recognize=None):
    global _service
    if not enabled():return []
    with _service_lock:
        if _service is None:_service=Service()
        service=_service
    return service.get(image,title,content,recognize)
