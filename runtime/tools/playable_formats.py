"""What the original player accepts, and how to convert everything else.

The firmware's transport player knows H.264 and MPEG-2 pictures with AAC, AC-3
and MPEG sound. DivX, HEVC, VC-1, AV1, E-AC-3, DTS, TrueHD, FLAC and the rest
were copied through unchanged and played black or silent.
"""
import os

VIDEO={'h264','mpeg2video'}
# E-AC-3 is absent: the player opens its picture but never starts its sound.
AUDIO={'aac','ac3','mp2','mp3'}


def video_stream(source):
    return next((row for row in source.get('MediaStreams') or [] if isinstance(row,dict) and row.get('Type')=='Video'
                 and not row.get('IsAttachedPic') and str(row.get('Codec') or '').lower() not in ('mjpeg','png','bmp','gif')),{})


def audio_streams(source):
    """Sound inside the file, in the order FFmpeg's 0:a maps it."""
    rows=[row for row in source.get('MediaStreams') or [] if isinstance(row,dict) and row.get('Type')=='Audio' and not row.get('IsExternal')]
    return sorted(rows,key=lambda row:row.get('Index') if type(row.get('Index')) is int else 0)


def needs_video(source):
    # A server that has not examined a file reports no codec: try it unchanged.
    codec=str(video_stream(source).get('Codec') or '').lower()
    return bool(codec) and codec not in VIDEO


def server_should_convert(source,cores=None):
    """4K and HDR need the server's scaling and colours; small machines need its CPU."""
    if source.get('SupportsTranscoding') is False or not needs_video(source):return False
    video=video_stream(source)
    return (int(video.get('Height') or 0)>1088 or int(video.get('Width') or 0)>1920 or
            str(video.get('VideoRange') or '').upper()=='HDR' or (cores or os.cpu_count() or 1)<=2)


def local_video_options():
    # The TiVo screen is 1280x720; never enlarge, and keep the film's shape.
    return ['-vf',"scale=w='min(1280,iw)':h=-2,format=yuv420p",'-c:v','libx264','-preset','veryfast','-crf','20',
            '-threads','4','-g','50','-bf','0']


def audio_options(source):
    result=['-c:a','copy']
    for number,row in enumerate(audio_streams(source)):
        codec=str(row.get('Codec') or '').lower()
        if codec and codec not in AUDIO:result+=[f'-c:a:{number}','aac',f'-b:a:{number}','192k',f'-ac:a:{number}','2']
    return result


def delivered(source):
    """The same source with the sound types the player will really receive."""
    rows=[dict(row,Codec='aac',Channels=2) if isinstance(row,dict) and row.get('Type')=='Audio' and row.get('Codec')
          and str(row['Codec']).lower() not in AUDIO else row for row in source.get('MediaStreams') or []]
    return dict(source,MediaStreams=rows)


def dvd_duration_ms(source):
    """A DVD image's real length when the server measured only its menu.

    DVDs carry at most about 10 Mbit/s. A 4.6 GB disc listed as two minutes
    would be cut off there, so estimate from its size instead.
    """
    listed=int(source.get('RunTimeTicks') or 0)//10_000;size=int(source.get('Size') or 0)
    if str(source.get('IsoType') or '').lower()!='dvd' or not size:return listed
    return listed if listed and size*8/listed<15_000 else int(size*8/5_000)
