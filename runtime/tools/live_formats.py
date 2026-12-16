"""Bounded codec discovery and original-player compatibility for live inputs."""
from collections import OrderedDict
import hashlib
import json
import re
import subprocess
import threading
import time

_cache=OrderedDict()
_lock=threading.Lock()
_pending={}


def manifest_formats(media,manifest):
    """Use a complete selected AVC/AAC declaration without another reader.

    The ordinary FFmpeg demux probe still discovers actual stream parameters
    and late audio. This only avoids the separate compatibility ffprobe when
    the already-fetched selected master declares both codecs unambiguously.
    Unknown/missing codecs retain the existing discovery/conversion path.
    """
    streams=media.get('MediaStreams') or []
    if any(s.get('Type')=='Video' and s.get('Codec') for s in streams):return media
    if not isinstance(manifest,bytes) or len(manifest)>512*1024:return media
    try:text=manifest.decode('utf-8-sig')
    except UnicodeError:return media
    from hls_manifest import ATTR
    declarations=[dict(ATTR.findall(line.partition(':')[2])) for line in text.splitlines() if line.startswith('#EXT-X-STREAM-INF:')]
    if len(declarations)!=1:return media
    value=declarations[0].get('CODECS','')
    if len(value)<2 or value[0]!='"' or value[-1]!='"':return media
    codecs=[c.strip() for c in value[1:-1].split(',')]
    if len(codecs)!=2:return media
    profiles={66:('Baseline',8),77:('Main',8),88:('Extended',8),100:('High',8),110:('High10',10),122:('High422',10),244:('High444',10)}
    video=audio=None
    for codec in codecs:
        match=re.fullmatch(r'avc[13]\.([0-9a-fA-F]{6})',codec)
        if match:
            profile=profiles.get(int(match[1][:2],16))
            if video is not None or profile is None:return media
            video=dict(Type='Video',Codec='h264',Profile=profile[0],BitDepth=profile[1])
        elif codec in ('mp4a.40.2','mp4a.40.5','mp4a.40.29'):
            if audio is not None:return media
            audio=dict(Type='Audio',Codec='aac')
        else:return media
    if video is None or audio is None:return media
    if any(s.get('Type')=='Audio' and s.get('Codec') and s['Codec'].lower()!='aac' for s in streams):return media
    return dict(media,MediaStreams=[video,audio])


def formats(media,path,headers,client,identity,ffmpeg):
    streams=media.get('MediaStreams') or []
    if any(s.get('Type')=='Video' and s.get('Codec') for s in streams):return media
    key=hashlib.sha256((str(client.url)+'\0'+str(client.user_id)+'\0'+identity).encode()).hexdigest()
    # Four tuners can open the same programme together. Probe it once, with a
    # short deadline, rather than starting four extra network readers.
    with _lock:
        now=time.monotonic();cached=_cache.get(key)
        if cached and cached[0]>now:
            _cache.move_to_end(key);return dict(media,MediaStreams=cached[1])
        waiting=_pending.get(key)
        if waiting is None:_pending[key]=threading.Event()
    if waiting is not None:
        waiting.wait(8)
        with _lock:cached=_cache.get(key)
        return dict(media,MediaStreams=cached[1]) if cached else media
    result=[]
    try:
        command=[str(ffmpeg).replace('ffmpeg','ffprobe'),'-v','error','-rw_timeout','3000000',
                 '-analyzeduration','1500000','-probesize','1048576']
        if headers:command+=['-headers',''.join(f'{k}: {v}\r\n' for k,v in headers.items())]
        command+=['-show_entries','stream=codec_type,codec_name,profile,pix_fmt,bits_per_raw_sample,width,height,r_frame_rate',
                  '-of','json',path]
        from media_process import owned_command
        probe=subprocess.run(owned_command(command),stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=7)
        if probe.returncode==0 and len(probe.stdout)<=65536:
            for stream in json.loads(probe.stdout).get('streams') or []:
                if stream.get('codec_type') not in ('video','audio'):continue
                result.append(dict(Type=stream['codec_type'].title(),Codec=stream.get('codec_name'),
                    Profile=stream.get('profile'),PixelFormat=stream.get('pix_fmt'),
                    BitDepth=stream.get('bits_per_raw_sample'),Width=stream.get('width'),Height=stream.get('height')))
    except (OSError,ValueError,TypeError,AttributeError,subprocess.TimeoutExpired):pass
    finally:
        if not any(s.get('Type')=='Video' and s.get('Codec') for s in result):result=streams
        known=any(s.get('Type')=='Video' and s.get('Codec') for s in result)
        with _lock:
            _cache[key]=(time.monotonic()+(300 if known else 5),result)
            while len(_cache)>256:_cache.popitem(last=False)
            _pending.pop(key).set()
    return dict(media,MediaStreams=result)


def options(source):
    from playable_formats import VIDEO,AUDIO,video_stream
    video=video_stream(source);codec=str(video.get('Codec') or '').lower()
    profile=str(video.get('Profile') or '').lower().replace(' ','')
    try:deep=int(video.get('BitDepth') or 8)>8
    except (TypeError,ValueError):deep=False
    result=[]
    if codec and (codec not in VIDEO or deep or profile in ('high10','high422','high444')):
        # Keep the source's frame rate and dimensions; the tested live path
        # needs a low-delay encoder rather than VOD's slower preset.
        result+=['-c:v','libx264','-preset','ultrafast','-tune','zerolatency','-pix_fmt','yuv420p',
                 '-threads','4','-g','50','-bf','0','-crf','20']
    audio=next((s for s in source.get('MediaStreams') or [] if s.get('Type')=='Audio'),{})
    codec=str(audio.get('Codec') or '').lower()
    if codec and codec not in AUDIO:result+=['-c:a','aac','-b:a','192k','-ac:a','2']
    return result
