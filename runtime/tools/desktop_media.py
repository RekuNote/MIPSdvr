"""Authenticated Desktop views of the device's existing provider inventory."""
import collections,json,os,re,socket,sqlite3,threading,time,uuid
from datetime import datetime,timedelta,timezone
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request,urlopen
from app_identity import user_agent

DATA=Path('/var/lib/opente3')

def iso(value):return value.astimezone(timezone.utc).isoformat().replace('+00:00','Z')


def player_frame(channel_id,data=DATA,port=11414):
    """JPEG of the TiVo's decoded video when it is playing this live channel.

    Reads the decoded video plane (linux_video.LinuxVideoPlane) only while the
    session's live channel is this one; other channels have no frame."""
    if not channel_id:return None
    try:
        session=json.loads((Path(data)/'viewer-session.json').read_text())['session_id']
        playing=(Path(data)/'linuxfs/sessions'/session/'run/opente3-live-channel').read_text().split()[2]
        current=json.loads((Path(data)/'jellyfin/current-media.json').read_text())
        if playing!=uuid.UUID(channel_id).hex or current.get('kind')!='live' or current.get('session')!=session:return None
        from linux_video import LinuxVideoPlane
        import io
        from PIL import Image
        plane=LinuxVideoPlane(port)
        try:video=plane.capture()
        finally:plane.close()
        if not video or not video.get('visible') or not video.get('pixels'):return None
        image=Image.frombytes('RGBA',video['size'],video['pixels'],'raw','BGRA',video['pitch'],1).convert('RGB')
        out=io.BytesIO();image.save(out,'JPEG',quality=90);return out.getvalue()
    except (OSError,ValueError,KeyError,IndexError,ImportError):return None


def channel_logo_card(channel_id,name='',data=DATA):
    """A 480x360 card with the channel's guide logo (channel_logos.py cache).

    Used for live programmes that have no artwork of their own."""
    if not channel_id:return None
    try:
        from live_selection import snapshot
        native=snapshot(data)[0]
        key=uuid.UUID(channel_id).hex
        major=next((a for a,b,identity in native if identity==key),None)
        if major is None:return None
        path=Path(data)/'jellyfin/logos'/f'{major}.png'
        import io
        from PIL import Image,ImageDraw,ImageFont
        card=Image.new('RGB',(480,360),(11,36,65))
        if path.is_file():
            logo=Image.open(path).convert('RGBA')
            scale=min(360/logo.width,150/logo.height)
            logo=logo.resize((max(1,round(logo.width*scale)),max(1,round(logo.height*scale))),Image.Resampling.LANCZOS)
            card.paste(logo,((480-logo.width)//2,(360-logo.height)//2),logo)
        else:
            # No logo in Jellyfin: the channel number and name, like the guide.
            draw=ImageDraw.Draw(card)
            def font(size):
                for name in ('/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf','DejaVuSans-Bold.ttf','arialbd.ttf'):
                    try:return ImageFont.truetype(name,size)
                    except OSError:continue
                return ImageFont.load_default()
            draw.text((240,150),str(major),font=font(110),fill=(226,238,250),anchor='mm')
            if name:
                label=name if len(name)<=22 else name[:21]+'â€¦'
                draw.text((240,262),label,font=font(34),fill=(168,196,224),anchor='mm')
        out=io.BytesIO();card.save(out,'JPEG',quality=90);return out.getvalue()
    except (OSError,ValueError,KeyError,sqlite3.Error):return None


def playing_channel(data=DATA):
    """(number, changed_at) of the live channel now streaming, or (None, 0).

    jellyfin_media writes <session>/run/opente3-live-channel ("major minor id")
    whenever the original Live TV starts a channel's stream.
    """
    try:
        session=json.loads((Path(data)/'viewer-session.json').read_text())['session_id']
        path=Path(data)/'linuxfs/sessions'/session/'run/opente3-live-channel'
        major,minor=path.read_text().split()[:2]
        return (major if minor in ('0','') else major+'.'+minor),path.stat().st_mtime
    except (OSError,ValueError,KeyError,IndexError):return None,0


def tune_live(channel,port=31340,deadline=20,press=None,playing=None,sleep=time.sleep,clock=time.monotonic,now=time.time):
    """Show Live TV and tune it with the original number keys, then confirm.

    The firmware refuses SETCH under translation ("CH_FAILED NO_LIVE": live
    video is the Jellyfin transport, not its tuner), and number keys typed
    before Live TV has started are lost. So: press Live TV, wait for its
    stream to start, type the number, and confirm the stream switched.
    """
    if not re.fullmatch(r'[0-9]{1,5}(?:\.0+)?',channel):
        raise ValueError('Only whole channel numbers can be tuned from here')
    number=channel.split('.')[0].lstrip('0') or '0'
    if press is None:
        from tivo_remote import send
        press=lambda keys:send(keys,port=port)
    if playing is None:playing=playing_channel
    end=clock()+deadline;started=now()
    def wait(test,limit):
        stop=min(end,clock()+limit)
        while clock()<stop:
            if test():return True
            sleep(.4)
        return test()
    for attempt in range(3):
        try:
            press(['LIVETV'])
            # Live TV (re)starts a stream on entry; give it time to settle.
            wait(lambda:playing()[1]>=started,6);sleep(1.0)
            if playing()[0]==number:return True
            press(['NUM'+digit for digit in number]+['ENTER'])
        except OSError:sleep(.5);continue  # the remote is briefly held by another sender
        if wait(lambda:playing()[0]==number,5):return True
        if clock()>=end:break
    raise ValueError('The TiVo did not switch to channel '+channel+' in time')


def when(value,default=None):
    try:return datetime.fromisoformat(value.replace('Z','+00:00')).astimezone(timezone.utc)
    except (AttributeError,ValueError):return default

class Media:
    def __init__(self,metadata_path=Path('/var/lib/opentivo-desktop/metadata-search-items.json')):
        self.lock=threading.RLock();self.catalog_lock=threading.Lock();self.items=collections.OrderedDict()
        self._source=None;self.signature=None;self.titles=None
        self.metadata_path=Path(metadata_path)
    def source(self):
        from debian_config import config_path
        from jellyfin_source import configured_source
        path=config_path();stamp=(str(path),path.stat().st_mtime_ns)
        old=None
        with self.lock:
            if self._source is None or self.signature!=stamp:
                old=self._source
                self._source=configured_source('api');self.signature=stamp
                from jellyfin_titles import Titles
                previous=self.titles
                self.titles=Titles(self._source,self.metadata_path)
                if previous:previous.workers.shutdown(wait=False,cancel_futures=True)
                self.items.clear()
            source=self._source
        if old and hasattr(old,'close_catalog'):old.close_catalog(wait=False)
        return source
    def generation(self):
        self.source();return self.signature
    def remember(self,item,kind='catalog',client=None,source_context=None):
        source=self.source();section=item.get('_server','jellyfin')
        local=False
        if item.get('_local_download'):
            from jellyfin_downloads import Downloads
            from types import SimpleNamespace
            downloads=Downloads();saved=downloads.item(item['Id'])
            if not saved or saved.get('_server')!=section:raise PermissionError('The local copy is unavailable')
            item=saved;local=True
            client=SimpleNamespace(url='opentivo-local://download',authorization='',user_id='local')
        if item.get('_metadata_only'):
            client=source.client
            section=next((name for name,s in getattr(source,'sources',[]) if s.client is client),getattr(source,'provider_section','jellyfin'))
        if source_context is not None and source is not source_context:raise ValueError('Provider settings changed')
        owners=getattr(source,'sources',[])
        if not local and owners and not any(name==section for name,_ in owners):raise ValueError('Provider was removed')
        if not local and client is not None and owners and not any(s.client is client for _,s in owners):raise ValueError('Provider was replaced')
        if client is None:
            owner=next((s for name,s in getattr(source,'sources',[]) if name==section),None)
            client=owner.client if owner else source.client_for(item['Id'])
        identity=uuid.uuid5(uuid.NAMESPACE_URL,'opentivo-desktop:'+kind+':'+section+':'+str(item['Id'])).hex
        with self.lock:
            self.items[identity]=(dict(item),client,kind);self.items.move_to_end(identity)
            while len(self.items)>8192:self.items.popitem(last=False)
        title=item.get('SeriesName') or item.get('Name') or 'Untitled'
        episode=item.get('Name') if item.get('SeriesName') else item.get('EpisodeTitle','')
        playable=item.get('Type') not in ('Series','Season','Folder') and not item.get('_metadata_only')
        extension=str(item.get('Container') or 'ts').lower()
        if not re.fullmatch('[a-z0-9]{1,8}',extension):extension='ts'
        return dict(id=identity,title=title,episode=episode or '',description=item.get('Overview') or '',
            type=item.get('Type') or '',children_url='/v1/catalog?series_id='+identity if item.get('Type')=='Series' else '',
            variants_url='/v1/media/'+identity+'/variants' if kind=='catalog' and not item.get('_metadata_only') else '',
            recorded_at=item.get('DateCreated') or item.get('StartDate') or item.get('PremiereDate') or '',
            duration_seconds=max(0,int(item.get('RunTimeTicks') or 0)//10_000_000),
            size_bytes=max(0,int(item.get('Size') or 0)),channel=item.get('ChannelName') or '',
            rating=item.get('OfficialRating') or '',genres=item.get('Genres') or [],
            season=item.get('ParentIndexNumber'),episode_number=item.get('IndexNumber'),
            art_url='/v1/media/'+identity+'/art',stream_url='/v1/media/'+identity+'/stream' if playable else '',
            download_url='/v1/media/'+identity+'/file' if playable and kind not in ('live','programme') else '',
            file_name=re.sub(r'[^\w .()-]','_',str(title))[:100]+'.'+extension)
    def resolve(self,identity):
        self.source()
        if not re.fullmatch('[0-9a-f]{32}',identity):raise KeyError('Unknown item')
        with self.lock:
            if identity not in self.items:raise KeyError('Refresh the device inventory')
            return self.items[identity]
    def now_playing(self,data=DATA,activity=None):
        """What the TiVo is playing now: live channel programme or VOD/recording.

        jellyfin/current-media.json names the latest accepted playback
        ('live' or 'vod', Jellyfin id) for the current viewer session; the
        session's opente3-live-channel file names the live channel on screen.
        Native DVR playback can bypass that provider marker. The current
        native activity snapshot supplies its channel or recording title.
        """
        data=Path(data)
        try:
            session=json.loads((data/'viewer-session.json').read_text())['session_id']
        except (OSError,ValueError,KeyError):return dict(item=None,kind='')
        try:current=json.loads((data/'jellyfin/current-media.json').read_text())
        except (OSError,ValueError):current={}
        if activity is not None:
            watching=activity.get('watching') or {}
            if watching.get('active') is not True or watching.get('available') is not True:
                return dict(item=None,kind='')
            kind='live' if watching.get('kind')=='LIVE_TV' else 'vod'
            if (current.get('session')!=session or current.get('kind')!=kind
                    or watching.get('kind')=='RECORDING'):
                channel=watching.get('channel') or ''
                title=(channel if kind=='live' else '') or watching.get('title') or ''
                return dict(item=dict(id='',title=title,channel=channel,
                    channel_number=watching.get('channel_number') or '',
                    type='TvChannel' if kind=='live' else 'Video',art_url=''),kind=kind)
        if current.get('session')!=session or current.get('kind') not in ('live','vod'):return dict(item=None,kind='')
        source=self.source()
        if current['kind']=='vod':
            identity=str(current.get('id',''))
            if not re.fullmatch('[0-9a-f]{32}',identity):return dict(item=None,kind='')
            client=source.client_for(identity)
            row=client.get('Users/'+client.user_id+'/Items/'+str(uuid.UUID(identity)))
            return dict(item=self.remember(row,'catalog',client=client),kind='vod')
        try:
            major,minor,identity=(data/'linuxfs/sessions'/session/'run/opente3-live-channel').read_text().split()[:3]
        except (OSError,ValueError):return dict(item=None,kind='')
        if not re.fullmatch('[0-9a-f]{32}',identity):return dict(item=None,kind='')
        number=major if minor in ('0','') else major+'.'+minor
        try:
            from channel_numbers import active_crosswalk,label
            from live_selection import snapshot
            native,_,_=snapshot(data)
            view=active_crosswalk(data,[{'id':i,'number':(a,b)} for a,b,i in native])
            if identity in view.by_id:number=label(view.by_id[identity].display_number)
        except (OSError,ValueError,sqlite3.Error):pass
        client=source.client_for(identity)
        try:name=client.get('LiveTv/Channels/'+str(uuid.UUID(identity)),userId=client.user_id).get('Name') or ''
        except (OSError,ValueError):name=''
        now=datetime.now(timezone.utc);airing=None
        try:
            for row in source.programs([identity],now-timedelta(hours=4),now+timedelta(hours=1)).get('Items') or []:
                if when(row.get('StartDate'),now)<=now<when(row.get('EndDate'),now):airing=row;break
        except (OSError,ValueError):pass
        if airing is None:
            item=dict(id='',title=name or 'Channel '+number,episode='',description='',type='TvChannel',art_url='')
        else:
            airing.setdefault('ChannelName',name)
            item=self.remember(airing,'programme',client=client)
        item.update(channel=name,channel_number=number)
        return dict(item=item,kind='live')
    def recordings(self,offset=0,limit=100):
        from jellyfin_downloads import Downloads
        source=self.source();local=Downloads().items()
        rows=local[offset:offset+limit]
        remote_offset=max(0,offset-len(local))
        wanted=limit-len(rows)
        page=source.recordings_page(remote_offset,max(1,wanted))
        if wanted:rows.extend((page.get('Items') or [])[:wanted])
        items=[self.remember(row,'recording',source_context=source) for row in rows]
        return dict(items=items,total=len(local)+int(page.get('TotalRecordCount') or 0),pending=bool(page.get('Pending')))
    def catalog(self,offset=0,limit=50,kind='Movie',query='',series=None):
        source=self.source()
        if series:
            item,client,_=self.resolve(series)
            if item.get('Type')!='Series':raise ValueError('Choose a series')
            owner=next((s for _,s in getattr(source,'sources',[]) if s.client is client),source)
            page=owner.library_page(offset,limit,series_id=item['Id'],kinds=['Episode'])
            section=item.get('_server','jellyfin')
            page={**page,'Items':[{**row,'_server':section} for row in page.get('Items') or []]}
        else:
            with self.catalog_lock:page=self.titles.page('search' if query else 'browse',offset,limit,query=query or None,kinds=[kind])
        return dict(items=[self.remember(row,source_context=source) for row in page.get('Items') or []],
                    total=int(page.get('TotalRecordCount') or 0),pending=bool(page.get('Pending')))
    def variants(self,identity):
        item,_,_=self.resolve(identity);source=self.source()
        with self.catalog_lock:rows=self.titles.resolve(item)
        values=[]
        for row in rows:
            section=row.get('_server','jellyfin')
            owner=next((s for name,s in getattr(source,'sources',[]) if name==section),source)
            value=self.remember(row,source_context=source)
            value['provider']=getattr(owner,'provider_name','Jellyfin')
            values.append(value)
        return {'items':values}
    def guide(self,start=None,end=None):
        source=self.source();start=when(start,datetime.now(timezone.utc));end=when(end,start+timedelta(hours=3))
        if not timedelta(0)<end-start<=timedelta(hours=8):raise ValueError('Choose a guide window of at most eight hours')
        channels=[]
        for offset in range(0,10000,200):
            page=source.channels(offset,200);batch=page.get('Items') or [];channels.extend(batch)
            total=page.get('TotalRecordCount')
            if not batch or len(batch)<200 or isinstance(total,int) and len(channels)>=total:break
        from live_selection import snapshot
        try:
            native,hidden,unavailable=snapshot(DATA)
            numbered={identity:(major,minor) for major,minor,identity in native if (major,minor) not in hidden and identity not in unavailable}
        except (OSError,ValueError,sqlite3.Error):numbered={}
        from channel_numbers import active_crosswalk,label
        entries=[{'id':identity,'number':(major,minor)} for major,minor,identity in native] if numbered else []
        displayed=active_crosswalk(DATA,entries) if entries else None
        # Retain visible native channels while an upstream inventory refresh
        # temporarily omits an item; identity/name come from the owned lineup.
        seen={uuid.UUID(c['Id']).hex for c in channels}
        try:
            from channel_number_menu import read_lineup
            for entry in read_lineup(DATA):
                if entry['id'] in numbered and entry['id'] not in seen:
                    channels.append({'Id':entry['id'],'Name':entry.get('name') or 'Channel '+label(entry['number'])})
                    seen.add(entry['id'])
        except (OSError,ValueError,KeyError):pass
        result=[]
        for channel in channels:
            # Manual hides apply to Desktop live playback as well.
            identity=uuid.UUID(channel['Id']).hex
            if identity not in numbered:continue
            row=self.remember(channel,'live',source_context=source);major,minor=numbered.get(identity,(0,0))
            number=label(displayed.by_id[identity].display_number) if displayed else label((major,minor))
            result.append(dict(id=row['id'],number=number,name=channel.get('Name') or '',programs=[],art_url=row['art_url']))
        # Group requests avoid a remote call for each visible channel.
        by_channel={}
        for row in result:
            item,client,_=self.resolve(row['id']);by_channel[uuid.UUID(item['Id']).hex]=(item,row)
        for at in range(0,len(by_channel),20):
            ids=list(by_channel)[at:at+20]
            try:programs=source.programs(ids,start,end,0,200).get('Items') or []
            except (OSError,ValueError):programs=[]
            for program in programs:
                try:pair=by_channel.get(uuid.UUID(program.get('ChannelId','')).hex)
                except ValueError:continue
                if pair:
                    channel,target=pair
                    _,client,_=self.resolve(target['id'])
                    art=self.remember({**program,'_server':channel.get('_server','jellyfin')},'programme',client,source_context=source)
                    target['programs'].append(dict(id=art['id'],title=program.get('Name') or '',
                        description=program.get('Overview') or '',start=program.get('StartDate') or '',
                        end=program.get('EndDate') or '',art_url=art['art_url'],
                        stream_url='/v1/media/'+target['id']+'/stream',channel_number=target['number']))
        result.sort(key=lambda row:tuple(int(v) for v in row['number'].split('.')))
        return dict(channels=result,start=iso(start),end=iso(end))
    def art(self,identity):
        item,client,kind=self.resolve(identity)
        if item.get('_local_download'):
            from jellyfin_downloads import Downloads
            downloads=Downloads();media=downloads.file(item['Id'])
            if not media:raise KeyError('Local copy unavailable')
            cover=downloads.folder(item['Id'])/'cover.jpg'
            from art_crop import crop_4x3
            title=item.get('SeriesName') or item.get('Name')
            if cover.is_file() and cover.stat().st_size<=4*1024*1024:return crop_4x3(cover.read_bytes(),title),'image/jpeg'
            from media_thumbnail import thumbnail
            return crop_4x3(thumbnail({'source':str(media)}),title),'image/jpeg'
        if item.get('_metadata_only'):
            state=self.device_action(identity)
            path=state.get('art_path','')
            if not re.fullmatch(r'/art/[0-9a-f]{16,64}\.jpg',path):raise KeyError('Artwork unavailable')
            with urlopen('http://127.0.0.1:11405'+path,timeout=10) as response:
                body=response.read(4*1024*1024+1);kind=response.headers.get_content_type()
            if not kind.startswith('image/') or len(body)>4*1024*1024:raise ValueError('Invalid artwork')
            return body,kind
        # Same picture as the TiVo: its 4:3 tile from the artwork service when
        # the TiVo has prepared one, else the same 4:3 framing of the image.
        from art_crop import crop_4x3,profile_version
        import hashlib
        title=item.get('SeriesName') or item.get('Name')
        for candidate in (item.get('_downloaded_from') or item['Id'],item.get('SeriesId')):
            if not candidate:continue
            hexid=uuid.UUID(candidate).hex
            for provider in (True,False):
                key=hashlib.md5((profile_version(title)+(':verified-provider-v2:' if provider else ':')+hexid).encode()).hexdigest()
                try:
                    with urlopen('http://127.0.0.1:11405/art/'+key+'.jpg',timeout=4) as response:
                        kind=response.headers.get_content_type();data=response.read(4*1024*1024+1)
                    if kind.startswith('image/') and len(data)<=4*1024*1024:return data,kind
                except OSError:continue  # not prepared by the TiVo (404) or service busy
        art_id=item.get('SeriesId') if item.get('SeriesPrimaryImageTag') else item.get('_downloaded_from') or item['Id']
        art_id=uuid.UUID(art_id).hex
        for image in ('Primary','Thumb','Backdrop'):
            from media_server_http import request_url
            request=Request(request_url(client,'Items/'+art_id+'/Images/'+image,maxWidth=640,quality=90))
            request.add_header('User-Agent',user_agent())
            request.add_unredirected_header('Authorization',client.authorization)
            try:
                with urlopen(request,timeout=6) as response:
                    kind=response.headers.get_content_type();data=response.read(4*1024*1024+1)
                if kind.startswith('image/') and len(data)<=4*1024*1024:return crop_4x3(data,title),'image/jpeg'
            except OSError:continue
        if item.get('Type')=='Program':
            # Live programmes rarely carry images. Like the TiVo's artwork
            # service: the provider-verified title's art, else the channel logo.
            source=self.source()
            enrich=getattr(source,'enrich_metadata',None)
            verified={}
            try:verified=(enrich(dict(item),wait=6) if enrich else {}).get('_verified_art_item') or {}
            except (OSError,ValueError,KeyError,TypeError):pass
            candidates=[]
            if verified.get('Id'):
                lookup=getattr(source,'provider_image',None)
                try:
                    remote=lookup(verified['Id'],True) if lookup else None
                    if remote:candidates.append(Request(remote.split(':',1)[1],headers={'User-Agent':'MIPSdvr artwork'}))
                except (OSError,ValueError):pass
                owner=source.client_for(verified['Id'])
                request=Request(request_url(owner,'Items/'+uuid.UUID(verified['Id']).hex+'/Images/Primary',maxWidth=960,quality=90))
                request.add_header('User-Agent',user_agent())
                request.add_unredirected_header('Authorization',owner.authorization);candidates.append(request)
            if item.get('ChannelId'):
                request=Request(request_url(client,'Items/'+uuid.UUID(item['ChannelId']).hex+'/Images/Primary',maxWidth=640,quality=90))
                request.add_header('User-Agent',user_agent())
                request.add_unredirected_header('Authorization',client.authorization);candidates.append(request)
            for request in candidates:
                try:
                    with urlopen(request,timeout=6) as response:
                        kind=response.headers.get_content_type();data=response.read(4*1024*1024+1)
                    if kind.startswith('image/') and len(data)<=4*1024*1024:return crop_4x3(data,title),'image/jpeg'
                except (OSError,ValueError):continue
            frame=player_frame(item.get('ChannelId'))
            if frame:return crop_4x3(frame,title),'image/jpeg'
            card=channel_logo_card(item.get('ChannelId'),item.get('ChannelName') or '')
            if card:return card,'image/jpeg'
        if item.get('Type') in ('Movie','Episode','Video','Recording'):
            # Like the TiVo (jellyfin_artwork.recording_frame): a real frame
            # from the recording when Jellyfin has no cover image.
            from media_thumbnail import thumbnail
            try:
                frame=thumbnail({'source':request_url(client,'Videos/'+uuid.UUID(item['Id']).hex+'/stream',static='true'),
                                 'authorization':client.authorization})
                return crop_4x3(frame,title),'image/jpeg'
            except (OSError,ValueError):pass
        raise KeyError('Artwork unavailable')
    def transport(self,identity):
        item,client,kind=self.resolve(identity)
        if kind=='programme':raise ValueError('Choose a playable programme channel')
        if item.get('Type') in ('Series','Season','Folder') or item.get('_metadata_only'):raise ValueError('Choose a playable file')
        from jellyfin_downloads import Downloads
        local=Downloads().file(item['Id'])
        if not local:
            policy=client.get('Users/'+client.user_id).get('Policy',{})
            if policy.get('IsDisabled') or not policy.get('EnableMediaPlayback',True):raise PermissionError('Playback is disabled')
            if kind=='live' and not policy.get('EnableLiveTvAccess'):raise PermissionError('Live TV is disabled')
        if kind=='live':
            from live_selection import allowed
            if not allowed(DATA,item['Id']):raise PermissionError('Channel is hidden or unavailable')
        # Independent transports never tune the DVR or change its native
        # playback markers, mini-player, caption choices or live handoff.
        from jellyfin_media import LiveStream,LibraryStream
        args=(client,uuid.UUID(item['Id']).hex,'/usr/bin/ffmpeg')
        return LiveStream(*args) if kind=='live' else LibraryStream(*args,native_controls=False)
    def file(self,identity):
        item,client,kind=self.resolve(identity)
        if kind=='live' or kind=='programme':raise ValueError('Live programmes are not transferable files')
        from jellyfin_downloads import Downloads
        local=Downloads().file(item['Id'])
        if local:return local.open('rb'),local.stat().st_size,'video/mp2t'
        policy=client.get('Users/'+client.user_id).get('Policy',{})
        if policy.get('IsDisabled') or policy.get('EnableContentDownloading') is False:raise PermissionError('Transfers are disabled for this account')
        from media_server_http import request_url
        request=Request(request_url(client,'Videos/'+uuid.UUID(item['Id']).hex+'/stream',static='true'))
        request.add_header('User-Agent',user_agent())
        request.add_unredirected_header('Authorization',client.authorization)
        response=urlopen(request,timeout=20)
        return response,int(response.headers.get('Content-Length') or 0),response.headers.get_content_type()

    def device_action(self,identity,action='inspect'):
        item,client,kind=self.resolve(identity)
        if kind in ('live','programme'):
            from live_selection import snapshot
            channel=uuid.UUID(item.get('ChannelId') if kind=='programme' else item['Id']).hex
            native,hidden,unavailable=snapshot(DATA)
            number=next(((a,b) for a,b,key in native if key==channel and (a,b) not in hidden and key not in unavailable),None)
            policy=client.get('Users/'+client.user_id).get('Policy',{})
            permitted=bool(number and not policy.get('IsDisabled') and policy.get('EnableLiveTvAccess'))
            if action=='inspect':return dict(play_on_tivo=permitted,download_to_tivo=False,watchlist_supported=False,in_watchlist=False,wishlist_supported=False,download_state='')
            if action!='play' or not permitted:raise PermissionError('Channel is unavailable')
            a,b=number;tune_live(str(a)+('.'+str(b) if b else ''))
            return {'ok':True}
        request=dict(action=action,identity=uuid.UUID(item['Id']).hex,section=item.get('_server','jellyfin'))
        if item.get('_metadata_only'):
            request['metadata']={k:item[k] for k in ('Name','Type','ProductionYear','ProviderIds','Overview','PremiereDate','ImageUrl') if k in item}
        with socket.create_connection(('127.0.0.1',11419),timeout=3) as connection:
            connection.settimeout(25);connection.sendall(json.dumps(request,ensure_ascii=False).encode()+b'\n')
            with connection.makefile('rb') as reader:raw=reader.readline(65537)
        if not raw.endswith(b'\n') or len(raw)>65536:raise ValueError('Device action reply is invalid')
        result=json.loads(raw)
        if not result.get('ok'):raise ValueError(result.get('error') or 'Device action was not accepted')
        value=result.get('result') or {'ok':True}
        if action=='inspect' and 'capabilities' in value:
            caps=value['capabilities']
            return dict(play_on_tivo=bool(caps.get('play')),download_to_tivo=bool(caps.get('download')),
                stream_on_pc=bool(caps.get('stream',caps.get('play'))),transfer_to_pc=bool(caps.get('transfer',caps.get('download'))),
                watchlist_supported=bool(caps.get('watchlist')),in_watchlist=bool(value.get('watchlisted')),
                wishlist_supported=bool(caps.get('wishlist')),download_state=(value.get('download') or {}).get('state') or '',
                art_path=value.get('art_path',''))
        return value
