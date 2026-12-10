"""Private, durable local copies requested through the native Download action."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import re
import threading
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from app_identity import version  # some servers refuse an unnamed app
import uuid

_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix='On Demand download')
_lock = threading.RLock()
_active = {}
ITEM_FIELDS = ('Name','Type','Overview','ProductionYear','ProviderIds','Genres','OfficialRating',
               'CommunityRating','SeriesId','SeriesName','IndexNumber','ParentIndexNumber',
               'RunTimeTicks','PremiereDate','ImageTags','SeriesPrimaryImageTag','IsKids','IsSports')
STREAM_FIELDS = ('Index','Type','Codec','Language','Title','DisplayTitle','Channels','IsDefault',
                 'IsExternal','IsTextSubtitleStream','IsForced','IsHearingImpaired')
RESERVE = 512*1024*1024
STORAGE_STATE=Path('/run/opentivo-hardware/storage.json')

class DownloadCancelled(ValueError):
    pass


def stamp():
    return datetime.now(timezone.utc).isoformat().replace('+00:00','Z')


class Downloads:
    def __init__(self, source=None, artwork=None, root=None):
        default_root=root is None
        if root is None:
            from setup_linux_translation import data_root
            root = data_root()/'downloads'
        self.internal_root = Path(root)
        self.external_enabled = default_root
        self.source, self.artwork = source, artwork

    def storage_roots(self):
        roots=[self.internal_root]
        if self.external_enabled:
            try:
                state=json.loads(STORAGE_STATE.read_text())
                target=Path(state['path']) if state.get('available') else None
                if target and target.is_dir():roots.insert(0,target)
            except (OSError,ValueError,TypeError,KeyError):pass
        return roots

    @property
    def root(self):return self.storage_roots()[0]

    def folder(self, identity):
        identity = uuid.UUID(identity).hex
        roots=[path.resolve() for path in self.storage_roots()]
        root=next((path for path in roots if (path/identity/'download.json').is_file()),roots[0])
        folder = (root/identity).resolve()
        if folder.parent != root:
            raise ValueError('Download directory escaped its storage root')
        return folder

    def read(self, identity):
        try:
            row = json.loads((self.folder(identity)/'download.json').read_text())
            if row.get('id') != uuid.UUID(identity).hex:return None
            return row
        except (OSError,ValueError,TypeError):
            return None

    def save(self, row):
        folder = self.folder(row['id']);folder.mkdir(parents=True,exist_ok=True)
        # A running transfer saves its in-memory row every 8 MB. Never let that
        # progress save undo a cancel written meanwhile by another process.
        if row.get('state')=='started' and (self.read(row['id']) or {}).get('state')=='cancelled':
            row['state']='cancelled'
        row['updated'] = stamp()
        temporary = folder/f'.download.{os.getpid()}.{threading.get_ident()}.tmp'
        temporary.write_text(json.dumps(row,ensure_ascii=False),encoding='utf-8')
        temporary.chmod(0o600);temporary.replace(folder/'download.json')

    def rows(self):
        result=[];seen=set()
        for root in self.storage_roots():
            if not root.is_dir():continue
            for folder in root.iterdir():
                try:uuid.UUID(folder.name)
                except ValueError:continue
                if folder.name in seen:continue
                row=self.read(folder.name)
                if row:result.append(row);seen.add(folder.name)
        return result

    def file(self, identity):
        row = self.read(identity)
        if row is None or row.get('state')!='completed':return None
        folder = self.folder(identity);path = folder/'media'
        if path.resolve().parent!=folder or not path.is_file():return None
        if path.stat().st_size != row.get('bytes'):return None
        return path

    def resume_client(self, identity):
        """Match a completed copy's recorded account to local configuration.

        No server query, synthetic account, or retrospective attribution of
        old downloads. A missing/changed account only disables the new
        resume overlay; it does not change existing offline playback.
        """
        from vod_resume import account
        try:
            row=self.read(identity)
            if not row or not self.file(identity):return None
            key=row.get('resume_account');section=row['section']
            if not isinstance(key,str) or not re.fullmatch('[0-9a-f]{64}',key):return None
            original=uuid.UUID(row['source_id']).hex
            expected=uuid.uuid5(uuid.NAMESPACE_URL,'opentivo:download:'+section+':'+original).hex
            if row['id']!=expected or row['item']['Type'] not in ('Movie','Episode'):return None
            providers=getattr(self.source,'sources',[(getattr(self.source,'provider_section','jellyfin'),self.source)])
            matches=[provider.client for name,provider in providers if name==section and account(provider.client)==key]
            return matches[0] if len(matches)==1 else None
        except (OSError,ValueError,TypeError,KeyError,AttributeError):return None

    def items(self):
        return [self.item(row['id']) for row in self.rows() if self.file(row['id'])]

    def item(self, identity):
        row = self.read(identity)
        if not row or not self.file(identity):return None
        media=row.get('media_source') or {}
        item=dict(row['item'])
        if not item.get('RunTimeTicks') and media.get('RunTimeTicks'):item['RunTimeTicks']=media['RunTimeTicks']
        if media:item['MediaSources']=[media]
        return {**item,'Id':row['id'],'DateCreated':row['completed'],
                '_local_download':True,'_downloaded_from':row['source_id'],
                '_server':row['section'],'UserData':row.get('user_data',{})}

    def owner(self, section):
        return next((s for name,s in getattr(self.source,'sources',[('jellyfin',self.source)]) if name==section),None)

    def queue(self, item):
        if item.get('_metadata_only') or item.get('Type') not in ('Movie','Episode'):
            raise ValueError('Choose a playable movie or episode to download')
        owner = self.owner(item.get('_server')) if item.get('_server') else None
        owner = owner or (self.source.source_for(item['Id']) if hasattr(self.source,'source_for') else self.source)
        section = getattr(owner,'provider_section',item.get('_server','jellyfin'))
        client = owner.client
        policy = client.get('Users/'+client.user_id).get('Policy') or {}
        if policy.get('IsDisabled') or policy.get('EnableContentDownloading') is False:
            raise ValueError('Downloads are disabled for this Jellyfin account')
        details = owner.item(item['Id'])
        if details.get('CanDownload') is False:
            raise ValueError('Downloads are disabled for this Jellyfin item')
        if details.get('Type') not in ('Movie','Episode'):
            raise ValueError('The selected item is no longer downloadable')
        identity = uuid.uuid5(uuid.NAMESPACE_URL,'opentivo:download:'+section+':'+uuid.UUID(item['Id']).hex).hex
        with _lock:
            row = self.read(identity)
            if row and self.file(identity):return row
            if row is None:
                row = {'id':identity,'source_id':uuid.UUID(item['Id']).hex,'section':section,
                       'item':{k:details[k] for k in ITEM_FIELDS if k in details},
                       'created':stamp(),'bytes':0}
            row.update(state='queued',error=None)
            self.save(row)
            key = str(self.folder(identity))
            if key not in _active or _active[key].done():
                _active[key] = _pool.submit(self.transfer,row,client)
        return row

    def resume_pending(self):
        def resume():
            for row in self.rows():
                if row['state'] not in ('queued','started'):continue
                with _lock:
                    job=_active.get(str(self.folder(row['id'])))
                    if job and not job.done():continue
                try:
                    if row['section'].startswith('pc:'):
                        from desktop_library_downloads import PCDownloads
                        PCDownloads(row['source_id'],root=self.internal_root,external_enabled=self.external_enabled).queue(
                            {**row['item'],'Id':row['source_id'],'_server':row['section']})
                    else:self.queue({**row['item'],'Id':row['source_id'],'_server':row['section']})
                except (OSError,ValueError):
                    row.update(state='failed',error='Reconnect the original PC to resume this download' if row['section'].startswith('pc:') else
                               'Reconnect the original Jellyfin provider to resume this download')
                    self.save(row)
        threading.Thread(target=resume,name='Resume local downloads',daemon=True).start()

    def cancel(self, identity):
        with _lock:
            row=self.read(identity)
            if row and row['state']!='completed':
                row.update(state='cancelled',error=None);self.save(row)

    def transfer(self, row, client):
        folder = self.folder(row['id']);partial=folder/'media.part'
        try:
            from vod_resume import account
            key=account(client)
            # Only the transfer that actually obtains the bytes may establish
            # their provenance. Never assign the selected account to a legacy
            # completed copy or to an unproven resumed partial file.
            row.pop('resume_account',None)
            row.update(state='started',error=None);self.save(row)
            info = client.get('Items/'+row['source_id']+'/PlaybackInfo',userId=client.user_id)
            media = (info.get('MediaSources') or [None])[0]
            if not media:raise ValueError('Jellyfin supplied no media source')
            row['media_source'] = {**{k:media[k] for k in ('VideoType','IsoType','Container','Size',
                'DefaultAudioStreamIndex') if k in media},'Id':row['id'],
                'RunTimeTicks':media.get('RunTimeTicks') or row['item'].get('RunTimeTicks',0),
                'DefaultSubtitleStreamIndex':media.get('DefaultSubtitleStreamIndex',-1),
                'MediaStreams':[{k:s[k] for k in STREAM_FIELDS if k in s} for s in media.get('MediaStreams') or []]}
            offset = partial.stat().st_size if partial.exists() else 0
            from media_server_http import request_url
            request = Request(request_url(client,'Items/'+row['source_id']+'/Download',**({'mediaSourceId':media['Id']} if media.get('Id') else {})))
            request.add_unredirected_header('Authorization',client.authorization)
            request.add_header('User-Agent','MIPSdvr/'+version())
            if offset:
                request.add_header('Range',f'bytes={offset}-')
                if row.get('etag'):request.add_header('If-Range',row['etag'])
            with urlopen(request,timeout=30) as response:
                resumed = response.status==206 and offset>0
                if resumed and not response.headers.get('Content-Range','').startswith(f'bytes {offset}-'):
                    raise ValueError('Jellyfin returned an invalid resume range')
                if not resumed:offset=0
                remaining = int(response.headers.get('Content-Length') or 0)
                if response.headers.get_content_type() in ('application/json','text/html'):
                    raise ValueError('Jellyfin did not return a media file')
                if shutil.disk_usage(folder).free < remaining+RESERVE:
                    raise ValueError('There is not enough free storage for this download')
                etag=response.headers.get('ETag')
                # For a resumed file require the previous transfer's account
                # and the same strong entity tag. A legacy partial still
                # downloads normally but cannot be given invented provenance.
                previous=row.pop('partial_resume_account',None)
                proven=bool(key and (response.status==200 or resumed and previous==key
                    and etag and not etag.startswith('W/') and etag==row.get('etag')))
                row.update(bytes=offset,total=offset+remaining if remaining else 0,etag=etag)
                self.save(row);written=offset;last_save=written
                with partial.open('ab' if resumed else 'wb') as output:
                    partial.chmod(0o600)
                    if proven:
                        row['partial_resume_account']=key;self.save(row)
                    while True:
                        if (self.read(row['id']) or {}).get('state')=='cancelled':raise DownloadCancelled('Download cancelled')
                        chunk=response.read(1024*1024)
                        if not chunk:break
                        if shutil.disk_usage(folder).free < len(chunk)+RESERVE:
                            raise ValueError('The download stopped because storage is low')
                        output.write(chunk);written+=len(chunk)
                        if written-last_save>=8*1024*1024:
                            row['bytes']=written;self.save(row);last_save=written
                    output.flush();os.fsync(output.fileno())
                if remaining and written-offset!=remaining:
                    raise ValueError('The download ended before the complete file arrived')
                if not written:raise ValueError('Jellyfin returned an empty file')
            # Keep cancellation authoritative through the final EOF/sidecars.
            # A copy enters My Shows only after the complete file is committed.
            if (self.read(row['id']) or {}).get('state')=='cancelled':raise DownloadCancelled('Download cancelled')
            self.sidecars(row,client,media)
            with _lock:
                if (self.read(row['id']) or {}).get('state')=='cancelled':raise DownloadCancelled('Download cancelled')
                row['media_source']['Size']=written
                partial.replace(folder/'media')
                if proven:
                    # A 206 must reach the declared whole-file length, not
                    # merely the end of a returned subsection.
                    bounds=re.fullmatch(r'bytes (\d+)-(\d+)/(\d+)',response.headers.get('Content-Range','')) if resumed else None
                    if not resumed or bounds and int(bounds[1])==offset and int(bounds[2])+1==int(bounds[3])==written:
                        row['resume_account']=key
                row.pop('partial_resume_account',None)
                row.update(state='completed',bytes=written,total=written,completed=stamp(),error=None)
                self.save(row)
        except Exception as error:
            cancelled=isinstance(error,DownloadCancelled) or (self.read(row['id']) or {}).get('state')=='cancelled'
            row.update(state='cancelled' if cancelled else 'failed',error=None if cancelled else (f'Jellyfin refused the download (HTTP {error.code})' if isinstance(error,HTTPError)
                       else str(error) if isinstance(error,ValueError) else 'The download was interrupted'))
            self.save(row)

    def sidecars(self,row,client,media):
        """Keep text subtitles and artwork with the local copy for offline use."""
        provider = hashlib.sha256(b'opentivo-local://download').hexdigest()[:16]
        directory = self.root.parent/'jellyfin/subtitles'/provider
        directory.mkdir(parents=True,exist_ok=True)
        available=[]
        for stream in row['media_source']['MediaStreams']:
            if stream.get('Type')!='Subtitle':available.append(stream);continue
            text=stream.get('IsTextSubtitleStream',stream.get('Codec') in ('subrip','srt','ass','ssa','webvtt','mov_text'))
            if not text:
                if not stream.get('IsExternal'):available.append(stream)
                continue
            try:
                path=f'/Videos/{row["source_id"]}/{media["Id"]}/Subtitles/{int(stream["Index"])}/Stream.ass'
                from media_server_http import request_url
                subtitle=getattr(type(client),'subtitle_ass',None)
                if callable(subtitle):data=subtitle(client,row['source_id'],str(media['Id']),int(stream['Index']))
                else:
                    request=Request(request_url(client,path))
                    request.add_unredirected_header('Authorization',client.authorization)
                    request.add_header('User-Agent','MIPSdvr/'+version())
                    with urlopen(request,timeout=20) as response:data=response.read(16*1024*1024+1)
                if len(data)>16*1024*1024:continue
                target=directory/f'{row["id"]}.{int(stream["Index"])}.ass'
                target.write_bytes(data);target.chmod(0o600);available.append(stream)
            except (OSError,ValueError):
                # Embedded tracks remain present in the downloaded original;
                # external tracks are offered only when their sidecar arrived.
                if not stream.get('IsExternal'):available.append(stream)
        row['media_source']['MediaStreams']=available
        if self.artwork:
            try:
                item={**row['item'],'Id':row['source_id'],'_opentivo_dvr':False}
                url=self.artwork.register(item,provider=True);key=url.rsplit('/',1)[-1].split('.')[0]
                data=self.artwork.image(key)
                target=self.folder(row['id'])/'cover.jpg';target.write_bytes(data);target.chmod(0o600)
            except (OSError,ValueError):pass

    def remove(self, identity):
        """Only a completed local copy; never delete the server's media."""
        folder=self.folder(identity)
        with _lock:
            job=_active.get(str(folder))
            if job and not job.done():raise ValueError('The download is still running')
            for name in ('media','media.part','cover.jpg','download.json'):
                path=folder/name
                if path.resolve().parent!=folder:raise ValueError('Invalid download path')
                path.unlink(missing_ok=True)
            if folder.exists():folder.rmdir()
