"""Read the same original Mind inventory as My Shows, without navigating it."""
import collections,json,re,socket,threading,time,uuid
from urllib.parse import urlsplit
from urllib.request import urlopen

NATIVE_ID=re.compile(r'tivo:[A-Za-z][A-Za-z0-9]{0,15}\.[0-9]{1,20}')
MAXIMUM=50

class NativeMyShows:
    """Typed loopback bridge boundary; no arbitrary RPC or UI wake request."""
    def __init__(self,current_adapter):
        self.current_adapter=current_adapter;self.slots=threading.BoundedSemaphore(1)
    @staticmethod
    def request(value):
        if not isinstance(value,dict) or set(value)-{'action','offset','limit','parent','deleted'} or value.get('action')!='myshows-list':
            raise ValueError('Unsupported My Shows request')
        offset=value.get('offset',0);limit=value.get('limit',MAXIMUM);parent=value.get('parent');deleted=value.get('deleted',False)
        if type(offset) is not int or not 0<=offset<=4096 or type(limit) is not int or not 1<=limit<=MAXIMUM or type(deleted) is not bool:
            raise ValueError('Invalid My Shows page')
        if parent is not None and (not isinstance(parent,str) or not NATIVE_ID.fullmatch(parent)):
            raise ValueError('Invalid My Shows folder')
        return offset,limit,parent,deleted
    @staticmethod
    def _page(adapter,helper,query):
        def read(request):
            if helper.claims('myShowsItemSearch',request):return helper.reply(request,'tsn:*UNSET*')
            return adapter.native_reader(request)
        # The original wire IDs are not the Trio rc/cl numbers displayed in
        # DTOs. Resolve the exact sequence, as the firmware UI does.
        sequence=read(dict(query,format='idSequence'))
        if not isinstance(sequence,dict) or sequence.get('type')!='idSequence':raise ValueError('Native My Shows sequence is unavailable')
        identities=sequence.get('objectIdAndType',[])
        if (not isinstance(identities,list) or len(identities)>query['count'] or
            any(not isinstance(value,str) or not value.isdecimal() or len(value)>20 or int(value)>=2**64 for value in identities)):
            raise ValueError('Invalid native My Shows sequence')
        if identities:
            result=read(dict(type='myShowsItemSearch',bodyId=query['bodyId'],objectIdAndType=identities,orderBy=query['orderBy']))
            if (not isinstance(result,dict) or result.get('type')!='myShowsItemList' or
                not isinstance(result.get('myShowsItem'),list) or len(result['myShowsItem'])!=len(identities)):
                raise ValueError('Native My Shows resolution is incomplete')
        else:result=dict(type='myShowsItemList',myShowsItem=[])
        return dict(result,isBottom=bool(sequence.get('isBottom')) or len(identities)<query['count'])
    def read(self,value):
        offset,limit,parent,deleted=self.request(value)
        if not self.slots.acquire(blocking=False):raise BlockingIOError('My Shows is busy')
        try:
            adapter=self.current_adapter()
            if adapter is None or not callable(getattr(adapter,'native_reader',None)):
                raise ValueError('Original My Shows is unavailable')
            query=dict(type='myShowsItemSearch',bodyId='tsn:*UNSET*',deviceType='stb',flatten=False,
                       orderBy=['title'],offset=offset,count=limit)
            if parent:query['parentMyShowsItemId']=parent
            helper=adapter.native_downloads();saved_episodes=False
            if deleted:
                # The original MyShowsItemSearch schema has no state field.
                # Recently Deleted is the original RecordingSearch contract.
                deleted_query=dict(type='recordingSearch',bodyId=query['bodyId'],state=['deleted'],
                    offset=offset,count=limit,orderBy=['startTime'],levelOfDetail='high')
                if parent:deleted_query['collectionId']=[parent]
                page=adapter.native_reader(deleted_query)
                if (not isinstance(page,dict) or page.get('type')!='recordingList' or
                    not isinstance(page.get('recording',[]),list)):raise ValueError('Recently Deleted is unavailable')
                deleted_rows=page.get('recording',[])
                if any(not isinstance(row,dict) or not isinstance(row.get('recordingId'),str) or
                    not row['recordingId'].startswith('tivo:rc.') or not NATIVE_ID.fullmatch(row['recordingId']) or row.get('state')!='deleted' for row in deleted_rows):
                    raise ValueError('Invalid native deleted recording')
                result=dict(type='myShowsItemList',myShowsItem=[dict(row,myShowsItemId=row['recordingId'],isFolder=False,
                    episodeTitle=row.get('subtitle','')) for row in deleted_rows],isBottom=page.get('isBottom',False))
            elif parent:
                helper.refresh();parent_number=int(parent.rsplit('.',1)[-1])
                saved=helper.bookmarks.get(parent_number)
                if saved and saved.get('collectionType')=='series' and not deleted:
                    # Opening a saved series follows the original episode
                    # guide adapter, scoped to that explicitly saved title.
                    page=adapter.on_demand.episode_guide_reply(dict(type='episodeGuide1ContentSearch',
                        collectionId=parent,offset=offset,count=limit))
                    if not isinstance(page,dict) or page.get('type')!='episodeGuide1ContentList':raise ValueError('Saved series is unavailable')
                    result=dict(type='myShowsItemList',myShowsItem=[dict(row,myShowsItemId=row['contentId'],isFolder=False)
                        for row in page.get('episodeGuide1Content',[])],isBottom=page.get('isBottom',False));saved_episodes=True
                else:result=self._page(adapter,helper,query)
            else:result=self._page(adapter,helper,query)
            adapt=getattr(adapter,'adapt_response',None)
            if callable(adapt):result=adapt(result)
            if self.current_adapter() is not adapter:raise ValueError('My Shows changed; refresh it')
            if not isinstance(result,dict) or result.get('type')!='myShowsItemList' or not isinstance(result.get('myShowsItem',[]),list):
                raise ValueError('The native My Shows query was not accepted')
            rows=result.get('myShowsItem',[])
            if len(rows)>limit or any(not isinstance(row,dict) for row in rows):raise ValueError('Invalid native My Shows page')
            media={}
            fields=('Id','Name','Type','SeriesName','SeriesId','Overview','Container','RunTimeTicks','Size','DateCreated','StartDate',
                'PremiereDate','ProductionYear','ParentIndexNumber','IndexNumber','EpisodeTitle','OfficialRating','Genres','UserData',
                'ProviderIds','ImageUrl','_server','_local_download','_metadata_only','_pc_device','_downloaded_from')
            for row in rows:
                identity=row.get('myShowsItemId');number=int(identity.rsplit('.',1)[-1]) if isinstance(identity,str) and NATIVE_ID.fullmatch(identity) else None
                if number is None or not saved_episodes and not helper.owns(identity,'myShowsItemId'):continue
                item=getattr(adapter.on_demand,'items',{}).get(number) if saved_episodes or number in helper.bookmarks else adapter.records.get(number)
                if isinstance(item,dict):media[identity]={key:item[key] for key in fields if key in item}
            return dict(items=rows,media_items=media,is_bottom=bool(result.get('isBottom')) or len(rows)<limit,offset=offset)
        finally:self.slots.release()

def bridge(request,port=11419):
    with socket.create_connection(('127.0.0.1',port),timeout=3) as connection:
        connection.settimeout(25);connection.sendall(json.dumps(request).encode()+b'\n')
        with connection.makefile('rb') as reader:raw=reader.readline(2*1024*1024+1)
    if len(raw)>2*1024*1024 or not raw.endswith(b'\n'):raise ValueError('My Shows reply exceeds its limit')
    value=json.loads(raw)
    if value.get('ok') is not True or not isinstance(value.get('result'),dict):raise ValueError('Original My Shows is unavailable. Refresh when the native session is ready.')
    return value['result']

def text(value,limit=4000):return str(value or '').encode('utf-8','replace').decode('utf-8')[:limit]

class MyShows:
    def __init__(self,service,reader=bridge):
        self.service=service;self.reader=reader;self.rows=collections.OrderedDict();self.lock=threading.RLock()
    def identity(self,native,deleted=False):return uuid.uuid5(uuid.NAMESPACE_URL,'opentivo:desktop-myshows:'+self.service.identity+':'+str(deleted)+':'+native).hex
    def find(self,identity):
        if not isinstance(identity,str) or not re.fullmatch('[0-9a-f]{32}',identity):raise KeyError('Unknown My Shows item')
        with self.lock:
            value=self.rows.get(identity)
            if value is None:raise KeyError('Refresh My Shows')
            return dict(value)
    def _remember(self,native,deleted,row):
        identity=self.identity(native,deleted)
        with self.lock:
            self.rows[identity]=dict(native=native,deleted=deleted,row=dict(row));self.rows.move_to_end(identity)
            while len(self.rows)>8192:self.rows.popitem(last=False)
        return identity

    def page(self,offset=0,limit=MAXIMUM,parent=None):
        if type(offset) is not int or not 0<=offset<=4096 or type(limit) is not int or not 1<=limit<=100:raise ValueError('Invalid My Shows page')
        deleted=False;native_parent=None
        if parent:
            value=self.find(parent);deleted=value['deleted']
            if not value['row'].get('isFolder'):raise ValueError('Choose a My Shows folder')
            native_parent=None if value['native']=='recently-deleted' else value['native']
        request=dict(action='myshows-list',offset=offset,limit=min(limit,MAXIMUM),deleted=deleted)
        if native_parent:request['parent']=native_parent
        result=self.reader(request);rows=result.get('items');media=result.get('media_items') or {}
        if not isinstance(rows,list) or len(rows)>MAXIMUM or type(result.get('is_bottom')) is not bool:raise ValueError('Invalid native My Shows reply')
        items=[];available_recordings=None
        for original in rows:
            if not isinstance(original,dict):raise ValueError('Invalid native My Shows row')
            native=original.get('myShowsItemId')
            if not isinstance(native,str) or not NATIVE_ID.fullmatch(native):raise ValueError('Native My Shows identity is missing')
            # Desktop still offers a series' episode list; the native TV's
            # programme-action navigation does not make it a recording folder.
            folder=original.get('isFolder') is True or original.get('collectionType')=='series' and native.startswith('tivo:cl.')
            identity=self._remember(native,deleted,dict(original,isFolder=folder))
            source=media.get(native);item={}
            if isinstance(source,dict) and not folder and not deleted:
                try:item=self.service.media.remember(source,'recording' if native.startswith('tivo:rc.') else 'catalog')
                except (OSError,ValueError,KeyError,PermissionError):source=None
            example=original.get('myShowsItemExampleForMyShowsItemId') or {}
            if not isinstance(example,dict):example={}
            detail=example.get('recordingForChildRecordingId') or original.get('recordingForRecordingId') or {}
            if not isinstance(detail,dict):detail={}
            # The episode guide carries a series title and an episodeTitle;
            # provider media holds its synopsis and duration. Keep both instead
            # of replacing the provider metadata with empty native fields.
            episode_title=(source.get('Name') if isinstance(source,dict) and source.get('Type')=='Episode' else None) or original.get('episodeTitle') or detail.get('subtitle') or ''
            display_title=(episode_title if parent and not folder else '') or original.get('title') or detail.get('title') or item.get('title') or 'Untitled'
            display_description=(source.get('Overview') if isinstance(source,dict) else None) or original.get('description') or detail.get('description')
            item.update(id=item.get('id') or identity,title=text(display_title,300),
                episode=text(episode_title,300),description=text(display_description),
                type='Folder' if folder else 'Bookmark' if native.startswith('tivo:ctl.') else 'Recording' if native.startswith('tivo:rc.') else 'MyShowsItem',
                item_kind='folder' if folder else 'bookmark' if native.startswith('tivo:ctl.') else 'recording' if native.startswith('tivo:rc.') else 'item',
                recorded_at=original.get('startTime') or detail.get('startTime') or item.get('recorded_at') or '',duration_seconds=original.get('duration') or detail.get('duration') or item.get('duration_seconds') or 0,
                children_url='/v1/myshows?parent='+identity if folder else '',deleted=deleted,
                status='Recently deleted' if deleted else 'Bookmark' if native.startswith('tivo:ctl.') else '')
            if not item.get('file_name'):item['file_name']=re.sub(r'[^\w .()-]','_',item['title'])[:100]+'.ts'
            if not source or folder or deleted:
                item.update(stream_url='',download_url='',art_url='',actions_url='')
                if not folder and not deleted and native.startswith('tivo:rc.'):
                    # Availability is rechecked against the original recording
                    # database and owned disk files when the transfer starts.
                    if available_recordings is None:available_recordings={row[5] for row in self.service.rooms.recordings.database()}
                    item.update(download_url='/v1/myshows/'+identity+'/file' if int(native.rsplit('.',1)[1]) in available_recordings else '',
                        actions_url='/v1/myshows/'+identity+'/actions')
            else:item['actions_url']='/v1/media/'+item['id']+'/actions'
            if not item.get('art_url') and self._art_path(original):item['art_url']='/v1/myshows/'+identity+'/art'
            items.append(item)
        bottom=result['is_bottom']
        if parent is None and bottom:
            identity=self._remember('recently-deleted',True,{'isFolder':True})
            items.append(dict(id=identity,title='Recently Deleted',type='Folder',item_kind='deleted-folder',
                children_url='/v1/myshows?parent='+identity,episode='',description='Items in the native TiVo Recently Deleted folder.',
                stream_url='',download_url='',art_url='',actions_url='',status='',deleted=False))
        return dict(items=items,total=offset+len(items)+(0 if bottom else 1),has_more=not bottom,pending=False,source='native-myshows')
    def actions(self,identity):
        row=self.find(identity)
        available=not row['deleted'] and row['native'].startswith('tivo:rc.') and bool(self._recording(row['native']))
        return dict(stream_on_pc=False,transfer_to_pc=available,
            play_on_tivo=False,download_to_tivo=False,watchlist_supported=False,wishlist_supported=False)
    def file(self,identity):
        value=self.find(identity)
        if value['deleted'] or not value['native'].startswith('tivo:rc.'):raise PermissionError('Choose an available recording')
        records=self.service.rooms.recordings;recording=self._recording(value['native'])
        if recording is None:raise KeyError('This recording is no longer available')
        row=records.find(records.key(recording[0]));stream=NativeFile(records,row)
        return stream,stream.size,'video/mp2t'
    def _recording(self,native):
        number=int(native.rsplit('.',1)[1]);matches=[row for row in self.service.rooms.recordings.database() if row[5]==number]
        return matches[0] if len(matches)==1 else None
    @staticmethod
    def _art_path(row):
        images=row.get('image') or (row.get('collectionForCollectionId') or {}).get('image') or []
        if not isinstance(images,list):return None
        for image in images[:16]:
            if not isinstance(image,dict):continue
            try:
                parsed=urlsplit(image.get('imageUrl',''))
                if (parsed.scheme=='http' and parsed.hostname in ('127.0.0.1','10.0.2.2') and parsed.port==11405 and
                    not parsed.username and not parsed.password and not parsed.query and not parsed.fragment and
                    re.fullmatch(r'/art/[0-9a-f]{16,64}\.jpg',parsed.path)):return parsed.path
            except ValueError:continue
        return None
    def art(self,identity):
        path=self._art_path(self.find(identity)['row'])
        if path is None:raise KeyError('Native artwork is unavailable')
        with urlopen('http://127.0.0.1:11405'+path,timeout=8) as response:
            kind=response.headers.get_content_type();body=response.read(4*1024*1024+1)
        if not kind.startswith('image/') or len(body)>4*1024*1024:raise ValueError('Invalid native artwork')
        return body,kind

class NativeFile:
    """A held read-only MFS view; deletion/reuse stops the transfer."""
    def __init__(self,records,row):
        from mfs_reader import Recording
        self.records=records;self.files=tuple(records.files[row['_lite']]);self.volume=records.volume();self.opened=[]
        try:
            self.volume.__enter__();self.opened=[self.volume.open(value) for value in self.files]
            self.recording=Recording(self.opened);self.size=self.recording.size;self.offset=0;self.checked=time.monotonic()
        except BaseException:self.volume.__exit__(None,None,None);raise
    def read(self,size=256*1024):
        if self.offset>=self.size:return b''
        if time.monotonic()-self.checked>5:
            self.checked=time.monotonic()
            if [self.volume.open(value).runs for value in self.files]!=[value.runs for value in self.opened]:raise OSError('The recording changed')
        body=self.recording.read(self.offset,min(size,self.size-self.offset));self.offset+=len(body);return body
    def close(self):self.volume.__exit__(None,None,None)
