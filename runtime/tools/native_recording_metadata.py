"""Provider metadata for original native DVR replies, without library files.

The firmware remains the source of recording identities, state and playback.
Only optional artwork and descriptive metadata are added to its own DTOs.
Network work is bounded and never runs in the menu-response thread.
"""
from collections import OrderedDict
from concurrent.futures import Future, ThreadPoolExecutor
import hashlib
import json
import re
import threading
import time
import unicodedata
from urllib.parse import urlsplit


def title_key(value):
    return re.sub(r'[^\w]+', ' ', unicodedata.normalize('NFKC', value).casefold()).strip()


def query_title(value):
    value = re.sub(r'^Manual:\s*', '', str(value), flags=re.I).strip()
    # A guide can append a descriptive episode label to its series title.
    # Keep meaningful series subtitles such as "Law & Order: SVU" intact.
    return re.sub(r':\s*(?:the (?:grand )?final|episode \d+|s\d+\s*e\d+)\s*$', '', value, flags=re.I)


def recording_titles(item):
    """Presentation only: the manual timer label is not a programme title."""
    changes={}
    for key in ('title','shortTitle','collectionTitle'):
        value=item.get(key)
        if not isinstance(value,str):continue
        clean=re.sub(r'^\s*Manual:\s*','',value,flags=re.I).strip()
        if clean and clean!=value:changes[key]=clean
    return dict(item,**changes) if changes else item


def match_results(rows, name, year=None):
    """Accept a unique exact work; conflicting remakes/IDs stay unmatched."""
    matches = [row for row in rows[:100] if isinstance(row, dict)
               and title_key(str(row.get('Name') or '')) == title_key(name)
               and (not year or not row.get('ProductionYear') or row['ProductionYear'] == year)
               and row.get('ProviderIds')]
    ids = {}; years = set()
    for row in matches:
        if row.get('ProductionYear'):years.add(row['ProductionYear'])
        for provider, identity in row['ProviderIds'].items():
            provider = provider.casefold()
            if provider not in ('tmdb', 'tvdb', 'imdb') or not identity:continue
            identity = str(identity)
            if provider in ids and ids[provider] != identity:return None
            ids[provider] = identity
    if not matches or not ids or len(years) > 1:return None
    result = {'Name': matches[0]['Name'], 'ProviderIds': ids}
    if years:result['ProductionYear'] = next(iter(years))
    for field in ('Overview', 'ImageUrl', 'PremiereDate'):
        for row in matches:
            value = row.get(field)
            if not isinstance(value, str) or not value:continue
            if field == 'ImageUrl':
                parsed = urlsplit(value)
                if parsed.scheme != 'https' or not parsed.hostname or parsed.username:continue
            result[field] = value[:8000]
            break
    return result


class NativeRecordingMetadata:
    RESPONSE_TYPES = {'recordingList', 'myShowsItemList', 'collectionList', 'contentList', 'idSequence'}
    ITEM_TYPES = {'recording', 'myShowsItem', 'collection', 'content'}

    def __init__(self, source, artwork, root=None, native_reader=None, preview_counts=None):
        from setup_linux_translation import data_root
        self.source, self.artwork = source, artwork
        self.root = root if root is not None else data_root()
        self.pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix='Native DVR metadata')
        self.lock = threading.Lock()
        self.jobs = OrderedDict()
        self.owners = {}
        self._entries = (None, [])
        self.saved = {}
        self.recordings = OrderedDict()
        self.broadcast_genres = OrderedDict()
        self.recording_lock = threading.RLock()
        self.native_reader=native_reader;self.catalog_job=None;self.catalog_at=0
        self.preview_counts=preview_counts
        self.series_names=OrderedDict();self.series_images=OrderedDict()
        # Ready metadata should be available on the first reply after reboot,
        # without racing an asynchronous disk read against the native menu.
        for path in list((self.root/'jellyfin/native-recording-metadata').glob('*.json'))[:512]:
            try:
                if path.stat().st_size>65536:continue
                value=json.loads(path.read_text())
                if isinstance(value,dict) and isinstance(value.get('metadata'),(dict,type(None))):self.saved[path.stem]=value
            except (OSError,ValueError):pass

    def refresh_recordings(self, body_id):
        if self.native_reader is None:return
        with self.recording_lock:
            if self.catalog_job is not None and (not self.catalog_job.done() or time.monotonic()-self.catalog_at<10):return
            self.catalog_at=time.monotonic()
            self.catalog_job=self.pool.submit(self._read_recordings,body_id)

    def _read_recordings(self, body_id):
        # Original Mind caps recordingSearch at 50, including injected reads.
        # Keep the total bounded without turning a rejected query into an
        # empty catalog that erases previously learned recording facts.
        rows=[]
        for offset in range(0,512,50):
            size=min(50,512-offset)
            inventory=self.native_reader(dict(type='myShowsItemSearch',bodyId=body_id,count=size,
                offset=offset,deviceType='stb',flatten=True,orderBy=['startTime']))
            if not isinstance(inventory,dict) or inventory.get('type')!='myShowsItemList':
                raise ValueError('Native recording catalog unavailable')
            page=inventory.get('myShowsItem',[])
            if not isinstance(page,list):raise ValueError('Invalid native recording catalog')
            identities=[item['myShowsItemId'] for item in page if isinstance(item,dict)
                and self.native_item(item) and str(item.get('myShowsItemId','')).startswith('tivo:rc.')]
            for identity in identities:
                # This firmware supports recordingSearch by original IDs;
                # its unfiltered SQL inventory path returns internalError.
                reply=self.native_reader(dict(type='recordingSearch',bodyId=body_id,
                    recordingId=identity,levelOfDetail='high'))
                if not isinstance(reply,dict) or reply.get('type')!='recordingList':
                    raise ValueError('Native recording details unavailable')
                rows.extend(reply.get('recording',[])[:512-len(rows)])
            if inventory.get('isBottom') or len(page)<size:break
        rows=[row for row in rows if isinstance(row,dict) and row.get('type')=='recording' and self.native_item(row)]
        with self.recording_lock:
            self.recordings=OrderedDict((row['recordingId'],dict(row)) for row in rows)
        self._publish_recordings(rows)

    def _publish_recordings(self, rows):
        """Titles for other boxes in the home that may browse My Shows."""
        fields=('title','subtitle','description','collectionType','movieYear','seasonNumber','episodeNum')
        value={str(row['recordingId']).rsplit('.',1)[-1]:{key:row[key] for key in fields if row.get(key)} for row in map(recording_titles,rows)}
        path=self.root/'jellyfin/native-recordings.json';text=json.dumps(value,sort_keys=True)
        try:
            if path.exists() and path.read_text()==text:return
            pending=path.with_suffix('.tmp');pending.write_text(text);pending.chmod(0o600);pending.replace(path)
        except OSError:pass

    def owner(self, item):
        providers = list(getattr(self.source, 'sources', [(getattr(self.source, 'provider_section', 'jellyfin'), self.source)]))
        live = getattr(self.source, 'live_tv', {section for section, _ in providers})
        providers = [(section, source) for section, source in providers if section in live and hasattr(source, 'client')]
        channel = item.get('channel') or {}
        number = str(channel.get('channelNumber') or '')
        identity = item.get('collectionId') if item.get('collectionId') != 'tivo:cl.0' else item.get('contentId')
        if number:
            path = self.root/'jellyfin/import-channels.json'
            try:
                stamp = path.stat().st_mtime_ns
                if self._entries[0] != stamp:
                    rows = json.loads(path.read_text())
                    self._entries = stamp, rows if isinstance(rows, list) else []
                entry = next((row for row in self._entries[1] if '.'.join(map(str,row['number'])).removesuffix('.0') == number), None)
                if entry:
                    found = next((source for section,source in providers if section == entry.get('provider','jellyfin')), None)
                    if found is not None:
                        if identity:
                            self.owners[identity] = found
                            while len(self.owners)>512:self.owners.pop(next(iter(self.owners)))
                        return found
            except (OSError, ValueError, KeyError, TypeError):pass
        if identity in self.owners:return self.owners[identity]
        # Collection/folder DTOs have no channel. Use the first configured
        # live-TV server's metadata plugins until a recording supplies its
        # owning channel; this never authorizes a library or media request.
        return providers[0][1] if providers else None

    def resolve(self, owner, kind, name, year, key):
        path = self.root/'jellyfin/native-recording-metadata'/f'{key}.json'
        try:
            saved = json.loads(path.read_text())
            if time.time()-saved['at'] < (7*86400 if saved.get('metadata') else 1800):return saved.get('metadata')
        except (OSError, ValueError, KeyError, TypeError):pass
        search = {'Name': name}
        if year:search['Year'] = year
        rows = owner.client.post('Items/RemoteSearch/'+kind,
                                 {'SearchInfo': search, 'IncludeDisabledProviders': False})
        result = match_results(rows if isinstance(rows,list) else [], name, year)
        try:
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            pending = path.with_suffix('.tmp')
            pending.write_text(json.dumps({'at':time.time(), 'metadata':result}))
            pending.chmod(0o600)
            pending.replace(path)
            # A private metadata cache is bounded independently of recording
            # count. Old provider responses are disposable, never media.
            old = sorted(path.parent.glob('*.json'),key=lambda p:p.stat().st_mtime)
            for stale in old[:-512]:stale.unlink()
        except OSError:pass
        return result

    def guide_series_title(self,item):
        """The native collection identifies its guide series, never an episode."""
        if item.get('collectionType')!='series':return None
        match=re.fullmatch(r'tivo:cl\.([1-9][0-9]*)',str(item.get('collectionId','')))
        if not match or int(match[1])>=0x20000000:return None
        from pathlib import Path
        import os,sqlite3
        folder=self.root/'linuxfs/runtime/db';database=folder/'PgDb.sqlite'
        try:
            try:database=folder/Path(os.readlink(database)).name
            except OSError:pass
            stamp=database.stat().st_mtime_ns;key=(match[1],stamp)
            with self.recording_lock:
                if key in self.series_names:return self.series_names[key]
            connection=sqlite3.connect(database.resolve().as_uri()+'?mode=ro',uri=True,timeout=.1)
            try:
                rows=connection.execute('SELECT title FROM series WHERE seriesId=? AND episodic=1 LIMIT 2',(int(match[1]),)).fetchall()
            finally:connection.close()
            if len(rows)!=1 or not isinstance(rows[0][0],str) or not rows[0][0].strip():return None
            title=rows[0][0].strip()
            with self.recording_lock:
                self.series_names[key]=title
                while len(self.series_names)>512:self.series_names.popitem(last=False)
            return title
        except (OSError,ValueError,sqlite3.Error):return None

    @staticmethod
    def usable_images(pictures):
        result=[]
        for picture in pictures or []:
            if not isinstance(picture,dict):continue
            url=picture.get('imageUrl') or ''
            if not isinstance(url,str):continue
            try:parsed=urlsplit(url)
            except ValueError:continue
            broken=(parsed.scheme in ('http','https') and (not parsed.hostname or
                    parsed.hostname=='file' and parsed.path.lstrip('/').startswith('tvbin/haxeapps/tivo_tcdui/images/')))
            if url and not broken:result.append(picture)
        return result

    def series_art(self,item):
        """Share a real cover only within one account and native collection."""
        if item.get('collectionType')!='series':return item
        collection=item.get('collectionId','')
        match=re.fullmatch(r'tivo:cl\.([1-9][0-9]*)',str(collection))
        if not match or int(match[1])>=0x20000000:return item
        owner=self.owner(item)
        if owner is None:return item
        from jellyfin_library_cache import account_key
        title=self.guide_series_title(item) or query_title(item.get('collectionTitle') or item.get('title') or '')
        key=(account_key(owner.client),collection,title_key(title))
        pictures=self.usable_images(item.get('image'))
        with self.recording_lock:
            if pictures:
                self.series_images[key]=[dict(picture) for picture in pictures]
                while len(self.series_images)>512:self.series_images.popitem(last=False)
            else:pictures=self.series_images.get(key)
        return dict(item,image=[dict(picture) for picture in pictures]) if pictures and not self.usable_images(item.get('image')) else item

    def lookup(self, item):
        owner = self.owner(item)
        if owner is None:return None
        kind = 'Movie' if item.get('collectionType') == 'movie' else 'Series'
        name = self.guide_series_title(item) or query_title(item.get('collectionTitle') or item.get('title') or '')
        if not name:return None
        # Guide contents carry the episode's production year. Filtering a
        # Series search by that year rejects the correct series premiere and
        # creates a separate negative-art cache for individual airings.
        year = item.get('movieYear') if kind=='Movie' else None
        year = year if type(year) is int and 1000 <= year <= 2999 else None
        from jellyfin_library_cache import account_key
        key = hashlib.sha256(json.dumps((account_key(owner.client),kind,title_key(name),year)).encode()).hexdigest()
        with self.lock:
            saved=self.saved.get(key)
            if saved is not None and time.time()-saved.get('at',0)<(7*86400 if saved.get('metadata') else 1800):
                ready=Future();ready.set_result(saved.get('metadata'));return key,ready
            now = time.monotonic()
            job = self.jobs.get(key)
            retry = 60 if job is not None and job[1].done() and job[1].exception() is not None else 1800
            if job is None or job[1].done() and now-job[0] > retry:
                if sum(not future.done() for _,future in self.jobs.values()) >= 24:return None
                job = now,self.pool.submit(self.resolve,owner,kind,name,year,key)
                self.jobs[key] = job
            while len(self.jobs)>256:
                old = next((key for key,(_,future) in self.jobs.items() if future.done()),None)
                if old is None:break
                self.jobs.pop(old)
        return key,job[1]

    def metadata(self,item):
        lookup=self.lookup(item)
        if lookup is None or not lookup[1].done():return None
        try:return lookup[1].result()
        except Exception:return None

    @staticmethod
    def native_item(item):
        if item.get('type') not in NativeRecordingMetadata.ITEM_TYPES:return False
        for field in ('recordingId','myShowsItemId','contentId','collectionId'):
            value = item.get(field)
            if not isinstance(value,str):continue
            match = re.fullmatch(r'tivo:(?:rc|ct|cl)\.(\d+)',value)
            if match and 0 < int(match[1]) < 0x20000000:return True
        return False

    def native_channel(self,item):
        channel=dict(item.get('channel') or {})
        number=str(channel.get('channelNumber') or item.get('stationLogoIndex') or '')
        if not re.fullmatch(r'[1-9][0-9]{0,4}(?:\.[0-9]{1,3})?',number):return channel
        try:
            entries=json.loads((self.root/'jellyfin/import-channels.json').read_text())
            entry=next((row for row in entries if '.'.join(map(str,row['number'])).removesuffix('.0')==number),None)
            major=int(number.split('.')[0]);logo=self.root/'jellyfin/logos'/f'{major}.png'
            if entry is None or logo.is_symlink() or not logo.is_file():return channel
            return dict(type='channel',name=entry['name'],callSign=entry['name'],channelNumber=number,
                        **{k:v for k,v in channel.items() if k not in ('type','name','callSign','channelNumber','logoIndex','channelLogoUrl')},
                        logoIndex=major,channelLogoUrl=f'file:///.opente3/logos/{major}.png')
        except (OSError,ValueError,KeyError,TypeError):return channel

    def native_base(self,item):
        if item.get('type')=='recording':
            channel=self.native_channel(item)
            result=dict(item,channel=channel) if channel and channel!=item.get('channel') else item
            try:
                owner=self.owner(result)
                number=str(channel.get('channelNumber') or '')
                entries=self._entries[1]
                entry=next((row for row in entries if '.'.join(map(str,row['number'])).removesuffix('.0')==number),None)
                if owner is not None and entry:
                    from native_programme_metadata import lookup
                    facts=lookup(result,entry['id'],owner.client,self.root)
                    genres=facts.pop('_genres',[])
                    if genres:
                        with self.recording_lock:
                            self.broadcast_genres[item['recordingId']]=genres
                            while len(self.broadcast_genres)>512:self.broadcast_genres.popitem(last=False)
                    missing={key:value for key,value in facts.items() if result.get(key) in (None,'',[])}
                    if missing:result=dict(result,**missing)
            except (OSError,ValueError,KeyError,TypeError):pass
            return result
        if item.get('type')!='myShowsItem' or item.get('isFolder'):return item
        recording_id=item.get('myShowsItemId','')
        if not recording_id.startswith('tivo:rc.'):return item
        with self.recording_lock:recording=dict(self.recordings.get(recording_id,{}))
        fields=('bodyId','title','description','duration','collectionId','contentId','collectionType',
                'movieYear','startTime','percentWatched','episodeTitle')
        recording.update({key:item[key] for key in fields if key in item})
        recording.update(type='recording',recordingId=recording_id)
        channel=self.native_channel(dict(item,channel=recording.get('channel',{})))
        if channel:recording['channel']=channel
        recording=self.native_base(recording)
        return dict(item,myShowsItemExampleForMyShowsItemId=dict(type='recordingFolderItem',
            bodyId=item.get('bodyId','tsn:*UNSET*'),recordingFolderItemId=recording_id.replace('tivo:rc.','tivo:rf.'),
            childRecordingId=recording_id,recordingForChildRecordingId=recording,
            collectionId=item.get('collectionId','tivo:cl.0'),title=item.get('title',''),folderItemCount=1,levelOfDetail='high'))

    def adapt_item(self, item):
        if not self.native_item(item):return item
        item=recording_titles(item)
        if item.get('type')=='myShowsItem':self.refresh_recordings(item.get('bodyId','tsn:*UNSET*'))
        item=self.series_art(self.native_base(item))
        if item.get('type')=='myShowsItem' and item.get('isFolder'):
            from native_folder_art import scope
            scope(item,self.owner(item),self.root/'jellyfin/native-myshows-previews')
        lookup=self.lookup(item)
        if lookup is None:return item
        key,future=lookup
        found=None
        if future.done():
            try:found=future.result()
            except Exception:return item
            if not found:return item
            self.saved[key]={'at':time.time(),'metadata':found}
        register_future=getattr(self.artwork,'register_future',None)
        if found is None and register_future is None:return item
        result = dict(item)
        existing=result.get('image') or []
        # The disconnected native catalog constructs an unusable
        # http:////tvbin/.../collection/.../showcaseBanner reference. Its
        # presence must not suppress real provider art on the detail page.
        usable_images=self.usable_images(existing)
        if usable_images!=existing:result['image']=usable_images
        if found and found.get('Overview'):
            if (item.get('type') == 'collection' or item.get('collectionType') == 'movie'
                    or item.get('type') == 'myShowsItem' and item.get('isFolder')):
                if not result.get('description'):result['description'] = found['Overview'][:4000]
            elif not result.get('collectionDescription'):
                # Preserve the guide's episode synopsis; a series overview
                # belongs only in the series/collection description.
                result['collectionDescription'] = found['Overview'][:4000]
        if found and not result.get('movieYear') and found.get('ProductionYear'):
            result['movieYear'] = found['ProductionYear']
        if not usable_images and self.artwork is not None and (found is None or found.get('ImageUrl')):
            if register_future is not None:
                # Supply a stable image URL now. Its existing artwork worker
                # waits for the provider result, so the first native highlight
                # can paint the cover without needing a second key press.
                url=register_future(key,future,title=query_title(item.get('collectionTitle') or item.get('title') or ''))
            elif found:
                url=self.artwork.register_url(found['ImageUrl'],crop=True,title=found['Name'])
            else:return item
            result['image'] = [dict(type='image',imageUrl=url,imageType=kind,width=480,height=360)
                               for kind in ('showcaseBanner','tvShowSeriesLogo','moviePoster')]
        if item.get('type') == 'recording':
            with self.recording_lock:self.recordings[item['recordingId']] = dict(result)
        if item.get('type') == 'myShowsItem' and not item.get('isFolder'):
            recording_id=item.get('myShowsItemId','')
            if recording_id.startswith('tivo:rc.'):
                recording=dict(result.get('myShowsItemExampleForMyShowsItemId',{}).get('recordingForChildRecordingId',{}))
                recording.update(result,type='recording',recordingId=recording_id)
                for field in ('myShowsItemId','myShowsItemExampleForMyShowsItemId'):
                    recording.pop(field,None)
                with self.recording_lock:
                    # Retain channel/rating/episode facts from the original
                    # full recording reply when the MSI omits those fields.
                    recording={**self.recordings.get(recording_id,{}),**recording}
                    self.recordings[recording_id]=recording
                result['myShowsItemExampleForMyShowsItemId']=dict(type='recordingFolderItem',
                    recordingFolderItemId=recording_id.replace('tivo:rc.','tivo:rf.'),
                    bodyId=item.get('bodyId','tsn:*UNSET*'),childRecordingId=recording_id,
                    recordingForChildRecordingId=recording,title=item.get('title',''),
                    collectionId=item.get('collectionId','tivo:cl.0'),contentId=item.get('contentId','tivo:ct.0'),
                    collectionType=item.get('collectionType','series'),folderItemCount=1,levelOfDetail='high')
        with self.recording_lock:
            while len(self.recordings)>512:self.recordings.popitem(last=False)
        if item.get('type') == 'myShowsItem' and item.get('isFolder'):
            hd=-1
            series_name=found['Name'] if found else query_title(item.get('title',''))
            overview=(found or {}).get('Overview') or result.get('description','')
            result['collectionForCollectionId'] = dict(type='collection',collectionId=result.get('collectionId',item.get('myShowsItemId')),
                collectionType=item.get('collectionType','series'),title=series_name,description=overview,
                image=result.get('image',[]),movieYear=(found or {}).get('ProductionYear',0))
            from native_folder_art import publish
            publish(item,result['collectionForCollectionId'],self.owner(item),self.artwork,
                self.root/'jellyfin/native-myshows-previews',metadata_key=key,
                lookup_title=self.guide_series_title(item) or query_title(item.get('collectionTitle') or item.get('title') or ''),
                proxy_title=query_title(item.get('collectionTitle') or item.get('title') or ''))
            result['myShowsItemExampleForMyShowsItemId'] = dict(type='recordingFolderItem',
                bodyId=item.get('bodyId','tsn:*UNSET*'),
                recordingFolderItemId=result['collectionForCollectionId']['collectionId'].replace('tivo:cl.','tivo:rf.'),
                collectionId=result['collectionForCollectionId']['collectionId'],
                collectionForCollectionId=result['collectionForCollectionId'],collectionType=item.get('collectionType','series'),
                title=series_name,description=overview,image=result.get('image',[]),
                folderItemCount=item.get('count',0),levelOfDetail='high')
            with self.recording_lock:original_recordings=list(self.recordings.values())
            candidates=[row for row in original_recordings
                        if title_key(query_title(row.get('collectionTitle') or row.get('title','')))==title_key(series_name)]
            if candidates:
                candidates=[self.native_base(row) for row in candidates]
                child=dict(candidates[-1],image=result.get('image',[]),collectionTitle=series_name)
                if overview:child.update(description=overview,collectionDescription=overview)
                channel=self.native_channel(dict(item,channel=child.get('channel',{})))
                if channel:child['channel']=channel
                if not item.get('collectionId') and child.get('collectionId') not in (None,'tivo:cl.0'):
                    result['collectionId']=child['collectionId']
                    result['collectionForCollectionId']['collectionId']=child['collectionId']
                    result['myShowsItemExampleForMyShowsItemId']['collectionId']=child['collectionId']
                result['myShowsItemExampleForMyShowsItemId'].update(childRecordingId=child['recordingId'],
                    recordingFolderItemId=child['recordingId'].replace('tivo:rc.','tivo:rf.'),
                    recordingForChildRecordingId=child,contentId=child.get('contentId','tivo:ct.0'))
                identity=re.fullmatch(r'tivo:cl\.(\d+)',str(item.get('myShowsItemId','')))
                count=item.get('count')
                if identity and type(count) is int and 0<=count<=512:
                    known=[row.get('hdtv') for row in candidates]
                    hd=sum(value is True for value in known) if len(known)==count and all(type(value) is bool for value in known) else -1
                    with self.recording_lock:
                        genres=list(dict.fromkeys(genre for row in candidates for genre in self.broadcast_genres.get(row['recordingId'],[])))[:12]
                    folder=self.root/'jellyfin/native-myshows-previews'
                    try:
                        folder.mkdir(parents=True,exist_ok=True,mode=0o700)
                        path=folder/(identity[1]+'.txt');pending=path.with_suffix('.tmp')
                        pending.write_text(f'{count} {hd}\n'+', '.join(genres)+'\n',encoding='utf-8')
                        pending.chmod(0o600);pending.replace(path)
                    except OSError:pass
            # Same original count text component; explicit VOD facts are
            # presentation sidecars, never recording/folder DTO identities.
            from native_download_inventory import number
            from native_preview_counts import write_counts
            summary=getattr(self,'preview_counts',None)
            try:counts=summary(item,found,self.owner(item),hd) if summary else None
            except (OSError,ValueError,KeyError,TypeError,AttributeError):counts=None
            write_counts(number(item.get('myShowsItemId')),counts,self.root/'jellyfin/native-myshows-previews')
        if found and found.get('ImageUrl'):result=self.series_art(result)
        return result if result != item else item

    def adapt(self, response):
        if response.get('type') not in self.RESPONSE_TYPES:return response
        def visit(value, depth=0):
            if depth>12:return value
            if isinstance(value,list):
                rows = [visit(row,depth+1) for row in value]
                return rows if any(new is not old for new,old in zip(rows,value)) else value
            if not isinstance(value,dict):return value
            changed = self.adapt_item(value)
            for key,entry in value.items():
                if not isinstance(entry,(dict,list)):continue
                updated = visit(entry,depth+1)
                if updated is not entry:
                    if changed is value:changed = dict(value)
                    changed[key] = updated
            return changed
        result=visit(response)
        if result.get('type')=='myShowsItemList':
            from jellyfin_myshows_display import show_year,SUFFIX
            enabled=show_year();rows=[]
            for row in result.get('myShowsItem',[]):
                if not isinstance(row,dict):rows.append(row);continue
                display=dict(row);title=str(row.get('title') or '')
                year=row.get('movieYear')
                if type(year) is not int or not 1000<=year<=2999:display.pop('movieYear',None)
                if not enabled:
                    display.pop('movieYear',None)
                    match=SUFFIX.match(title)
                    if match:title=match['title']
                count=row.get('count')
                if row.get('isFolder') and type(count) is int and count>=0:
                    title=re.sub(r'\s+\[\d+\]$','',title)
                    if enabled and display.get('movieYear') and not SUFFIX.match(title):
                        title+=f" ({display['movieYear']})"
                    display.pop('movieYear',None)
                    # The original My Shows formatter appends [count], even
                    # for this firmware's single-recording WishList folder.
                    # Appending it to the DTO duplicates it on the screen.
                    if count==0:title+=' [0]'
                display['title']=title;rows.append(display)
            result=dict(result,myShowsItem=rows)
        return result
