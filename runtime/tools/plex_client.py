"""Experimental, account-scoped Plex video libraries behind the server opt-in.

Plex stays a Plex server: only the in-process catalog shape matches the existing
video adapter. Rating keys are reversibly namespaced; credentials never enter
catalog IDs, error messages, or native UI metadata.
"""
from datetime import datetime, timezone
import hashlib
import json
import re
import shutil
import subprocess
import threading
import time
import uuid
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, quote, unquote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
import xml.etree.ElementTree as ET


TYPES={'movie':'Movie','show':'Series','season':'Season','episode':'Episode'}
TYPE_NUMBERS={'Movie':1,'Series':2,'Season':3,'Episode':4}
MARKERS={'item':'7051','library':'7052','part':'7053'}
MAX_RESPONSE=16<<20


def number(value,default=0):
    try:return int(value)
    except (TypeError,ValueError,OverflowError):return default


def rating(value):
    try:return max(0,min(10,float(value or 0)))
    except (TypeError,ValueError,OverflowError):return 0


def rows(value,key):
    value=value.get(key) or []
    return value if isinstance(value,list) else [value] if isinstance(value,dict) else []


def xml_value(node):
    result=dict(node.attrib)
    for child in node:
        key=child.tag.rsplit('}',1)[-1]
        result.setdefault(key,[]).append(xml_value(child))
    return result


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):raise ValueError('Plex redirected the request; use its direct server address')


class PlexClient:
    server_type='plex'
    supports_live_tv=False
    supports_transcoding=False

    def __init__(self,url,token,user_id=None):
        parsed=urlsplit(str(url))
        if parsed.scheme not in ('http','https') or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError('Plex needs a direct HTTP or HTTPS server URL')
        if not isinstance(token,str) or not re.fullmatch(r'[A-Za-z0-9_.-]{1,512}',token):raise ValueError('Invalid Plex access token')
        self.url=self.origin_url=str(url).rstrip('/');self.token=token;self.authorization=''
        private=hashlib.sha256((self.origin_url+'\0'+token).encode()).hexdigest()
        self._scope=private[:12];self.user_id=uuid.uuid5(uuid.NAMESPACE_URL,'mipsdvr-plex-account:'+private).hex
        self.device_id=uuid.uuid5(uuid.NAMESPACE_URL,'mipsdvr-plex-device:'+private).hex
        self._opener=build_opener(ProxyHandler({}),NoRedirect());self._lock=threading.RLock();self._verified=None;self._can_download=False
        try:
            from jellyfin_connection_stats import identity
            self.connection_stats_key=identity(self.origin_url,token)
        except ImportError:self.connection_stats_key=None

    def encode_id(self,value,kind='item'):
        text=str(value)
        if kind not in MARKERS or not text.isdigit() or not 0<int(text)<1<<64:raise ValueError('Invalid Plex item identity')
        return MARKERS[kind]+self._scope+format(int(text),'016x')

    def decode_id(self,value,kind=None):
        try:value=uuid.UUID(str(value)).hex
        except (ValueError,TypeError,AttributeError):raise ValueError('Invalid Plex item identity') from None
        found=next((name for name,marker in MARKERS.items() if value.startswith(marker)),None)
        if found is None or value[4:16]!=self._scope or kind is not None and found!=kind or not int(value[16:],16):
            raise ValueError('Plex item belongs to another server or account')
        return str(int(value[16:],16))

    def request_headers(self):
        return {'X-Plex-Token':self.token,'X-Plex-Client-Identifier':self.device_id,'X-Plex-Product':'MIPSdvr',
                'Accept':'application/json','User-Agent':'MIPSdvr'}

    def _native_url(self,path,params=None,media=False):
        parsed=urlsplit(str(path))
        if (parsed.scheme or parsed.netloc or parsed.query or parsed.fragment or not parsed.path.startswith('/') or
                '\\' in parsed.path or any(c in parsed.path for c in '\r\n') or any(p in ('.','..') for p in unquote(parsed.path).split('/'))):
            raise ValueError('Invalid Plex media address')
        params=dict(params or {})
        if any(str(key).lower()=='x-plex-token' for key in params):raise ValueError('Invalid Plex request parameters')
        if media:params['X-Plex-Token']=self.token
        return self.origin_url+quote(parsed.path,safe='/%:@-._~!$&\'()*+,;=')+('?'+urlencode(params,doseq=True) if params else '')

    def _read(self,path,params=None,timeout=15,headers=None,maximum=MAX_RESPONSE):
        request=Request(self._native_url(path,params),headers={**self.request_headers(),**dict(headers or {})})
        try:
            with self._opener.open(request,timeout=timeout) as response:
                data=response.read(maximum+1)
                if len(data)>maximum:raise ValueError('Plex response exceeds the size limit')
                return data,dict(response.headers)
        except HTTPError as error:raise ValueError('Plex returned HTTP '+str(error.code)) from None
        except (URLError,OSError,TimeoutError):raise ValueError('Plex could not be reached') from None

    def _api(self,path,params=None,timeout=15,start=None,limit=None):
        headers={}
        if start is not None:headers.update({'X-Plex-Container-Start':str(start),'X-Plex-Container-Size':str(limit)})
        data,response_headers=self._read(path,params,timeout,headers)
        try:
            if not data.strip():return {}
            if data.lstrip().startswith(b'<'):
                if b'<!DOCTYPE' in data.upper() or b'<!ENTITY' in data.upper():raise ValueError()
                root=ET.fromstring(data);value={root.tag:xml_value(root)}
            else:value=json.loads(data)
            container=value.get('MediaContainer')
            if not isinstance(container,dict):raise ValueError()
            lower={key.lower():value for key,value in response_headers.items()}
            if 'offset' not in container and 'x-plex-container-start' in lower:container['offset']=lower['x-plex-container-start']
            if 'totalSize' not in container and 'x-plex-container-total-size' in lower:container['totalSize']=lower['x-plex-container-total-size']
            return container
        except (ValueError,TypeError,AttributeError,ET.ParseError):raise ValueError('Plex returned an invalid response') from None

    @staticmethod
    def _entries(container):return rows(container,'Metadata')+rows(container,'Video')+rows(container,'Directory')

    def _sections(self,timeout=15):
        with self._lock:
            if self._verified and time.monotonic()-self._verified[0]<60:return self._verified[1]
        container=self._api('/library/sections',timeout=timeout);result=[]
        self._can_download=str(container.get('allowSync') or '').lower() in ('1','true')
        for entry in self._entries(container):
            if entry.get('type') not in ('movie','show'):continue
            result.append(dict(Id=self.encode_id(entry.get('key'),'library'),Name=entry.get('title') or 'Plex library',Type='CollectionFolder',
                               CollectionType='movies' if entry['type']=='movie' else 'tvshows',IsFolder=True))
        with self._lock:self._verified=time.monotonic(),result
        return result

    def verify(self):self._sections();return self.user_id

    def _owner(self,params):
        user=next((value for key,value in params.items() if key.lower()=='userid'),None)
        if user is not None and str(user)!=self.user_id:raise ValueError('Plex request belongs to another account')

    def _metadata(self,identity,timeout=15):
        rating=self.decode_id(identity,'item');container=self._api('/library/metadata/'+rating,{'includeGuids':1},timeout)
        result=next((row for row in self._entries(container) if str(row.get('ratingKey'))==rating),None)
        if result is None:raise ValueError('Plex item is not available to this account')
        return result

    @staticmethod
    def _date(value):
        try:return datetime.fromtimestamp(int(value),timezone.utc).isoformat()
        except (ValueError,TypeError,OverflowError,OSError):return None

    def _source(self,item,media,part,index):
        key=self._part_key(part.get('key'));streams=[];default_audio=-1;default_subtitle=-1
        for ordinal,stream in enumerate(rows(part,'Stream')):
            kind={1:'Video',2:'Audio',3:'Subtitle'}.get(number(stream.get('streamType')))
            if not kind:continue
            codec={'srt':'subrip','vtt':'webvtt','vobsub':'dvd_subtitle','pgs':'hdmv_pgs_subtitle'}.get(stream.get('codec'),stream.get('codec') or '')
            if kind=='Subtitle' and (not stream.get('key') or codec not in ('subrip','webvtt','ass','ssa')):continue
            if kind=='Subtitle':self._subtitle_key(stream['key'])
            stream_index=number(stream.get('index'),ordinal)
            row=dict(Type=kind,Index=stream_index,Codec=codec,Language=stream.get('languageCode') or 'und',
                     DisplayTitle=stream.get('displayTitle') or stream.get('title') or stream.get('language') or kind,
                     IsDefault=bool(number(stream.get('default',stream.get('selected')))),IsForced=bool(number(stream.get('forced'))),
                     IsExternal=kind=='Subtitle',IsTextSubtitleStream=kind=='Subtitle',
                     Channels=number(stream.get('channels')),Width=number(stream.get('width')),Height=number(stream.get('height')))
            streams.append(row)
            if row['IsDefault'] and kind=='Audio':default_audio=stream_index
            if row['IsDefault'] and kind=='Subtitle':default_subtitle=stream_index
        part_id=part.get('id') or re.fullmatch(r'/library/parts/([0-9]+)/.+',key).group(1)
        return dict(Id=self.encode_id(part_id,'part'),Name=media.get('videoResolution') or media.get('container') or 'Plex video',
                    Path=self._native_url(key),Protocol='Http',Container=media.get('container') or part.get('container') or '',
                    Size=number(part.get('size')),RunTimeTicks=number(media.get('duration') or item.get('duration'))*10000,
                    Bitrate=number(media.get('bitrate'))*1000,MediaStreams=streams,SupportsDirectPlay=True,SupportsDirectStream=True,
                    SupportsTranscoding=False,IsRemote=True,RequiresOpening=False,RequiredHttpHeaders=self.request_headers(),
                    DefaultAudioStreamIndex=default_audio,DefaultSubtitleStreamIndex=default_subtitle)

    def _sources(self,item):
        result=[]
        for index,media in enumerate(rows(item,'Media')):
            parts=rows(media,'Part')
            if len(parts)==1:result.append(self._source(item,media,parts[0],index))
        return result

    def _item(self,row):
        kind=TYPES.get(row.get('type'))
        if not kind:return None
        identity=self.encode_id(row.get('ratingKey'));providers={}
        for entry in rows(row,'Guid')+[{'id':row.get('guid') or ''}]:
            value=entry.get('id') or '';match=re.match(r'^(?:com\.plexapp\.agents\.)?(imdb|tmdb|themoviedb|tvdb|thetvdb)://([^?]+)',value)
            if match:providers[{'imdb':'Imdb','tmdb':'Tmdb','themoviedb':'Tmdb','tvdb':'Tvdb','thetvdb':'Tvdb'}[match[1]]]=match[2]
        # Unmatched library files still belong to Plex, rather than disappearing
        # merely because this catalog uses provider IDs to hide stray uploads.
        if not providers:providers['Plex']=str(row['ratingKey'])
        result=dict(Id=identity,Name=row.get('title') or 'Untitled',SortName=row.get('titleSort') or row.get('title') or '',Type=kind,
                    Overview=row.get('summary') or '',ProductionYear=number(row.get('year')) or None,RunTimeTicks=number(row.get('duration'))*10000,
                    OfficialRating=row.get('contentRating') or '',CommunityRating=rating(row.get('audienceRating') or row.get('rating')),
                    ProviderIds=providers,Genres=[r.get('tag') for r in rows(row,'Genre') if r.get('tag')],
                    Studios=[dict(Name=r['tag']) for r in rows(row,'Studio') if r.get('tag')],ImageTags={},
                    IsFolder=kind in ('Series','Season'),ChildCount=number(row.get('childCount')),RecursiveItemCount=number(row.get('leafCount')),
                    UserData=dict(PlaybackPositionTicks=number(row.get('viewOffset'))*10000,Played=number(row.get('viewCount'))>0,
                                  PlayCount=number(row.get('viewCount')),IsFavorite=False,LastPlayedDate=self._date(row.get('lastViewedAt'))),
                    MediaSources=self._sources(row),PlayAccess='Full')
        for source,target in (('thumb','Primary'),('art','Backdrop')):
            if row.get(source):result['ImageTags'][target]=hashlib.sha256(str(row[source]).encode()).hexdigest()[:16]
        if row.get('addedAt'):result['DateCreated']=self._date(row['addedAt'])
        if row.get('originallyAvailableAt'):result['PremiereDate']=row['originallyAvailableAt']+'T00:00:00Z'
        if row.get('librarySectionID'):result['ParentId']=self.encode_id(row['librarySectionID'],'library')
        if kind=='Season' and row.get('parentRatingKey'):result['SeriesId']=self.encode_id(row['parentRatingKey'])
        if kind=='Episode':
            if row.get('grandparentRatingKey'):result['SeriesId']=self.encode_id(row['grandparentRatingKey'])
            if row.get('parentRatingKey'):result['SeasonId']=self.encode_id(row['parentRatingKey'])
            result.update(IndexNumber=number(row.get('index')),ParentIndexNumber=number(row.get('parentIndex')),SeriesName=row.get('grandparentTitle') or '')
        elif kind=='Season':result['IndexNumber']=number(row.get('index'))
        result['People']=[dict(Name=entry.get('tag') or '',Type=kind,Role=entry.get('role') or '') for tag,kind in (('Role','Actor'),('Director','Director'),('Writer','Writer')) for entry in rows(row,tag) if entry.get('tag')]
        return result

    def _page(self,path,params,timeout):
        lower={key.lower():value for key,value in params.items()};start=max(0,number(lower.get('startindex')));limit=number(lower.get('limit'),100)
        if not 1<=limit<=1000:raise ValueError('Plex page size must be between 1 and 1000')
        kinds=[value for value in str(lower.get('includeitemtypes') or 'Movie,Series').split(',') if value in TYPE_NUMBERS]
        query={'includeGuids':1}
        if kinds:query['type']=','.join(str(TYPE_NUMBERS[kind]) for kind in kinds)
        if lower.get('searchterm'):query['title']=str(lower['searchterm'])[:200]
        sort_map={'SortName':'titleSort','CommunityRating':'rating','DateCreated':'addedAt','DatePlayed':'lastViewedAt','ParentIndexNumber':'parentIndex','IndexNumber':'index','ProductionYear':'year'}
        descending=str(lower.get('sortorder','')).lower()=='descending';sort=[sort_map[key] for key in str(lower.get('sortby') or 'SortName').split(',') if key in sort_map]
        if sort:query['sort']=','.join(value+(':desc' if descending else ':asc') for value in sort)
        if 'isplayed' in lower:query['unwatched']=0 if str(lower['isplayed']).lower()=='true' else 1
        if 'IsResumable' in str(lower.get('filters','')):query['inProgress']=1
        if 'IsPlayed' in str(lower.get('filters','')):query['unwatched']=0
        if 'IsUnplayed' in str(lower.get('filters','')):query['unwatched']=1
        ids=lower.get('ids')
        if ids:
            identities=str(ids).split(',')
            if len(identities)>200:raise ValueError('Too many Plex item identities')
            path='/library/metadata/'+','.join(self.decode_id(value,'item') for value in identities)
        elif lower.get('parentid'):
            identity=uuid.UUID(str(lower['parentid'])).hex
            if identity.startswith(MARKERS['library']):path='/library/sections/'+self.decode_id(identity,'library')+'/all'
            else:path='/library/metadata/'+self.decode_id(identity,'item')+('/allLeaves' if kinds==['Episode'] else '/children')
        container=self._api(path,query,timeout,start,limit);entries=self._entries(container)
        offset=number(container.get('offset'),0)
        if offset!=start:
            # A non-paging server may return the whole list. Slice only if its
            # response really contains the requested range; never repeat page 0.
            if offset==0 and len(entries)>=start+1 and number(container.get('totalSize'),len(entries))==len(entries):entries=entries[start:start+limit]
            elif start and entries:raise ValueError('Plex did not honor catalog pagination')
        else:entries=entries[:limit]
        items=[item for row in entries if (item:=self._item(row)) and (not kinds or item['Type'] in kinds)]
        excluded=set(str(lower.get('excludeitemids') or '').split(','));items=[item for item in items if item['Id'] not in excluded]
        total=number(container.get('totalSize'),max(number(container.get('size')),start+len(entries)+(1 if len(entries)>=limit else 0)))
        return dict(Items=items,TotalRecordCount=total,StartIndex=start)

    def get(self,path,*,_timeout=None,**params):
        path=str(path).strip('/');timeout=_timeout or 15;self._owner(params)
        if path=='System/Info/Public':
            info=self._api('/identity',timeout=timeout);return dict(Id=info.get('machineIdentifier') or '',ServerName='Plex',Version=info.get('version') or '')
        if path=='Users/Me' or path=='Users/'+self.user_id:
            self._sections(timeout);return dict(Id=self.user_id,Name='Plex',Policy=dict(IsDisabled=False,EnableMediaPlayback=True,EnableContentDownloading=self._can_download,EnableLiveTvAccess=False,IsAdministrator=False))
        if path.startswith('Users/') and path.endswith('/Views'):
            if path.split('/')[1]!=self.user_id:raise ValueError('Plex request belongs to another account')
            value=self._sections(timeout);return dict(Items=value,TotalRecordCount=len(value))
        if path.startswith('LiveTv/') or path in ('LiveTv','Genres','Studios','Persons'):return dict(Items=[],TotalRecordCount=0,StartIndex=0)
        if path in ('Users/'+self.user_id+'/Items/Resume','Shows/NextUp'):
            return self._page('/library/onDeck',{**params,'includeItemTypes':'Episode','filters':'IsResumable'},timeout)
        if path=='Users/'+self.user_id+'/Items/Latest':return self._page('/library/recentlyAdded',params,timeout)['Items']
        match=re.fullmatch(r'(?:Users/([^/]+)/)?Items/([^/]+)(?:/(PlaybackInfo|RemoteImages))?',path)
        if match:
            if match[1] is not None and match[1]!=self.user_id:raise ValueError('Plex request belongs to another account')
            item=self._metadata(match[2],timeout)
            if match[3]=='PlaybackInfo':return dict(MediaSources=self._sources(item),PlaySessionId='plex-'+self.decode_id(match[2]))
            if match[3]=='RemoteImages':return dict(Images=[],TotalRecordCount=0)
            return self._item(item)
        match=re.fullmatch(r'Shows/([^/]+)/(Episodes|Seasons)',path)
        if match:
            season=next((value for key,value in params.items() if key.lower()=='seasonid'),None)
            params=dict(params,parentId=season if season and match[2]=='Episodes' else match[1],includeItemTypes='Episode' if match[2]=='Episodes' else 'Season')
            return self._page('/library/all',params,timeout)
        if path in ('Items','Users/'+self.user_id+'/Items'):
            lower={key.lower():value for key,value in params.items()}
            if str(lower.get('recursive','true')).lower()=='false' and not lower.get('parentid'):
                all_rows=self._sections(timeout);start=max(0,number(lower.get('startindex')));limit=number(lower.get('limit'),100)
                return dict(Items=all_rows[start:start+limit],TotalRecordCount=len(all_rows),StartIndex=start)
            return self._page('/library/all',params,timeout)
        raise ValueError('This Plex operation is not supported by the experimental adapter')

    def steady_get(self,path,**params):
        try:return self.get(path,_timeout=6,**params)
        except ValueError as error:
            if 'HTTP 4' in str(error):raise
            return self.get(path,**params)

    def _part_key(self,key):
        if not isinstance(key,str) or not re.fullmatch(r'/library/parts/[0-9]+/[^\r\n?]+',key):raise ValueError('Plex returned an invalid media part')
        self._native_url(key);return key

    def _subtitle_key(self,key):
        if not isinstance(key,str) or not re.fullmatch(r'/library/streams/[0-9]+(?:/[^\r\n?]*)?',key):raise ValueError('Plex returned an invalid subtitle')
        self._native_url(key);return key

    def _chosen_source(self,identity,source_id=None):
        item=self._metadata(identity);sources=self._sources(item)
        if not sources:raise ValueError('Plex has no supported single-part video for this item')
        source=next((row for row in sources if row['Id']==source_id),None) if source_id else sources[0]
        if source is None:raise ValueError('Plex media version belongs to another item')
        return item,source

    def request_url(self,path,**params):
        parsed=urlsplit(str(path));query={key:value[-1] for key,value in parse_qs(parsed.query,keep_blank_values=True).items()};query.update(params)
        if parsed.scheme or parsed.netloc or parsed.fragment:raise ValueError('Use an owned Plex item address')
        path=parsed.path.strip('/');self._owner(query)
        match=re.fullmatch(r'Items/([^/]+)/Images/(Primary|Thumb|Backdrop|Banner)(?:/[0-9]+)?',path)
        if match:
            item=self._metadata(match[1]);key=item.get('art' if match[2]=='Backdrop' else 'banner' if match[2]=='Banner' else 'thumb')
            if not key:raise ValueError('Plex artwork is unavailable')
            if not re.fullmatch(r'/library/metadata/[0-9]+/(?:thumb|art|banner)(?:/[^\r\n?]*)?',key):raise ValueError('Plex returned an invalid artwork address')
            width=min(2048,max(64,number(query.get('maxWidth') or query.get('width'),1280)))
            options=dict(url=key,width=width,upscale=0,quality=min(95,max(40,number(query.get('quality'),90))))
            height=number(query.get('maxHeight') or query.get('height'))
            if height>0:options['height']=min(2048,max(64,height))
            return self._native_url('/photo/:/transcode',options,media=True)
        download=re.fullmatch(r'Items/([^/]+)/Download',path)
        match=download or re.fullmatch(r'Videos/([^/]+)/stream(?:\.[A-Za-z0-9]+)?',path)
        if match:
            if download:
                self._sections()
                if not self._can_download:raise ValueError('This Plex account does not allow downloads')
            source_id=query.get('mediaSourceId') or query.get('MediaSourceId');_,source=self._chosen_source(match[1],source_id)
            part=urlsplit(source['Path']).path
            base_path=urlsplit(self.origin_url).path.rstrip('/')
            if base_path and part.startswith(base_path+'/'):part=part[len(base_path):]
            return self._native_url(self._part_key(unquote(part)),media=True)
        raise ValueError('This Plex media route is not supported')

    def subtitle_ass(self,identity,source_id,index):
        item,source=self._chosen_source(identity,source_id);wanted=number(index,-1)
        if not any(row['Type']=='Subtitle' and row['Index']==wanted for row in source['MediaStreams']):raise ValueError('Plex subtitle is not available for this video')
        part=next((parts[0] for media in rows(item,'Media') if len(parts:=rows(media,'Part'))==1 and self.encode_id(parts[0].get('id') or re.fullmatch(r'/library/parts/([0-9]+)/.+',parts[0]['key']).group(1),'part')==source['Id']),None)
        stream=next((row for row in rows(part or {},'Stream') if number(row.get('index'),-1)==wanted and row.get('key')),None)
        if stream is None:raise ValueError('Plex subtitle is not available for this video')
        data,_=self._read(self._subtitle_key(stream['key']),maximum=10<<20)
        if b'[Script Info]' in data:return data
        codec={'srt':'srt','subrip':'srt','webvtt':'webvtt','vtt':'webvtt','ass':'ass','ssa':'ass'}.get(stream.get('codec'))
        executable=shutil.which('ffmpeg')
        if not codec or not executable:raise ValueError('Plex text subtitles could not be converted')
        try:result=subprocess.run([executable,'-v','error','-nostdin','-f',codec,'-i','pipe:0','-c:s','ass','-f','ass','pipe:1'],input=data,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=20)
        except (OSError,subprocess.SubprocessError):raise ValueError('Plex text subtitles could not be converted') from None
        if result.returncode or len(result.stdout)>10<<20 or b'[Script Info]' not in result.stdout:raise ValueError('Plex text subtitles could not be converted')
        return result.stdout

    def post(self,path,payload=None,**params):
        path=str(path).strip('/');payload=payload or {};self._owner(params)
        if path.endswith('/PlaybackInfo'):return self.get(path,**params)
        if path in ('Sessions/Playing','Sessions/Playing/Progress','Sessions/Playing/Stopped'):
            identity=payload.get('ItemId');item=self._metadata(identity);rating=self.decode_id(identity,'item')
            state='stopped' if path.endswith('/Stopped') else 'paused' if payload.get('IsPaused') else 'playing'
            self._api('/:/timeline',dict(ratingKey=rating,key='/library/metadata/'+rating,state=state,time=max(0,number(payload.get('PositionTicks'))//10000),duration=number(item.get('duration'))))
            return {}
        match=re.fullmatch(r'Users/([^/]+)/PlayedItems/([^/]+)',path)
        if match:
            if match[1]!=self.user_id:raise ValueError('Plex request belongs to another account')
            self._metadata(match[2]);self._api('/:/scrobble',dict(key=self.decode_id(match[2]),identifier='com.plexapp.plugins.library'));return {}
        raise ValueError('This Plex write operation is not supported')

    def delete(self,path,**params):
        match=re.fullmatch(r'Users/([^/]+)/PlayedItems/([^/]+)',str(path).strip('/'))
        if not match or match[1]!=self.user_id:raise ValueError('This Plex write operation is not supported')
        self._metadata(match[2]);self._api('/:/unscrobble',dict(key=self.decode_id(match[2]),identifier='com.plexapp.plugins.library'));return {}

    def items(self,path,**params):
        offset=0;seen=set()
        while True:
            page=self.get(path,startIndex=offset,limit=200,**params);values=page.get('Items') or []
            if not values:return
            identities={row['Id'] for row in values}
            if identities<=seen:raise ValueError('Plex repeated a catalog page')
            for row in values:
                if row['Id'] not in seen:seen.add(row['Id']);yield row
            offset+=len(values)
            if offset>=number(page.get('TotalRecordCount'),offset):return


Plex=PlexClient
