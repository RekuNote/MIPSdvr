"""Bounded codec discovery and original-player compatibility for live inputs."""
from collections import OrderedDict
import hashlib
import json
import subprocess
import threading
import time

_cache=OrderedDict()
_lock=threading.Lock()
_pending={}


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
