"""Permission-checked PC files for the existing original VOD transport.

The compatibility client never connects directly to a PC or knows its bearer.
Its URLs are fixed loopback routes owned by the paired companion registry.
"""
import collections, json, math, subprocess, threading, time
from desktop_libraries import Bridge, identity, native_item

_lock=threading.RLock();_probes=collections.OrderedDict();_slots=threading.BoundedSemaphore(2)


class Client:
    pc_library=True
    authorization=''
    user_id='pc-local'
    def __init__(self,key,bridge=None,*,native_transport=True):
        self.identity=identity(key);self.bridge=bridge or Bridge()
        self.native_transport=native_transport
        self.url=self.bridge.base+'/playback'
        self.current()
    def current(self):
        value=self.bridge.resolve(self.identity)
        if value['item']['type'] not in ('Movie','Episode'):raise PermissionError('Choose a movie or episode from the PC')
        return value['device_id'],value['item']
    def probe(self):
        pc,item=self.current();key=(self.identity,item.get('modified_at'),item.get('size_bytes'))
        with _lock:
            saved=_probes.get(key)
            if saved and time.monotonic()-saved[0]<300:return dict(saved[1])
        if not _slots.acquire(timeout=1):raise BlockingIOError('Media inspection is busy')
        try:
            result=subprocess.run(['/usr/bin/ffprobe','-v','error','-rw_timeout','10000000','-show_streams','-show_format','-of','json',
                                   self.bridge.media_url(self.identity,'file')],capture_output=True,timeout=15)
            if result.returncode or len(result.stdout)>1024*1024:raise ValueError('The PC media file could not be inspected')
            raw=json.loads(result.stdout)
            listed=item.get('duration_seconds') if item.get('container')=='ts' else 0
            # A recording in several parts has gaps in its own clock.
            duration=float(listed or (raw.get('format') or {}).get('duration') or item.get('duration_seconds') or 0)
            if not math.isfinite(duration) or not 0<duration<=7*86400:raise ValueError('The PC media has no valid duration')
            streams=[];default=-1
            for stream in (raw.get('streams') or [])[:64]:
                kind={'video':'Video','audio':'Audio','subtitle':'Subtitle'}.get(stream.get('codec_type'))
                if kind is None:continue
                tags=stream.get('tags') or {};disposition=stream.get('disposition') or {}
                value=dict(Index=int(stream['index']),Type=kind,Codec=str(stream.get('codec_name') or '')[:32],
                           IsExternal=False,IsDefault=bool(disposition.get('default')))
                for source,target in [('language','Language'),('title','Title')]:
                    if tags.get(source):value[target]=str(tags[source])[:160]
                for source,target in [('width','Width'),('height','Height'),('channels','Channels')]:
                    if type(stream.get(source)) is int:value[target]=max(0,min(65536,stream[source]))
                if kind=='Subtitle':
                    value['IsTextSubtitleStream']=value['Codec'] in ('subrip','srt','ass','ssa','webvtt','mov_text')
                    if value['IsDefault']:default=value['Index']
                streams.append(value)
            if not any(s['Type']=='Video' for s in streams):raise ValueError('The PC item has no video stream')
            media=dict(Id=self.identity,RunTimeTicks=int(duration*10000000),MediaStreams=streams,DefaultSubtitleStreamIndex=default)
            if item.get('container')=='ts':media['Container']='ts'
            with _lock:
                _probes[key]=(time.monotonic(),media);_probes.move_to_end(key)
                while len(_probes)>256:_probes.popitem(last=False)
            return dict(media)
        except (OSError,ValueError,KeyError,subprocess.SubprocessError):raise ValueError('The PC media file is unavailable') from None
        finally:_slots.release()
    def get(self,path,**params):
        pc,item=self.current()
        if path=='Users/'+self.user_id:
            return {'Policy':{'IsDisabled':False,'EnableMediaPlayback':True,'EnableContentDownloading':True}}
        if path in ('Users/'+self.user_id+'/Items/'+self.identity,'Items/'+self.identity):return native_item(pc,item)
        if path=='Items/'+self.identity+'/PlaybackInfo':
            media=self.probe()
            # PC inputs are transcoded to AAC for native MPEG-TS. Track labels
            # describe that actual transport; retained downloads keep raw info.
            if self.native_transport:
                media['MediaStreams']=[{**s,**({'Codec':'aac'} if s['Type']=='Audio' else {})} for s in media['MediaStreams']]
                media['_local_path']=self.bridge.media_url(self.identity,'file')
            return {'MediaSources':[media]}
        raise ValueError('Unsupported PC playback query')


def client_or_none(key,bridge=None):
    try:return Client(key,bridge)
    except KeyError:return None
