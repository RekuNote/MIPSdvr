"""Privileged, asynchronous Local Channels provisioning and source management.

Packages come through Debian's signed extrepo chain. The private engine binds
only loopback and has its own account/data, separate from any existing server.
The native UI only receives public progress plus its own editable source URLs.
"""
import calendar
import base64
import configparser
from contextlib import closing
import copy
import json
import os
from pathlib import Path
import re
import secrets
import shlex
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
from local_channels_tvlist import IPC_BYTES
from local_channels import TvListRecordingConflict

STATE=Path('/var/lib/opentivo-local-channels')
CACHE=Path('/var/cache/opentivo-local-channels')
PUBLIC=Path('/run/opentivo-local-channels')
DATA=Path('/var/lib/opente3')
# The installed service starts without OPENTE3_TRANSLATION_DATA. Guest calls
# (hidden-channel export/import through tivosh) find the running session
# from it, and would otherwise look in a developer folder.
os.environ.setdefault('OPENTE3_TRANSLATION_DATA',str(DATA))
ENGINE='opentivo-local-channels.service'
ENGINE_UNIT=Path('/etc/systemd/system')/ENGINE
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
        self.tvlist_path=self.root/'tvlist-import.json'
        self.tvlist_job=read_json(self.tvlist_path,None)
        self.tvlist_result=read_json(self.root/'tvlist-result.json',{})
        self._publish('ready' if self.values.get('installed') else 'not-installed',False,
                      'Local Channels is ready.' if self.values.get('installed') else 'Local Channels support is not installed.')
        if start_worker:self.start_worker()

    def start_worker(self):
        with self.lock:
            if self.worker is not None:return
            self.worker=threading.Thread(target=self._work,name='Local Channels configuration',daemon=True);self.worker.start()
            if self.values.get('installed') and (self.values.get('pending_delete') or
                    self.values.get('revision',0)>self.values.get('applied_revision',0) or self.tvlist_job):
                self.changed.set()

    def migrate_probe_guard_on_start(self):
        """Adopt the bounded probe on a stable owned service before IPC/workers.

        The signed updater restarts this helper after committing the new
        application. Constructors and read-only Manager users never restart
        services; pending edits retain their existing authorized worker path.
        """
        with self.lock:
            if (not self.values.get('installed') or self.worker is not None or
                    self.changed.is_set() or self.install_requested or self.values.get('pending_delete') or
                    self.values.get('revision',0)!=self.values.get('applied_revision',0) or
                    read_json(self.path,self.values)!=self.values):return False
            phase=read_json(Path('/run/opentivo-update/state.json'),{}).get('phase')
            if phase in ('validating','copying','preparing','installing','finalizing'):return False
            if (ENGINE_UNIT.is_symlink() or not ENGINE_UNIT.is_file() or
                    ENGINE_UNIT.stat().st_uid!=0 or ENGINE_UNIT.stat().st_mode&0o022):return False
            original=ENGINE_UNIT.read_text()
            try:
                config=configparser.ConfigParser(interpolation=None)
                config.read_string(original);service=config['Service']
                args=shlex.split(service.get('ExecStart',''))
                before='--ffmpeg /usr/bin/ffmpeg '
                after='--ffmpeg '+str(self.root/'bin/ffmpeg')+' '
                encoder=args[args.index('--ffmpeg')+1]
                expected=['/usr/bin/jellyfin','--datadir',str(self.root/'server'),'--configdir',str(self.root/'config'),
                          '--cachedir',str(self.cache),'--logdir',str(self.root/'log'),'--webdir','/usr/share/jellyfin/web',
                          '--ffmpeg',encoder,'--nowebclient']
                if (service.get('User')!='opentivo-local-channels' or service.get('Group')!='opentivo-local-channels' or
                        args!=expected or encoder not in ('/usr/bin/ffmpeg',str(self.root/'bin/ffmpeg'))):return False
            except (KeyError,ValueError,IndexError,configparser.Error):return False
            if encoder!='/usr/bin/ffmpeg':
                self.install_probe_tools()
                return False
            if original.count(before)!=1:return False
            updated=original.replace(before,after,1)
            self._publish('service',True,'Configuring Local Channels media tools.',45)
            try:self._start_engine(expected_unit=original)
            except Exception:
                # A failed restart must not leave a guarded-looking unit
                # while an old process still uses the unbounded binary.
                # Restore only our exact replacement, never a foreign edit.
                if not ENGINE_UNIT.is_symlink() and ENGINE_UNIT.read_text()==updated:
                    pending=ENGINE_UNIT.with_name(ENGINE_UNIT.name+'.'+secrets.token_hex(5)+'.new')
                    try:
                        with pending.open('x') as output:os.chmod(pending,0o644);output.write(original);output.flush();os.fsync(output.fileno())
                        os.replace(pending,ENGINE_UNIT)
                        self.runner(['systemctl','daemon-reload'],timeout=30)
                    finally:pending.unlink(missing_ok=True)
                raise
            self._publish('ready',False,'Local Channels is ready.',100)
            return True

    def _persist(self):atomic(self.path,self.values)

    def _publish(self,phase,busy,message,percent=0):
        with self.lock:
            self.status_value=dict(installed=bool(self.values.get('installed')),busy=busy,phase=phase,message=message,
                                   percent=percent,stream_count=len(self.values['streams']),epg_count=len(self.values['epg']))
            atomic(self.public/'status.json',self.status_value,0o644)

    def status(self):
        with self.lock:return copy.deepcopy(self.status_value)

    def request_install(self):
        self._tvlist_edit_guard()
        update=read_json(Path('/run/opentivo-update/state.json'),{})
        if update.get('phase') in ('validating','copying','preparing','installing','finalizing','restarting'):
            raise LocalChannelsError('Please finish the software update before installing Local Channels.')
        with self.lock:
            self.install_requested=True;self.changed.set()
            self._publish('queued',True,'Preparing Local Channels support.',0)
            return self.status()

    def refresh(self):
        self._tvlist_edit_guard()
        with self.lock:
            if not self.values.get('installed'):raise LocalChannelsError('Install Local Channels support first.')
            self.changed.set();self._publish('queued',True,'Refreshing Local Channels.',85)
            return self.status()

    GUIDE_AGE,GUIDE_RETRY=6*3600,1800

    def refresh_guide(self):
        """Fetch newer listings only. Unlike refresh(), TiVo is not restarted."""
        with self.lock:
            if not self.values.get('installed'):raise LocalChannelsError('Install Local Channels support first.')
            now=time.monotonic();last=getattr(self,'guide_asked',None)
            if self.changed.is_set() or last is not None and now-last<self.GUIDE_RETRY:return dict(requested=False)
            self.guide_asked=now
        threading.Thread(target=self._start_guide,name='Local guide refresh',daemon=True).start()
        return dict(requested=True)

    def _start_guide(self):
        try:
            api=self.api_factory(read_json(self.root/'credentials.json',{})['admin_token'])
            task=next(row for row in api.call('ScheduledTasks') if row.get('Key')=='RefreshGuide')
            ended=str((task.get('LastExecutionResult') or {}).get('EndTimeUtc') or '1970-01-01T00:00:00')[:19]
            age=time.time()-calendar.timegm(time.strptime(ended,'%Y-%m-%dT%H:%M:%S'))
            if task.get('State')=='Idle' and age>self.GUIDE_AGE:
                api.call('ScheduledTasks/Running/'+task['Id'],'POST');print('OPENTIVO_LOCAL_GUIDE_REFRESH started=1',flush=True)
            else:print(f'OPENTIVO_LOCAL_GUIDE_REFRESH started=0 state={task.get("State")} age_hours={age/3600:.1f}',flush=True)
        except Exception as error:print('OPENTIVO_LOCAL_GUIDE_REFRESH_FAILED '+type(error).__name__,flush=True)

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
            self._tvlist_edit_guard()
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
            self._tvlist_edit_guard()
            rows=self.values[kind];row=next((item for item in rows if item['id']==identifier),None)
            if row is None:raise LocalChannelsError('This source no longer exists.')
            if row.get('backend_id'):self.values['pending_delete'].append(dict(kind=kind,id=row['backend_id']))
            rows.remove(row);self.values['revision']=self.values.get('revision',0)+1
            self._persist();self.changed.set()
            self._publish('queued',True,'Applying Local Channels settings.',80);return True

    def _tvlist_edit_guard(self):
        if self.tvlist_job or self.tvlist_path.exists():
            raise LocalChannelsError('Please finish the .TVLIST import before changing sources.')

    def export_tvlist(self):
        from local_channels_tvlist import export
        from tvlist_channel_assets import export_assets
        with self.lock:return export(self.values,self.root,export_assets(DATA))

    def tvlist_status(self,identifier):
        if not isinstance(identifier,str) or not re.fullmatch('[0-9a-f]{32}',identifier):
            raise LocalChannelsError('Choose the current .TVLIST import.')
        with self.lock:
            if self.tvlist_result.get('id')!=identifier:raise LocalChannelsError('This .TVLIST import is no longer current.')
            return copy.deepcopy(self.tvlist_result)

    def _tvlist_result(self,job,state,error=None):
        result=dict(ok=state not in ('failed','recovery-needed'),pending=state in ('queued','applying','waiting-recording'),
                    id=job['id'],state=state,streams=len(job['document']['streams']),epg=len(job['document']['epg']))
        if error:result['error']=error
        with self.lock:
            self.tvlist_result=result;atomic(self.root/'tvlist-result.json',result)
        return copy.deepcopy(result)

    def import_tvlist(self,document):
        from local_channels_tvlist import validate,merge
        from tvlist_channel_assets import prepare_assets
        document=validate(document)
        with self.lock:
            self._tvlist_edit_guard()
            if not self.values.get('installed'):raise LocalChannelsError('Install Local Channels support first.')
            if (self._update_active() or self.status_value.get('busy') or self.changed.is_set() or
                    self.values.get('pending_delete') or self.values.get('revision',0)!=self.values.get('applied_revision',0)):
                raise LocalChannelsError('Wait for Local Channels to finish before importing a .TVLIST file.')
            merged=merge(self.values,document,self.root)
            assets=prepare_assets(DATA,document['assets']) if 'assets' in document else None
            # The image bundle is already represented in the rollback plan.
            # Keeping its base64 PNGs in both the source document and that
            # plan nearly doubles the durable journal (and repeats PNG work
            # when the worker prepares it again). Keep only source metadata in
            # the journal and use this single plan for apply/recovery.
            journal_document={key:value for key,value in document.items() if key!='assets'}
            job=dict(version=1,id=uuid.uuid4().hex,phase='queued',document=journal_document)
            if assets is not None:job['assets_plan']=assets
            if merged==self.values and (not assets or not assets['after']):return self._tvlist_result(job,'complete')
            self._tvlist_recording_guard()
            # Queue the entire validated document; source settings remain the
            # previous complete configuration until the engine accepts it.
            atomic(self.tvlist_path,job);self.tvlist_job=job
            result=self._tvlist_result(job,'queued');self.changed.set()
            self._publish('queued',True,'Importing Local Channels source list.',0)
            return result

    def _tvlist_files(self,rows):
        result={}
        for row in rows:
            identity=row['id']
            if not re.fullmatch('[0-9a-f]{32}',identity):raise LocalChannelsError('The existing source identities need attention.')
            path=self.root/'streams'/(identity+'.m3u')
            if path.is_symlink():raise LocalChannelsError('A local stream wrapper needs attention.')
            if path.exists():
                if not path.is_file() or path.stat().st_size>16384:raise LocalChannelsError('A local stream wrapper needs attention.')
                result[identity]=base64.b64encode(path.read_bytes()).decode('ascii')
            else:result[identity]=None
        return result

    def _restore_tvlist_files(self,files):
        for identity,encoded in files.items():
            if not re.fullmatch('[0-9a-f]{32}',identity):raise LocalChannelsError('The source recovery record needs attention.')
            path=self.root/'streams'/(identity+'.m3u')
            if path.is_symlink():raise LocalChannelsError('A local stream wrapper needs attention.')
            if encoded is None:path.unlink(missing_ok=True);continue
            raw=base64.b64decode(encoded,validate=True)
            if len(raw)>16384:raise LocalChannelsError('The source recovery record needs attention.')
            path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
            pending=path.with_name(path.name+'.'+secrets.token_hex(5)+'.new')
            try:
                with pending.open('xb') as output:os.chmod(pending,0o600);output.write(raw);output.flush();os.fsync(output.fileno())
                if path.exists() and hasattr(os,'chown'):
                    owner=path.stat();os.chown(pending,owner.st_uid,owner.st_gid)
                os.replace(pending,path)
            finally:pending.unlink(missing_ok=True)

    def _tvlist_backend(self,values,configured):
        result=copy.deepcopy(configured)
        for kind,field in (('streams','TunerHosts'),('epg','ListingProviders')):
            existing=result.get(field) or []
            if not isinstance(existing,list) or any(not isinstance(row,dict) or not row.get('Id') for row in existing):
                raise LocalChannelsError('The current source configuration needs attention.')
            by_id={row['Id']:row for row in existing}
            if len(by_id)!=len(existing):raise LocalChannelsError('The current source configuration needs attention.')
            for row in values[kind]:
                identity=row.get('backend_id')
                if identity and identity not in by_id:raise LocalChannelsError('An existing source is unavailable. Try again shortly.')
                payload=copy.deepcopy(by_id[identity]) if identity else {}
                if kind=='streams':
                    if not identity:payload.update(TunerCount=0,AllowStreamSharing=True,AllowHWTranscoding=False,IgnoreDts=True)
                    payload.update(Type='m3u',Url=self._stream_url(row),FriendlyName=row['name'])
                else:
                    if not identity:payload.update(EnableAllTuners=True)
                    payload.update(Type='xmltv',Path=row['url'])
                payload['Id']=identity or uuid.uuid4().hex;row['backend_id']=payload['Id']
                if identity:existing[existing.index(by_id[identity])]=payload
                else:existing.append(payload)
            result[field]=existing
        return result

    def _rollback_tvlist(self,job,api):
        from local_channels_tvlist import playlist_files
        from tvlist_channel_assets import recover_assets
        self._tvlist_recording_guard()
        self._restore_tvlist_files(job.get('stream_files',{}))
        api.call('System/Configuration/livetv','POST',job['backend_before'])
        playlist_files(self.root,job.get('playlist_files',{}),restore=True)
        if job.get('assets_plan'):recover_assets(DATA,job['assets_plan'])
        with self.lock:self.values=copy.deepcopy(job['before']);self._persist()

    def _tvlist_first_run(self):
        return (DATA/'first-run-active').is_file() and read_json(DATA/'first-run-input.json',{}).get('source_selection') is True

    def _tvlist_recording_guard(self):
        if self._tvlist_first_run():return
        from desktop_activity import NativeReader,lease
        unknown='The DVR could not confirm whether it is recording. Wait for native recording status before importing a .TVLIST file.'
        try:
            identity=lease(DATA)
            if identity is None:raise ValueError('No native session')
            value=NativeReader(DATA)(identity)
            if (not isinstance(value,dict) or value.get('recording_available') is not True or
                    not isinstance(value.get('recordings'),list)):
                raise ValueError('Native recording status unavailable')
        except Exception:raise TvListRecordingConflict(unknown) from None
        if value['recordings']:
            raise TvListRecordingConflict('The DVR is recording. Wait for recordings to finish before importing a .TVLIST file.')

    def _tvlist_reload(self):
        if not self._tvlist_first_run():
            self._tvlist_recording_guard()
            DATA.mkdir(parents=True,exist_ok=True);(DATA/'debian-service-stop.flag').touch()

    def _finish_tvlist(self,job):
        # Keep the committed journal until a safe reload has been requested.
        self._tvlist_reload()
        self._tvlist_result(job,'complete');self.tvlist_path.unlink(missing_ok=True);self.tvlist_job=None
        self._publish('ready',False,'Local Channels source list imported.',100)

    def _run_tvlist(self,job):
        """One engine configuration transaction; retain a private crash journal."""
        from local_channels_tvlist import merge,playlist_plan,playlist_files
        from tvlist_channel_assets import prepare_assets,apply_assets
        api=None;prepared=job.get('phase')=='prepared';committed=job.get('phase')=='committed'
        try:
            self._tvlist_recording_guard()
            if job.get('phase')=='committed':
                self._finish_tvlist(job);return
            credentials=read_json(self.root/'credentials.json',{});api=self.api_factory(credentials['admin_token'])
            if prepared:
                self._rollback_tvlist(job,api)
                self._tvlist_result(job,'failed','The interrupted import was rolled back. Previous sources were restored.')
                self.tvlist_path.unlink(missing_ok=True);self.tvlist_job=None
                self._publish('error',False,'The interrupted .TVLIST import was rolled back.');return
            with self.lock:before=copy.deepcopy(self.values)
            merged=merge(before,job['document'],self.root);configured=api.call('System/Configuration/livetv')
            if not isinstance(configured,dict):raise LocalChannelsError('The current source configuration could not be checked.')
            job.update(phase='prepared',before=before,backend_before=copy.deepcopy(configured),
                       stream_files=self._tvlist_files(merged['streams']),
                       playlist_files=playlist_plan(self.root,job['document'],merged))
            # Accept pre-R58 queued journals which still contain the original
            # bundle, then compact them before writing the prepared phase.
            if 'assets' in job['document']:
                job['assets_plan']=prepare_assets(DATA,job['document'].pop('assets'))
            atomic(self.tvlist_path,job);prepared=True
            self._tvlist_result(job,'applying');self._publish('sources',True,'Applying imported Local Channels sources.',40)
            self._tvlist_recording_guard()
            playlist_files(self.root,job['playlist_files'])
            updated=self._tvlist_backend(merged,configured)
            api.call('System/Configuration/livetv','POST',updated)
            task=next((row for row in api.call('ScheduledTasks') if row.get('Key')=='RefreshGuide'),None)
            if not task:raise LocalChannelsError('The local guide refresh is not available.')
            if task.get('State')!='Running':api.call('ScheduledTasks/Running/'+task['Id'],'POST')
            self._wait_for_guide(api,task['Id'])
            self._tvlist_recording_guard()
            if job.get('assets_plan'):apply_assets(DATA,job['assets_plan'])
            self._tvlist_recording_guard()
            merged['revision']=before.get('revision',0)+1;merged['applied_revision']=merged['revision']
            with self.lock:
                if self.values!=before:raise LocalChannelsError('The source configuration changed during import.')
                self.values=merged
                try:self._persist()
                except Exception:self.values=before;raise
            job['phase']='committed';atomic(self.tvlist_path,job);committed=True
            self._finish_tvlist(job)
        except TvListRecordingConflict as error:
            # A recording can begin while a queued import waits for its guide.
            # Preserve every recovery phase and never roll back or restart the
            # engine under an active recording. The worker retries safely.
            self._tvlist_result(job,'waiting-recording',str(error))
            self._publish('waiting-recording',True,str(error))
        except Exception:
            if committed:
                # Configuration and engine are already durably committed.
                # A failed progress-file write must not roll them back; the
                # committed journal can safely finish on helper recovery.
                self.tvlist_result=dict(ok=True,pending=False,id=job['id'],state='complete',
                    streams=len(job['document']['streams']),epg=len(job['document']['epg']))
                return
            restored=not prepared
            if prepared and api is not None:
                try:self._rollback_tvlist(job,api);restored=True
                except TvListRecordingConflict as error:
                    self._tvlist_result(job,'waiting-recording',str(error))
                    self._publish('waiting-recording',True,str(error));return
                except Exception:restored=False
            if restored:
                self.tvlist_path.unlink(missing_ok=True);self.tvlist_job=None
                self._tvlist_result(job,'failed','Import failed. The previous Local Channels sources were kept.')
                self._publish('error',False,'The .TVLIST import failed; previous sources were kept.')
            else:
                self._tvlist_result(job,'recovery-needed','Import could not finish restoring the local service. Try again when the service is available.')
                self._publish('error',False,'Local Channels source recovery is waiting for the local service.')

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

    def install_probe_tools(self):
        """Install trusted sibling launchers; the caller owns any engine restart."""
        import pwd
        if not Path(__file__).with_name('local_probe_guard.py').is_file():
            raise LocalChannelsError('The local media tools are unavailable.')
        account=pwd.getpwnam('opentivo-local-channels')
        slots=self.cache/'probe-slots'
        if slots.is_symlink():raise LocalChannelsError('The local media tools need attention.')
        slots.mkdir(mode=0o700,parents=True,exist_ok=True);os.chown(slots,account.pw_uid,account.pw_gid);slots.chmod(0o700)
        folder=self.root/'bin'
        if folder.is_symlink():raise LocalChannelsError('The local media tools need attention.')
        folder.mkdir(mode=0o755,exist_ok=True);os.chown(folder,0,0);folder.chmod(0o755)
        encoder=folder/'ffmpeg'
        if encoder.is_symlink():
            if os.readlink(encoder)!='/usr/bin/ffmpeg':raise LocalChannelsError('The local media tools need attention.')
        elif encoder.exists():raise LocalChannelsError('The local media tools need attention.')
        else:encoder.symlink_to('/usr/bin/ffmpeg')
        probe=folder/'ffprobe'
        if probe.is_symlink():raise LocalChannelsError('The local media tools need attention.')
        content='#!/bin/sh\nexec /usr/bin/python3 /opt/opente3/project/tools/local_probe_guard.py "$@"\n'
        if probe.exists() and probe.read_text()==content:probe.chmod(0o755);os.chown(probe,0,0);return
        pending=folder/('ffprobe.'+secrets.token_hex(5)+'.new')
        try:
            with pending.open('x') as output:
                os.chmod(pending,0o755);os.chown(pending,0,0);output.write(content);output.flush();os.fsync(output.fileno())
            os.replace(pending,probe)
        finally:pending.unlink(missing_ok=True)

    def _start_engine(self,expected_unit=None):
        """Migrate the owned probe path during an authorized settings operation."""
        self.install_probe_tools()
        original=ENGINE_UNIT.read_text();before='--ffmpeg /usr/bin/ffmpeg '
        if expected_unit is not None and (ENGINE_UNIT.is_symlink() or original!=expected_unit):
            raise LocalChannelsError('The local media service changed during startup.')
        after='--ffmpeg '+str(self.root/'bin/ffmpeg')+' '
        if after not in original:
            if original.count(before)!=1:raise LocalChannelsError('The local media service needs attention.')
            updated=original.replace(before,after,1)
            pending=ENGINE_UNIT.with_name(ENGINE_UNIT.name+'.'+secrets.token_hex(5)+'.new')
            try:
                with pending.open('x') as output:os.chmod(pending,0o644);output.write(updated);output.flush();os.fsync(output.fileno())
                os.replace(pending,ENGINE_UNIT)
            finally:pending.unlink(missing_ok=True)
            self.runner(['systemctl','daemon-reload'],timeout=30)
            self.runner(['systemctl','restart',ENGINE],timeout=60)
        else:self.runner(['systemctl','start',ENGINE],timeout=60)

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
        self.install_probe_tools()
        unit=ENGINE_UNIT;unit.write_text(engine_unit());unit.chmod(0o644)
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
        # Preserve the backend's per-tuner guide scopes, channel mappings and
        # stream headers/options when editing an existing source. Defaults are
        # only for new sources. Validate every owned ID before any mutations.
        existing={'streams':{},'epg':{}}
        if any(row.get('backend_id') for kind in existing for row in snapshot[kind]):
            configured=api.call('System/Configuration/livetv')
            for kind,field in (('streams','TunerHosts'),('epg','ListingProviders')):
                owned={row['backend_id'] for row in snapshot[kind] if row.get('backend_id')}
                if len(owned)!=sum(bool(row.get('backend_id')) for row in snapshot[kind]):
                    raise LocalChannelsError('The existing sources need attention.')
                for provider in configured.get(field) or []:
                    identifier=provider.get('Id')
                    if identifier in owned:
                        if identifier in existing[kind]:raise LocalChannelsError('The existing sources need attention.')
                        existing[kind][identifier]=provider
                if set(existing[kind])!=owned:
                    raise LocalChannelsError('An existing source is unavailable. Try again shortly.')
        for row in snapshot['pending_delete']:
            api.call('LiveTv/'+('TunerHosts' if row['kind']=='streams' else 'ListingProviders'),'DELETE',id=row['id'])
            with self.lock:
                if row in self.values['pending_delete']:self.values['pending_delete'].remove(row);self._persist()
        for kind in ('streams','epg'):
            for row in snapshot[kind]:
                endpoint='LiveTv/'+('TunerHosts' if kind=='streams' else 'ListingProviders')
                if row.get('backend_id'):
                    payload=copy.deepcopy(existing[kind][row['backend_id']])
                    if kind=='streams':payload.update(Type='m3u',Url=self._stream_url(row),FriendlyName=row['name'])
                    else:payload['Path']=row['url']
                elif kind=='streams':
                    payload=dict(Type='m3u',Url=self._stream_url(row),FriendlyName=row['name'],TunerCount=0,
                                 AllowStreamSharing=True,AllowHWTranscoding=False,IgnoreDts=True)
                else:payload=dict(Type='xmltv',Path=row['url'],EnableAllTuners=True)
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
        DATA.mkdir(parents=True,exist_ok=True)
        # First-run owns its final restart. Keep its original setup screen
        # open while the owner adds further playlists or EPG sources.
        first_run=(DATA/'first-run-active').is_file() and read_json(DATA/'first-run-input.json',{}).get('source_selection') is True
        if not first_run:(DATA/'debian-service-stop.flag').touch()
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
            self.changed.wait(30 if self.tvlist_job else None);self.changed.clear()
            with self.lock:install=self.install_requested;self.install_requested=False;tvlist=self.tvlist_job
            if tvlist:
                self._run_tvlist(tvlist);continue
            try:
                api=None
                if install:
                    if not self.values.get('installed'):
                        self._install_packages();self._configure_engine()
                    else:self._start_engine()
                    api=self._provision()
                if self.values.get('installed'):
                    if api is None:self._start_engine()
                    self._apply(api)
                if not self.changed.is_set():self._publish('ready',False,'Local Channels is ready.',100)
            except Exception as error:
                # Neither a package command nor authenticated URL is safe as
                # native screen text. The original data remains available.
                message=str(error) if isinstance(error,LocalChannelsError) else 'Local Channels could not finish. Check the connection and try again.'
                self._publish('error',False,message)

    def share_media(self,folder=Path('/var/lib/opentivo-torrents/media')):
        """Offer finished torrents as two libraries of this private server.

        Installs the server first on a device that does not have it yet.
        """
        if not self.values.get('installed'):
            if self.status().get('busy'):return dict(shared=False)
            return dict(self.request_install(),shared=False)
        api=self.api_factory(read_json(self.root/'credentials.json',{})['admin_token'])
        have={row.get('Name') for row in api.call('Library/VirtualFolders')}
        for name,kind,part in (('Torrent Movies','movies','movies'),('Torrent Shows','tvshows','shows')):
            if name in have or not (folder/part).is_dir():continue
            api.call('Library/VirtualFolders','POST',dict(LibraryOptions=dict(Enabled=True,PathInfos=[dict(Path=str(folder/part))],EnableRealtimeMonitor=False,
                EnableTrickplayImageExtraction=False,EnableChapterImageExtraction=False,SaveLocalMetadata=False)),name=name,collectionType=kind,refreshLibrary='false')
        api.call('Library/Refresh','POST');return dict(shared=True)

    def dispatch(self,request):
        action=request.get('action')
        if action=='status':return self.status()
        if action=='install':return self.request_install()
        if action=='refresh':return self.refresh()
        if action=='refresh_guide':return self.refresh_guide()
        if action=='share_media':return self.share_media()
        if action=='export_tvlist':return self.export_tvlist()
        if action=='import_tvlist':return self.import_tvlist(request.get('document'))
        if action=='tvlist_status':return self.tvlist_status(request.get('identifier'))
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
    manager=Manager(start_worker=False)
    try:manager.migrate_probe_guard_on_start()
    except Exception:manager._publish('error',False,'Local Channels media tools could not start. Try refreshing Local Channels.')
    manager.start_worker();path=PUBLIC/'control.sock'
    if path.exists():
        if not path.is_socket():raise SystemExit('Local Channels socket path is not a socket')
        path.unlink()
    class Handler(socketserver.StreamRequestHandler):
        def handle(self):
            try:
                self.connection.settimeout(3)
                _,uid,_=struct.unpack('3i',self.connection.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
                if uid not in (0,account.pw_uid):return
                line=self.rfile.readline(IPC_BYTES+1)
                if len(line)>IPC_BYTES or not line.endswith(b'\n'):raise LocalChannelsError('Invalid Local Channels request.')
                request=json.loads(line)
                if not isinstance(request,dict):raise LocalChannelsError('Invalid Local Channels request.')
                response=dict(ok=True,result=manager.dispatch(request))
            except TvListRecordingConflict as error:response=dict(ok=False,code='tvlist-recording-conflict',error=str(error))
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
