"""Owned native notification images: cached posters and real channel frames."""
from collections import OrderedDict
import hashlib
import io
import json
import os
from pathlib import Path
import re
import threading
import time

MAX_IMAGE=2*1024*1024
IDENTITY=re.compile(r'tivo:rc\.[1-9][0-9]{0,9}')


def native_id(value):
    return isinstance(value,str) and bool(IDENTITY.fullmatch(value)) and int(value.split('.')[-1])<=2147483647


def jpeg(raw):
    if not isinstance(raw,bytes) or not 4<=len(raw)<=MAX_IMAGE or not raw.startswith(b'\xff\xd8') or not raw.endswith(b'\xff\xd9'):
        raise KeyError('Recording image unavailable')
    from PIL import Image
    with Image.open(io.BytesIO(raw)) as image:
        if image.format!='JPEG' or not 0<image.width<=4096 or not 0<image.height<=2160 or image.width*image.height>4096*2160:
            raise KeyError('Recording image unavailable')
        image.verify()
    return raw


class RecordingArt:
    def __init__(self,service,clock=time.monotonic):
        self.service=service;self.data=Path(service.data);self.clock=clock
        self.lock=threading.Lock();self.capture=threading.BoundedSemaphore(1)
        self.owned={};self.cache=OrderedDict()

    def channels(self):
        """Use the current native index and existing UUID map, never a search."""
        try:
            path=self.data/'viewer-session.json'
            if path.stat().st_size>65536:return {}
            session=json.loads(path.read_text())['session_id']
            if not isinstance(session,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,96}',session):return {}
            for path in (self.data/'jellyfin/jellyfin-channel-map.tsv',
                         self.data/'linuxfs/sessions'/session/'run/opente3-channel-index.tsv'):
                if not path.is_file() or path.stat().st_size>2*1024*1024:return {}
            native=set();identities=set()
            for line in path.read_text().splitlines():
                identity,a,b,bits=map(int,line.split())
                if (not 0<identity or not 0<a<=65535 or not 0<=b<=32767 or
                        identity in identities or (a,b) in native or len(native)>=10000):return {}
                identities.add(identity);native.add((a,b))
            if not native:return {}
            from live_selection import snapshot
            rows,hidden,unavailable=snapshot(self.data)
            return {str(a)+('.'+str(b) if b else ''):identity for a,b,identity in rows[:10000]
                    if (a,b) in native and re.fullmatch('[0-9a-f]{32}',identity) and (a,b) not in hidden and identity not in unavailable}
        except (OSError,ValueError,KeyError,TypeError):return {}

    def poster(self,detail):
        """Only a JPEG already prepared for a current account and native work."""
        try:
            from native_recording_metadata import query_title,title_key
            from jellyfin_library_cache import account_key
            from art_crop import profile_version
            source=self.service.media.source()
            owners=getattr(source,'sources',None) or [(getattr(source,'provider_section','jellyfin'),source)]
            live=getattr(source,'live_tv',None)
            clients=[owner.client for section,owner in owners if hasattr(owner,'client') and (live is None or section in live)]
            accounts=list(dict.fromkeys(account_key(client) for client in clients))
            art_accounts=list(dict.fromkeys(account_key(owner.client) for _,owner in owners if hasattr(owner,'client')))
            name=query_title(detail.get('title') or '')
            if not name:return None
            kind='Movie' if detail.get('collectionType')=='movie' else 'Series'
            year=detail.get('movieYear') if kind=='Movie' else None
            if type(year) is not int or not 1000<=year<=2999:year=None
            root=Path(os.environ.get('OPENTE3_LIBRARY_CACHE') or self.data/'jellyfin/library-cache')
            revision={key:None for key in ('ImageTags','SeriesPrimaryImageTag','ParentPrimaryImageTag','DateLastSaved','Name','SeriesName')}
            for account in accounts:
                key=hashlib.sha256(json.dumps((account,kind,title_key(name),year)).encode()).hexdigest()
                metadata=self.data/'jellyfin/native-recording-metadata'/(key+'.json')
                if metadata.is_symlink() or not metadata.is_file() or metadata.stat().st_size>65536:continue
                found=json.loads(metadata.read_text()).get('metadata') or {}
                if title_key(str(found.get('Name') or ''))!=title_key(name):continue
                if year and found.get('ProductionYear') not in (None,year):continue
                image=hashlib.md5((profile_version(name)+':native-provider:'+key).encode()).hexdigest()
                digest=hashlib.sha256((image+json.dumps(revision,sort_keys=True)).encode()).hexdigest()
                # Native future artwork uses the artwork service's account;
                # accept only currently configured accounts, never old caches.
                for art_account in art_accounts:
                    path=root/art_account/'artwork'/(digest+'.jpg')
                    if path.is_symlink() or not path.is_file() or path.stat().st_size>MAX_IMAGE:continue
                    if path.resolve().is_relative_to(root.resolve()):return path
        except (OSError,ValueError,KeyError,TypeError,AttributeError):pass
        return None

    def decorate(self,value,private):
        channels=self.channels() if any(row.get('state')=='recording' for row in private.values()) else {}
        owned={}
        for row in value['items']:
            identity=row['id'];item=dict(private[identity])
            if row['state']=='saved':
                path=self.poster(item.get('detail') or {})
                if path is not None:
                    item['poster']=path;row['art_url']='/v1/notification-recordings/'+identity+'/art'
            else:
                number=str(item.get('channel_number') or '')
                if re.fullmatch(r'[1-9][0-9]{0,4}(?:\.[0-9]{1,5})?',number):
                    number=number.removesuffix('.0');channel=channels.get(number)
                    if channel:
                        item['channel_id']=channel;row['screenshot_url']='/v1/notification-recordings/'+identity+'/frame'
            owned[identity]=item
        with self.lock:self.owned=owned
        return value

    def image(self,identity,kind,authorization='',port=11440):
        if not native_id(identity) or kind not in ('art','frame'):raise KeyError('Unknown recording image')
        # Refresh only the already supported private SQL/activity snapshots.
        value=self.service.recording_status()
        if value.get('available') is not True:raise KeyError('Recording unavailable')
        field='art_url' if kind=='art' else 'screenshot_url'
        route='/v1/notification-recordings/'+identity+'/'+kind
        if not any(row.get('id')==identity and row.get(field)==route for row in value.get('items',[])):
            raise KeyError('Recording image unavailable')
        with self.lock:item=dict(self.owned.get(identity) or {})
        if kind=='art':
            if item.get('state')!='saved' or not item.get('poster'):raise KeyError('Recording artwork unavailable')
            path=item['poster']
            if path.is_symlink() or path.stat().st_size>MAX_IMAGE:raise KeyError('Recording artwork unavailable')
            return jpeg(path.read_bytes()),'image/jpeg'
        channel=item.get('channel_id')
        if item.get('state')!='recording' or not channel:raise KeyError('Recording frame unavailable')
        generation=getattr(self.service.media,'generation',lambda:None)()
        cache_key=(identity,channel,item.get('start_time'),generation)
        with self.lock:
            cached=self.cache.get(cache_key)
            if cached and self.clock()-cached[0]<45:
                if cached[1] is None:raise KeyError('Recording frame unavailable')
                return cached[1],'image/jpeg'
        if not self.capture.acquire(blocking=False):raise KeyError('Recording frame capture busy')
        raw=None;payload=None
        try:
            from desktop_media import player_frame
            raw=player_frame(channel,data=self.data)
            if raw is None:
                # The existing authenticated media gateway owns an independent
                # LiveStream and closes it when thumbnail's private pipe exits.
                # No remote key, tune operation or now-playing marker is used.
                if not authorization.startswith('Bearer ') or len(authorization)>128 or type(port) is not int or not 0<port<65536:
                    raise KeyError('Recording frame unavailable')
                media=self.service.media;source=media.source();client=source.client_for(channel)
                section=next((name for name,owner in getattr(source,'sources',[]) if owner.client is client),getattr(source,'provider_section','jellyfin'))
                dto=media.remember({'Id':channel,'Type':'TvChannel','Name':item.get('title') or '', '_server':section},'live',client=client,source_context=source)
                media_id=dto.get('id','')
                if not re.fullmatch('[0-9a-f]{32}',media_id):raise KeyError('Recording frame unavailable')
                from media_thumbnail import thumbnail
                raw=thumbnail({'source':'http://127.0.0.1:'+str(port)+'/v1/media/'+media_id+'/stream','authorization':authorization})
            payload=jpeg(raw)
            return payload,'image/jpeg'
        finally:
            with self.lock:
                self.cache[cache_key]=(self.clock() if payload is not None else self.clock()-40,payload)
                while len(self.cache)>8:self.cache.popitem(last=False)
            self.capture.release()
