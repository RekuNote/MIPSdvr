"""Map authorized source metadata onto the selected Blu-ray title's PID table.

Container stream positions can change between disc probing and title selection.
Use the selected playlist's transport PIDs for FFmpeg, and fail an inconsistent
table rather than silently selecting another language or subtitle.
"""
from dataclasses import dataclass


class DiscTrackError(ValueError):
    pass


_CODECS={0x1:'mpeg1video',0x2:'mpeg2video',0x1b:'h264',0x24:'hevc',0xea:'vc1',
         0x3:'mp2',0x4:'mp2',0xf:'aac',0x11:'aac',0x80:'pcm_bluray',0x81:'ac3',0x82:'dts',
         0x83:'truehd',0x84:'eac3',0x85:'dts',0x86:'dts',0x90:'pgssub'}
_KNOWN={'Video':{'mpeg1video','mpeg2video','h264','hevc','vc1'},
        'Audio':{'mp2','aac','pcmbluray','ac3','dts','truehd','eac3'},
        'Subtitle':{'pgssub'}}


def _pid(row):
    value=row.get('pid')
    if type(value) is not int or not 0x20<=value<0x1fff:
        raise DiscTrackError('Invalid selected-title transport PID')
    return value


def _codec(value):
    value=str(value or '').casefold().replace('-','').replace('_','')
    return {'avc':'h264','h265':'hevc','dtshd':'dts','dtshdma':'dts',
            'pgs':'pgssub','hdmvpgssubtitle':'pgssub','lpcm':'pcmbluray'}.get(value,value)


def _language(value):
    value=str(value or '').casefold().strip('\0 ')
    return {'en':'eng','fr':'fra','fre':'fra','de':'deu','ger':'deu','ja':'jpn',
            'es':'spa','it':'ita','und':'','unknown':'','undefined':'','unreported':''}.get(value,value)


def input_options():
    """The selected title already supplies a known MPEG-TS/M2TS transport."""
    return ['-f','mpegts','-probesize','2097152','-analyzeduration','1000000']


def _table(source,kind,navrows):
    # A playlist's ordered stream table and the source probe describe the same
    # elementary streams. Metadata Index orders each kind, not an assumed PID.
    rows=[row for row in source.get('MediaStreams',[]) if isinstance(row,dict)
          and row.get('Type')==kind and not row.get('IsExternal')]
    if any(type(row.get('Index')) is not int or row['Index']<0 for row in rows):
        raise DiscTrackError('Invalid source stream identity')
    rows.sort(key=lambda row:row['Index'])
    if len(rows)!=len(navrows) or len(rows)>32:
        raise DiscTrackError('Source and selected-title stream counts differ')
    found={}
    for source_row,nav in zip(rows,navrows):
        source_codec=_codec(source_row.get('Codec'))
        coding=nav.get('coding_type')
        nav_codec=_codec(_CODECS.get(coding)) if type(coding) is int else ''
        if source_codec not in _KNOWN[kind] or nav_codec not in _KNOWN[kind]:
            raise DiscTrackError('Source or selected-title stream codec is unclassified')
        if source_codec!=nav_codec:
            raise DiscTrackError('Source and selected-title stream codecs differ')
        source_language=_language(source_row.get('Language'))
        nav_language=_language(nav.get('language') or nav.get('lang'))
        if source_language and nav_language and source_language!=nav_language:
            raise DiscTrackError('Source and selected-title stream languages differ')
        index=source_row['Index']
        if index in found:raise DiscTrackError('Duplicate source stream identity')
        found[index]=_pid(nav)
    return found


@dataclass(frozen=True)
class DiscTrackMap:
    video_pid:int
    audio_pid:int|None
    subtitle_pids:dict

    def video_mapping(self):return ['-map',f'0:i:{self.video_pid}']
    def audio_mapping(self):return ['-map',f'0:i:{self.audio_pid}'] if self.audio_pid is not None else ['-an']


def map_tracks(source,title):
    video=title.get('video') or []
    if len(video)!=1:raise DiscTrackError('Selected title requires exactly one video stream')
    mapped_video=_table(source,'Video',video)
    if len(mapped_video)!=1:raise DiscTrackError('Source requires exactly one video stream')
    video_pid=next(iter(mapped_video.values()))
    audio=_table(source,'Audio',title.get('audio') or [])
    subtitles=_table(source,'Subtitle',title.get('pg') or [])
    wanted=source.get('DefaultAudioStreamIndex')
    if wanted is not None and (type(wanted) is not int or wanted < -1):
        raise DiscTrackError('Invalid selected source audio identity')
    if wanted in (None,-1):wanted=next(iter(audio),None)
    if wanted is not None and wanted not in audio:
        raise DiscTrackError('Selected source audio is absent from the title')
    pids=[video_pid,*audio.values(),*subtitles.values()]
    if len(set(pids))!=len(pids):raise DiscTrackError('Duplicate selected-title transport PID')
    return DiscTrackMap(video_pid,audio.get(wanted),subtitles)


def enrich_languages(source,title):
    """Fill absent languages from the validated title, preserving real labels.

    Matching still relies on ordered metadata Index, count and known codecs
    when the server omits languages; these filled labels are not independent
    evidence of agreement. Duplicate PG languages remain distinct indices.
    """
    names={'eng':'English','spa':'Spanish','por':'Portuguese','cat':'Catalan',
           'fra':'French','deu':'German','jpn':'Japanese','ita':'Italian'}
    def meaningful(value):
        text=' '.join(str(value or '').split()).casefold()
        return bool(text and text not in ('und','undefined','unknown','unreported') and
            not text.startswith(('undefined -','unknown -','unreported -','und -')))
    streams=[dict(row) for row in source.get('MediaStreams',[]) if isinstance(row,dict)]
    result=dict(source,MediaStreams=streams)
    for kind,key in (('Audio','audio'),('Subtitle','pg')):
        rows=sorted((row for row in streams if row.get('Type')==kind and not row.get('IsExternal')),key=lambda row:row['Index'])
        _table(source,kind,title.get(key) or [])
        for row,nav in zip(rows,title.get(key) or []):
            lang=_language(nav.get('lang') or nav.get('language'))
            if _language(row.get('Language')) or not lang:continue
            row['Language']=lang
            if kind=='Audio':
                if not meaningful(row.get('DisplayTitle')):
                    row['DisplayTitle']=row['Title'] if meaningful(row.get('Title')) else names.get(lang,lang)+' AAC'
            else:
                # The existing subtitle label builder adds language/SDH/Forced
                # flags when no meaningful provider title is supplied.
                for field in ('DisplayTitle','Title'):
                    if field in row and not meaningful(row[field]):row.pop(field)
    return result


def video_options(tracks,mapping,start_ms):
    """Keep native menu identities while addressing embedded PGS by PID."""
    stream=tracks.selected_stream()
    if not stream:return ['-c:v','copy']
    if stream.get('IsExternal') or tracks.text_stream(stream):
        if tracks.server_overlay():
            raise DiscTrackError('External bitmap disc subtitles are unavailable')
        return tracks.video_options(start_ms)
    pid=mapping.subtitle_pids.get(stream.get('Index'))
    if pid is None or _codec(stream.get('Codec'))!='pgssub':
        raise DiscTrackError('Selected disc subtitle is absent or unsupported')
    graph=f'[0:i:{mapping.video_pid}][0:i:{pid}]overlay=eof_action=pass[v]'
    return ['-filter_complex',graph,'-map','[v]','-c:v','libx264','-preset','veryfast',
            '-crf','20','-tune','zerolatency','-threads','2','-filter_threads','2',
            '-g','50','-bf','0','-pix_fmt','yuv420p']
