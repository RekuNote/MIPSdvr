"""Disc images need a playable stream from their owning Jellyfin server.

Container describes the video inside an ISO, not the bytes returned by a static
file download. Keep ordinary files on their existing path. Never feed a raw
ISO/DVD/Blu-ray image to the local transport demuxer or change provider on retry.
"""
from urllib.parse import urlencode
import uuid


class DiscTransportError(ValueError):
    pass


def disc_image(source):
    video=str(source.get('VideoType') or '').casefold()
    iso=str(source.get('IsoType') or '').casefold()
    return video in ('iso','bluray','dvd','hd-dvd','hddvd') or iso in ('bluray','dvd','hd-dvd','hddvd')


def audio_stream(source):
    streams=[row for row in source.get('MediaStreams',[]) if isinstance(row,dict) and row.get('Type')=='Audio']
    wanted=source.get('DefaultAudioStreamIndex')
    return next((row for row in streams if row.get('Index')==wanted),streams[0] if streams else None)


def disc_tracks(source):
    """The progressive server stream carries the selected audio as AAC.

    Preserve the original subtitle indices for server-side rendering. Publish
    only the audio PID actually delivered, rather than five source-disc tracks.
    """
    selected=audio_stream(source)
    streams=[dict(row) for row in source.get('MediaStreams',[]) if isinstance(row,dict) and row.get('Type')!='Audio']
    if selected is not None:
        selected=dict(selected,Codec='aac',Channels=2)
        streams.append(selected)
    return dict(source,MediaStreams=streams)


def disc_url(client,identity,source,start_ms,subtitle_choice):
    if not disc_image(source):raise DiscTransportError('Disc transport requires disc metadata')
    if source.get('_local_path'):raise DiscTransportError('Disc image playback requires its owning Jellyfin server')
    if source.get('SupportsTranscoding') is False and source.get('SupportsDirectStream') is not True:
        raise DiscTransportError('Jellyfin does not offer a playable disc stream for this account')
    identity=uuid.UUID(str(identity)).hex
    media_source=str(source.get('Id') or '')
    if not media_source or len(media_source)>256 or any(c in media_source for c in '\r\n'):
        raise DiscTransportError('Invalid disc media source identity')
    if type(start_ms) is not int or start_ms<0:raise DiscTransportError('Invalid disc playback position')
    enabled,index=subtitle_choice
    available={row.get('Index') for row in source.get('MediaStreams',[]) if isinstance(row,dict) and row.get('Type')=='Subtitle'}
    subtitle=index if enabled and type(index) is int and index>=0 and index in available else -1
    query={'static':'false','mediaSourceId':media_source,'videoCodec':'h264','audioCodec':'aac',
           'enableAutoStreamCopy':'true','allowVideoStreamCopy':'false' if subtitle>=0 else 'true',
           'allowAudioStreamCopy':'true','videoBitRate':12000000,'audioBitRate':192000,'maxAudioChannels':2,
           'subtitleMethod':'Encode','subtitleStreamIndex':subtitle,'startTimeTicks':start_ms*10000,
           'copyTimestamps':'false','enableMpegtsM2TsMode':'false'}
    audio=audio_stream(source)
    if audio is not None and type(audio.get('Index')) is int and audio['Index']>=0:query['audioStreamIndex']=audio['Index']
    # Authentication is supplied separately by LibraryStream, from this exact
    # already-permitted client. No remote path, token query or fallback server.
    from media_server_http import request_url
    return request_url(client,'Videos/'+identity+'/stream.ts',**query)
