"""Public presence artwork for the currently accepted playback only.

Local tuner IDs come from an exact Jellyfin item -> external tuner ID ->
XMLTV/tvg-id crosswalk. Names, channel numbers and fuzzy matches are never used.
Private server URLs, tokens and database identifiers never leave the DVR.
"""
from datetime import datetime,timezone,timedelta
import json
from pathlib import Path
import re
import sqlite3
import threading
import time
from urllib.parse import urlsplit
from urllib.request import Request,build_opener,HTTPRedirectHandler,ProxyHandler
import uuid

LOGOS='https://reximemo.net/channellogos/'
ART_HOSTS=frozenset(('image.tmdb.org','artworks.thetvdb.com','www.thetvdb.com','thetvdb.com','images.thetvdb.com'))
# Inspected provider region-block notice: never a channel logo.
PLACEHOLDERS=frozenset(('logos/a7fc015d9ba1c6e9348890bd5ba1160afc6430300e856ddd04c063c8cbfe36a5.png',))


def identifier(value):
    return (value if isinstance(value,str) and 0<len(value)<=256 and
            not re.search(r'[\x00-\x1f\x7f]|://|(?i:api_key=|access_token=|bearer )',value) else '')


def public_art(value):
    try:
        p=urlsplit(value)
        return value if (len(value)<=2048 and p.scheme=='https' and p.hostname in ART_HOSTS and
            p.port in (None,443) and not p.username and not p.password and not p.query and not p.fragment) else ''
    except (ValueError,TypeError):return ''


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):return None


class LogoManifest:
    def __init__(self,clock=time.monotonic):self.clock=clock;self.until=0;self.rows={};self.lock=threading.Lock()
    @staticmethod
    def validate(value):
        if not isinstance(value,dict) or value.get('schema')!=1 or value.get('match')!='exact-xmltv-id' or value.get('case_sensitive') is not True:raise ValueError('Unknown logo manifest')
        rows=value.get('channels');conflicts=value.get('conflicts',[])
        if not isinstance(rows,dict) or len(rows)>20000 or not isinstance(conflicts,list):raise ValueError('Invalid logo registry')
        blocked={r.get('id') for r in conflicts if isinstance(r,dict) and isinstance(r.get('id'),str)}
        return {key:LOGOS+row['file'] for key,row in rows.items() if identifier(key) and key not in blocked and isinstance(row,dict)
                and isinstance(row.get('file'),str) and row['file'] not in PLACEHOLDERS and re.fullmatch(r'logos/[0-9a-f]{64}\.png',row['file'])}
    def get(self,key):
        if not identifier(key):return ''
        with self.lock:
            if self.clock()>=self.until:
                try:
                    with build_opener(ProxyHandler({}),NoRedirect()).open(Request(LOGOS+'manifest.json',headers={'User-Agent':'OpenTiVo/1'}),timeout=5) as response:
                        body=response.read(2*1024*1024+1)
                        if len(body)>2*1024*1024:raise ValueError('Logo registry exceeds limit')
                    self.rows=self.validate(json.loads(body));self.until=self.clock()+3600
                except (OSError,ValueError):self.rows={};self.until=self.clock()+60
            return self.rows.get(key,'')


def cached_channels(path,sources):
    raw=path.read_text()
    try:return json.loads(raw)
    except json.JSONDecodeError as error:
        if error.msg!='Extra data':raise
        # Some engine cache writes leave a suffix from an older, longer file.
        # Accept no mapping from that prefix unless the current configured
        # source independently confirms both the exact stream and tvg-id.
        values,_=json.JSONDecoder().raw_decode(raw)
        if not isinstance(values,list):raise ValueError('Invalid channel cache')
        configured=json.loads(Path(sources).read_text())
        backend=path.name.removesuffix('_channels').replace('-','').lower()
        source=next((s for s in configured.get('streams',[]) if str(s.get('backend_id','')).replace('-','').lower()==backend),None)
        if source is None:return []
        playlist=Path(source.get('url',''))
        if not playlist.is_absolute() or not playlist.is_file() or playlist.stat().st_size>4*1024*1024:return []
        from curate_live_tv import parse_m3u
        pairs={(r['url'],identifier(r['attributes'].get('tvg-id'))) for r in parse_m3u(playlist.read_bytes())}
        return [r for r in values if isinstance(r,dict) and (r.get('Path'),identifier(r.get('TunerChannelId'))) in pairs]


def local_channel_identifier(identity,database=Path('/var/lib/opentivo-local-channels/server/data/jellyfin.db'),cache=Path('/var/cache/opentivo-local-channels'),sources=Path('/var/lib/opentivo-local-channels/sources.json')):
    identity=uuid.UUID(identity);database=Path(database)
    if not database.is_file():return ''
    try:
        db=sqlite3.connect(database.as_uri()+'?mode=ro',uri=True,timeout=.2)
        try:
            db.execute('PRAGMA query_only=ON');deadline=time.monotonic()+.2
            db.set_progress_handler(lambda:time.monotonic()>deadline,1000)
            row=db.execute('SELECT ExternalId,Type FROM BaseItems WHERE Id IN (?,?,?,?)',
                           (str(identity),str(identity).upper(),identity.hex,identity.hex.upper())).fetchone()
        finally:
            db.rollback();db.close();del db
        if not row or row[1]!='MediaBrowser.Controller.LiveTv.LiveTvChannel' or not isinstance(row[0],str):return ''
        matches=set()
        for path in Path(cache).glob('*_channels'):
            try:
                if path.stat().st_size>8*1024*1024:continue
                values=cached_channels(path,sources)
                if not isinstance(values,list) or len(values)>10000:continue
                for value in values:
                    if isinstance(value,dict) and value.get('Id')==row[0]:
                        found=identifier(value.get('TunerChannelId'))
                        if found:matches.add(found)
            except (OSError,ValueError):continue
        return next(iter(matches)) if len(matches)==1 else ''
    except (OSError,ValueError,sqlite3.Error):return ''


class PublicPresence:
    def __init__(self,media,data,logos=None):self.media=media;self.data=Path(data);self.logos=logos or LogoManifest()
    def recording_channel(self,activity,session):
        from channel_numbers import active_crosswalk,number
        from live_selection import snapshot
        entries=[{'id':i,'number':(a,b)} for a,b,i in snapshot(self.data)[0]]
        view=active_crosswalk(self.data,entries,session)
        for row in activity.get('recordings') or []:
            if row.get('active') is not True:continue
            try:channel=view.by_native.get(number(row.get('channel_number')))
            except ValueError:continue
            if channel:return channel.id
        return ''

    def channel_logo(self,source,identity,*,recording=False):
        channel_id=local_channel_identifier(identity)
        local=next((o for section,o in getattr(source,'sources',[]) if section=='jellyfin.local'),None)
        client=local.client if channel_id and local is not None else source.client_for(identity)
        channel=client.get('LiveTv/Channels/'+str(uuid.UUID(identity)),userId=client.user_id,_timeout=4)
        ids=channel.get('ProviderIds') or {}
        channel_id=channel_id or next((identifier(channel.get(k)) for k in ('TunerChannelId','XmlTvId','EpgChannelId') if identifier(channel.get(k))), '')
        if not channel_id:channel_id=next((identifier(ids.get(k)) for k in ('tvg-id','xmltv','XmlTv','XMLTV') if identifier(ids.get(k))), '')
        from local_channels_setup import BASE
        if not channel_id and str(client.url).rstrip('/')==BASE:channel_id=local_channel_identifier(identity)
        logo=self.logos.get(channel_id)
        name=channel.get('Name') or ''
        return (dict(channel_identifier=channel_id,channel_logo_url=logo,
                     channel_logo_text=('Recording: ' if recording else '')+name) if logo else {})

    def key(self,activity):
        watching=activity.get('watching') or {}
        if not watching.get('active') or watching.get('kind')=='RECORDING':return None
        try:
            from desktop_activity import json_file
            session=json_file(self.data/'viewer-session.json')['session_id']
            kind='live' if watching.get('kind')=='LIVE_TV' else 'vod'
            if kind=='live':
                path=self.data/'linuxfs/sessions'/session/'run/opente3-live-channel'
                major,minor,raw=path.read_text().split()[:3];identity=uuid.UUID(raw).hex
                number=int(major),int(minor)
                from channel_numbers import active_crosswalk,label
                from live_selection import snapshot
                entries=[{'id':i,'number':(a,b)} for a,b,i in snapshot(self.data)[0]]
                view=active_crosswalk(self.data,entries,session)
                channel=view.by_id.get(identity)
                if not channel or channel.native_number!=number or watching.get('channel_number') not in (label(number),label(channel.display_number)):return None
                return session,kind,identity,str(path.stat().st_mtime_ns),watching.get('title',''),''
            current=json_file(self.data/'jellyfin/current-media.json')
            if current.get('session')!=session or current.get('kind')!=kind:return None
            identity=uuid.UUID(current['id']).hex;owner=current.get('owner')
            if not isinstance(owner,str) or not re.fullmatch('[0-9a-f]{32}',owner):return None
            return session,kind,identity,owner,watching.get('title',''),self.recording_channel(activity,session)
        except (OSError,ValueError,KeyError,TypeError):return None
    def resolve(self,key):
        session,kind,identity,owner,title,recording=key;result={};source=self.media.source()
        if kind=='vod':
            from desktop_activity import current_vod
            from vod_resume import account
            proof=current_vod(self.data)
            if not proof or (proof['session'],proof['id'],proof['owner'])!=(session,identity,owner):return {}
            matches=[o.client for _,o in getattr(source,'sources',[(None,source)]) if account(o.client)==proof['account']]
            if len(matches)!=1:return {}
            client=matches[0]
        else:client=source.client_for(identity)
        row=None
        if kind=='live':
            result.update(self.channel_logo(source,identity))
            now=datetime.now(timezone.utc)
            from desktop_media import when
            current=[]
            for candidate in source.programs([identity],now-timedelta(hours=4),now+timedelta(hours=1)).get('Items',[]):
                if when(candidate.get('StartDate'),now)<=now<when(candidate.get('EndDate'),now):
                    current.append(candidate)
            # The original player supplies the title being shared. Prefer its
            # exact guide row; a single current row remains authoritative when
            # Jellyfin has normalized the displayed title differently.
            row=next((candidate for candidate in current if candidate.get('Name')==title),None)
            if row is None and len(current)==1:row=current[0]
        else:
            row=client.get('Users/'+client.user_id+'/Items/'+str(uuid.UUID(identity)),_timeout=4)
            if recording:
                try:result.update(self.channel_logo(source,recording,recording=True))
                except (OSError,ValueError,KeyError):pass
        if row:
            direct=public_art(row.get('ImageUrl'))
            if not direct:
                verified=row.get('_verified_art_item') or {}
                image_ids=(row.get('Id'),row.get('SeriesId'),verified.get('Id'),verified.get('SeriesId'))
                for image_id in dict.fromkeys(image_ids):
                    if not image_id:continue
                    try:
                        images=client.get('Items/'+str(uuid.UUID(image_id))+'/RemoteImages',type='Primary',limit=20,_timeout=4)
                        direct=next((public_art(r.get('Url')) for r in images.get('Images',[])[:20] if isinstance(r,dict) and public_art(r.get('Url'))),'')
                    except (OSError,ValueError,KeyError):continue
                    if direct:break
            if direct:result['programme_art_url']=direct
        return result
