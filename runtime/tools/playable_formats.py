"""What the original player accepts, and how to convert everything else.

The firmware's transport player knows H.264 and MPEG-2 pictures with AAC, AC-3
and MPEG sound. DivX, HEVC, VC-1, AV1, E-AC-3, DTS, TrueHD, FLAC and the rest
were copied through unchanged and played black or silent.
"""
import os,re
from host_performance import low_end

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


def english(row):
    return str(row.get('Language') or '').lower().replace('_','-').split('-')[0] in ('en','eng')


def _extra(row):
    """Commentary and described tracks are never the film's main sound."""
    return bool(re.search(r'comment|descri|visually',f"{row.get('Title') or ''} {row.get('DisplayTitle') or ''}",re.I))


def prefer_english(source):
    """Start with English sound, the language of the original menus.

    A file with 26 languages in alphabetical order marked Catalan as default.
    Without a known English track the file's own default stays. Subtitles in
    another language are not switched on by themselves.
    """
    result=dict(source);rows=[row for row in audio_streams(source) if type(row.get('Index')) is int]
    best=next((row for row in rows if english(row) and not _extra(row)),None)
    if best:result['DefaultAudioStreamIndex']=best['Index']
    subtitle=next((row for row in source.get('MediaStreams') or [] if isinstance(row,dict) and row.get('Type')=='Subtitle'
                   and row.get('Index')==source.get('DefaultSubtitleStreamIndex')),None)
    if subtitle and str(subtitle.get('Language') or 'und').lower() not in ('und','unknown') and not english(subtitle):
        result['DefaultSubtitleStreamIndex']=-1
    return result


def chosen_audio(source,cores=None):
    """(tracks to send, whether the file's own order is kept).

    The player starts with the first track. Converting dozens of languages at
    once wastes the processor, so send the likely ones.
    """
    rows=audio_streams(source);limit=2 if (cores<=2 if cores is not None else low_end()) else 6
    if any(type(row.get('Index')) is not int for row in rows):return rows,True
    default=source.get('DefaultAudioStreamIndex')
    order=sorted(rows,key=lambda row:(row['Index']!=default,not english(row) or _extra(row),not row.get('IsDefault'),row['Index']))
    if len(rows)<=limit and (not rows or rows[0]['Index']==order[0]['Index']):return rows,True
    return order[:limit],False


def audio_mapping(source):
    rows,unchanged=chosen_audio(source)
    return ['-map','0:a?'] if unchanged else [word for row in rows for word in ('-map',f"0:{row['Index']}?")]


def needs_video(source):
    # A server that has not examined a file reports no codec: try it unchanged.
    codec=str(video_stream(source).get('Codec') or '').lower()
    return bool(codec) and codec not in VIDEO


def server_should_convert(source,cores=None):
    """4K and HDR need the server's scaling and colours; small machines need its CPU."""
    if source.get('SupportsTranscoding') is False or not needs_video(source):return False
    video=video_stream(source)
    return (int(video.get('Height') or 0)>1088 or int(video.get('Width') or 0)>1920 or
            str(video.get('VideoRange') or '').upper()=='HDR' or (cores<=2 if cores is not None else low_end()))


def local_video_options():
    # The TiVo screen is 1280x720; never enlarge, and keep the film's shape.
    return ['-vf',"scale=w='min(1280,iw)':h=-2,format=yuv420p",'-c:v','libx264','-preset','veryfast','-crf','20',
            '-threads','4','-g','50','-bf','0']


def converted_input(source):
    """How much of a server-converted stream FFmpeg examines first.

    It always reads the whole amount for MPEG-TS. A DVD can open with half a
    minute of silence, and its sound must be found; other films start at once.
    """
    if source.get('_dvd'):return ['-f','mpeg','-probesize',str(4<<20),'-analyzeduration','3000000']
    dvd=str(source.get('IsoType') or '').lower()=='dvd'
    return ['-f','mpegts','-probesize',str(32<<20 if dvd else 2<<20),'-analyzeduration','30000000' if dvd else '1500000']


def conversion_rate(source):
    """The film's own picture rate, at most 30.

    Servers list a 23.976 disc as 47.952. Asking only for "30 or less" turned
    its 24 pictures into 30 by repeating every fourth one, a visible stutter.
    """
    video=video_stream(source);rates=[]
    for key in ('AverageFrameRate','RealFrameRate'):
        try:rate=float(video.get(key) or 0)
        except (TypeError,ValueError):continue
        if 10<=rate<=125:rates.append(rate)
    if not rates:return 30
    rate=min(rates)
    while rate>30.01:rate/=2
    return round(rate,3)


def audio_options(source):
    result=['-c:a','copy']
    for number,row in enumerate(chosen_audio(source)[0]):
        codec=str(row.get('Codec') or '').lower()
        if codec and codec not in AUDIO:result+=[f'-c:a:{number}','aac',f'-b:a:{number}','192k',f'-ac:a:{number}','2']
    return result


def delivered(source):
    """The same source with the sound types the player will really receive."""
    sound=[dict(row,Codec='aac',Channels=2) if row.get('Codec') and str(row['Codec']).lower() not in AUDIO else row
           for row in chosen_audio(source)[0]]
    others=[row for row in source.get('MediaStreams') or [] if not (isinstance(row,dict) and row.get('Type')=='Audio')]
    return dict(source,MediaStreams=others+sound)


def dvd_duration_ms(source):
    """A DVD image's real length when the server measured only its menu.

    DVDs carry at most about 10 Mbit/s. A 4.6 GB disc listed as two minutes
    would be cut off there, so estimate from its size instead.
    """
    listed=int(source.get('RunTimeTicks') or 0)//10_000;size=int(source.get('Size') or 0)
    if source.get('_dvd'):return listed
    if str(source.get('IsoType') or '').lower()!='dvd' or not size:return listed
    return listed if listed and size*8/listed<15_000 else int(size*8/5_000)
