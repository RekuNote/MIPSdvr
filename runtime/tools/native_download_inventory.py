"""Merge verified copies and explicit bookmarks into native My Shows queries.

Native recordings, folders and filters remain original Mind objects. Only
verified local copies, managed torrent completions and user-selected bookmarks
are supplied here. The general library never supplies this inventory.

Refresh model: disk, torrent and saved-title (Jellyfin) work runs in one
background worker at a time. A UI reply never holds the refresh lock; it
copies the last published rows under a short state lock and waits at most
REPLY_WAIT for a refresh it started. A failed, slow or offline source keeps
the rows last published for it instead of shrinking My Shows.
"""
from copy import copy,deepcopy
from datetime import datetime,timezone
import json
import math
import re
import threading
import time
import uuid

from native_genres import owned_category_ids,programme_labels
from torrent_media import owned as torrent_owned

MAX_PREFIX=4096
MAX_LOCAL=512
FILTER_KINDS=frozenset(('category','episodicShows','suggestions','goingAwaySoon','partiallyViewed','videoProviders','otherBodies'))
# The firmware abandons a Mind query after 20 s (C501). A reply may wait this
# long for a refresh it started; otherwise it answers from published rows.
REPLY_WAIT=1.5
# One refresh stops starting saved-title lookups after this many seconds;
# titles not reached keep their last rows and are tried first next time.
REFRESH_BUDGET=30.0
# After a refresh slower than REPLY_WAIT, replies reuse its rows this long.
REFRESH_COOLDOWN=10.0
# Published state quality. A weaker state never replaces a stronger one.
STATE_NONE,STATE_PLACEHOLDER,STATE_PARTIAL,STATE_COMPLETE=range(4)


def write_bookmark_previews(rows,directory=None,retain=()):
    """Give the original collection image factory only explicitly saved art.

    MyShowsItem's native image helper uses its folder flag, so series bookmarks
    otherwise select the filmstrip placeholder. These collection-only receipts
    contain no recording/provider identities and use the existing preview mount.
    Receipts for numbers in retain (saved titles that could not be resolved
    this time) are kept as they are.
    """
    from pathlib import Path
    from urllib.parse import urlsplit
    import os,tempfile
    if directory is None:
        from setup_linux_translation import data_root
        directory=data_root()/'jellyfin/native-myshows-previews'
    directory=Path(directory)
    try:
        directory.mkdir(parents=True,exist_ok=True,mode=0o700)
        keep={f'{n}.bookmark.json' for n in retain}
        for n,row in list(rows.items())[:MAX_LOCAL]:
            identity=f'tivo:cl.{n}'
            collection=row.get('collectionForCollectionId') or {}
            if not 0x20000000<=n<0x40000000 or row.get('myShowsItemId')!=identity or row.get('collectionType')!='series' or collection.get('collectionId')!=identity:continue
            images=[]
            for picture in values(collection.get('image'))[:8]:
                if not isinstance(picture,dict):continue
                url=picture.get('imageUrl','')
                try:
                    parsed=urlsplit(url);port=parsed.port
                except ValueError:continue
                if parsed.scheme!='http' or parsed.hostname not in ('10.0.2.2','127.0.0.1') or port!=11405 or not parsed.path.startswith('/art/') or parsed.username or parsed.password or parsed.fragment:continue
                if picture.get('imageType') not in ('showcaseBanner','tvShowSeriesLogo','moviePoster'):continue
                images.append({key:picture[key] for key in ('type','imageType','imageUrl','width','height') if key in picture})
            if not images:continue
            preview=dict(type='collection',collectionId=identity,collectionType='series',
                         title=collection.get('title') or row.get('title',''),image=images)
            raw=json.dumps(preview,ensure_ascii=False,separators=(',',':')).encode('utf-8')
            if len(raw)>32768:continue
            name=f'{n}.bookmark.json';target=directory/name;keep.add(name)
            if target.is_symlink():continue
            if target.exists() and target.read_bytes()==raw:continue
            with tempfile.NamedTemporaryFile(prefix='.bookmark-',dir=directory,delete=False) as output:
                pending=Path(output.name);output.write(raw)
            try:
                pending.chmod(0o600);os.replace(pending,target)
            finally:pending.unlink(missing_ok=True)
        for target in directory.glob('*.bookmark.json'):
            if target.name not in keep and not target.is_symlink():target.unlink()
    except (OSError,ValueError,TypeError):
        pass # Presentation availability must never discard saved titles.


def values(value):
    return value if isinstance(value,list) else [] if value is None else [value]


def media_key(item):
    identity=item.get('_downloaded_from') or item.get('Id')
    try:identity=uuid.UUID(identity).hex
    except (ValueError,TypeError,AttributeError):pass
    return item.get('_server',''),identity


def number(value):
    try:
        text=str(value)
        value=int(text.rsplit('.',1)[-1])
        return value & 0xffffffff if 0<=value<2**64 else None
    except (ValueError,TypeError):return None


def row_id(row,kind):
    if kind=='recordingSearch':return row.get('recordingId')
    return row.get('myShowsItemId')


def object_id(row,kind):
    identity=row_id(row,kind)
    if kind=='myShowsItemSearch' and isinstance(identity,str) and identity.startswith('tivo:ctl.'):
        return str((12<<32)|number(identity))
    if isinstance(identity,str) and identity.startswith('tivo:rc.'):
        return str((18<<32)|number(identity))
    if kind=='myShowsItemSearch' and isinstance(identity,str) and identity.startswith('tivo:cl.'):
        return str((17<<32)|number(identity))
    return None


def bookmark_projection(n,item,record,body_id,*,collection=None,episode_count=None,availability=None):
    """Saved series open the original programme/episode actions, not recordings.

    MyShowsRfiScreenController.onExamineItem asks MdoUtil.getFolderType;
    MyShowsItem.isFolder (Trio field 1422) chooses its recording-group screen.
    A streaming bookmark has a collection identity, but no recording folder.
    Keeping this flag false follows the original goGroupActions route. The
    native series adapter supplies its Collection to that actions factory
    so it selects programme details, the episode guide and VOD actions.
    """
    series=item['Type']=='Series'
    row={'type':'myShowsItem','myShowsItemId':f'tivo:{"cl" if series else "ctl"}.{n}',
         'bodyId':body_id,'collectionId':record['collectionId'],
         'title':item['Name'],'description':item.get('Overview',''),
         'collectionType':'series' if series else 'movie','isFolder':False,
         'count':1,'startTime':record['createDate'],
         **({'movieYear':item['ProductionYear']} if item.get('ProductionYear') else {})}
    # The My Shows info pane reads artwork and text from the item's image
    # list and collectionForCollectionId; a bare movie row showed neither.
    images=(collection or {}).get('image')
    if images:row['image']=images
    if availability is None:
        partners=list(dict.fromkeys(offer['example']['partnerId']
            for offer in (collection or {}).get('broadbandOfferGroupForCollectionId',[])
            if (offer.get('example') or {}).get('transportType')=='ipVod' and
               isinstance(offer['example'].get('partnerId'),str)))
        availability=([dict(type='onDemandAvailability',brandingPartnerId=partners,deviceType='stb')]
                      if partners else [])
    # MyShowsItem has its own original Trio availability field. Inline
    # collection offer groups alone do not supply the native availability
    # indicator for a My Shows row.
    if availability:row['onDemandAvailability']=availability
    if not series:
        # MdoUtil.isMovie looks only for this attribute; without it the info
        # pane has no type for the row and stays empty.
        row['attribute']=['movie']
        if record.get('contentId'):row['contentId']=record['contentId']
        if collection:row.update(levelOfDetail='medium',collectionForCollectionId=collection)
        return row
    if episode_count is None:
        episode_count=next((item[key] for key in ('RecursiveItemCount','ChildCount')
                            if type(item.get(key)) is int and item[key]>=0),0)
    unplayed=(item.get('UserData') or {}).get('UnplayedItemCount')
    row.update(attribute=['tvSeries'],count=max(0,episode_count),
               newItemCount=unplayed if type(unplayed) is int and unplayed>=0 else 0,
               levelOfDetail='medium',collectionForCollectionId=collection or
               dict(type='collection',collectionId=record['collectionId'],collectionType='series',
                    title=item['Name'],description=item.get('Overview','')))
    return row


class NativeDownloads:
    def __init__(self,provider,items=None):
        self.provider=provider
        self.items=items or self._disk_items
        # Refresh lock: held only by a refresh (background worker or an
        # explicit refresh() caller) while it does disk/network work. The UI
        # reply path never acquires it.
        self.lock=threading.RLock()
        # State lock: held only to publish or copy the state below. Never
        # held during I/O or while waiting for anything.
        self._state_lock=threading.Lock()
        self._refreshed=threading.Condition(self._state_lock)
        self.snapshot=(frozenset(),{},frozenset())
        self.bookmarks={}
        self.bookmark_counts={}
        self.filter_snapshot=(0,{})
        self.category_ids=owned_category_ids
        self.reply_wait=REPLY_WAIT
        self.refresh_budget=REFRESH_BUDGET
        self.refresh_cooldown=REFRESH_COOLDOWN
        self._state=STATE_NONE
        self.revision=0
        self._running=False;self._started=0.0;self._stuck_logged=False
        self._finished=None;self._slow=False
        self._deferred=frozenset();self._torrent_rows=()

    @property
    def leaves(self):return self.snapshot[0]
    @property
    def groups(self):return self.snapshot[1]
    @property
    def owned(self):return self.snapshot[2]

    def _local_items(self):
        from jellyfin_downloads import Downloads
        return Downloads().items()

    def _torrent_items(self,keep=False):
        torrents=getattr(self.provider,'torrents',None)
        if not callable(torrents):return []
        try:rows=[item for item in torrents().finished_items() if torrent_owned(item)]
        except (OSError,ValueError,KeyError,TypeError):
            # For My Shows, an offline or failing torrent owner keeps the
            # completions last verified instead of removing them.
            return list(self._torrent_rows) if keep else []
        self._torrent_rows=tuple(rows)
        return rows

    def _disk_items(self,local=None,keep=False):
        rows=list(self._local_items() if local is None else local)
        rows.extend(self._torrent_items(keep))
        unique={}
        for item in rows:
            if isinstance(item,dict):unique.setdefault(media_key(item),item)
        return list(unique.values())[:MAX_LOCAL]

    def refresh(self):
        """Refresh now in the calling thread (explicit callers and the worker).

        Never hold this lock while asking original Mind for an upstream
        response, and never call this from the UI reply path.
        """
        with self.lock:return self._refresh()

    def _publish(self,snapshot,bookmarks,counts,state):
        with self._state_lock:
            if state<self._state:return False
            if (snapshot,bookmarks,counts,state)!=(self.snapshot,self.bookmarks,self.bookmark_counts,self._state):
                self.revision+=1
            self.snapshot=snapshot;self.bookmarks=bookmarks;self.bookmark_counts=counts
            self._state=state
            return True

    def _snapshot(self,items):
        rows=[item for item in items if isinstance(item,dict) and
              (item.get('_local_download') or torrent_owned(item)) and
              item.get('Type') in ('Movie','Episode','Video','Recording')]
        # Keep the saved copy and exact Jellyfin identities stable. Never
        # merge unrelated editions merely because their display titles match.
        unique={}
        for item in rows:unique.setdefault(media_key(item),item)
        rows=list(unique.values())[:MAX_LOCAL]
        leaves=[];groups={}
        remember=getattr(self.provider,'remember_inventory',None) or getattr(self.provider,'remember',None)
        for item in rows:
            n=remember(item);leaves.append(n)
            if item.get('Type')=='Episode' and item.get('SeriesName'):
                identity=item.get('SeriesId') or uuid.uuid5(uuid.NAMESPACE_URL,
                    'opentivo:dvr-series:'+str(item.get('_server',''))+':'+item['SeriesName'].strip().casefold()).hex
                try:identity=uuid.UUID(identity).hex
                except (ValueError,TypeError):continue
                groups.setdefault(identity,[]).append(n)
        folders={};local_series={}
        for identity,children in groups.items():
            managed=all(torrent_owned(self.provider.records[n]) for n in children)
            if len(children)<2 and not managed:continue
            latest=max((self.provider.records[n] for n in children),
                       key=lambda r:r.get('DateCreated') or r.get('StartDate') or '')
            series={**latest,'Id':identity,'Name':latest['SeriesName'],'Type':'Series',
                'RecursiveItemCount':len(children),'ChildCount':len(children),'_children':children,
                'UserData':{'UnplayedItemCount':sum(not self.provider.records[n].get('UserData',{}).get('Played',False)
                                                  for n in children)}}
            catalog=getattr(self.provider,'on_demand',None)
            if managed and callable(getattr(catalog,'remember',None)):
                # Completed seasons are library episodes, not DVR recordings.
                # Use the catalogue's collection identity all the way through
                # the original programme-actions/season/episode guide.
                series['_torrent_series']=True
                with catalog.lock:
                    parent=catalog.items.get(catalog.numbers.get(identity),{})
                    if parent.get('Type')=='Series' and parent.get('_server')=='jellyfin.local':
                        # Keep the series synopsis/provider IDs, not the last
                        # episode's plot and episode-specific TVDB identity.
                        series={**parent,**{key:series[key] for key in
                            ('Id','Name','Type','DateCreated','_torrent_series','_children','RecursiveItemCount','ChildCount','UserData')}}
                    folder=catalog.remember(series)
                    episodes=[self.provider.records[n] for n in children]
                    for episode in episodes:catalog.remember(episode)
                    local_series[folder]=tuple(episodes)
                self.provider.records[folder]=series
            else:folder=remember(series)
            folders[folder]=children
        catalog=getattr(self.provider,'on_demand',None)
        if callable(getattr(catalog,'remember',None)):
            with catalog.lock:catalog.local_series=local_series
        snapshot=(frozenset(leaves),{n:tuple(children) for n,children in folders.items()},
                  frozenset(leaves)|frozenset(folders))
        return snapshot,leaves

    def _refresh(self):
        deadline=time.monotonic()+self.refresh_budget
        with self._state_lock:
            previous=dict(self.bookmarks);cold=self._state<STATE_PARTIAL
        if self.items==self._disk_items:
            local=self._local_items()
            if cold:
                # Cold start: publish verified local copies and saved titles
                # from cached metadata before any torrent or Jellyfin request.
                snapshot,_=self._snapshot(local)
                self._publish(snapshot,self._cached_bookmarks(previous),{},STATE_PARTIAL)
            items=self._disk_items(local,keep=True)
        else:items=self.items()
        snapshot,leaves=self._snapshot(items)
        # A cold My Shows reply must see completed files as soon as their
        # local owner verifies them. Resolving unrelated remote bookmarks
        # can take several seconds; it must not hide completed seasons.
        self._publish(snapshot,self._cached_bookmarks(previous),{},STATE_PARTIAL)
        bookmarks,counts,kept=self._resolve_bookmarks(previous,deadline)
        self._publish(snapshot,bookmarks,counts,STATE_COMPLETE)
        series_rows={n:self.provider.item(n,'-') for n in snapshot[1]
                     if self.provider.records[n].get('_torrent_series')}
        write_bookmark_previews({**series_rows,**bookmarks},retain=kept)
        self._publish_preview_counts()
        return leaves

    def _saved_bookmarks(self):
        """Resolve saved titles now and record their counts (explicit callers)."""
        with self._state_lock:previous=dict(self.bookmarks)
        result,counts,kept=self._resolve_bookmarks(previous)
        write_bookmark_previews(result,retain=kept)
        with self._state_lock:self.bookmark_counts=counts
        return result

    def _cached_bookmark(self,catalog,n,record):
        """A saved row from already cached metadata only (no network or disk)."""
        item=getattr(catalog,'items',{}).get(n)
        if item is None:
            # OnDemand loads this verified metadata dictionary at startup.
            # Reuse the same opaque identity as ensure_item(), without making
            # its possible network request on a cold My Shows reply.
            identity=getattr(catalog,'restore',{}).get(n)
            remote=getattr(getattr(catalog,'titles',None),'remote',{})
            cached=remote.get(identity) if isinstance(remote,dict) else None
            if isinstance(cached,dict) and cached.get('Id')==identity:item=cached
        if not isinstance(item,dict) or item.get('Type') not in ('Movie','Series'):return None
        try:
            from jellyfin_myshows_display import bookmark_row
            record=dict(record)
            if item['Type']=='Series':record.pop('contentId',None)
            return bookmark_row(bookmark_projection(n,item,record,'-'))
        except (ValueError,KeyError,TypeError,AttributeError):return None

    def _saved_records(self):
        catalog=getattr(self.provider,'on_demand',None)
        records=getattr(catalog,'bookmarks',{})
        if not isinstance(records,dict) or not records:return catalog,[]
        saved=[]
        for key,record in list(records.items())[:MAX_LOCAL]:
            n=number(key)
            if n is None or not 0x20000000<=n<0x40000000 or not isinstance(record,dict):continue
            saved.append((n,record))
        return catalog,saved

    def _cached_bookmarks(self,previous):
        """Saved titles for a cold start: last rows, else cached metadata."""
        catalog,saved=self._saved_records();result={}
        for n,record in saved:
            row=previous.get(n) or self._cached_bookmark(catalog,n,record)
            if row is not None:result[n]=row
        return result

    def _resolve_bookmarks(self,previous,deadline=None):
        """Resolve only IDs the user explicitly saved; never enumerate a library.

        Runs in the refresh worker, never in claims()/the socket reader or the
        UI reply path. A removed or unavailable saved title must not discard
        other bookmarks or recordings. A saved title whose provider is slow,
        offline or failing keeps the row last published for it (or one built
        from cached metadata) instead of disappearing. Returns rows, counts
        and the numbers that were kept rather than resolved.
        """
        catalog,saved=self._saved_records()
        if not saved:return {},{},set()
        from jellyfin_myshows_display import bookmark_row
        resolved={};counts={};kept=set();deferred=set()
        # Titles the last budget did not reach go first; output order below
        # stays the saved order, so IDs and row order do not change.
        for n,record in sorted(saved,key=lambda pair:pair[0] not in self._deferred):
            if deadline is not None and time.monotonic()>=deadline:deferred.add(n)
            else:
                try:
                    catalog.ensure_item(n);item=catalog.items[n]
                    if item.get('Type') not in ('Movie','Series'):continue
                    if item['Type']=='Series':record.pop('contentId',None)
                    maker=getattr(catalog,'bookmark_item',None)
                    resolved[n]=bookmark_row(maker(n,'-') if maker else bookmark_projection(n,item,record,'-'))
                except (OSError,ValueError,KeyError,TypeError):pass
                else:
                    if item['Type']=='Series':
                        from native_preview_counts import available_episodes
                        try:counts[n]=available_episodes(catalog,item)
                        except (OSError,ValueError,KeyError,TypeError):pass
                    continue
            row=previous.get(n) or self._cached_bookmark(catalog,n,record)
            if row is not None:resolved[n]=row;kept.add(n)
        self._deferred=frozenset(deferred)
        if deferred:print(f'OPENTE3_MYSHOWS_REFRESH_DEFERRED saved={len(deferred)}',flush=True)
        return {n:resolved[n] for n,_ in saved if n in resolved},counts,kept

    def _publish_preview_counts(self):
        from native_preview_counts import write_counts
        from myshows_metadata import _hd
        catalog=getattr(self.provider,'on_demand',None)
        items=getattr(catalog,'items',{})
        for n,(available,hd) in self.bookmark_counts.items():write_counts(n,(0,available,hd))
        # The existing inventory already displays the local folder instead
        # of its saved row when account + SeriesId are identical. Supply its
        # split summary without changing that choice, IDs or title [count].
        for folder,children in self.groups.items():
            item=self.provider.records[folder]
            matches=[n for n in self.bookmark_counts if media_key(items.get(n,{}))==media_key(item)]
            if len(matches)!=1:continue
            available,vod_hd=self.bookmark_counts[matches[0]]
            known=[_hd(self.provider.records[n]) for n in children]
            hd=sum(value is True for value in known)+vod_hd if vod_hd>=0 and all(type(value) is bool for value in known) else -1
            write_counts(folder,(len(children),available,hd))

    def native_preview_counts(self,item,metadata,owner,hd=-1):
        """Describe one original DVR folder only with an exact saved work."""
        if not item.get('isFolder') or item.get('collectionType')!='series' or not metadata:return None
        recordings=item.get('count')
        if type(recordings) is not int or not 0<recordings<=100000:return None
        ids={str(key).casefold():str(value).casefold() for key,value in metadata.get('ProviderIds',{}).items() if value}
        if not ids:return None
        from jellyfin_library_cache import account_key
        try:account=account_key(owner.client)
        except (AttributeError,TypeError,ValueError):return None
        catalog=getattr(self.provider,'on_demand',None);source=getattr(catalog,'source',None)
        matches=[]
        # Short state lock only: a running refresh must not delay this.
        with self._state_lock:known_counts=dict(self.bookmark_counts)
        for n in known_counts:
            saved=getattr(catalog,'items',{}).get(n,{})
            if saved.get('Type')!='Series' or str(n) not in getattr(catalog,'bookmarks',{}):continue
            saved_ids={str(key).casefold():str(value).casefold() for key,value in saved.get('ProviderIds',{}).items() if value}
            common=ids.keys() & saved_ids.keys()
            if not common or any(ids[key]!=saved_ids[key] for key in common):continue
            provider=source
            if hasattr(source,'sources'):
                provider=dict(source.sources).get(saved.get('_server'))
                if provider is None:provider=getattr(source,'owner',{}).get(saved.get('Id'))
            try:
                if provider is None or account_key(provider.client)!=account:continue
            except (AttributeError,TypeError,ValueError):continue
            matches.append(known_counts[n])
        if len(matches)!=1:return None
        available,vod_hd=matches[0]
        return recordings,available,hd+vod_hd if hd>=0 and vod_hd>=0 else -1

    def bookmark(self,n,body_id):
        return {**self.bookmarks[n],'bodyId':body_id}

    def explicit(self,request):
        kind=request.get('type')
        fields=('objectIdAndType','myShowsItemId') if kind=='myShowsItemSearch' else (
            'recordingId','recordingIdForResolve','contentId','collectionId','objectIdAndType')
        present=[field for field in fields if request.get(field) not in (None,'',[])]
        if len(present)>1:return None,None
        if not present:return None,[]
        field=present[0];requested=values(request[field])
        if len(requested)>MAX_LOCAL:return None,None
        return field,requested

    def owns(self,identity,field):
        n=number(identity)
        text=str(identity)
        if n in self.bookmarks:
            series=self.bookmarks[n].get('collectionType')=='series'
            if field=='objectIdAndType':
                try:return int(text)>>32==(17 if series else 12)
                except ValueError:return False
            return field=='myShowsItemId' and text.startswith('tivo:cl.' if series else 'tivo:ctl.')
        if n not in self.owned:return False
        if field=='objectIdAndType':
            try:kind=int(text)>>32
            except ValueError:return False
            return kind==(17 if n in self.groups else 18)
        if field=='myShowsItemId':
            return text.startswith('tivo:cl.' if n in self.groups else 'tivo:rc.')
        if field in ('recordingId','recordingIdForResolve'):return text.startswith('tivo:rc.') and n in self.leaves
        return text.startswith('tivo:ct.' if field=='contentId' else 'tivo:cl.')

    @staticmethod
    def query_supported(request):
        for key,prefix in (('categoryId','ca'),('recordingFilterId','rfs')):
            if any(not isinstance(v,str) or not re.fullmatch(r'tivo:'+prefix+r'\.[0-9]+',v)
                   for v in values(request.get(key))):return False
        if any(kind not in FILTER_KINDS for kind in values(request.get('filterType'))):return False
        for entry in values(request.get('filter')):
            if isinstance(entry,str):
                if not re.fullmatch(r'tivo:rfs\.[0-9]+',entry):return False
            elif not isinstance(entry,dict) or entry.get('filterType') not in FILTER_KINDS:return False
        if any(request.get(key) for key in ('collectionType','recordingType','source','minStartTime','maxStartTime')):return False
        order=values(request.get('orderBy'))
        if order not in ([],['title'],['startTime']):return False
        if request.get('format') not in (None,'record','idSequence'):return False
        states={str(value).casefold().replace('_','') for value in values(request.get('state'))}
        if states-{'complete','completed','inprogress','scheduled','cancelled','canceled','error','deleted'}:return False
        try:
            offset=int(request.get('offset',0));count=int(request.get('count',100))
        except (ValueError,TypeError):return False
        return 0<=offset and 1<=count<=1000 and offset+count<=MAX_PREFIX

    def claims(self,kind,request):
        if kind not in ('myShowsItemSearch','recordingSearch') or not isinstance(request,dict):return False
        # handles() calls this on the asyncio reader. It must never lock, read
        # files, publish IDLs, or wait for a worker that awaits native_reader.
        if not self.query_supported(request):return False
        field,requested=self.explicit(request)
        if requested is None:return False
        if field:
            local=any(self.owns(identity,field) for identity in requested)
            mixed=any(not self.owns(identity,field) for identity in requested)
            return local and (not mixed or callable(getattr(self.provider,'native_reader',None)))
        if kind=='recordingSearch':return False
        parent=request.get('parentMyShowsItemId')
        if parent:
            n=number(parent)
            return (n in self.groups or n in self.bookmarks and self.bookmarks[n].get('collectionType')=='series') and self.owns(parent,'myShowsItemId')
        # The worker verifies disk copies. With none, it forwards this exact
        # original query unchanged, so no native inventory is replaced.
        return callable(getattr(self.provider,'native_reader',None))

    def _native(self,request):
        reader=getattr(self.provider,'native_reader',None)
        if not callable(reader):raise ValueError('Original native inventory is unavailable')
        return reader(deepcopy(request))

    def _filter_specs(self,request):
        """Resolve original filter IDs in the worker, retaining native queries."""
        entries=list(values(request.get('filter')))+list(values(request.get('recordingFilterId')))
        entries.extend({'filterType':kind} for kind in values(request.get('filterType')))
        if request.get('categoryId'):
            entries.append({'filterType':'category','source':{'categoryId':values(request['categoryId'])}})
        if not entries:return []
        references=[entry for entry in entries if isinstance(entry,str)]
        if references:
            stamp,known=self.filter_snapshot
            if time.monotonic()-stamp>30 or any(identity not in known for identity in references):
                query={key:deepcopy(request[key]) for key in ('bodyId','schemaVersion') if key in request}
                reply=self._native({**query,'type':'recordingFilterSearch','offset':0,'count':50})
                if not isinstance(reply,dict) or reply.get('type')!='recordingFilterList':return None
                rows=reply.get('recordingFilter',[])
                if not isinstance(rows,list) or len(rows)>100:return None
                known={row['recordingFilterId']:row for row in rows if isinstance(row,dict) and
                       isinstance(row.get('recordingFilterId'),str)}
                self.filter_snapshot=(time.monotonic(),known)
            entries=[known.get(entry) if isinstance(entry,str) else entry for entry in entries]
        mapping=None;result=[]
        for entry in entries:
            if not isinstance(entry,dict) or entry.get('filterType') not in FILTER_KINDS:return None
            kind=entry['filterType'];labels=set()
            if kind=='category':
                sources=values(entry.get('source'))
                identities=[identity for source in sources if isinstance(source,dict)
                            for identity in values(source.get('categoryId'))]
                if not identities or any(not isinstance(identity,str) or
                    not re.fullmatch(r'tivo:ca\.[0-9]+',identity) for identity in identities):return None
                if mapping is None:mapping=self.category_ids()
                if any(identity not in mapping for identity in identities):return None
                labels={mapping[identity] for identity in identities}
            result.append((kind,labels))
        return result

    def _facts(self,n):
        if n in self.groups:return [self.provider.records[child] for child in self.groups[n]]
        if n in self.bookmarks:
            catalog=getattr(self.provider,'on_demand',None)
            return [getattr(catalog,'items',{}).get(n,{})]
        return [self.provider.records.get(n,{})]

    def _matches_filters(self,n,specs):
        if specs is None:return False
        facts=self._facts(n)
        for kind,labels in specs:
            if kind=='category':matched=any(labels.intersection(programme_labels(item)) for item in facts)
            elif kind=='episodicShows':matched=any(item.get('Type') in ('Series','Episode') for item in facts)
            elif kind=='suggestions':matched=any(item.get('IsSuggestion') is True for item in facts)
            elif kind=='goingAwaySoon':
                matched=False
                for item in facts:
                    try:
                        expiry=datetime.fromisoformat(item['ExpirationDate'].replace('Z','+00:00'))
                        matched|=expiry.tzinfo is not None and expiry>datetime.now(timezone.utc)
                    except (KeyError,ValueError,TypeError,AttributeError):pass
            elif kind=='partiallyViewed':
                matched=False
                for item in facts:
                    user=item.get('UserData') or {};position=user.get('PlaybackPositionTicks')
                    duration=item.get('RunTimeTicks')
                    matched|=(type(position) in (int,float) and math.isfinite(position) and position>0 and not user.get('Played') and
                              (type(duration) not in (int,float) or 0<position<duration))
            else:
                # Provider/device nodes belong to the original discovery flow;
                # a local title is not a fabricated device or provider folder.
                matched=False
            if not matched:return False
        return True

    def local_rows(self,request,body_id):
        parent=request.get('parentMyShowsItemId')
        if parent:
            selected=list(self.groups.get(number(parent),[]))
        elif request.get('flatten'):
            selected=sorted(self.leaves)
        else:
            folder_for={n:folder for folder,children in self.groups.items() for n in children}
            selected=list(dict.fromkeys(folder_for.get(n,n) for n in sorted(self.leaves)))
        states={str(v).casefold().replace('_','') for v in values(request.get('state'))}
        include=not states or bool(states&{'complete','completed'})
        if not include:selected=[]
        specs=self._filter_specs(request)
        rows=[self.provider.item(n,body_id) for n in selected if self._matches_filters(n,specs)]
        if include and not parent and request['type']=='myShowsItemSearch':
            # Keep saved locators and their IDs resolvable, but display a
            # completed local copy once when it was also bookmarked earlier.
            local={media_key(self.provider.records[n]) for n in self.leaves}
            local.update(media_key({'_server':item.get('_server',''),'Id':item['SeriesId']}) for n in self.leaves
                         if (item:=self.provider.records[n]).get('SeriesId'))
            catalog=getattr(self.provider,'on_demand',None)
            items=getattr(catalog,'items',{})
            rows.extend(self.bookmark(n,body_id) for n in self.bookmarks
                        if media_key(items.get(n,{})) not in local and self._matches_filters(n,specs))
        return rows

    def _explicit_reply(self,request,body_id,field,requested):
        kind=request['type'];key='myShowsItem' if kind=='myShowsItemSearch' else 'recording'
        reply_type='myShowsItemList' if kind=='myShowsItemSearch' else 'recordingList'
        remote=[v for v in requested if not self.owns(v,field)]
        base={};by_identity={};native_wire={}
        if remote:
            for at in range(0,len(remote),50):
                chunk=remote[at:at+50]
                query={**request,field:chunk,'offset':0,'count':len(chunk)}
                query.pop('format',None)
                base=self._native(query)
                if not isinstance(base,dict) or base.get('type')!=reply_type or not isinstance(base.get(key),list):return base
                if len(base[key])!=len(chunk):return self._native(request)
                by_identity.update((str(identity),row) for identity,row in zip(chunk,base[key]))
                if request.get('format')=='idSequence':
                    if field=='objectIdAndType':wire=chunk
                    else:
                        sequence=self._native({**query,'format':'idSequence'})
                        if not isinstance(sequence,dict) or sequence.get('type')!='idSequence':return sequence
                        wire=sequence.get('objectIdAndType',[])
                        if len(wire)!=len(chunk):return self._native(request)
                    native_wire.update((str(identity),str(w)) for identity,w in zip(chunk,wire))
        ordered=[]
        states={str(v).casefold().replace('_','') for v in values(request.get('state'))}
        include_local=not states or bool(states&{'complete','completed'})
        specs=self._filter_specs(request)
        for value in requested:
            n=number(value)
            if self.owns(value,field):
                if not include_local or not self._matches_filters(n,specs):continue
                if kind=='myShowsItemSearch' and n in self.bookmarks:
                    row=self.bookmark(n,body_id);ordered.append((object_id(row,kind),row));continue
                children=self.groups.get(n,[n]) if kind=='recordingSearch' else [n]
                publish=getattr(self.provider,'publish_recording_map',None)
                if kind=='recordingSearch' and len(requested)==len(children)==1 and callable(publish):
                    publish(rating_numbers=children)
                for child in children:
                    row=self.provider.recording(child,body_id) if kind=='recordingSearch' else self.provider.item(child,body_id)
                    ordered.append((object_id(row,kind),row))
            elif str(value) in by_identity:ordered.append((native_wire.get(str(value)),by_identity[str(value)]))
        offset=max(0,int(request.get('offset',0)));count=min(1000,max(1,int(request.get('count',100))))
        page=ordered[offset:offset+count]
        return self._format(request,{**base,'type':reply_type,key:[row for _,row in page],
            'isTop':offset==0,'isBottom':offset+len(page)>=len(ordered)},kind,page)

    @staticmethod
    def _sort_key(row,title):
        if title:return str(row.get('title') or '').casefold()
        return str(row.get('startTime') or '')

    def _inventory_reply(self,request,body_id):
        offset=int(request.get('offset',0));count=int(request.get('count',100))
        needed=offset+count;native=[];base={};bottom=True
        if not request.get('parentMyShowsItemId'):
            for at in range(0,needed,50):
                size=min(50,needed-at)
                query={**request,'offset':at,'count':size,'format':'idSequence'}
                query.pop('responseTemplate',None)
                reply=self._native(query)
                if not isinstance(reply,dict) or reply.get('type')!='idSequence':return reply
                # Original Trio omits an empty repeated field. An absent ID
                # array is empty; explicit null/malformed values stay errors.
                identities=reply.get('objectIdAndType',[])
                if not isinstance(identities,list):return reply
                if len(identities)>size or any(number(identity) is None for identity in identities):return self._native(request)
                if identities:
                    resolve={**request,'objectIdAndType':identities}
                    for key in ('offset','count','format'):resolve.pop(key,None)
                    base=self._native(resolve)
                    if not isinstance(base,dict) or base.get('type')!='myShowsItemList' or not isinstance(base.get('myShowsItem'),list):return base
                    rows=base['myShowsItem']
                    if len(rows)!=len(identities) or any(not isinstance(row,dict) for row in rows):return self._native(request)
                    native.extend((str(identity),row) for identity,row in zip(identities,rows))
                bottom=bool(reply.get('isBottom')) or len(identities)<size
                if bottom:break
        local=self.local_rows(request,body_id)
        native_ids={row_id(r,'myShowsItemSearch') for _,r in native}
        local=[r for r in local if row_id(r,'myShowsItemSearch') not in native_ids]
        title=values(request.get('orderBy'))==['title']
        local.sort(key=lambda r:self._sort_key(r,title),reverse=not title)
        # Insert local copies without reordering original native rows/folders.
        merged=list(native)
        for row in local:
            wanted=self._sort_key(row,title);place=len(merged)
            for at,(_,current) in enumerate(merged):
                actual=self._sort_key(current,title)
                if (wanted<actual if title else wanted>actual):place=at;break
            merged.insert(place,(object_id(row,'myShowsItemSearch'),row))
        page=merged[offset:offset+count]
        return self._format(request,{**base,'type':'myShowsItemList','myShowsItem':[row for _,row in page],
            'isTop':offset==0,'isBottom':bottom and offset+len(page)>=len(merged)},'myShowsItemSearch',page)

    @staticmethod
    def _format(request,reply,kind,pairs=None):
        if request.get('format')!='idSequence':return reply
        key='myShowsItem' if kind=='myShowsItemSearch' else 'recording'
        ids=[identity for identity,_ in pairs] if pairs is not None else [object_id(row,kind) for row in reply[key]]
        if any(identity is None for identity in ids):raise ValueError('Unsupported native item identity')
        return {'type':'idSequence','objectIdAndType':ids,'isTop':reply.get('isTop',True),
                'isBottom':reply.get('isBottom',True)}

    def _request_refresh(self):
        """Start the single background refresh unless one is running.

        Returns the monotonic time until which a reply may wait for the
        running refresh, or None when replies should use published rows now.
        """
        now=time.monotonic()
        with self._state_lock:
            if self._running:
                if not self._stuck_logged and now-self._started>2*self.refresh_budget+60:
                    self._stuck_logged=True
                    print(f'OPENTE3_MYSHOWS_REFRESH_STUCK s={int(now-self._started)}',flush=True)
                # Once a partial snapshot is published, later requests can
                # use it while the same refresh completes. Cold callers still
                # receive the short initial wait for their first rows.
                return None if self._state>=STATE_PARTIAL else self._started+self.reply_wait
            if self._slow and self._finished is not None and now-self._finished<self.refresh_cooldown:
                return None
            self._running=True;self._started=now;self._stuck_logged=False
        try:
            threading.Thread(target=self._background_refresh,name='My Shows inventory',daemon=True).start()
        except RuntimeError:
            with self._refreshed:
                self._running=False;self._refreshed.notify_all()
            print('OPENTE3_MYSHOWS_REFRESH_FAILED error=RuntimeError',flush=True)
            return None
        return now+self.reply_wait

    def _background_refresh(self):
        started=time.monotonic();ok=False
        try:
            self.refresh();ok=True
        except Exception as error:
            # Keep every previously published row. Log the type only: no
            # titles, IDs, URLs or credentials.
            print(f'OPENTE3_MYSHOWS_REFRESH_FAILED error={type(error).__name__}',flush=True)
        finally:
            finished=time.monotonic();slow=finished-started>self.reply_wait
            with self._refreshed:
                self._running=False;self._finished=finished;self._slow=slow
                self._refreshed.notify_all()
            if slow:print(f'OPENTE3_MYSHOWS_REFRESH_SLOW ms={int((finished-started)*1000)} ok={int(ok)}',flush=True)

    def _await_refresh(self,until):
        """Wait, without holding any lock, until the refresh ends or until."""
        if until is None:return
        with self._refreshed:
            while self._running:
                remaining=until-time.monotonic()
                if remaining<=0:break
                self._refreshed.wait(remaining)

    def _cold_start(self):
        """Before any refresh has published: saved titles from cached metadata."""
        with self._state_lock:
            if self._state!=STATE_NONE:return
        self._publish(self.snapshot,self._cached_bookmarks({}),{},STATE_PLACEHOLDER)

    def _view(self):
        """One consistent copy of the published state for a whole reply."""
        with self._state_lock:view=copy(self)
        catalog=getattr(self.provider,'on_demand',None)
        saved=getattr(catalog,'bookmarks',None)
        if isinstance(saved,dict) and view.bookmarks:
            # A title the user removed since the last refresh is not shown
            # again. Unavailable saved titles are never removed here.
            saved={number(key) for key in list(saved)}
            view.bookmarks={n:row for n,row in view.bookmarks.items() if n in saved}
        return view

    def reply(self,request,body_id):
        """Answer one UI query without waiting on disk, torrent or Jellyfin I/O.

        A refresh this reply starts is used if it completes within
        reply_wait; otherwise the last published rows answer now and the
        refresh updates later replies.
        """
        self._await_refresh(self._request_refresh())
        self._cold_start()
        view=self._view();filters=view.filter_snapshot
        try:return view._answer(request,body_id)
        finally:
            if view.filter_snapshot is not filters:self.filter_snapshot=view.filter_snapshot

    def _answer(self,request,body_id):
        if not self.leaves and not self.bookmarks:return self._native(request)
        field,requested=self.explicit(request)
        if requested is None:return self._native(request)
        if field:return self._explicit_reply(request,body_id,field,requested)
        return self._inventory_reply(request,body_id)
