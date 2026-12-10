"""Jellyfin subtitle identities and the original player's local track choices."""
import hashlib,json,os,threading
from pathlib import Path
from urllib.parse import quote
from urllib.request import Request,urlopen
from app_identity import user_agent
from setup_linux_translation import data_root

_lock=threading.RLock()
_downloads={}


def repair_plain_ass_cache(path,stream):
    """Atomically repair previously cached converted cues when next selected."""
    from subtitle_style import clean_plain_ass,plain_text_source
    if not plain_text_source(stream):return
    with path.open('rb') as source:data=source.read(10*1024*1024+1)
    if len(data)>10*1024*1024:raise ValueError('Subtitle exceeds limit')
    cleaned=clean_plain_ass(data,stream)
    if cleaned==data:return
    pending=path.with_suffix(f'.{os.getpid()}.{threading.get_ident()}.clean.pending')
    try:
        pending.write_bytes(cleaned);pending.chmod(0o600);pending.replace(path)
    finally:pending.unlink(missing_ok=True)

def subtitle_title(stream):
    """Use the server's readable label; don't display generated codec dumps."""
    display=' '.join(str(stream.get('DisplayTitle') or '').split())
    if display and not display.casefold().startswith(('undefined','unknown','und -')):
        return display[:160]
    title=' '.join(str(stream.get('Title') or '').split())
    if title and not title.casefold().startswith(('undefined','unknown')):
        return title[:160]
    language=str(stream.get('Language') or '').lower().replace('_','-').split('-')[0]
    names={'en':'English','eng':'English','fr':'French','fra':'French','fre':'French',
           'es':'Spanish','spa':'Spanish','de':'German','deu':'German','ger':'German',
           'it':'Italian','ita':'Italian','pt':'Portuguese','por':'Portuguese',
           'nl':'Dutch','nld':'Dutch','dut':'Dutch','ja':'Japanese','jpn':'Japanese',
           'ko':'Korean','kor':'Korean','zh':'Chinese','zho':'Chinese','chi':'Chinese',
           'ar':'Arabic','ara':'Arabic','pl':'Polish','pol':'Polish','ru':'Russian','rus':'Russian'}
    label=names.get(language,language if language not in ('','und','undefined','unknown') else 'Unknown language')
    flags=[]
    if stream.get('IsHearingImpaired'):flags.append('SDH')
    if stream.get('IsForced'):flags.append('Forced')
    if stream.get('IsExternal'):flags.append('External')
    return label+(' ('+', '.join(flags)+')' if flags else '')
def run_directory():
    root=data_root();session=json.loads((root/'viewer-session.json').read_text())['session_id']
    directory=root/'linuxfs/sessions'/session/'run'
    if not directory.is_dir():raise OSError('No active firmware session')
    return directory

def selection(identity):
    try:
        parts=(run_directory()/'opente3-vod-subtitles').read_text().split()
        if len(parts)==3 and parts[0]==identity:return bool(int(parts[1])),int(parts[2])
    except (OSError,ValueError,KeyError):pass
    return False,-1

def _write(path,text,mode=0o644):
    pending=path.with_suffix(f'.{os.getpid()}.{threading.get_ident()}.tmp')
    pending.write_text(text,encoding='utf-8');pending.chmod(mode);pending.replace(path)

class Tracks:
    @staticmethod
    def text_stream(stream):
        return stream.get('IsTextSubtitleStream',stream.get('Codec') in ('subrip','srt','ass','ssa','webvtt','mov_text'))

    def selected_stream(self):
        enabled,index=self.choice
        return next((s for s in self.subtitles if enabled and int(s['Index'])==index),None)

    def server_overlay(self):
        stream=self.selected_stream()
        return bool(stream and stream.get('IsExternal') and not self.text_stream(stream))

    def video_mapping(self):
        stream=self.selected_stream()
        return [] if stream and not self.text_stream(stream) and not self.server_overlay() else ['-map','0:v:0?']

    def __init__(self,client,identity,media_source,*,native_controls=True):
        self.client,self.identity,self.media_source=client,identity,media_source
        self.subtitles=[s for s in media_source.get('MediaStreams',[]) if s.get('Type')=='Subtitle']
        if not native_controls:
            self.choice=(False,-1)
            return
        with _lock:
            directory=run_directory()
            try:active=(directory/'opente3-vod-active').read_text().strip()
            except OSError:active=identity
            if active!=identity:
                # A departing HTTP reader may finish opening after the next
                # film has claimed the native player. Do not replace its menu.
                self.choice=(False,-1);return
            rows=[identity]
            for stream in self.menu_order():
                title=subtitle_title(stream)
                rows.append(str(int(stream['Index']))+'\t'+title)
            _write(directory/'opente3-vod-subtitle-tracks.tsv','\n'.join(rows)+'\n')
            # The native audio chooser reads TvNpkAvailableStreams rather than
            # Jellyfin metadata. MPEG-TS output maps video first (PID 256),
            # followed by each audio stream in this exact order.
            from idl_wire import Codec
            try:codec=Codec(data_root()/'linuxfs/firmware/tvlib/idl/all.tvbin')
            except OSError:codec=None
            audio=[s for s in media_source.get('MediaStreams',[]) if s.get('Type')=='Audio']
            kinds={'aac':516,'ac3':513,'eac3':517,'mp2':515,'mp3':514}
            definitions=[]
            for ordinal,stream in enumerate(audio[:32]):
                language=(stream.get('Language') or 'und')[:3].lower()
                definitions.append({'.type':'TvNpkChannelStreamDefinition','pid':257+ordinal,
                    'language':int.from_bytes(language.encode('ascii',errors='ignore'),'big'),
                    'type':kinds.get(str(stream.get('Codec')).lower(),512),'hpkAvFormat':0,
                    'strLabel':stream.get('DisplayTitle') or stream.get('Title') or language,
                    'audioType':0,'audioServiceType':4})
            raw=(codec.encode({'.type':'TvNpkAvailableStreams','recordChannelId':0,'tuneEventId':0,
                              'sessionId':0,'vStreams':definitions}) if codec else b'')
            target=directory/f'opente3-vod-audio.{identity}.idl'
            pending=target.with_suffix('.tmp');pending.write_bytes(raw);pending.replace(target)
            state=directory/'opente3-vod-subtitles'
            try:existing=state.read_text().split()[0]
            except (OSError,IndexError):existing=None
            if existing!=identity:
                default=media_source.get('DefaultSubtitleStreamIndex',-1)
                if default is None:default=-1
                found=any(int(s['Index'])==int(default) for s in self.subtitles)
                # Off, but ready with the track a viewer most likely wants. The
                # first one can be "Forced - Czech": on, yet nothing to see.
                order=self.menu_order()
                index=int(default) if found else int(order[0]['Index']) if order else -1
                _write(state,f'{identity} {int(found)} {index}\n')
        self.choice=selection(identity)

    def subtitle_path(self,index):
        stream=next(s for s in self.subtitles if int(s['Index'])==index)
        # Jellyfin converts both embedded and sidecar text tracks to ASS.
        # Bitmap tracks use their embedded stream in the FFmpeg overlay path.
        if not self.text_stream(stream):
            return None,stream
        provider=hashlib.sha256(self.client.url.encode()).hexdigest()[:16]
        folder=data_root()/'jellyfin/subtitles'/provider;folder.mkdir(parents=True,exist_ok=True)
        target=folder/f'{self.identity}.{index}.ass'
        with _lock:download_lock=_downloads.setdefault(str(target),threading.Lock())
        with download_lock:
            if target.exists():
                repair_plain_ass_cache(target,stream)
                return target,stream
            local=self.media_source.get('_local_path')
            if local:
                if stream.get('IsExternal'):raise ValueError('Downloaded subtitle sidecar is unavailable')
                import subprocess,shutil
                pending=target.with_suffix(f'.{os.getpid()}.{threading.get_ident()}.pending.ass')
                result=subprocess.run([shutil.which('ffmpeg') or 'ffmpeg','-v','error','-nostdin','-i',local,
                    '-map',f'0:{index}','-c:s','ass','-f','ass','-y',str(pending)],
                    stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                    timeout=60,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
                if result.returncode or not pending.is_file():raise ValueError('Local subtitle extraction failed')
                pending.chmod(0o600);pending.replace(target)
                repair_plain_ass_cache(target,stream)
                return target,stream
            media=quote(str(self.media_source['Id']),safe='')
            subtitle=getattr(type(self.client),'subtitle_ass',None)
            if callable(subtitle):data=subtitle(self.client,self.identity,str(self.media_source['Id']),index)
            else:
                from media_server_http import request_url
                request=Request(request_url(self.client,f'Videos/{self.identity}/{media}/Subtitles/{index}/Stream.ass'),
                                headers={'Authorization':self.client.authorization,'User-Agent':user_agent()})
                with urlopen(request,timeout=15) as response:data=response.read(10*1024*1024+1)
            if len(data)>10*1024*1024:raise ValueError('Subtitle exceeds limit')
            if b'[Script Info]' not in data:raise ValueError('Jellyfin returned no ASS subtitles')
            from subtitle_style import clean_plain_ass
            data=clean_plain_ass(data,stream)
            pending=target.with_suffix(f'.{os.getpid()}.{threading.get_ident()}.pending')
            pending.write_bytes(data);pending.chmod(0o600);pending.replace(target)
        return target,stream

    def menu_order(self):
        """English first and forced tracks last. The menu starts on the first."""
        from playable_formats import english
        return sorted(self.subtitles,key=lambda s:(bool(s.get('IsForced')),not english(s)))

    def current_choice(self):return selection(self.identity)

    def prepare(self,choice):
        """Fetch the chosen text subtitles before the film has to restart."""
        enabled,index=choice
        if enabled and any(int(s['Index'])==index for s in self.subtitles):self.subtitle_path(index)

    def video_options(self,start_ms):
        enabled,index=self.choice
        if not enabled or not any(int(s['Index'])==index for s in self.subtitles):return ['-c:v','copy']
        if self.server_overlay():return ['-c:v','copy']
        path,stream=self.subtitle_path(index)
        offset=f'{start_ms/1000:.3f}'
        if path:
            # Our generated path has no quotes, colons or filter metacharacters.
            if any(c in str(path) for c in "':,;[]\\"):raise ValueError('Unsafe subtitle cache path')
            from subtitle_style import force_style,font_directory
            style=force_style(path,stream,self.media_source)
            subtitle_filter=f'subtitles=filename={path}'
            if style:
                fonts=font_directory()
                if fonts:
                    # These are original assets from the user's own VHD, not
                    # a font redistributed in the runtime or public source.
                    if any(c in str(fonts) for c in "':,;[]\\"):raise ValueError('Unsafe subtitle font path')
                    subtitle_filter+=f':fontsdir={fonts}'
                subtitle_filter+=f":force_style='{style}'"
            # TiVo's screen is 1280x720. Drawing on and encoding a 1080p film
            # took more than one processor core and made playback uneven.
            graph=f"scale=w='min(1280,iw)':h=-2,setpts=PTS+{offset}/TB,{subtitle_filter},setpts=PTS-{offset}/TB"
            filters=['-vf',graph]
        elif not stream.get('IsExternal'):
            filters=['-filter_complex',f"[0:v:0][0:{index}]overlay=eof_action=pass,scale=w='min(1280,iw)':h=-2[v]",'-map','[v]']
        else:raise ValueError('External bitmap subtitle requires a supported sidecar decoder')
        return [*filters,'-c:v','libx264','-preset','superfast','-crf','20','-tune','zerolatency',
                '-threads','4','-filter_threads','2','-g','50','-bf','0','-pix_fmt','yuv420p']
