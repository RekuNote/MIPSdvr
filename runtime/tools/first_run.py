"""Local controller for the original firmware's SD setup input screen.

Only the firmware renders setup. This service performs network/authentication
work and persists literal settings; passwords and tokens are never logged.
"""
import configparser,json,os,re,socket,threading,time,uuid
from pathlib import Path
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.parse import urlsplit,urlunsplit,quote
from setup_http import AnyCancel,Cancelled,request_json

class FirstRun:
    QUICK_POLL_INTERVAL=5
    QUICK_LIFETIME=600
    NATIVE_ENTRY_TIMEOUT=600
    # A fresh install's first boot prepares storage/firmware before any
    # session exists; that wait must not consume the readiness budget.
    NATIVE_ENTRY_STARTUP_TIMEOUT=4*3600
    NATIVE_ENTRY_ACK_TIMEOUT=20
    NATIVE_ENTRY_KEY_INTERVAL=.7
    NATIVE_ENTRY_TRANSITION_INTERVAL=2
    def __init__(self,config_path,data_root,user=None,add_server=False,rename_only=False):
        # add_server: Settings > MIPSdvr > Add Jellyfin Server. Saves another
        # [jellyfin.N] section (any number); the primary server is untouched.
        self.add_server=add_server
        self.rename_only=rename_only;self.provider_name='';self.rename_section=None
        self.path=Path(config_path);self.root=Path(data_root);self.user=user
        self.created=time.time();self.lock=threading.RLock();self.revision=0;self.phase='internet';self.title='Testing Internet Connection';self.value='Connecting...';self.editable=False;self.secret=False
        self.server_url='';self.username='';self.token='';self.user_id='';self.inputs=[];self.done=threading.Event();self.busy=False;self.internet_started=False
        self.saved=False
        self.entered=threading.Event();self.native_navigation_started=False
        self.quick_enabled=False;self.quick_cancel=threading.Event()
        self.connection_cancel=threading.Event()
        self._generation=0;self._work=threading.local()
        self.device_id=uuid.uuid5(uuid.NAMESPACE_URL,str(uuid.getnode())+str(self.root.resolve())).hex
        self.root.mkdir(parents=True,exist_ok=True);self.active=self.root/'first-run-active';self.active.touch(mode=0o644)
        (self.root/'first-run-rendered').unlink(missing_ok=True)
    def launch_native_entry(self):
        """Use original navigation to hand display ownership to SiHost.

        This exact firmware's Central -> Settings & Messages -> Settings route
        starts the native host. The session-only adapter selects its SD entry.
        The viewer keeps the original boot image until that entry has drawn.
        """
        with self.lock:
            if self.native_navigation_started:return
            self.native_navigation_started=True
        session=None
        def current_session():
            try:
                view=json.loads((self.root/'viewer-session.json').read_text())
                identity=view.get('session_id','')
                if view.get('running') is not True or not re.fullmatch(r'[A-Za-z0-9_-]{1,80}',identity):return None
                directory=self.root/'linuxfs/sessions'/identity
                # Kernel file times use a coarse clock (can trail time.time() by ms).
                if directory.stat().st_ctime<self.created-.5:return None
                return identity,directory
            except (OSError,ValueError,TypeError):return None
        def stopped():
            if self.entered.is_set():return 'entered'
            if self.done.is_set() or not self.active.exists():return 'cancelled'
            if session is not None:
                selected=current_session()
                if selected is None or selected[0]!=session:return 'session_changed'
            return None
        def wait(seconds):
            deadline=time.monotonic()+seconds
            while not stopped():
                left=deadline-time.monotonic()
                if left<=0:return None
                self.done.wait(min(.1,left))
            return stopped()
        def report(result):
            print('OPENTIVO_SETUP native_navigation='+result,flush=True)
        print('OPENTIVO_SETUP waiting_for_native_navigation',flush=True)
        deadline=time.monotonic()+self.NATIVE_ENTRY_STARTUP_TIMEOUT;seen=None
        while True:
            reason=stopped()
            if reason:report(reason);return
            selected=current_session()
            if selected is not None:
                session,directory=selected
                if seen!=session:
                    # Readiness is bounded from when this session started.
                    seen=session;deadline=min(deadline,time.monotonic()+self.NATIVE_ENTRY_TIMEOUT)
                try:
                    with (directory/'firmware.log').open('rb') as log:
                        log.seek(max(0,log.seek(0,2)-262144));ready=b'Screen Done Loading at Screen' in log.read()
                except OSError:ready=False
                if ready:break
            if time.monotonic()>=deadline:report('readiness_timeout');return
            self.done.wait(min(.1,max(0,deadline-time.monotonic())))
        print('OPENTIVO_SETUP navigating_to_original_sd_entry',flush=True)
        # Anchor at Central: its current Premiere menu has six rows, with
        # Settings & Messages last. The previous two-Down route opened Manage
        # Recordings instead, leaving SiHost (and the held setup frame) idle.
        keys=('TIVO',)+('DOWN',)*5+('SELECT','SELECT')
        try:
            reason=stopped()
            if reason:report(reason);return
            with socket.create_connection(('127.0.0.1',31340),timeout=2) as remote:
                for index,key in enumerate(keys):
                    reason=stopped()
                    if reason:report(reason);return
                    remote.sendall(('IRCODE '+key+'\r\n').encode('ascii'))
                    if index<len(keys)-1:
                        # A cold Central or Settings & Messages can take
                        # longer than an ordinary focus change to accept keys.
                        delay=self.NATIVE_ENTRY_TRANSITION_INTERVAL if index in (0,len(keys)-2) else self.NATIVE_ENTRY_KEY_INTERVAL
                        reason=wait(delay)
                        if reason:report(reason);return
        except OSError:
            report('transport_failed');return
        # Sending the keys is not proof of entry. Only the original SD
        # TvSetupEnterName::Enter callback posts /entered. Do not repeat a
        # route when a slow firmware callback has not acknowledged it yet.
        report(wait(self.NATIVE_ENTRY_ACK_TIMEOUT) or 'entry_timeout')
    def _current(self):
        generation=getattr(self._work,'generation',self._generation)
        cancel=getattr(self._work,'cancel',None)
        return generation==self._generation and not self.done.is_set() and not (cancel and cancel.is_set())
    def _guard(self):
        if not self._current():raise Cancelled('Setup operation cancelled')
    def _cancel_work(self):
        self.connection_cancel.set();self.quick_cancel.set();self._generation+=1;self.busy=False
    def _defer_finish(self,delay):
        generation=self._generation;cancel=getattr(self._work,'cancel',self.connection_cancel)
        def finish_later():
            self._work.generation=generation;self._work.cancel=cancel
            if not AnyCancel(cancel,self.done).wait(delay) and self._current():self.finish()
        threading.Thread(target=finish_later,daemon=True).start()
    def update(self,phase,title,value='',editable=False,secret=False,_force=False):
        with self.lock:
            if not _force and not self._current():return False
            self.inputs.clear()
            self.phase,self.title,self.value,self.editable,self.secret=phase,title,value,editable,secret;self.revision+=1
            status={'active':not self.done.is_set(),'phase':phase,'editable':editable,'password':secret}
            tmp=self.root/'first-run-input.tmp';tmp.write_text(json.dumps(status));tmp.chmod(0o644);tmp.replace(self.root/'first-run-input.json')
    def state(self,consume=True):
        with self.lock:
            # Text injected by the host keyboard is delivered once to the real
            # SiTextField. It is not written to disk or to the access log.
            queued=self.inputs[:] if consume else []
            if consume:self.inputs.clear()
            return {'revision':self.revision,'phase':self.phase,'title':self.title,'value':self.value if not self.secret else '', 'editable':self.editable,'password':self.secret,'inputs':queued}
    def background(self,func,*args):
        with self.lock:
            if self.busy or self.done.is_set() or not self._current():return
            if self.connection_cancel.is_set():self.connection_cancel=threading.Event()
            self.busy=True;generation=self._generation;cancel=self.connection_cancel
        def work():
            self._work.generation=generation;self._work.cancel=cancel
            try:func(*args)
            except Cancelled:pass
            except Exception as error:
                # Exception types help diagnose stale helpers or network errors;
                # messages can contain URLs or authentication data, so omit them.
                if self._current():
                    print('OPENTIVO_SETUP_ERROR phase='+self.phase+' error='+type(error).__name__,flush=True)
                    self.update('error','Connection Problem','Please go back and try again.')
            finally:
                with self.lock:
                    if generation==self._generation:self.busy=False
        threading.Thread(target=work,daemon=True).start()
    @staticmethod
    def internet_ok(*,deadline=None,cancel=None):
        from network_probe import probe_internet
        return probe_internet(fix_dns=getattr(os,'geteuid',lambda:1)()==0,deadline=deadline,cancel=cancel)[0]
    def test_internet(self):
        self._guard()
        self.update('internet','Testing Internet Connection','Connecting...')
        cancel=AnyCancel(getattr(self._work,'cancel',self.connection_cancel),self.done)
        deadline=time.monotonic()+45;attempt=0
        while self._current():
            if self.internet_ok(deadline=min(deadline,time.monotonic()+12),cancel=cancel):
                self._guard();self.update('server','Jellyfin Server Address','https://',True);return
            if cancel.is_set() or not self._current():return
            if time.monotonic()>=deadline:
                self.update('internet-error','Check Your Internet Connection','Press Continue to retry.');return
            attempt+=1;self.update('internet','Waiting for the Network','Still connecting... ('+str(attempt)+')')
            if cancel.wait(min(2,max(0,deadline-time.monotonic()))):return
    def json_request(self,path,method='GET',body=None,token=None,timeout=12,*,deadline=None,cancel=None,base_url=None):
        self._guard()
        headers={'Content-Type':'application/json','Accept':'application/json',
          'User-Agent':'MIPSdvr/'+__import__('app_identity').version(),
          'Authorization':__import__('app_identity').authorization(token,self.device_id)}
        stopped=AnyCancel(getattr(self._work,'cancel',self.connection_cancel),cancel,self.done)
        answer=request_json((self.server_url if base_url is None else base_url)+'/'+path,method,body,headers,
                            timeout=timeout,deadline=deadline,cancel=stopped)
        self._guard();return answer
    def submit(self,value):
        if not isinstance(value,str) or len(value)>1024:raise ValueError('Invalid input')
        with self.lock:phase=self.phase
        if self.busy:return
        if phase=='rename-provider':
            from debian_config import read_settings,managed_jellyfin_servers
            servers=managed_jellyfin_servers(read_settings(self.path))
            if not value.strip().isdigit() or not 1<=int(value)<=len(servers):return
            server=servers[int(value)-1];self.rename_section=server['section']
            self.update('rename-name','Name This Jellyfin Provider',server['name'],True)
        elif phase in ('provider-name','rename-name'):
            name=' '.join(value.split())[:48]
            if not name:
                self.update(phase,'Enter a Provider Name',self.default_provider_name(),True);return
            self.provider_name=name
            if phase=='rename-name':
                from debian_config import read_settings,save_settings
                c=read_settings(self.path);c.set(self.rename_section,'provider_name',name);save_settings(c,self.path)
                self.saved=True;self.update('ready','Provider Name Saved','Opening TiVo Central...')
                self._defer_finish(2)
            else:self.show_username()
        elif phase in ('internet-error','internet'):self.background(self.test_internet)
        elif phase=='server':
            v=value.strip().rstrip('/')
            # Pasting a full URL over the prefilled scheme must not produce
            # https://https://host and send retries to a host named "https".
            if v.startswith(('https://https://','https://http://','http://https://','http://http://')):
                v=v.split('://',1)[1]
            try:
                p=urlsplit(v);port=p.port
                valid=p.scheme in ('http','https') and p.hostname and p.username is None and p.password is None and not (p.query or p.fragment) and v.count('://')==1
            except ValueError:valid=False
            if not valid:
                self.update('server','Enter a Valid Jellyfin Server URL','https://',True);return
            self.connection_cancel=threading.Event()
            self.server_url=v;self.update('checking-server','Testing Jellyfin Connection','Connecting...');self.background(self.check_server)
        elif phase=='quick-error':self.update('username','Jellyfin Username','',True)
        elif phase=='quick-expired':self.background(self.start_quick_connect)
        elif phase=='username':
            self.username=value
            if value:self.update('password','Jellyfin Password','',True,True)
            elif self.quick_enabled:self.background(self.start_quick_connect)
            else:self.update('token','Jellyfin Access Token','',True,True)
        elif phase=='password':
            self.update('auth','Signing In to Jellyfin','Connecting...');self.background(self.authenticate,value)
        elif phase=='token':
            if not value or not all(c.isalnum() or c in '_-' for c in value):self.update('token','Enter a Valid Access Token','',True,True);return
            self.token=value;self.update('user-id','Jellyfin User ID','',True)
        elif phase=='user-id':
            try:self.user_id=uuid.UUID(value.strip()).hex
            except ValueError:self.update('user-id','Enter a Valid Jellyfin User ID','',True);return
            self.update('auth','Testing Jellyfin Connection','Connecting...');self.background(self.load_guide)
        elif phase=='ready':self.finish()
        elif phase=='error':self.back()
    def check_server(self):
        deadline=time.monotonic()+30;attempt=0;cancel=self.connection_cancel;original=self.server_url
        while True:
            if cancel.is_set() or self.done.is_set():return
            try:
                chosen=original
                try:info=self.json_request('System/Info/Public',timeout=5,deadline=deadline,cancel=cancel,base_url=original)
                except HTTPError:raise
                except Cancelled:return
                except OSError:
                    parts=urlsplit(original)
                    if parts.scheme!='https':raise
                    chosen=urlunsplit(('http',parts.netloc,parts.path,'',''))
                    info=self.json_request('System/Info/Public',timeout=5,deadline=deadline,cancel=cancel,base_url=chosen)
                if not info.get('Version'):raise ValueError()
                with self.lock:self._guard();self.server_url=chosen
                break
            except Cancelled:return
            except (HTTPError,ValueError):
                if cancel.is_set() or self.done.is_set():return
                # The address answered, but it is not a Jellyfin server.
                self.update('server','Cannot Connect to Jellyfin',self.server_url,True);return
            except OSError:
                if cancel.is_set() or self.done.is_set():return
                # Unreachable or timed out: often the network is still coming up.
                if time.monotonic()>deadline:
                    self.update('server','Cannot Connect to Jellyfin',self.server_url,True);return
                attempt+=1;self.update('checking-server','Waiting for the Network','Retrying Jellyfin... ('+str(attempt)+')')
                if cancel.wait(2):return
        if cancel.is_set() or self.done.is_set():return
        try:quick_enabled=self.json_request('QuickConnect/Enabled',timeout=5,deadline=deadline,cancel=cancel) is True
        except Cancelled:return
        except (OSError,ValueError):quick_enabled=False
        if cancel.is_set() or self.done.is_set():return
        with self.lock:
            self._guard();self.quick_enabled=quick_enabled
            self.update('provider-name','Name This Jellyfin Provider',self.default_provider_name(),True)
    def default_provider_name(self):
        from debian_config import read_settings,provider_name
        c=read_settings(self.path)
        for section in c.sections():
            if section.startswith('jellyfin') and c.get(section,'server',fallback='').rstrip('/')==self.server_url:
                return provider_name(c,section)
        if not self.add_server:return provider_name(c,'jellyfin')
        numbers=[int(s.partition('.')[2]) for s in c.sections() if s.startswith('jellyfin.') and s.partition('.')[2].isdigit()]
        return 'Jellyfin '+str(max(numbers+[1])+1)
    def begin_rename(self):
        from debian_config import read_settings,managed_jellyfin_servers
        servers=managed_jellyfin_servers(read_settings(self.path))
        if len(servers)==1:
            self.rename_section=servers[0]['section']
            self.update('rename-name','Name This Jellyfin Provider',servers[0]['name'],True)
        else:
            self.update('rename-provider','Provider Number (1-'+str(len(servers))+')','1',True)
    def show_username(self):
        self.update('username','Username (Blank = Quick Connect)' if self.quick_enabled else 'Jellyfin Username','',True)
    def accept_auth(self,answer):
        token=answer['AccessToken'];user_id=uuid.UUID(answer['User']['Id']).hex
        if not isinstance(token,str) or not token or not all(c.isalnum() or c in '_-' for c in token):raise ValueError()
        with self.lock:self._guard();self.token,self.user_id=token,user_id
    def start_quick_connect(self):
        with self.lock:
            self._guard();self.quick_cancel.set();cancel=threading.Event();self.quick_cancel=cancel
        deadline=time.monotonic()+15
        self.update('quick-start','Starting Quick Connect','Connecting...')
        try:
            try:answer=self.json_request('QuickConnect/Initiate','POST',{},deadline=deadline,cancel=cancel)
            except HTTPError as error:
                if error.code not in (404,405):raise
                answer=self.json_request('QuickConnect/Initiate',deadline=deadline,cancel=cancel)
            secret=answer['Secret'];code=answer['Code']
            if not isinstance(secret,str) or not secret or not isinstance(code,str) or len(code)!=6 or not code.isdigit():raise ValueError()
        except Exception:
            if not cancel.is_set():self.update('quick-error','Quick Connect Unavailable','Continue to use a password.')
            return
        if cancel.is_set():return
        self.update('quick-wait','Quick Connect: '+code,'Approve in Jellyfin > Quick Connect')
        threading.Thread(target=self.poll_quick_connect,args=(secret,cancel,self._generation),daemon=True).start()
    def poll_quick_connect(self,secret,cancel,generation=None):
        if generation is not None:
            self._work.generation=generation;self._work.cancel=cancel
        deadline=time.monotonic()+self.QUICK_LIFETIME
        while not cancel.wait(self.QUICK_POLL_INTERVAL):
            if time.monotonic()>=deadline:
                self.update('quick-expired','Quick Connect Code Expired','Continue for a new code.');return
            try:
                state=self.json_request('QuickConnect/Connect?secret='+quote(secret,safe=''),deadline=deadline,cancel=cancel)
                if not state.get('Authenticated'):continue
                answer=self.json_request('Users/AuthenticateWithQuickConnect','POST',{'Secret':secret},deadline=deadline,cancel=cancel)
                with self.lock:
                    if cancel.is_set() or not self._current():return
                    self.busy=True
                try:
                    self.accept_auth(answer);self.load_guide()
                finally:
                    with self.lock:
                        if generation is None or generation==self._generation:self.busy=False
                return
            except HTTPError as error:
                if cancel.is_set():return
                if error.code==404:self.update('quick-expired','Quick Connect Code Expired','Continue for a new code.')
                else:self.update('quick-error','Quick Connect Unavailable','Continue to use a password.')
                return
            except (OSError,ValueError,KeyError):
                if not cancel.is_set():self.update('quick-error','Quick Connect Failed','Continue to use a password.')
                return
    def authenticate(self,password):
        try:
            answer=self.json_request('Users/AuthenticateByName','POST',{'Username':self.username,'Pw':password})
            self.accept_auth(answer)
        except Cancelled:return
        except Exception:self.update('password','Sign In Failed - Try Your Password','',True,True);return
        finally:password=None
        self.load_guide()
    def load_guide(self):
        self._guard();deadline=time.monotonic()+60
        self.update('guide','Loading Channels and TV Guide','Please wait...')
        try:
            user=self.json_request('Users/'+self.user_id,token=self.token,deadline=deadline)
            if user.get('Policy',{}).get('IsDisabled'):raise ValueError()
            if not self.add_server and not user.get('Policy',{}).get('EnableLiveTvAccess',False):
                self.update('username','Enable Live TV Access for This User',self.username,True);return
            count=0
            # Bounded pages; do not scan a large movie/series library at boot.
            for start in range(0,10000,200):
                page=self.json_request('LiveTv/Channels?userId='+self.user_id+'&startIndex='+str(start)+'&limit=200',token=self.token,deadline=deadline)
                items=page.get('Items',[]);count+=len(items)
                if not items or count>=page.get('TotalRecordCount',count):break
            if count:self.json_request('LiveTv/Programs?userId='+self.user_id+'&isAiring=true&limit=1',token=self.token,deadline=deadline)
            with self.lock:
                self._guard();self.save_extra() if self.add_server else self.save();self.saved=True
                self.update('ready','Server Added' if self.add_server else 'Setup Complete',str(count)+' channels. Opening TiVo Central...')
                self._defer_finish(3)
        except Cancelled:return
        except Exception:self.update('username','Could Not Load Jellyfin - Try Again',self.username,True);return
    def save(self):
        c=configparser.ConfigParser(interpolation=None);c.read(self.path)
        for section in ('startup','jellyfin','audio','remote'):
            if not c.has_section(section):c.add_section(section)
        c['startup'].update(autoboot='true',fullscreen='true');c['jellyfin'].update(server=self.server_url,access_token=self.token,user_id=self.user_id,metadata_mode='api',provider_name=self.provider_name or self.default_provider_name())
        # SSH stays off until the owner turns it on; keep an earlier choice.
        if not c.has_option('remote','ssh'):c['remote']['ssh']='false'
        self.path.parent.mkdir(parents=True,exist_ok=True);tmp=self.path.with_name(self.path.name+'.first-run.tmp')
        fd=os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600)
        with os.fdopen(fd,'w') as f:c.write(f)
        if self.user:
            import pwd
            a=pwd.getpwnam(self.user);os.chown(tmp,a.pw_uid,a.pw_gid)
        os.replace(tmp,self.path);self.path.chmod(0o600)
    def save_extra(self):
        """Store this server as the next [jellyfin.N] section (N >= 2)."""
        c=configparser.ConfigParser(interpolation=None);c.read(self.path,encoding='utf-8-sig')
        numbers=[int(x.split('.',1)[1]) for x in c.sections() if x.startswith('jellyfin.') and x.split('.',1)[1].isdigit()]
        for x in c.sections():
            if x.startswith('jellyfin') and c.get(x,'server',fallback='').rstrip('/')==self.server_url:
                section=x;break
        else:section='jellyfin.'+str(max(numbers+[1])+1);c.add_section(section)
        c[section].update(server=self.server_url,access_token=self.token,user_id=self.user_id,provider_name=self.provider_name or self.default_provider_name())
        tmp=self.path.with_name(self.path.name+'.add-server.tmp')
        fd=os.open(tmp,os.O_WRONLY|os.O_CREAT|os.O_TRUNC,0o600)
        with os.fdopen(fd,'w') as f:c.write(f)
        if self.user:
            import pwd
            a=pwd.getpwnam(self.user);os.chown(tmp,a.pw_uid,a.pw_gid)
        os.replace(tmp,self.path);self.path.chmod(0o600)
    def finish(self):
        with self.lock:
            if not self._current():return
            self._cancel_work();self.done.set();self.active.unlink(missing_ok=True)
            if self.add_server and self.saved:
                # Keep the original setup screen until its runtime restart.
                self.update('restart','Restarting OpenTiVo','Provider saved. Please wait...',_force=True)
            else:self.update('done','Opening TiVo Central','Please wait...',_force=True)
    def back(self):
        with self.lock:
            phase=self.phase
            self._cancel_work()
            if phase=='checking-server':
                self.update('server','Jellyfin Server Address',self.server_url or 'https://',True);return
            if self.rename_only:self.finish();return
            if phase.startswith('quick-'):
                self.show_username();return
            if self.add_server and phase=='server':
                self.finish();return   # cancel: nothing saved
            if phase in ('password','token','user-id','auth','guide','error','ready'):
                self.token='';self.user_id='';self.update('username','Jellyfin Username',self.username,True)
            else:self.update('server','Jellyfin Server Address',self.server_url or 'https://',True)
    def serve(self,port=11417,navigate=True):
        state=self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def send(self,body,content_type='application/json'):
                data=body.encode();self.send_response(200);self.send_header('Content-Type',content_type);self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)
            def do_GET(self):
                if self.path=='/status':
                    # Monitoring must never drain text intended for the native
                    # keyboard timer. Do not return typed values or secrets.
                    d=state.state(consume=False)
                    self.send(json.dumps({k:d[k] for k in ('revision','phase','title','editable')}));return
                d=state.state()
                if self.path=='/wire':
                    # Tab-delimited state; tabs/newlines in native fields are
                    # rejected on submission. Queued Unicode travels as JSON
                    # through /state for the host input adapter only.
                    inp=''.join(d.pop('inputs',[])).replace('\n','').replace('\r','').replace('\t','')
                    values=[str(d['revision']),d['phase'],d['title'],d['value'],'1' if d['editable'] else '0','1' if d['password'] else '0',inp]
                    self.send('\t'.join(v.replace('\t',' ').replace('\r',' ').replace('\n',' ') for v in values)+'\n','text/plain; charset=utf-8')
                else:self.send(json.dumps(d))
            def do_POST(self):
                try:
                    length=int(self.headers.get('Content-Length','0'))
                    if not 0<=length<=8192:raise ValueError()
                    raw=self.rfile.read(length)
                    if self.path=='/submit':state.submit(raw.decode('utf-8'))
                    elif self.path=='/entered':
                        (state.root/'first-run-rendered').touch(mode=0o644)
                        state.entered.set()
                        if not state.internet_started:
                            state.internet_started=True
                            if state.rename_only:state.begin_rename()
                            elif state.add_server:state.update('server','Add Jellyfin Server','https://',True)
                            else:state.background(state.test_internet)
                    elif self.path=='/back':state.back()
                    elif self.path=='/left':
                        # Add Jellyfin Server: the viewer left the entry screen.
                        if state.add_server and not state.saved:state.finish()
                    elif self.path=='/text':
                        text=raw.decode('utf-8')
                        with state.lock:
                            if (state.editable or text=='\x01') and len(state.inputs)<128:
                                if state.phase=='server' and text.startswith(('http://','https://')):state.inputs.append('\x02')
                                state.inputs.append(text[:1024])
                    else:raise ValueError()
                    self.send('{}')
                except (ValueError,UnicodeDecodeError):self.send_error(400,'Invalid setup input')
        server=ThreadingHTTPServer(('127.0.0.1',port),Handler)
        self.update('internet','Testing Internet Connection','Connecting...')
        threading.Thread(target=server.serve_forever,daemon=True).start()
        if navigate:threading.Thread(target=self.launch_native_entry,daemon=True).start()
        return server
