"""Privileged, asynchronous Local Channels provisioning and source management.

Packages come through Debian's signed extrepo chain. The private engine binds
only loopback and has its own account/data, separate from any existing server.
The native UI only receives public progress plus its own editable source URLs.
"""
import configparser
from contextlib import closing
import copy
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import socketserver
import struct
import subprocess
import threading
import time
from urllib.error import HTTPError,URLError
from urllib.parse import urlencode,urlsplit,parse_qs
from urllib.request import Request,build_opener,HTTPRedirectHandler
import uuid

STATE=Path('/var/lib/opentivo-local-channels')
CACHE=Path('/var/cache/opentivo-local-channels')
PUBLIC=Path('/run/opentivo-local-channels')
DATA=Path('/var/lib/opente3')
ENGINE='opentivo-local-channels.service'
BASE='http://127.0.0.1:8097'
MAX_SOURCES=32
COUNTRY=Path('/etc/opentivo/country')


def startup_metadata():
    try:country=COUNTRY.read_text().strip()
    except OSError:country=''
    code={'United States':'US','Canada':'CA','United Kingdom':'GB','Australia':'AU'}.get(country,'')
    return dict(ServerName='Local Channels',UICulture='en-'+code if code else 'en-US',
                MetadataCountryCode=code,PreferredMetadataLanguage='en')


class LocalChannelsError(ValueError):pass


def atomic(path,value,mode=0o600):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    pending=path.with_name(path.name+'.'+secrets.token_hex(5)+'.new')
    try:
        with pending.open('x',encoding='utf-8') as stream:
            os.chmod(pending,mode);json.dump(value,stream,ensure_ascii=False)
            stream.write('\n');stream.flush();os.fsync(stream.fileno())
        os.replace(pending,path)
    finally:pending.unlink(missing_ok=True)


def read_json(path,default):
    try:return json.loads(Path(path).read_text())
    except (OSError,ValueError):return copy.deepcopy(default)


def source_values(name,url):
    name=' '.join(str(name or '').split())[:80]
    if not name:raise LocalChannelsError('Enter a name for this source.')
    url=str(url or '').strip()
    if len(url)>4096 or any(ord(c)<32 for c in url):raise LocalChannelsError('Enter a valid HTTP or HTTPS URL.')
    try:parsed=urlsplit(url);port=parsed.port
    except ValueError:raise LocalChannelsError('Enter a valid HTTP or HTTPS URL.') from None
    if parsed.scheme not in ('http','https') or not parsed.hostname or parsed.fragment:
        raise LocalChannelsError('Enter a valid HTTP or HTTPS URL.')
    return name,url


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):return None


class EngineApi:
    def __init__(self,token=None):self.token=token
    def call(self,path,method='GET',body=None,timeout=25,**query):
        from app_identity import authorization
        suffix=('?'+urlencode(query)) if query else ''
        data=json.dumps(body).encode() if body is not None else b'' if method=='POST' else None
        request=Request(BASE+'/'+path+suffix,data=data,method=method,
                        headers={'Content-Type':'application/json','Accept':'application/json',
                                 'Authorization':authorization(self.token,identity='opente3-local-channels')})
        try:
            with build_opener(NoRedirect()).open(request,timeout=timeout) as response:
                payload=response.read(8*1024*1024+1)
                if len(payload)>8*1024*1024:raise LocalChannelsError('The local service returned too much data.')
                return json.loads(payload) if payload else {}
        except HTTPError as error:
            # Retrying a removal after a helper/device restart is harmless.
            if method=='DELETE' and error.code==404:return {}
            raise LocalChannelsError('The Local Channels service did not accept the request.') from None
        except (OSError,ValueError):
            raise LocalChannelsError('The Local Channels service did not accept the request.') from None


class Manager:
    def __init__(self,state=STATE,public=PUBLIC,cache=CACHE,settings_path=None,runner=None,api_factory=EngineApi,start_worker=True):
        self.root,self.public,self.cache=Path(state),Path(public),Path(cache)
        self.root.mkdir(parents=True,exist_ok=True);self.public.mkdir(parents=True,exist_ok=True)
        self.path=self.root/'sources.json';self.settings_path=settings_path
        self.values=read_json(self.path,dict(schema=1,installed=False,streams=[],epg=[],pending_delete=[]))
        if not isinstance(self.values,dict) or self.values.get('schema')!=1:raise LocalChannelsError('Local Channels settings need attention.')
        self.lock=threading.RLock();self.changed=threading.Event();self.install_requested=False
        self.runner=runner or self._run;self.api_factory=api_factory;self.status_value={};self.worker=None
        self._publish('ready' if self.values.get('installed') else 'not-installed',False,
                      'Local Channels is ready.' if self.values.get('installed') else 'Local Channels support is not installed.')
        if start_worker:
            self.worker=threading.Thread(target=self._work,name='Local Channels configuration',daemon=True);self.worker.start()
            if self.values.get('installed') and (self.values.get('pending_delete') or
                    self.values.get('revision',0)>self.values.get('applied_revision',0)):
                self.changed.set()

    def _persist(self):atomic(self.path,self.values)

    def _publish(self,phase,busy,message,percent=0):
        with self.lock:
            self.status_value=dict(installed=bool(self.values.get('installed')),busy=busy,phase=phase,message=message,
                                   percent=percent,stream_count=len(self.values['streams']),epg_count=len(self.values['epg']))
            atomic(self.public/'status.json',self.status_value,0o644)

    def status(self):
        with self.lock:return copy.deepcopy(self.status_value)

    def request_install(self):
        update=read_json(Path('/run/opentivo-update/state.json'),{})
        if update.get('phase') in ('validating','copying','preparing','installing','finalizing','restarting'):
            raise LocalChannelsError('Please finish the software update before installing Local Channels.')
        with self.lock:
            self.install_requested=True;self.changed.set()
            self._publish('queued',True,'Preparing Local Channels support.',0)
            return self.status()

    def refresh(self):
        with self.lock:
            if not self.values.get('installed'):raise LocalChannelsError('Install Local Channels support first.')
            self.changed.set();self._publish('queued',True,'Refreshing Local Channels.',85)
            return self.status()

    def _update_active(self):
        return read_json(Path('/run/opentivo-update/state.json'),{}).get('phase') in (
            'validating','copying','preparing','installing','finalizing','restarting')

    def list(self,kind):
        if kind not in ('streams','epg'):raise LocalChannelsError('Unknown source list.')
        with self.lock:return [{key:value for key,value in row.items() if key!='backend_id'} for row in self.values[kind]]

    def save(self,kind,name,url,identifier=None,stream_kind='auto',channel_id=''):
        name,url=source_values(name,url)
        if kind not in ('streams','epg'):raise LocalChannelsError('Unknown source list.')
        if stream_kind not in ('auto','stream','playlist'):raise LocalChannelsError('Choose a stream or playlist source.')
        channel_id=' '.join(str(channel_id or '').split())[:120]
        if any(c in channel_id for c in ('"','<','>')):raise LocalChannelsError('Enter a valid channel identifier.')
        with self.lock:
            if not self.values.get('installed'):raise LocalChannelsError('Install Local Channels support first.')
            rows=self.values[kind];old=next((row for row in rows if row['id']==identifier),None)
            if identifier and old is None:raise LocalChannelsError('This source no longer exists.')
            if old is None and len(rows)>=MAX_SOURCES:raise LocalChannelsError('The source list is full.')
            row=dict(old or {},id=identifier or uuid.uuid4().hex,name=name,url=url)
            if kind=='streams':row.update(kind=stream_kind,channel_id=channel_id)
            if old is None:rows.append(row)
            else:rows[rows.index(old)]=row
            self.values['revision']=self.values.get('revision',0)+1
            self._persist();self.changed.set();self._publish('queued',True,'Applying Local Channels settings.',80)
            return {key:value for key,value in row.items() if key!='backend_id'}

    def remove(self,kind,identifier):
        if kind not in ('streams','epg'):raise LocalChannelsError('Unknown source list.')
        with self.lock:
            rows=self.values[kind];row=next((item for item in rows if item['id']==identifier),None)
            if row is None:raise LocalChannelsError('This source no longer exists.')
            if row.get('backend_id'):self.values['pending_delete'].append(dict(kind=kind,id=row['backend_id']))
            rows.remove(row);self.values['revision']=self.values.get('revision',0)+1
            self._persist();self.changed.set()
            self._publish('queued',True,'Applying Local Channels settings.',80);return True

    def _run(self,args,timeout=600,**kwargs):
        # Never expose package names/command lines or user URLs in native UI.
        log=self.root/'setup.log'
        with log.open('ab') as output:
            os.chmod(log,0o600)
            result=subprocess.run(args,stdin=subprocess.DEVNULL,stdout=output,stderr=subprocess.STDOUT,
                                  timeout=timeout,env={**os.environ,'DEBIAN_FRONTEND':'noninteractive','LC_ALL':'C'},**kwargs)
        if result.returncode:raise LocalChannelsError('Local Channels setup could not finish.')
        return result

    def _install_packages(self):
        if Path('/usr/bin/jellyfin').is_file():return
        self._publish('packages',True,'Installing Local Channels packages.',10)
        # extrepo obtains the repository/key from Debian-signed data rather
        # than running a fetched shell script or trusting an unsigned .deb.
        self.runner(['apt-get','update'],timeout=600)
        self.runner(['apt-get','install','-y','--no-install-recommends','extrepo','ca-certificates'],timeout=900)
        self.runner(['extrepo','enable','jellyfin'],timeout=120)
        self.runner(['apt-get','update'],timeout=600)
        # Suppress only a fresh package's generic default service. Never stop
        # or reconfigure an already installed server owned by the user.
        generic=Path('/etc/systemd/system/jellyfin.service')
        packaged=Path('/usr/lib/systemd/system/jellyfin.service')
        if generic.exists() or generic.is_symlink() or packaged.exists():
            raise LocalChannelsError('An existing local service needs attention before installation.')
        mask=Path('/run/systemd/system/jellyfin.service');created=False
        try:
            if mask.exists() or mask.is_symlink():raise LocalChannelsError('Local service setup is already in use.')
            mask.parent.mkdir(parents=True,exist_ok=True);mask.symlink_to('/dev/null');created=True
            self.runner(['systemctl','daemon-reload'],timeout=30)
            self.runner(['apt-get','install','-y','--no-install-recommends','jellyfin-server','jellyfin-web'],timeout=1200)
            self.runner(['systemctl','disable','jellyfin.service'],timeout=30)
        finally:
            if created and mask.is_symlink() and os.readlink(mask)=='/dev/null':mask.unlink()
            self.runner(['systemctl','daemon-reload'],timeout=30)

    def _configure_engine(self):
        import pwd
        from local_channels import engine_unit
        self._publish('service',True,'Configuring Local Channels.',45)
        # Do not run a first-time wizard against another application's port.
        with closing(socket.socket()) as probe:
            probe.settimeout(1);occupied=probe.connect_ex(('127.0.0.1',8097))==0
        if occupied:
            active=subprocess.run(['systemctl','is-active','--quiet',ENGINE],timeout=5).returncode==0
            if not active:raise LocalChannelsError('The local service port is already in use.')
        try:account=pwd.getpwnam('opentivo-local-channels')
        except KeyError:
            self.runner(['useradd','--system','--user-group','--home-dir',str(self.root),
                         '--no-create-home','--shell','/usr/sbin/nologin','opentivo-local-channels'],timeout=30)
            account=pwd.getpwnam('opentivo-local-channels')
        os.chown(self.root,0,account.pw_gid);os.chmod(self.root,0o750)
        for directory in (self.root/'server',self.root/'config',self.root/'log',self.root/'streams',self.cache):
            directory.mkdir(parents=True,exist_ok=True);os.chown(directory,account.pw_uid,account.pw_gid);os.chmod(directory,0o700)
        network=self.root/'config/network.xml'
        # An isolated instance: no LAN listener, discovery or port forwarding.
        network.write_text('''<?xml version="1.0" encoding="utf-8"?>
<NetworkConfiguration><BaseUrl></BaseUrl><EnableHttps>false</EnableHttps><RequireHttps>false</RequireHttps>
<InternalHttpPort>8097</InternalHttpPort><PublicHttpPort>8097</PublicHttpPort><AutoDiscovery>false</AutoDiscovery>
<EnableUPnP>false</EnableUPnP><EnableIPv4>true</EnableIPv4><EnableIPv6>false</EnableIPv6><EnableRemoteAccess>false</EnableRemoteAccess>
<LocalNetworkSubnets><string>127.0.0.0/8</string></LocalNetworkSubnets>
<LocalNetworkAddresses><string>127.0.0.1</string></LocalNetworkAddresses></NetworkConfiguration>''')
        os.chown(network,account.pw_uid,account.pw_gid);os.chmod(network,0o600)
        unit=Path('/etc/systemd/system')/ENGINE;unit.write_text(engine_unit());unit.chmod(0o644)
        self.runner(['systemctl','daemon-reload'],timeout=30)
        self.runner(['systemctl','enable',ENGINE],timeout=30)
        self.runner(['systemctl','restart',ENGINE],timeout=60)

    def _provision(self):
        from debian_config import read_settings,save_settings
        self._publish('initializing',True,'Initializing Local Channels.',60)
        credentials_path=self.root/'credentials.json'
        credentials=read_json(credentials_path,{})
        if not credentials:
            credentials=dict(admin_name='OpenTiVo Local Administrator',admin_password=secrets.token_urlsafe(36),
                             viewer_name='Local Channels',viewer_password=secrets.token_urlsafe(36))
            atomic(credentials_path,credentials)
        api=self.api_factory();deadline=time.monotonic()+120
        while True:
            try:
                info=api.call('System/Info/Public',timeout=3)
                # Newer engines expose public info through a minimal startup
                # server before their actual wizard/API stops returning503.
                # Probe its read-only wizard endpoint before mutating setup.
                if not info.get('StartupWizardCompleted',False):api.call('Startup/User',timeout=3)
                break
            except LocalChannelsError:
                if time.monotonic()>=deadline:raise
                time.sleep(.5)
        listening=subprocess.check_output(['ss','-H','-ltn','sport = :8097'],text=True,timeout=5)
        endpoints=[line.split()[3] for line in listening.splitlines() if len(line.split())>=4]
        if not endpoints or any(address not in ('127.0.0.1:8097','[::1]:8097') for address in endpoints):
            self.runner(['systemctl','stop',ENGINE],timeout=30)
            raise LocalChannelsError('Local Channels could not secure its local connection.')
        if not info.get('StartupWizardCompleted',False):
            api.call('Startup/Configuration','POST',startup_metadata())
            api.call('Startup/User','POST',dict(Name=credentials['admin_name'],Password=credentials['admin_password']))
            api.call('Startup/RemoteAccess','POST',dict(EnableRemoteAccess=False,EnableAutomaticPortMapping=False))
            api.call('Startup/Complete','POST')
        login=api.call('Users/AuthenticateByName','POST',dict(Username=credentials['admin_name'],Pw=credentials['admin_password']))
        credentials['admin_token']=login['AccessToken'];admin=self.api_factory(credentials['admin_token'])
        users=admin.call('Users')
        viewer=next((user for user in users if user.get('Name')==credentials['viewer_name']),None)
        if viewer is None:viewer=admin.call('Users/New','POST',dict(Name=credentials['viewer_name'],Password=credentials['viewer_password']))
        policy=admin.call('Users/'+viewer['Id']).get('Policy',{})
        policy.update(IsAdministrator=False,IsHidden=True,IsDisabled=False,EnableLiveTvAccess=True,
                      EnableLiveTvManagement=True,EnableMediaPlayback=True,EnableAllFolders=True,EnableRemoteAccess=False)
        admin.call('Users/'+viewer['Id']+'/Policy','POST',policy)
        token=api.call('Users/AuthenticateByName','POST',dict(Username=credentials['viewer_name'],Pw=credentials['viewer_password']))
        credentials.update(viewer_id=viewer['Id'],viewer_token=token['AccessToken']);atomic(credentials_path,credentials)
        settings=read_settings(self.settings_path)
        if not settings.has_section('jellyfin.local'):settings.add_section('jellyfin.local')
        settings['jellyfin.local'].update(server=BASE,access_token=credentials['viewer_token'],user_id=credentials['viewer_id'],
            provider_name='Local Channels',hidden='true',internal_provider='local_channels',metadata_mode='api')
        save_settings(settings,self.settings_path)
        with self.lock:self.values['installed']=True;self._persist()
        return admin

    def _stream_url(self,row):
        kind=row.get('kind','auto');url=row['url']
        if kind=='auto':
            parsed=urlsplit(url);query=parse_qs(parsed.query)
            kind='playlist' if parsed.path.lower().endswith('.m3u') or any(
                str(value).lower().startswith('m3u') for value in query.get('type',[])) else 'stream'
        if kind=='playlist':return url
        # The service reads a private M3U wrapper for a single stream/HLS URL.
        # XMLTV can match tvg-id or the user-supplied channel name.
        path=self.root/'streams'/(row['id']+'.m3u')
        identifier=(row.get('channel_id') or row['name']).replace('"','')
        name=row['name'].replace('"','')
        text='#EXTM3U\n#EXTINF:-1 tvg-id="'+identifier+'" tvg-name="'+name+'",'+name+'\n'+url+'\n'
        path.write_text(text,encoding='utf-8');path.chmod(0o600)
        try:
            import pwd
            account=pwd.getpwnam('opentivo-local-channels');os.chown(path,account.pw_uid,account.pw_gid)
        except KeyError:raise LocalChannelsError('Local Channels support needs to be installed again.') from None
        return str(path)

    def _apply(self,api=None):
        self._publish('sources',True,'Updating channel streams and guide data.',80)
        if api is None:
            credentials=read_json(self.root/'credentials.json',{});api=self.api_factory(credentials['admin_token'])
        with self.lock:snapshot=copy.deepcopy(self.values)
        for row in snapshot['pending_delete']:
            api.call('LiveTv/'+('TunerHosts' if row['kind']=='streams' else 'ListingProviders'),'DELETE',id=row['id'])
            with self.lock:
                if row in self.values['pending_delete']:self.values['pending_delete'].remove(row);self._persist()
        for kind in ('streams','epg'):
            for row in snapshot[kind]:
                endpoint='LiveTv/'+('TunerHosts' if kind=='streams' else 'ListingProviders')
                payload=(dict(Type='m3u',Url=self._stream_url(row),FriendlyName=row['name'],TunerCount=0,
                              AllowStreamSharing=True,AllowHWTranscoding=False,IgnoreDts=True)
                         if kind=='streams' else dict(Type='xmltv',Path=row['url'],EnableAllTuners=True))
                if row.get('backend_id'):payload['Id']=row['backend_id']
                answer=api.call(endpoint,'POST',payload,validateListings='false',validateLogin='false')
                backend=answer.get('Id') or row.get('backend_id')
                if not backend:raise LocalChannelsError('This source could not be saved.')
                with self.lock:
                    current=next((item for item in self.values[kind] if item['id']==row['id']),None)
                    if current is not None:current['backend_id']=backend
                    else:self.values['pending_delete'].append(dict(kind=kind,id=backend));self.changed.set()
                    self._persist()
        tasks=api.call('ScheduledTasks')
        for task in tasks:
            if task.get('Key')=='RefreshGuide':
                if task.get('State')!='Running':api.call('ScheduledTasks/Running/'+task['Id'],'POST')
                self._wait_for_guide(api,task['Id'])
                break
        else:raise LocalChannelsError('The local guide refresh is not available. Try again shortly.')
        # The runtime's normal reload rebuilds all sources without touching
        # native user hides. Only do this after configuration was accepted.
        while self._update_active():time.sleep(2)
        DATA.mkdir(parents=True,exist_ok=True);(DATA/'debian-service-stop.flag').touch()
        with self.lock:self.values['applied_revision']=snapshot.get('revision',0);self._persist()

    def _wait_for_guide(self,api,identifier):
        # A save schedules a refresh; reloading immediately can otherwise
        # mistake its temporarily empty channel inventory for a removal.
        # The helper worker may wait, while native navigation stays live.
        deadline=time.monotonic()+300;idle_since=None
        while time.monotonic()<deadline:
            tasks=api.call('ScheduledTasks')
            task=next((row for row in tasks if row.get('Id')==identifier),None)
            if task is None:raise LocalChannelsError('The local guide refresh could not be checked.')
            if task.get('State') not in ('Running','Cancelling'):
                if idle_since is None:idle_since=time.monotonic()
                if time.monotonic()-idle_since>=2:
                    result=(task.get('LastExecutionResult') or {}).get('Status')
                    if result in ('Failed','Aborted','Cancelled'):
                        raise LocalChannelsError('The local guide could not refresh. Check the sources and try again.')
                    return
            else:idle_since=None
            try:progress=min(99,85+int(float(task.get('CurrentProgressPercentage') or 0)*.14))
            except (TypeError,ValueError):progress=85
            self._publish('guide',True,'Refreshing Local Channels guide data.',progress)
            time.sleep(1)
        raise LocalChannelsError('Local guide data is still updating. Try refreshing again shortly.')

    def _work(self):
        while True:
            self.changed.wait();self.changed.clear()
            with self.lock:install=self.install_requested;self.install_requested=False
            try:
                api=None
                if install:
                    if not self.values.get('installed'):
                        self._install_packages();self._configure_engine()
                    else:self.runner(['systemctl','start',ENGINE],timeout=60)
                    api=self._provision()
                if self.values.get('installed'):
                    if api is None:self.runner(['systemctl','start',ENGINE],timeout=60)
                    self._apply(api)
                if not self.changed.is_set():self._publish('ready',False,'Local Channels is ready.',100)
            except Exception as error:
                # Neither a package command nor authenticated URL is safe as
                # native screen text. The original data remains available.
                message=str(error) if isinstance(error,LocalChannelsError) else 'Local Channels could not finish. Check the connection and try again.'
                self._publish('error',False,message)

    def dispatch(self,request):
        action=request.get('action')
        if action=='status':return self.status()
        if action=='install':return self.request_install()
        if action=='refresh':return self.refresh()
        if action in ('list_streams','list_epg'):return self.list('streams' if action=='list_streams' else 'epg')
        if action in ('remove_stream','remove_epg'):return self.remove('streams' if action=='remove_stream' else 'epg',request.get('identifier'))
        if action in ('save_stream','save_epg'):
            return self.save('streams' if action=='save_stream' else 'epg',request.get('name'),request.get('url'),
                             request.get('identifier'),request.get('kind','auto'),request.get('channel_id',''))
        raise LocalChannelsError('Unknown Local Channels action.')


def main():
    if not hasattr(os,'geteuid') or os.geteuid()!=0:raise SystemExit('Run the installed Local Channels helper as root')
    import pwd
    from linux_host import runtime_account
    account=runtime_account();PUBLIC.mkdir(parents=True,exist_ok=True);os.chown(PUBLIC,0,account.pw_gid);PUBLIC.chmod(0o750)
    manager=Manager();path=PUBLIC/'control.sock'
    if path.exists():
        if not path.is_socket():raise SystemExit('Local Channels socket path is not a socket')
        path.unlink()
    class Handler(socketserver.StreamRequestHandler):
        def handle(self):
            try:
                self.connection.settimeout(3)
                _,uid,_=struct.unpack('3i',self.connection.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
                if uid not in (0,account.pw_uid):return
                line=self.rfile.readline(16385)
                if len(line)>16384 or not line.endswith(b'\n'):raise LocalChannelsError('Invalid Local Channels request.')
                request=json.loads(line)
                if not isinstance(request,dict):raise LocalChannelsError('Invalid Local Channels request.')
                response=dict(ok=True,result=manager.dispatch(request))
            except LocalChannelsError as error:response=dict(ok=False,error=str(error))
            except Exception:response=dict(ok=False,error='Local Channels could not process this request.')
            self.wfile.write(json.dumps(response,ensure_ascii=False).encode()+b'\n')
    with socketserver.ThreadingUnixStreamServer(str(path),Handler) as server:
        from companion_lifetime import watch_release
        lifetime=watch_release(server)
        os.chown(path,0,account.pw_gid);path.chmod(0o660);server.daemon_threads=True
        try:server.serve_forever(poll_interval=.5)
        finally:lifetime.set()


if __name__=='__main__':main()
