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
    def __init__(self,config_path,data_root,user=None,add_server=False,rename_only=False,server_type='jellyfin'):
        # add_server: Settings > MIPSdvr > Add Jellyfin Server. Saves another
        # [jellyfin.N] section (any number); the primary server is untouched.
        self.add_server=add_server
        self.rename_only=rename_only;self.provider_name='';self.rename_section=None
        self.path=Path(config_path);self.root=Path(data_root);self.user=user
        self.server_type=server_type
        self.require_server_type()
        self.created=time.time();self.lock=threading.RLock();self.revision=0;self.phase='internet';self.title='Testing Internet Connection';self.value='Connecting...';self.editable=False;self.secret=False
        self.server_url='';self.username='';self.token='';self.user_id='';self.inputs=[];self.done=threading.Event();self.busy=False;self.internet_started=False
        self.saved=False
        self.local_name='';self.local_kind='streams';self.local_message='';self.local_finished=False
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
            status={'active':not self.done.is_set(),'phase':phase,'editable':editable,'password':secret,
                    'native_list':self.screen_kind()=='list','revision':self.revision,'revision_guard':True,
                    'source_selection':not self.add_server and not self.rename_only}
            tmp=self.root/'first-run-input.tmp';tmp.write_text(json.dumps(status));tmp.chmod(0o644);tmp.replace(self.root/'first-run-input.json')
    def state(self,consume=True):
        with self.lock:
            # Text injected by the host keyboard is delivered once to the real
            # SiTextField. It is not written to disk or to the access log.
            queued=self.inputs[:] if consume else []
            if consume:self.inputs.clear()
            return {'revision':self.revision,'phase':self.phase,'title':self.title,'value':self.value if not self.secret else '', 'editable':self.editable,'password':self.secret,'inputs':queued}
    def screen_kind(self):
        return 'list' if self.phase in ('source-choice','server-type','local-install','local-error','local-menu','local-check') else 'input'
    def other_servers(self):
        from debian_config import read_settings,other_servers_enabled
        return other_servers_enabled(read_settings(self.path))
    def require_server_type(self):
        kind=getattr(self,'server_type','jellyfin')
        if kind not in ('jellyfin','emby','plex') or kind!='jellyfin' and not self.other_servers():
            raise ValueError('This media server is not enabled')
    def server_label(self):
        return {'jellyfin':'Jellyfin','emby':'Emby','plex':'Plex'}[getattr(self,'server_type','jellyfin')]
    def pick_server_type(self):
        if self.other_servers():self.update('server-type','Choose a Media Server')
        else:self.choose_server_type('jellyfin')
    def choose_server_type(self,kind):
        self.server_type=kind;self.require_server_type()
        self.server_url='';self.token='';self.user_id='';self.username='';self.quick_enabled=False
        self.background(self.test_internet)
    def source_choice(self):
        self.local_finished=False
        self.update('source-choice','Choose Your TV and Media Sources')
    def list_choices(self):
        if self.phase=='source-choice':
            return [('Add Media Server Now' if self.other_servers() else 'Add Jellyfin Now',self.pick_server_type),
                    ('Add Local Channels',lambda:self.background(self.install_local))]
        if self.phase=='server-type':
            if not self.other_servers():return [('Add Jellyfin Now',lambda:self.choose_server_type('jellyfin')),('Back',self.back)]
            return [(label,lambda kind=kind:self.choose_server_type(kind)) for kind,label in
                    (('jellyfin','Jellyfin'),('emby','Emby'),('plex','Plex'))]+[('Back',self.back)]
        if self.phase=='local-install':
            return [(self.value or 'Preparing Local Channels...',None),('Back',self.back)]
        if self.phase=='local-check':
            return [('Checking Local Channels...',None),('Back',self.back)]
        if self.phase=='local-error':
            return [('Local Channels could not finish. Check the connection.',None),
                    ('Try Again',lambda:self.background(self.install_local)),('Back',self.back)]
        if self.phase=='local-menu':
            return [(self.local_message,None),('Add Playlist or Stream',lambda:self.begin_local_source('streams')),
                    ('Add EPG Source',lambda:self.begin_local_source('epg')),
                    ('Finish Setup',lambda:self.background(self.finish_local)),('Back',self.back)]
        return []
    def list_wire(self):
        with self.lock:
            def clean(value):return ' '.join(str(value).split())[:120]
            return (str(self.revision)+'\twifi\t'+clean(self.title)+'\n'+
                    ''.join('0\t'+clean(text)+'\n' for text,_ in self.list_choices()))
    def list_action(self,body):
        fields=body.split('\t')
        if len(fields)!=4:raise ValueError('Invalid setup choice')
        mode,revision,index=map(int,fields[:3]);action=fields[3]
        with self.lock:
            # Original list Exit posts its old revision while moving into the
            # keyboard. Never interpret that delayed exit as a new Back.
            if mode!=2 or revision!=self.revision or self.screen_kind()!='list':return 'stay'
            if action=='back':self.back();return 'stay'
            rows=self.list_choices()
            if action=='select' and 0<=index<len(rows) and rows[index][1] is not None:
                rows[index][1]()
            return 'stay'
    def install_local(self):
        from local_channels import status,request_install
        self._guard();self.update('local-install','Setting Up Local Channels','Preparing Local Channels...')
        try:
            value=status()
            if not value.get('busy') and not (value.get('installed') and value.get('phase')=='ready'):
                request_install()
            self.wait_local()
            self.show_local()
        except Cancelled:raise
        except (OSError,ValueError,RuntimeError):
            self.update('local-error','Local Channels Setup Problem')
    def wait_local(self,timeout=1800):
        from local_channels import status
        deadline=time.monotonic()+timeout
        cancel=AnyCancel(getattr(self._work,'cancel',self.connection_cancel),self.done)
        while self._current():
            value=status()
            if value.get('installed') and value.get('phase')=='ready' and not value.get('busy'):return value
            if value.get('phase') in ('error','unavailable') or time.monotonic()>=deadline:
                raise ValueError('Local Channels is not ready')
            if self.phase=='local-install':
                percent=max(0,min(100,int(value.get('percent') or 0)))
                self.update('local-install','Setting Up Local Channels',f'Preparing Local Channels... {percent}%')
            if cancel.wait(.5):raise Cancelled('Setup operation cancelled')
        self._guard()
    def show_local(self,message=''):
        from local_channels import list_streams,list_epg
        self._guard();streams=list_streams();epg=list_epg()
        self.local_message=message or f'{len(streams)} stream sources, {len(epg)} EPG sources'
        self.update('local-menu','Local Channels')
    def begin_local_source(self,kind):
        self.local_kind=kind;self.local_name=''
        self.update('local-name','Name This EPG Source' if kind=='epg' else 'Name This Playlist or Stream','',True)
    def save_local_source(self,url):
        from local_channels import save_stream,save_epg
        self._guard();self.update('local-check','Saving Local Channel Source')
        try:
            (save_epg if self.local_kind=='epg' else save_stream)(self.local_name,url)
            self.wait_local();self.show_local('Source saved. Add another or finish setup.')
        except Cancelled:raise
        except (OSError,ValueError,RuntimeError):self.update('local-error','Local Channels Setup Problem')
    def finish_local(self):
        from debian_config import read_settings,save_settings,jellyfin_servers
        from local_channels import list_streams
        self._guard();self.update('local-check','Checking Local Channels')
        try:
            self.wait_local()
            if not list_streams():
                self.show_local('Add at least one playlist or stream before finishing.');return
            config=read_settings(self.path)
            local=next((row for row in jellyfin_servers(config) if row['section']=='jellyfin.local' and
                        row['internal_provider']=='local_channels'),None)
            if local is None:raise ValueError('Local provider is not ready')
            from jellyfin_catalog import Jellyfin
            client=Jellyfin(local['url'],local['token'],local['user_id'])
            channels=client.get('LiveTv/Channels',userId=client.user_id,limit=1,_timeout=10)
            self._guard()
            if not channels.get('Items'):
                self.show_local('No channels found yet. Check the playlist or stream source.');return
            if not config.has_section('startup'):config.add_section('startup')
            config['startup'].update(autoboot='true',fullscreen='true')
            if not config.has_section('remote'):config.add_section('remote')
            if not config.has_option('remote','ssh'):config['remote']['ssh']='false'
            self._guard();save_settings(config,self.path);self.saved=True;self.local_finished=True
            self.update('ready','Setup Complete','Local Channels is ready. Opening TiVo Central...')
            self._defer_finish(2)
        except Cancelled:raise
        except (OSError,ValueError,RuntimeError):self.update('local-error','Local Channels Setup Problem')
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
                self._guard();self.update('server',self.server_label()+' Server Address','https://',True);return
            if cancel.is_set() or not self._current():return
            if time.monotonic()>=deadline:
                self.update('internet-error','Check Your Internet Connection','Press Continue to retry.');return
            attempt+=1;self.update('internet','Waiting for the Network','Still connecting... ('+str(attempt)+')')
            if cancel.wait(min(2,max(0,deadline-time.monotonic()))):return
    def json_request(self,path,method='GET',body=None,token=None,timeout=12,*,deadline=None,cancel=None,base_url=None):
        self._guard()
        self.require_server_type()
        headers={'Content-Type':'application/json','Accept':'application/json',
          'User-Agent':'MIPSdvr/'+__import__('app_identity').version(),
          'Authorization':__import__('app_identity').authorization(token,self.device_id)}
        if self.server_type=='emby':
            headers['X-Emby-Authorization']=headers.pop('Authorization').replace('MediaBrowser ','Emby ',1)
            if token:headers['X-Emby-Token']=token
        stopped=AnyCancel(getattr(self._work,'cancel',self.connection_cancel),cancel,self.done)
        answer=request_json((self.server_url if base_url is None else base_url)+'/'+path,method,body,headers,
                            timeout=timeout,deadline=deadline,cancel=stopped)
        self._guard();return answer
    def submit(self,value):
        with self.lock:phase=self.phase
        if not isinstance(value,str) or len(value)>(4096 if phase=='local-url' else 1024):raise ValueError('Invalid input')
        if self.busy:return
        if phase=='local-name':
            self.local_name=' '.join(value.split())[:80]
            if not self.local_name:return
            self.update('local-url','EPG XMLTV Address' if self.local_kind=='epg' else 'Playlist or Stream Address','https://',True)
        elif phase=='local-url':
            self.background(self.save_local_source,value.strip())
        elif phase=='rename-provider':
            from debian_config import read_settings,managed_jellyfin_servers
            servers=managed_jellyfin_servers(read_settings(self.path))
            if not value.strip().isdigit() or not 1<=int(value)<=len(servers):return
            server=servers[int(value)-1];self.rename_section=server['section']
            self.update('rename-name','Name This Media Provider' if self.other_servers() else 'Name This Jellyfin Provider',server['name'],True)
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
                self.update('server','Enter a Valid '+self.server_label()+' Server URL','https://',True);return
            self.connection_cancel=threading.Event()
            from media_servers import server_base_url
            self.require_server_type();self.server_url=server_base_url(self.server_type,v)
            if self.server_type=='plex':
                self.update('provider-name','Name This Plex Provider',self.default_provider_name(),True)
            else:
                self.update('checking-server','Testing '+self.server_label()+' Connection','Connecting...');self.background(self.check_server)
        elif phase=='quick-error':self.update('username',self.server_label()+' Username','',True)
        elif phase=='quick-expired':self.background(self.start_quick_connect)
        elif phase=='username':
            self.username=value
            if value:self.update('password',self.server_label()+' Password','',True,True)
            elif self.quick_enabled:self.background(self.start_quick_connect)
            else:self.update('token',self.server_label()+' Access Token','',True,True)
        elif phase=='password':
            self.update('auth','Signing In to '+self.server_label(),'Connecting...');self.background(self.authenticate,value)
        elif phase=='token':
            if not value or not all(c.isalnum() or c in '_-' for c in value):self.update('token','Enter a Valid Access Token','',True,True);return
            self.token=value
            if self.server_type=='plex':
                self.update('auth','Testing Plex Connection','Connecting...');self.background(self.authenticate_plex)
            else:self.update('user-id',self.server_label()+' User ID','',True)
        elif phase=='user-id':
            try:
                raw=value.strip()
                if self.server_type=='emby':
                    if not re.fullmatch(r'[A-Za-z0-9_-]{1,128}',raw):raise ValueError()
                    self.user_id=raw
                else:self.user_id=uuid.UUID(raw).hex
            except ValueError:self.update('user-id','Enter a Valid '+self.server_label()+' User ID','',True);return
            self.update('auth','Testing '+self.server_label()+' Connection','Connecting...');self.background(self.load_guide)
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
                self.update('server','Cannot Connect to '+self.server_label(),self.server_url,True);return
            except OSError:
                if cancel.is_set() or self.done.is_set():return
                # Unreachable or timed out: often the network is still coming up.
                if time.monotonic()>deadline:
                    self.update('server','Cannot Connect to '+self.server_label(),self.server_url,True);return
                attempt+=1;self.update('checking-server','Waiting for the Network','Retrying '+self.server_label()+'... ('+str(attempt)+')')
                if cancel.wait(2):return
        if cancel.is_set() or self.done.is_set():return
        try:quick_enabled=self.server_type=='jellyfin' and self.json_request('QuickConnect/Enabled',timeout=5,deadline=deadline,cancel=cancel) is True
        except Cancelled:return
        except (OSError,ValueError):quick_enabled=False
        if cancel.is_set() or self.done.is_set():return
        with self.lock:
            self._guard();self.quick_enabled=quick_enabled
            self.update('provider-name','Name This '+self.server_label()+' Provider',self.default_provider_name(),True)
    def default_provider_name(self):
        from debian_config import read_settings,provider_name
        c=read_settings(self.path)
        for section in c.sections():
            if section.startswith('jellyfin') and c.get(section,'server',fallback='').rstrip('/')==self.server_url:
                return provider_name(c,section)
        if not self.add_server:return provider_name(c,'jellyfin') if self.server_type=='jellyfin' else self.server_label()
        numbers=[int(s.partition('.')[2]) for s in c.sections() if s.startswith('jellyfin.') and s.partition('.')[2].isdigit()]
        return self.server_label()+' '+str(max(numbers+[1])+1)
    def begin_rename(self):
        from debian_config import read_settings,managed_jellyfin_servers
        servers=managed_jellyfin_servers(read_settings(self.path))
        if not servers:
            self.update('ready','No Providers to Rename','Add a server first.');self._defer_finish(2)
        elif len(servers)==1:
            self.rename_section=servers[0]['section']
            self.update('rename-name','Name This Media Provider' if self.other_servers() else 'Name This Jellyfin Provider',servers[0]['name'],True)
        else:
            self.update('rename-provider','Provider Number (1-'+str(len(servers))+')','1',True)
    def show_username(self):
        if self.server_type=='plex':self.update('token','Plex Access Token','',True,True)
        else:self.update('username','Username (Blank = Quick Connect)' if self.quick_enabled else self.server_label()+' Username','',True)
    def accept_auth(self,answer):
        token=answer['AccessToken'];raw=answer['User']['Id']
        if self.server_type=='emby':
            if not isinstance(raw,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}',raw):raise ValueError()
            user_id=raw
        else:user_id=uuid.UUID(raw).hex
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
    def authenticate_plex(self):
        try:
            self._guard();self.require_server_type()
            from plex_client import PlexClient
            client=PlexClient(self.server_url,self.token)
            identity=client.verify()
            with self.lock:self._guard();self.user_id=identity
            self.load_guide()
        except Cancelled:return
        except (OSError,ValueError,KeyError):self.update('token','Plex Sign In Failed - Try Your Token','',True,True)
    def load_guide(self):
        self._guard();deadline=time.monotonic()+60
        self.require_server_type()
        if self.server_type!='jellyfin':
            self.update('guide','Loading '+self.server_label()+' Libraries','Please wait...')
            try:
                from jellyfin_catalog import Jellyfin
                client=Jellyfin(self.server_url,self.token,self.user_id,server_type=self.server_type)
                user=client.get('Users/'+self.user_id,_timeout=20)
                if user.get('Policy',{}).get('IsDisabled'):raise ValueError()
                libraries=client.get('Users/'+self.user_id+'/Views',_timeout=20).get('Items') or []
                with self.lock:
                    self._guard();self.require_server_type();self.save_extra() if self.add_server else self.save();self.saved=True
                    self.update('ready','Server Added' if self.add_server else 'Setup Complete',str(len(libraries))+' libraries. Opening TiVo Central...')
                    self._defer_finish(3)
            except Cancelled:return
            except (OSError,ValueError,KeyError):self.update('token' if self.server_type=='plex' else 'username','Could Not Load '+self.server_label()+' - Try Again','',True,self.server_type=='plex')
            return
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
        self.require_server_type()
        c=configparser.ConfigParser(interpolation=None);c.read(self.path)
        for section in ('startup','jellyfin','audio','remote'):
            if not c.has_section(section):c.add_section(section)
        c['startup'].update(autoboot='true',fullscreen='true');c['jellyfin'].update(server=self.server_url,access_token=self.token,user_id=self.user_id,metadata_mode='api',provider_name=self.provider_name or self.default_provider_name())
        c['jellyfin']['type']=getattr(self,'server_type','jellyfin')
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
        self.require_server_type();c=configparser.ConfigParser(interpolation=None);c.read(self.path,encoding='utf-8-sig')
        numbers=[int(x.split('.',1)[1]) for x in c.sections() if x.startswith('jellyfin.') and x.split('.',1)[1].isdigit()]
        for x in c.sections():
            if x.startswith('jellyfin') and c.get(x,'server',fallback='').rstrip('/')==self.server_url:
                section=x;break
        else:section='jellyfin.'+str(max(numbers+[1])+1);c.add_section(section)
        c[section].update(server=self.server_url,access_token=self.token,user_id=self.user_id,provider_name=self.provider_name or self.default_provider_name())
        c[section]['type']=self.server_type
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
            if not self.add_server and not self.rename_only:
                if phase=='ready' and self.local_finished:
                    self.local_finished=False;self.background(self.show_local);return
                if phase in ('local-name','local-url'):
                    if phase=='local-url':
                        self.update('local-name','Name This EPG Source' if self.local_kind=='epg' else 'Name This Playlist or Stream',self.local_name,True)
                    else:self.background(self.show_local)
                    return
                if phase in ('local-menu','local-install','local-error','local-check','source-choice','server-type','server','internet','internet-error'):
                    self.source_choice();return
            if phase=='checking-server':
                self.update('server',self.server_label()+' Server Address',self.server_url or 'https://',True);return
            if self.rename_only:self.finish();return
            if phase.startswith('quick-'):
                self.show_username();return
            if self.add_server and phase=='server':
                self.finish();return   # cancel: nothing saved
            if self.server_type=='plex' and phase in ('token','user-id','auth','guide','error','ready'):
                self.token='';self.user_id=''
                self.update('provider-name','Name This Plex Provider',self.provider_name or self.default_provider_name(),True);return
            if phase in ('password','token','user-id','auth','guide','error','ready'):
                self.token='';self.user_id='';self.update('username',self.server_label()+' Username',self.username,True)
            else:self.update('server',self.server_label()+' Server Address',self.server_url or 'https://',True)
    def serve(self,port=11417,navigate=True):
        state=self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def send(self,body,content_type='application/json'):
                data=body.encode();self.send_response(200);self.send_header('Content-Type',content_type);self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)
            def do_GET(self):
                if self.path=='/live/screen':self.send(state.screen_kind(),'text/plain');return
                if self.path=='/control/opente3/list-mode':self.send('wifi','text/plain');return
                if self.path=='/control/opente3/list-wire':self.send(state.list_wire(),'text/plain');return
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
                    if self.path=='/control/opente3/list-action':
                        self.send(state.list_action(raw.decode('utf-8')),'text/plain');return
                    if self.path in ('/submit','/text'):
                        revision=self.headers.get('X-OpenTiVo-Revision')
                        if revision is not None and revision!=str(state.revision):self.send('{}');return
                    if self.path=='/submit':state.submit(raw.decode('utf-8'))
                    elif self.path=='/entered':
                        (state.root/'first-run-rendered').touch(mode=0o644)
                        state.entered.set()
                        if not state.internet_started:
                            state.internet_started=True
                            if state.rename_only:state.begin_rename()
                            elif state.add_server:state.update('server','Add '+state.server_label()+' Server','https://',True)
                            else:state.source_choice()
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
        # The native list adapter already talks to this local port during USB
        # setup. Installed first-run has no Jellyfin media backend occupying it.
        lists=None
        try:
            if not self.add_server and not self.rename_only and port==11417:
                lists=ThreadingHTTPServer(('127.0.0.1',11408),Handler)
        except OSError:
            server.server_close();raise
        if self.add_server or self.rename_only:self.update('internet','Testing Internet Connection','Connecting...')
        else:self.source_choice()
        threading.Thread(target=server.serve_forever,daemon=True).start()
        if lists is not None:
            threading.Thread(target=lists.serve_forever,daemon=True).start()
            original_shutdown,original_close=server.shutdown,server.server_close
            def shutdown():
                lists.shutdown();original_shutdown()
            def close():
                lists.server_close();original_close()
            server.shutdown,server.server_close=shutdown,close
        if navigate:threading.Thread(target=self.launch_native_entry,daemon=True).start()
        return server
