"""Private Sonarr, Radarr, Jackett and Transmission for the Torrents screens.

This root helper installs the projects' own builds (exact versions and
checksums below) under a separate account, reachable only from this device.
No indexer is included or chosen: the owner adds them. Finished titles go to
two folders that the Local Channels Jellyfin shares with My Shows.
"""
import grp
import hashlib
import json
import os
import pwd
import re
import secrets
import shutil
import socket
import socketserver
import struct
import subprocess
import tarfile
import threading
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import HTTPCookieProcessor,ProxyHandler,Request,build_opener
from xml.sax.saxutils import escape

ACCOUNT='opentivo-torrents'
STATE=Path('/var/lib/opentivo-torrents')
APPS=Path('/opt/opentivo-torrents')
PUBLIC=Path('/run/opentivo-torrents')
UNITS=Path('/etc/systemd/system')
TRANSMISSION=Path('/usr/bin/transmission-daemon')
MAX_ACTIVE=4
RESERVE=5<<30
PORTS=dict(radarr=17878,sonarr=18989,jackett=19117,transmission=19091)
BUILDS=dict(
    radarr=('7.0.3.10918','https://github.com/Radarr/Radarr/releases/download/v7.0.3.10918/Radarr.master.7.0.3.10918.linux-core-x64.tar.gz',
            '1737e72150ea991c8f224fcf529c419b7e6c567ba672cbf27a61f11c9a51fe8e','Radarr/Radarr'),
    sonarr=('4.0.20.3014','https://github.com/Sonarr/Sonarr/releases/download/v4.0.20.3014/Sonarr.main.4.0.20.3014.linux-x64.tar.gz',
            '1fc48544b5a3401b2fc3df8d0642c1e6a73a28e41a351169edd9cd8f54770db5','Sonarr/Sonarr'),
    jackett=('0.25.112','https://github.com/Jackett/Jackett/releases/download/v0.25.112/Jackett.Binaries.LinuxAMDx64.tar.gz',
             '1218f13707962e7e60d29a39748bb917c94185842786f06455f9858812acaf40','Jackett/jackett'))
PACKAGES=('transmission-daemon','libsqlite3-0','libicu76')
SERVICES=('transmission','jackett','radarr','sonarr')
KINDS=dict(radarr='movies',sonarr='shows')


class TorrentsError(Exception):
    pass


def atomic(path,text,mode=0o600,owner=None):
    path=Path(path);temporary=path.with_name('.'+path.name+'.'+secrets.token_hex(5))
    fd=os.open(temporary,os.O_WRONLY|os.O_CREAT|os.O_EXCL,mode)
    with os.fdopen(fd,'w',encoding='utf-8') as output:output.write(text);output.flush();os.fsync(output.fileno())
    os.chmod(temporary,mode)
    if owner:os.chown(temporary,*owner)
    os.replace(temporary,path)


def verified_download(url,digest,target,progress=None):
    """Only the exact reviewed file is ever unpacked."""
    request=Request(url,headers={'User-Agent':'MIPSdvr'});hasher=hashlib.sha256();done=0
    with build_opener().open(request,timeout=60) as response,open(target,'wb') as output:
        total=int(response.headers.get('Content-Length') or 0)
        while block:=response.read(1<<20):
            output.write(block);hasher.update(block);done+=len(block)
            if progress and total:progress(done/total)
    if hasher.hexdigest()!=digest:
        Path(target).unlink();raise TorrentsError('A downloaded file did not match its checksum.')


def unit(name,state=STATE,apps=APPS):
    command={'transmission':f'/usr/bin/transmission-daemon --foreground --config-dir {state}/transmission',
             'jackett':f'{apps}/jackett/Jackett/jackett --NoRestart --NoUpdates --DataFolder {state}/jackett',
             'radarr':f'{apps}/radarr/Radarr/Radarr -nobrowser -data={state}/radarr',
             'sonarr':f'{apps}/sonarr/Sonarr/Sonarr -nobrowser -data={state}/sonarr'}[name]
    return f'''[Unit]
Description=MIPSdvr Torrents: {name}
After=network-online.target
Wants=network-online.target
PartOf=opentivo-torrents.target
[Service]
Type=simple
User={ACCOUNT}
Group={ACCOUNT}
ExecStart={command}
Restart=on-failure
RestartSec=10
UMask=0022
Nice=10
IOSchedulingClass=idle
MemoryHigh=450M
Environment=DOTNET_gcServer=0 DOTNET_GCConserveMemory=7 DOTNET_CLI_TELEMETRY_OPTOUT=1
NoNewPrivileges=true
PrivateTmp=true
ProtectHome=true
ProtectSystem=strict
ReadWritePaths={state}
RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6 AF_NETLINK
[Install]
WantedBy=opentivo-torrents.target
'''


def target_unit():return '[Unit]\nDescription=MIPSdvr Torrents\nAfter=network-online.target\n[Install]\nWantedBy=multi-user.target\n'


def arr_config(name,key,bind='127.0.0.1'):
    rows=dict(BindAddress=bind,Port=PORTS[name],SslPort=PORTS[name]+20000,EnableSsl='False',LaunchBrowser='False',ApiKey=key,
              AuthenticationMethod='External',AuthenticationRequired='Enabled',Branch='master' if name=='radarr' else 'main',LogLevel='info',
              UpdateMechanism='External',UpdateAutomatically='False',AnalyticsEnabled='False',InstanceName=name.capitalize())
    return '<Config>\n'+''.join(f'  <{k}>{escape(str(v))}</{k}>\n' for k,v in rows.items())+'</Config>\n'


def jackett_config(key):
    return json.dumps(dict(Port=PORTS['jackett'],LocalBindAddress='127.0.0.1',AllowExternal=False,APIKey=key,AdminPassword=None,
        InstanceId=secrets.token_hex(32),BlackholeDir=None,UpdateDisabled=True,UpdatePrerelease=False,BasePathOverride=None,
        CacheEnabled=True,CacheTtl=2100,CacheMaxResultsPerIndexer=1000),indent=2)


def transmission_config(state,key):
    return json.dumps({'rpc-bind-address':'127.0.0.1','rpc-port':PORTS['transmission'],'rpc-authentication-required':True,'rpc-username':'mipsdvr',
        'rpc-password':key,'rpc-whitelist':'127.0.0.1','rpc-host-whitelist-enabled':True,'download-dir':f'{state}/downloads','incomplete-dir-enabled':False,
        'download-queue-enabled':True,'download-queue-size':MAX_ACTIVE,'peer-port':51413,'port-forwarding-enabled':False,'encryption':1,
        'ratio-limit-enabled':True,'ratio-limit':1.0,'idle-seeding-limit-enabled':True,'idle-seeding-limit':60,'peer-limit-global':120,
        'peer-limit-per-torrent':40,'cache-size-mb':8,'umask':'022','preallocation':1,'start-added-torrents':True},indent=2)


class Api:
    """One of the private services. Its key never leaves this device."""
    def __init__(self,name,key):self.name,self.key=name,key;self.opener=build_opener(ProxyHandler({}),HTTPCookieProcessor());self.session=''
    def call(self,path,method='GET',body=None,timeout=60,**query):
        base=f'http://127.0.0.1:{PORTS[self.name]}/';headers={'Accept':'application/json','Content-Type':'application/json'}
        if self.name in KINDS:base+='api/v3/';headers['X-Api-Key']=self.key
        elif self.name=='jackett':
            # Its settings pages hand out a session to this device first.
            if not self.session:
                try:self.opener.open(base+'UI/Login',timeout=timeout).close();self.session='open'
                except OSError:raise TorrentsError('Jackett is not answering.') from None
            base+='api/v2.0/';query['apikey']=self.key
        request=Request(base+path+('?'+urlencode(query,doseq=True) if query else ''),method=method,headers=headers,
                        data=None if body is None else json.dumps(body).encode())
        try:
            with self.opener.open(request,timeout=timeout) as response:
                data=response.read(64<<20);return json.loads(data) if data.strip() else {}
        except HTTPError as error:
            # Never the address or body: both can contain an indexer's login.
            raise TorrentsError(f'{self.name.capitalize()} did not accept the request ({error.code}).') from None
        except (OSError,ValueError):raise TorrentsError(f'{self.name.capitalize()} is not answering.') from None
    def rpc(self,method,**arguments):
        """Transmission."""
        import base64
        for _ in range(2):
            request=Request(f'http://127.0.0.1:{PORTS["transmission"]}/transmission/rpc',method='POST',data=json.dumps(dict(method=method,arguments=arguments)).encode(),
                headers={'X-Transmission-Session-Id':self.session,'Authorization':'Basic '+base64.b64encode(f'mipsdvr:{self.key}'.encode()).decode()})
            try:
                with self.opener.open(request,timeout=20) as response:result=json.loads(response.read(16<<20))
            except HTTPError as error:
                if error.code==409:self.session=error.headers.get('X-Transmission-Session-Id','');continue
                raise TorrentsError('The torrent client did not accept the request.') from None
            except (OSError,ValueError):raise TorrentsError('The torrent client is not answering.') from None
            if result.get('result')!='success':raise TorrentsError('The torrent client did not accept the request.')
            return result.get('arguments') or {}
        raise TorrentsError('The torrent client did not accept the request.')


def fields(schema,**values):
    """A Sonarr/Radarr settings form with these fields filled in."""
    result={key:value for key,value in schema.items() if key not in ('id','presets')};known={row['name'].lower():row for row in result['fields']}
    for name,value in values.items():
        if name.lower() in known:known[name.lower()]['value']=value
    return result


class Manager:
    def __init__(self,state=STATE,apps=APPS,public=PUBLIC,run=None,api=Api):
        self.state,self.apps,self.public=Path(state),Path(apps),Path(public);self.path=self.state/'settings.json';self.run=run or self._run;self.api=api
        self.lock=threading.RLock();self.worker=None;self.services={}
        try:self.values=json.loads(self.path.read_text())
        except (OSError,ValueError):self.values={}
        self.values.setdefault('keys',{});self.values.setdefault('installed',{});self.status=dict(phase='',message='',percent=0,busy=False)
        self.publish()

    def resume_catalog(self):
        from torrents_catalog import Catalog
        with self.lock:
            if not hasattr(self,'catalog'):self.catalog=Catalog(self)
            return self.catalog

    @staticmethod
    def _run(command,timeout=900,**options):
        result=subprocess.run(command,capture_output=True,text=True,timeout=timeout,env={**os.environ,'DEBIAN_FRONTEND':'noninteractive'},**options)
        if result.returncode:raise TorrentsError('Setup could not run '+Path(command[0]).name+'.')
        return result.stdout

    def save(self):atomic(self.path,json.dumps(self.values))
    def ready(self):
        """Saved versions alone cannot prove a complete installation."""
        if not self.values.get('configured'):return False
        try:
            if not TRANSMISSION.is_file() or not os.access(TRANSMISSION,os.X_OK):return False
            for name,(version,_,_,program) in BUILDS.items():
                executable=self.apps/name/program
                if self.values['installed'].get(name)!=version or not executable.is_file() or not os.access(executable,os.X_OK):return False
            return all((UNITS/f'opentivo-torrents-{name}.service').read_text()==unit(name,self.state,self.apps) for name in SERVICES) and (UNITS/'opentivo-torrents.target').read_text()==target_unit()
        except (OSError,UnicodeError):return False

    def reconcile_startup(self):
        """An enabled installation adopts new units and repairs missing files.

        Disabled installations retain their data without installing or starting
        engines. All service work stays off the control socket's main thread.
        """
        if self.values.get('enabled'):return self.install()
        self.publish('off','Torrents is off.');return self.status
    def key(self,name):
        if name not in self.values['keys']:self.values['keys'][name]=secrets.token_hex(16);self.save()
        return self.values['keys'][name]
    def service(self,name):
        with self.lock:
            if name not in self.services:self.services[name]=self.api(name,self.key(name))
            return self.services[name]

    def publish(self,phase=None,message='',percent=0,busy=False):
        if phase is not None:self.status=dict(phase=phase,message=message,percent=percent,busy=busy)
        self.public.mkdir(parents=True,exist_ok=True)
        atomic(self.public/'status.json',json.dumps(dict(self.status,ready=self.ready(),enabled=bool(self.values.get('enabled')))),0o644)

    # ---- installation ---------------------------------------------------
    def install(self):
        with self.lock:
            if self.worker and self.worker.is_alive():return self.status
            self.publish('queued','Preparing Torrents...',0,True)
            self.worker=threading.Thread(target=self._install,name='Torrents setup',daemon=True);self.worker.start();return self.status

    def _install(self):
        try:
            self._packages();self._account();self._programs();self._files()
            self.values['enabled']=True;self.save();self._start();self._configure();self.resume_catalog().share();self.publish('ready','Torrents is ready.',100)
        except TorrentsError as error:self.publish('error',str(error))
        except Exception as error:
            print('OPENTIVO_TORRENTS_SETUP_FAILED '+type(error).__name__,flush=True);self.publish('error','Torrents could not be set up. Check the connection and try again.')

    def _packages(self):
        self.publish('packages','Installing the torrent client...',3,True)
        missing=[name for name in PACKAGES if subprocess.run(['dpkg-query','-W','-f=${Status}',name],capture_output=True,text=True).stdout!='install ok installed']
        damaged=[] if 'transmission-daemon' in missing or TRANSMISSION.is_file() and os.access(TRANSMISSION,os.X_OK) else ['transmission-daemon']
        if missing or damaged:
            # Debian would start its own copy with its own settings.
            self.run(['apt-get','update'],timeout=600);self.run(['apt-get','install','-y','--no-install-recommends',*(['--reinstall'] if damaged else []),*missing,*damaged])
            if 'transmission-daemon' in missing+damaged:self.run(['systemctl','disable','--now','transmission-daemon.service'])

    def _account(self):
        try:pwd.getpwnam(ACCOUNT)
        except KeyError:self.run(['useradd','--system','--home-dir',str(self.state),'--shell','/usr/sbin/nologin','--user-group',ACCOUNT])
        owner=pwd.getpwnam(ACCOUNT).pw_uid,grp.getgrnam(ACCOUNT).gr_gid;self.state.mkdir(parents=True,exist_ok=True);self.state.chmod(0o711)
        # Settings can hold an indexer's login; only finished media is shared.
        for name,mode in (*((name,0o700) for name in SERVICES),('downloads',0o700),('media',0o755),('media/movies',0o755),('media/shows',0o755)):
            folder=self.state/name;folder.mkdir(exist_ok=True);folder.chmod(mode);os.chown(folder,*owner)

    def _programs(self):
        self.apps.mkdir(parents=True,exist_ok=True);self.apps.chmod(0o755)
        for number,(name,(version,url,digest,program)) in enumerate(BUILDS.items()):
            if self.values['installed'].get(name)==version and (self.apps/name/program).is_file():
                executable=self.apps/name/program;executable.chmod(executable.stat().st_mode|0o755)
                self.run(['chgrp','-R',ACCOUNT,str(self.apps/name)]);self.run(['chmod','-R','g+rX',str(self.apps/name)]);continue
            if shutil.disk_usage(self.state).free<RESERVE:raise TorrentsError('At least 5 GB of free space is needed.')
            show=lambda part:self.publish('download',f'Downloading {name.capitalize()}...',int(8+(number+part)*24),True)
            show(0);archive=self.apps/(name+'.tar.gz');pending=self.apps/(name+'.new');shutil.rmtree(pending,ignore_errors=True)
            try:
                verified_download(url,digest,archive,show)
                with tarfile.open(archive) as package:package.extractall(pending,filter='data')
                if not (pending/program).is_file():raise TorrentsError(f'{name.capitalize()} is incomplete.')
                (pending/program).chmod(0o755);self.run(['chgrp','-R',ACCOUNT,str(pending)]);self.run(['chmod','-R','g+rX',str(pending)]);subprocess.run(['systemctl','stop',f'opentivo-torrents-{name}.service'],capture_output=True)
                shutil.rmtree(self.apps/name,ignore_errors=True);pending.rename(self.apps/name)
            finally:archive.unlink(missing_ok=True);shutil.rmtree(pending,ignore_errors=True)
            self.values['installed'][name]=version;self.save()

    def _files(self):
        owner=pwd.getpwnam(ACCOUNT).pw_uid,grp.getgrnam(ACCOUNT).gr_gid
        for name,path,text in (('radarr','config.xml',lambda:arr_config('radarr',self.key('radarr'))),('sonarr','config.xml',lambda:arr_config('sonarr',self.key('sonarr'))),
                               ('jackett','ServerConfig.json',lambda:jackett_config(self.key('jackett'))),('transmission','settings.json',lambda:transmission_config(self.state,self.key('transmission')))):
            if not (self.state/name/path).exists():atomic(self.state/name/path,text(),0o600,owner)
        for name in SERVICES:atomic(UNITS/f'opentivo-torrents-{name}.service',unit(name,self.state,self.apps),0o644)
        atomic(UNITS/'opentivo-torrents.target',target_unit(),0o644);self.run(['systemctl','daemon-reload'])
        self.run(['systemctl','enable',*(f'opentivo-torrents-{name}.service' for name in SERVICES)])

    def _start(self):
        self.publish('starting','Starting Torrents...',82,True);self.run(['systemctl','enable','--now','opentivo-torrents.target'])
        self.run(['systemctl','start',*(f'opentivo-torrents-{name}.service' for name in SERVICES)])
        deadline=time.monotonic()+300
        for name in ('radarr','sonarr','jackett','transmission'):
            while True:
                try:
                    api=self.service(name)
                    if name=='transmission':api.rpc('session-get')
                    elif name=='jackett':api.call('indexers',configured='true')
                    else:api.call('system/status')
                    break
                except TorrentsError:
                    if time.monotonic()>deadline:raise TorrentsError(f'{name.capitalize()} did not start.') from None
                    time.sleep(2)

    def _configure(self):
        self.publish('configuring','Connecting the parts...',92,True)
        for name,kind in KINDS.items():
            api=self.service(name);root=str(self.state/'media'/kind)
            if not any(row['path'].rstrip('/')==root for row in api.call('rootfolder')):api.call('rootfolder','POST',dict(path=root))
            if not any(row['name']=='MIPSdvr' for row in api.call('downloadclient')):
                form=next(row for row in api.call('downloadclient/schema') if row['implementation']=='Transmission')
                body=fields(form,host='127.0.0.1',port=PORTS['transmission'],urlBase='/transmission/',username='mipsdvr',password=self.key('transmission'),
                            movieCategory=kind,tvCategory=kind)
                api.call('downloadclient','POST',dict(body,name='MIPSdvr',enable=True,priority=1,removeCompletedDownloads=True,removeFailedDownloads=True),forceSave='true')
            # Every download is somebody's own choice on the TV: no automatic
            # searches, feeds, upgrades or renamed releases.
            naming=api.call('config/naming')
            naming['renameMovies' if name=='radarr' else 'renameEpisodes']=True;api.call(f'config/naming/{naming["id"]}','PUT',naming)
            media=api.call('config/mediamanagement');media.update(copyUsingHardlinks=True,downloadPropersAndRepacks='doNotUpgrade',setPermissionsLinux=False)
            api.call(f'config/mediamanagement/{media["id"]}','PUT',media)
        self.values['configured']=True;self.save()

    def enable(self,on):
        with self.lock:
            if on:return self.install()
            if self.worker and self.worker.is_alive():raise TorrentsError('Wait for setup to finish before turning Torrents off.')
            self.values['enabled']=False;self.save();self.run(['systemctl','disable','--now','opentivo-torrents.target'])
            self.run(['systemctl','stop',*(f'opentivo-torrents-{name}.service' for name in SERVICES)]);self.publish('off','Torrents is off.');return self.status

    # ---- indexers ---------------------------------------------------------
    def indexers(self,configured=True):
        rows=self.service('jackett').call('indexers',configured=str(configured).lower())
        return [dict(id=row['id'],name=row['name'],type=row.get('type'),site=row.get('site_link'),error=bool(row.get('last_error'))) for row in rows]

    def add_indexer(self,identity,values=None):
        """Configure one of Jackett's own definitions with the owner's answers."""
        if not re.fullmatch(r'[A-Za-z0-9_.-]{1,80}',str(identity)):raise TorrentsError('Choose an indexer from the list.')
        api=self.service('jackett');form=api.call(f'indexers/{identity}/config')
        for row in form:
            if values and row.get('id') in values:row['value']=values[row['id']]
        api.call(f'indexers/{identity}/config','POST',form,timeout=90);self.clear_searches();return self.indexers()

    def indexer_form(self,identity):
        if not re.fullmatch(r'[A-Za-z0-9_.-]{1,80}',str(identity)):raise TorrentsError('Choose an indexer from the list.')
        return [dict(id=row['id'],name=row.get('name'),type=row.get('type')) for row in self.service('jackett').call(f'indexers/{identity}/config')
                if row.get('type') in ('inputstring','password')]

    def remove_indexer(self,identity):
        if not re.fullmatch(r'[A-Za-z0-9_.-]{1,80}',str(identity)):raise TorrentsError('Choose an indexer from the list.')
        self.service('jackett').call(f'indexers/{identity}','DELETE');self.clear_searches();return self.indexers()

    def clear_searches(self):
        if hasattr(self,'catalog'):
            with self.catalog.lock:self.catalog.search_cache.clear();self.catalog.found.clear()

    def preferences(self):
        return dict(download_kib=int(self.values.get('download_kib',0)),
                    movie_profile=self.values.get('movie_profile'),show_profile=self.values.get('show_profile'))

    def profiles(self):
        return {kind:[dict(id=row['id'],name=row['name']) for row in self.service(app).call('qualityprofile')]
                for app,kind in (('radarr','movies'),('sonarr','shows'))}

    def set_preferences(self,**values):
        if set(values)-{'download_kib','movie_profile','show_profile'}:raise TorrentsError('Unknown Torrents setting.')
        for key,value in values.items():
            if type(value) is not int:raise TorrentsError('Choose a value from the list.')
            if key=='download_kib':
                if not 0<=value<=1000000:raise TorrentsError('Choose a download speed from the list.')
            elif value not in [row['id'] for row in self.profiles()['movies' if key=='movie_profile' else 'shows']]:
                raise TorrentsError('Choose an available quality profile.')
        if 'download_kib' in values:
            limit=values['download_kib'];self.service('transmission').rpc('session-set',**{'speed-limit-down-enabled':bool(limit),'speed-limit-down':max(1,limit)})
        self.values.update(values);self.save();return self.preferences()

    def dispatch(self,request):
        action=request.get('action')
        if action=='status':return dict(self.status,ready=self.ready(),enabled=bool(self.values.get('enabled')))
        if action=='enable':return self.enable(request.get('on') is True)
        if not self.ready() or not self.values.get('enabled'):raise TorrentsError('Turn on Torrents in Settings first.')
        if action=='indexers':return self.indexers(request.get('configured') is not False)
        if action=='indexer_form':return self.indexer_form(request.get('id'))
        if action=='add_indexer':return self.add_indexer(request.get('id'),request.get('values'))
        if action=='remove_indexer':return self.remove_indexer(request.get('id'))
        if action=='preferences':return self.preferences()
        if action=='profiles':return self.profiles()
        if action=='set_preferences':return self.set_preferences(**{k:v for k,v in request.items() if k!='action'})
        self.resume_catalog()
        if action in ('search','releases','download','progress','finished','cancel','remove','pause','resume'):
            return getattr(self.catalog,action)(**{key:value for key,value in request.items() if key!='action'})
        raise TorrentsError('Unknown Torrents action.')


def main():
    if os.geteuid():raise SystemExit('Run the installed Torrents helper as root')
    from linux_host import runtime_account
    account=runtime_account();STATE.mkdir(parents=True,exist_ok=True);STATE.chmod(0o711);PUBLIC.mkdir(parents=True,exist_ok=True)
    os.chown(PUBLIC,0,account.pw_gid);PUBLIC.chmod(0o750);manager=Manager();path=PUBLIC/'control.sock';path.unlink(missing_ok=True)
    manager.reconcile_startup()
    class Handler(socketserver.StreamRequestHandler):
        def handle(self):
            try:
                self.connection.settimeout(5);_,uid,_=struct.unpack('3i',self.connection.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
                if uid not in (0,account.pw_uid):return
                line=self.rfile.readline(65537);request=json.loads(line) if len(line)<=65536 else None
                if not isinstance(request,dict):raise TorrentsError('Invalid Torrents request.')
                self.connection.settimeout(None);answer=dict(ok=True,result=manager.dispatch(request))
            except TorrentsError as error:answer=dict(ok=False,error=str(error))
            except Exception as error:
                print('OPENTIVO_TORRENTS_ERROR '+type(error).__name__,flush=True);answer=dict(ok=False,error='Torrents could not do that.')
            try:self.wfile.write(json.dumps(answer,ensure_ascii=False).encode()+b'\n')
            except OSError:pass
    with socketserver.ThreadingUnixStreamServer(str(path),Handler) as server:
        server.daemon_threads=True;os.chown(path,0,account.pw_gid);path.chmod(0o660)
        from companion_lifetime import watch_release
        lifetime=watch_release(server)
        try:server.serve_forever(poll_interval=.5)
        finally:lifetime.set()


if __name__=='__main__':main()
