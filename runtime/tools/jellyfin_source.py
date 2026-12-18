"""Bounded Jellyfin library pages and visible-channel guide windows.

API mode uses the selected user's permissions. The optional local-db metadata
mode opens the server database read-only; authentication, artwork and playback
still use Jellyfin. It is limited to unrestricted administrators until all of
Jellyfin's per-item access rules can be reproduced locally.
"""
import argparse
import concurrent.futures
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import queue
import sqlite3
import threading
import time
import uuid
from jellyfin_catalog import Jellyfin, load_local_config


FIELDS = 'Overview,DateCreated,ChildCount,RecursiveItemCount,UserData,ProviderIds,Genres'
# Finished torrent inventory needs the same artwork descriptors as ordinary
# catalogue rows.  Without these fields the native My Shows adapter receives
# a playable file and synopsis but no cover identity, so it cannot expose the
# cover through the existing artwork transport.
LIBRARY_FIELDS = ('Overview,DateCreated,ProviderIds,Genres,Studios,MediaSources,MediaStreams,People,'
                  'ChildCount,RecursiveItemCount,PlayAccess,Path,ImageTags,SeriesPrimaryImageTag,'
                  'ParentPrimaryImageTag,BackdropImageTags,PrimaryImageTag')
TYPES = {
    'Movie': 'MediaBrowser.Controller.Entities.Movies.Movie',
    'Series': 'MediaBrowser.Controller.Entities.TV.Series',
    'Episode': 'MediaBrowser.Controller.Entities.TV.Episode',
    'TvChannel': 'MediaBrowser.Controller.LiveTv.LiveTvChannel',
    'Program': 'MediaBrowser.Controller.LiveTv.LiveTvProgram',
}


def identified(item):
    """True when Jellyfin's metadata providers identified this title.

    On Demand (TiVo and Desktop) hides movies/series with no provider id
    (TMDb, IMDb, TVDb, ...): unmatched files such as stray uploads.
    """
    return any(str(value).strip() for value in (item.get('ProviderIds') or {}).values())


def bounded(limit):
    if not 1 <= limit <= 200:
        raise ValueError('Page size must be between 1 and 200')
    return limit


class ApiSource:
    catalog_request_timeout = 120
    def __init__(self, client):
        self.client = client
        self.library_cache = None
        self.libraries = None
        self._episode_lock=threading.Lock()
        self._episode_states={}
        self._episode_pool=None

    def close_catalog(self,wait=True):
        if self._episode_pool is not None:self._episode_pool.shutdown(wait=wait,cancel_futures=True)

    def episode_count(self,series_id):
        if self.library_cache is None:return None
        try:return self.library_cache.series_episode_count(series_id)
        except (OSError,sqlite3.Error):return None

    def episode_page(self,series_id,offset,limit):
        """Known episodes stay visible while one bounded background read retries."""
        cached=self.cached_page(offset,limit,series_id=series_id)
        if cached and not cached.get('Pending'):return cached
        key=uuid.UUID(str(series_id)).hex,self.library_signature(),offset,limit
        now=time.monotonic();started=[]
        with self._episode_lock:
            state=self._episode_states.setdefault(key,dict(value=None,future=None,retry=0,updated=0))
            future=state['future']
            if future is not None and future.done():
                try:state.update(value=future.result(),retry=0,updated=now)
                except (OSError,ValueError,concurrent.futures.CancelledError):state['retry']=now+3
                state['future']=None
            if state['future'] is None and now>=state['retry'] and (
                    state['value'] is None or now-state['updated']>=300):
                if self._episode_pool is None:
                    self._episode_pool=concurrent.futures.ThreadPoolExecutor(max_workers=2,thread_name_prefix='Series episodes')
                state['future']=self._episode_pool.submit(self.library_page,offset,limit,series_id=series_id,_timeout=15)
                started.append(state['future'])
            for old in list(self._episode_states):
                if len(self._episode_states)<=32:break
                prior=self._episode_states[old]
                if old!=key and (prior['future'] is None or prior['future'].done() or prior['future'].cancel()):
                    self._episode_states.pop(old)
        if started and not (cached and cached.get('Items')):
            concurrent.futures.wait(started,timeout=.2)
        with self._episode_lock:
            future=state['future']
            if future is not None and future.done():
                try:state.update(value=future.result(),retry=0,updated=time.monotonic())
                except (OSError,ValueError,concurrent.futures.CancelledError):state['retry']=time.monotonic()+3
                state['future']=None
            pending=state['future'] is not None or state['retry']>0 or state['value'] is None
            result=state['value'] or cached
            if result is None:
                result=dict(Items=[],TotalRecordCount=max(1,self.episode_count(series_id) or 0),StartIndex=offset)
            return {**result,'Pending':pending or bool(result.get('Pending'))}

    def enable_library_cache(self):
        from jellyfin_library_cache import LibraryCache
        try:
            self.library_cache = LibraryCache(self.client)
            from jellyfin_libraries import Libraries
            self.libraries=Libraries(self.client,self.provider_section)
            self.libraries.refresh()
            self.selected_libraries()
        except (OSError, sqlite3.Error):
            # An unavailable cache must not prevent normal authenticated use.
            self.library_cache = None

    def selected_libraries(self):
        if self.libraries is None:return None
        rows=self.libraries.selected()
        if self.library_cache is not None:self.library_cache.selection=rows if rows is not None else False
        return rows

    def library_signature(self):
        rows=self.selected_libraries()
        return tuple(sorted(i['Id'] for i in rows)) if rows is not None else ('pending',)

    def cached_page(self, offset, limit, **query):
        if self.library_cache is None:return None
        if self.libraries is not None:self.selected_libraries()
        try:return self.library_cache.page(offset,limit,**query)
        except (OSError, sqlite3.Error):return None

    def remember_page(self, page, offset, kinds=None, series_id=None, library_id=None):
        if self.library_cache is None:return
        if self.libraries is not None and library_id is None:return
        try:self.library_cache.seed_page(page.get('Items') or [],kinds,offset,
                                        int(page.get('TotalRecordCount') or 0),series_id,library_id)
        except (OSError, sqlite3.Error):pass

    def _scoped_page(self,operation,offset,limit,*,text=None,kinds=None,_timeout=120,
                     search_sort='relevance'):
        from jellyfin_libraries import relevant
        rows=self.selected_libraries()
        if rows is None:raise ValueError('Library list is loading')
        values={};total=0;wanted=offset+limit;pending=False
        for library in relevant(rows,kinds or ('Movie','Series')):
            gathered=[];position=0;count=0
            try:
                while position<wanted:
                    size=min(200,wanted-position)
                    page=(self.search_page(text,position,size,_timeout=_timeout,_library_id=library['Id'],search_sort=search_sort)
                          if operation=='search' else self.library_page(position,size,kinds=kinds,
                              _timeout=_timeout,_library_id=library['Id']))
                    chunk=page.get('Items') or [];gathered.extend(chunk);position+=len(chunk)
                    count=int(page.get('TotalRecordCount') or 0)
                    pending|=bool(page.get('Pending'))
                    if not chunk or position>=count:break
            except (OSError,ValueError):
                # One unavailable library must not hide later selected ones.
                # Keep this prefix provisional so its missing rows get retried.
                pending=True
            total+=count
            values.update((i['Id'],i) for i in gathered)
        values=list(values.values())
        if operation=='search' and search_sort=='relevance':
            from jellyfin_titles import search_order
            values.sort(key=lambda item:search_order(item,text or ''))
        else:values.sort(key=lambda i:((i.get('SortName') or i.get('Name') or '').casefold(),i['Id']))
        return dict(Items=values[offset:offset+limit],TotalRecordCount=max(total,len(values)+(1 if pending else 0)),
                    StartIndex=offset,Pending=pending)

    def client_for(self, item_id):
        """The client that serves this item (MultiSource: its own server)."""
        return self.client

    def enrich_metadata(self, item, wait=0):
        from jellyfin_metadata import enrich
        return enrich(self, item, wait)

    def discovery_items(self,limit=24):
        """Sample bounded pages across the library, not its alphabetic prefix."""
        import random
        first=self.library_page(0,1);total=int(first.get('TotalRecordCount') or 0)
        if total<=limit:return self.library_page(0,max(1,limit))['Items']
        size=min(8,limit);positions=range(max(1,total-size+1));values={}
        for offset in random.sample(positions,min(len(positions),(limit+size-1)//size)):
            for item in self.library_page(offset,size)['Items']:values[item['Id']]=item
        return list(values.values())[:limit]

    def item(self, item_id):
        return self.client.get(f'Users/{self.client.user_id}/Items/{uuid.UUID(item_id).hex}')

    _dvr_cache = None

    def dvr_identities(self, _timeout=None):
        """IDs of Jellyfin DVR recordings and their series groupings.

        Jellyfin also exposes its DVR folder as a "Recordings" library, so a
        recursive Items search returns recordings. Those belong to My Shows
        only; On Demand excludes them. Cached briefly; IDs only."""
        now = time.monotonic()
        cached = self._dvr_cache
        if cached and cached[0] is self.client and now - cached[1] < 60:
            return cached[2]
        identities = set()
        for offset in range(0, 2000, 200):
            page = self.client.get('LiveTv/Recordings', userId=self.client.user_id,
                                   startIndex=offset, limit=200, enableTotalRecordCount='true',
                                   **({'_timeout':_timeout} if _timeout else {}))
            for item in page.get('Items', []):
                for key in ('Id', 'SeriesId'):
                    if item.get(key):
                        identities.add(uuid.UUID(item[key]).hex)
            if offset + len(page.get('Items', [])) >= page.get('TotalRecordCount', 0):
                break
        self._dvr_cache = (self.client, now, frozenset(identities))
        return self._dvr_cache[2]

    def library_page(self, offset=0, limit=100, series_id=None, kinds=None, _timeout=None,
                     _scan_total=None, _library_id=None):
        bounded(limit)
        if offset < 0:
            raise ValueError('Negative page offset')
        if _timeout is None:
            if series_id:return self.episode_page(series_id,offset,limit)
            cached=self.cached_page(offset,limit,kinds=kinds,series_id=series_id)
            if cached is not None:return cached
        if self.libraries is not None and _library_id is None:
            if not series_id:
                return self._scoped_page('library',offset,limit,kinds=kinds,_timeout=_timeout or 120)
            self.selected_libraries()
            _library_id=self.library_cache.library_for(series_id)
            if not _library_id:raise ValueError('Series is outside the selected libraries')
        params = dict(userId=self.client.user_id, recursive='true',
                      includeItemTypes='Episode' if series_id else ','.join(kinds or ('Movie', 'Series')),
                      startIndex=offset, limit=limit, fields=LIBRARY_FIELDS,
                      enableUserData='true', sortBy='SortName', sortOrder='Ascending',
                      enableTotalRecordCount='true' if _scan_total is None else 'false')
        excluded = self.dvr_identities(_timeout=_timeout) if _timeout else self.dvr_identities()
        if excluded:
            params['excludeItemIds'] = ','.join(sorted(excluded))
        if _library_id:params['parentId']=uuid.UUID(_library_id).hex
        if series_id:
            params['parentId'] = uuid.UUID(series_id).hex
            params['sortBy'] = 'ParentIndexNumber,IndexNumber,SortName'
        page=self.client.get('Items', **params, **({'_timeout':_timeout} if _timeout else {}))
        if series_id and (not isinstance(page,dict) or not isinstance(page.get('Items'),list)):
            raise ValueError('Episode listing is incomplete')
        if _scan_total is not None:page['TotalRecordCount']=_scan_total
        if series_id and not page.get('Items'):
            expected=self.episode_count(series_id)
            if int(page.get('TotalRecordCount') or 0)>offset or offset==0 and expected is not None and expected>0:
                raise ValueError('Episode listing is temporarily incomplete')
        self.remember_page(page,offset,kinds,series_id,_library_id)
        if not series_id and _scan_total is None:
            # Until the local index has this page (it filters exactly), drop
            # unidentified titles from the live page as well.
            page=dict(page,Items=[i for i in page.get('Items') or [] if identified(i)])
        return page

    def provider_image(self, item_id, landscape, *, _prefer_title=False, _candidates=False):
        """Art for a library item from Jellyfin's metadata providers.

        Uses Items/{id}/RemoteImages: the providers Jellyfin itself uses
        (TMDb, OMDb, ...) for the exact item it identified, so no title
        guessing. Returns 'remote:<url>', 'crop43:<url>' or None.
        landscape: the TiVo slot is 4:3. Prefer a real 4:3 image; otherwise
        a 16:9 thumbnail, centre-cropped to 4:3. Portrait slots get posters."""
        try:
            images = self.client.get(f'Items/{item_id}/RemoteImages',
                                     includeAllLanguages='false', limit=100).get('Images') or []
        except (OSError, ValueError):
            return None
        images = [i for i in images if (i.get('Url') or '').startswith('https://')
                  and i.get('Width') and i.get('Height') and i.get('Type') != 'Logo']
        if not images:
            return None

        def size(url):
            return url.replace('/t/p/original/', '/t/p/w780/')

        def rank(image):
            language = 0 if image.get('Language') in ('en', None, '') else 1
            return (language, -(image.get('CommunityRating') or 0), -image['Width'])

        if _prefer_title:
            # An English backdrop can still be entirely untitled. Prefer a
            # provider's titled thumbnail or poster before plain scenic art.
            thumbs=[i for i in images if i.get('Type')=='Thumb' and i.get('Language')=='en']
            posters=[i for i in images if i.get('Type')=='Primary' and i.get('Language')=='en']
            # Keep one landscape choice first, but let OCR compare posters
            # when that thumbnail turns out to contain no readable title.
            titled=sorted(thumbs,key=rank)[:1]+sorted(posters,key=rank)
            if titled:
                urls=['crop43:'+size(i['Url']) for i in titled[:3]]
                return urls if _candidates else urls[0]
        if landscape:
            near = [i for i in images if abs(i['Width'] / i['Height'] - 4 / 3) <= 0.08]
            if near:
                return 'remote:' + size(min(near, key=rank)['Url'])
            wide = [i for i in images if i.get('Type') in ('Thumb', 'Backdrop')
                    and i['Width'] > i['Height']]
            # Titled thumbnails (with a language) read as cover art.
            wide.sort(key=lambda i: (i.get('Type') != 'Thumb', rank(i)))
            if wide:
                return 'crop43:' + size(wide[0]['Url'])
        posters = [i for i in images if i.get('Type') == 'Primary']
        if posters:
            return 'remote:' + size(min(posters, key=rank)['Url'])
        return None

    def provider_image_for_browse(self,item_id,landscape=True):
        return self.provider_image(item_id,landscape,_prefer_title=True)

    def provider_image_candidates_for_browse(self,item_id,landscape=True):
        result=self.provider_image(item_id,landscape,_prefer_title=True,_candidates=True)
        return result if isinstance(result,list) else [result] if result else []

    def art_for_title(self, title):
        """Id of a Jellyfin item with Primary art for this title, or None.

        Recordings of live TV often have no image of their own; the guide
        programme (XMLTV icon), its series, or its channel logo usually does."""
        if not title:
            return None
        try:
            page = self.client.get('Items', userId=self.client.user_id, recursive='true',
                                   searchTerm=title, limit=10,
                                   includeItemTypes='Program,Series,Movie,Episode,TvChannel')
        except (OSError, ValueError):
            return None
        items = page.get('Items') or []
        exact = [i for i in items if (i.get('Name') or '').strip().casefold() == title.strip().casefold()]
        for item in exact:
            if (item.get('ImageTags') or {}).get('Primary'):
                return item['Id']
            if item.get('ChannelId') and item.get('ChannelPrimaryImageTag'):
                return item['ChannelId']
        return None

    def search_page(self, text, offset=0, limit=100, _timeout=None, _library_id=None,
                    search_sort='relevance'):
        """Movies and series whose title matches text (TiVo Search)."""
        bounded(limit)
        if offset < 0:
            raise ValueError('Negative page offset')
        if _timeout is None:
            cached=self.cached_page(offset,limit,text=text,search_sort=search_sort)
            if cached is not None:return cached
        if self.libraries is not None and _library_id is None:
            return self._scoped_page('search',offset,limit,text=text,_timeout=_timeout or 120,search_sort=search_sort)
        params = dict(userId=self.client.user_id, recursive='true', searchTerm=text,
                      includeItemTypes='Movie,Series', startIndex=offset, limit=limit,
                      fields=LIBRARY_FIELDS, enableUserData='true', sortBy='SortName',
                      sortOrder='Ascending', enableTotalRecordCount='true')
        excluded = self.dvr_identities(_timeout=_timeout) if _timeout else self.dvr_identities()
        if excluded:
            params['excludeItemIds'] = ','.join(sorted(excluded))
        if _library_id:params['parentId']=uuid.UUID(_library_id).hex
        page=self.client.get('Items', **params, **({'_timeout':_timeout} if _timeout else {}))
        self.remember_page(page,offset,library_id=_library_id)
        # Search follows the authenticated library, including playable titles
        # without provider IDs. Filtering after paging also corrupts offsets.
        return page

    def channels(self, offset=0, limit=100):
        try:
            page=self.client.get('LiveTv/Channels',userId=self.client.user_id,
                                 startIndex=offset,limit=bounded(limit),enableTotalRecordCount='true',fields='Genres,Tags')
        except (OSError,ValueError):
            self.channels_incomplete=True
            raise
        self.channels_incomplete=False
        return page

    def recordings_page(self, offset=0, limit=100, series_id=None):
        # This endpoint is the DVR inventory. General Items/library searches
        # belong to On Demand and must never populate My Shows.
        if offset < 0:
            raise ValueError('Negative page offset')
        return self.client.get('LiveTv/Recordings', userId=self.client.user_id,
            startIndex=offset, limit=bounded(limit), fields=FIELDS,
            enableUserData='true', enableTotalRecordCount='true')

    def programs(self, channel_ids, start, end, offset=0, limit=200):
        if not channel_ids or len(channel_ids) > 20 or end <= start or end - start > timedelta(hours=8):
            raise ValueError('Guide requests need 1–20 visible channels and a window of at most eight hours')
        page = self.client.get('LiveTv/Programs', userId=self.client.user_id,
            channelIds=','.join(uuid.UUID(i).hex for i in channel_ids),
            minEndDate=start.isoformat(), maxStartDate=end.isoformat(),
            startIndex=offset, limit=bounded(limit), fields='Overview,Genres,ProviderIds',
            sortBy='StartDate', sortOrder='Ascending', enableTotalRecordCount='true')
        # The first pass schedules identity checks. Subsequent guide refreshes
        # or banner/art requests can consume completed checks without blocking
        # the firmware on metadata services.
        page['Items'] = [self.enrich_metadata({**item, '_opentivo_dvr': True}) for item in page.get('Items') or []]
        from native_programme_metadata import remember
        remember(page['Items'],self.client)
        return page


class LocalDatabaseSource(ApiSource):
    catalog_request_timeout = None
    def __init__(self, client, database):
        super().__init__(client)
        self.path = Path(database).resolve(strict=True)
        policy = client.get(f'Users/{client.user_id}').get('Policy', {})
        if (not policy.get('IsAdministrator') or not policy.get('EnableAllFolders')
                or policy.get('BlockedTags') or policy.get('BlockItemsWithTags')
                or policy.get('MaxParentalRating') is not None):
            raise ValueError('Local database mode currently requires an unrestricted administrator; use API mode for this user')
        self.live_tv = policy.get('EnableLiveTvAccess', False)

    def connect(self):
        connection = sqlite3.connect(self.path.as_uri() + '?mode=ro', uri=True, timeout=2)
        connection.execute('PRAGMA query_only=ON')
        connection.row_factory = sqlite3.Row
        return connection

    def _page(self, kinds, offset, limit, extra='', values=(), order='Id'):
        bounded(limit)
        if offset < 0:
            raise ValueError('Negative page offset')
        where = 'Type IN (' + ','.join('?' for _ in kinds) + ')' + extra
        params = tuple(TYPES[k] for k in kinds) + tuple(values)
        with self.connect() as connection:
            total = connection.execute('SELECT COUNT(*) FROM BaseItems WHERE ' + where, params).fetchone()[0]
            rows = connection.execute('SELECT * FROM BaseItems WHERE ' + where +
                                      ' ORDER BY ' + order + ' LIMIT ? OFFSET ?', params + (limit, offset)).fetchall()
        return {'Items': [self.normalize(row) for row in rows], 'TotalRecordCount': total,
                'StartIndex': offset}

    @staticmethod
    def normalize(row):
        result = {key: row[key] for key in ('Id', 'Name', 'Overview', 'DateCreated', 'ProductionYear',
                  'RunTimeTicks', 'SeriesId', 'SeriesName', 'SeasonId', 'IndexNumber', 'ParentIndexNumber',
                  'PremiereDate', 'StartDate', 'EndDate', 'ChannelId', 'EpisodeTitle', 'IsMovie', 'IsSeries',
                  'IsRepeat') if row[key] is not None}
        for key in ('Id', 'SeriesId', 'SeasonId', 'ChannelId'):
            if key in result:
                try:
                    result[key] = uuid.UUID(result[key]).hex
                except ValueError:
                    pass
        result['Type'] = next((kind for kind, full in TYPES.items() if full == row['Type']), row['Type'])
        result['IsFolder'] = bool(row['IsFolder'])
        # ChannelNumber and image descriptors are stored in the serialized Data.
        data = json.loads(row['Data'] or '{}')
        for key in ('ChannelNumber', 'ChannelType', 'IsLive', 'IsSports', 'IsNews', 'IsKids'):
            if key in data:
                result[key] = data[key]
        return result

    def library_page(self, offset=0, limit=100, series_id=None, kinds=None):
        if series_id:
            return self._page(['Episode'], offset, limit, ' AND SeriesId=?',
                              (str(uuid.UUID(series_id)).upper(),), 'ParentIndexNumber,IndexNumber,Id')
        # Type narrows the query using Jellyfin's existing indexes. Sorting is
        # intentionally explicit: no index or other server state is modified.
        return self._page(list(kinds or ('Movie', 'Series')), offset, limit, order='SortName,Id')

    def search_page(self, text, offset=0, limit=100):
        # Word-prefix match ("first few letters of a title"), as TiVo Search.
        escaped = text.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')
        return self._page(['Movie', 'Series'], offset, limit,
                          " AND (Name LIKE ? ESCAPE '\\' OR Name LIKE ? ESCAPE '\\')",
                          (escaped + '%', '% ' + escaped + '%'), order='SortName,Id')

    def channels(self, offset=0, limit=100):
        if not self.live_tv:
            return {'Items': [], 'TotalRecordCount': 0}
        return self._page(['TvChannel'], offset, limit)

    def programs(self, channel_ids, start, end, offset=0, limit=200):
        if not self.live_tv:
            return {'Items': [], 'TotalRecordCount': 0}
        if not channel_ids or len(channel_ids) > 20 or end <= start or end - start > timedelta(hours=8):
            raise ValueError('Guide requests need 1–20 visible channels and a window of at most eight hours')
        ids = [str(uuid.UUID(i)).upper() for i in channel_ids]
        return self._page(['Program'], offset, limit,
            ' AND ChannelId IN (' + ','.join('?' for _ in ids) + ') AND EndDate>? AND StartDate<?',
            (*ids, start.astimezone(timezone.utc).strftime('%Y-%m-%d %H:%M:%S'),
             end.astimezone(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')), 'StartDate,Id')


def extra_servers():
    """[(section, ApiSource)] for servers beyond the primary ([jellyfin.N])."""
    try:
        from debian_config import read_settings, jellyfin_servers
        servers = jellyfin_servers(read_settings())
    except Exception:
        return []
    result=[]
    for server in servers:
        if server['section']=='jellyfin':continue
        source=ApiSource(Jellyfin(server['url'],server['token'],server['user_id'],
                         **({'server_type':server['type']} if server.get('type') in ('emby','plex') else {})))
        source.provider_section,source.provider_name=server['section'],server['name']
        source.client.provider_section=server['section']
        source.enable_library_cache()
        result.append((server['section'],source))
    return result


class MultiSource:
    """Several Jellyfin servers presented as one source (same interface as
    ApiSource). Lists are merged; each item remembers the server it came from
    (items carry '_server', the server's settings section), and an unknown id
    is looked up on each server once and cached, so the media gateway and
    artwork server, separate processes, still reach the right server."""

    def __init__(self, sources, live_tv=None, preferred_section=None):
        self.sources = sources                       # [(section, ApiSource)]
        self.live_tv = set(live_tv or [s for s, _ in sources])
        self.preferred_section=preferred_section
        self.owner = {}                              # item id hex -> ApiSource
        # A stalled remote provider cannot occupy the local provider's workers.
        self._catalog_pools = {section:concurrent.futures.ThreadPoolExecutor(
            max_workers=2,thread_name_prefix='Catalog '+section) for section,_ in sources}
        self._catalog_lock = threading.Lock()
        self._catalog_queries = {}
        self.catalog_budget = 2.5
        self._dvr_pool=concurrent.futures.ThreadPoolExecutor(max_workers=4,thread_name_prefix='DVR inventory')
        self._dvr_lock=threading.Lock();self._dvr_states={};self.dvr_budget=2.5

    def close_catalog(self,wait=True):
        for pool in self._catalog_pools.values():pool.shutdown(wait=wait,cancel_futures=True)
        for _,source in self.sources:
            close=getattr(source,'close_catalog',None)
            if close:close(wait=wait)
        pool=getattr(self,'_dvr_pool',None)
        if pool is not None:pool.shutdown(wait=wait,cancel_futures=True)

    def warm_catalog(self):
        """Start the two Browse categories while the native firmware boots."""
        if getattr(self,'_catalog_warming',False):return
        self._catalog_warming=True
        def warm():
            for kind in ('Movie','Series'):
                self.library_page(0,25,kinds=[kind])
        threading.Thread(target=warm,name='Browse prefetch',daemon=True).start()

    def adopt_catalog(self,previous):
        """Retain ready pages across a bridge reload for the same accounts."""
        if previous is self or not hasattr(previous,'_catalog_queries'):return
        previous_sources=dict(previous.sources)
        with previous._catalog_lock,self._catalog_lock:
            for section,source in self.sources:
                old=previous_sources.get(section)
                if old is None:continue
                # Scoped disk rows replace RAM adoption. A freshly changed
                # library selection must never inherit the old query's rows.
                if getattr(source,'libraries',None) is not None:continue
                def identity(s):
                    c=getattr(s,'client',None)
                    signature=s.library_signature() if getattr(s,'libraries',None) is not None else None
                    return tuple(getattr(c,k,None) for k in ('url','user_id','authorization'))+(signature,)
                key=identity(source)
                if not all(key[:3]) or key!=identity(old):continue
                for (owner,query),state in previous._catalog_queries.items():
                    if owner!=section or not state['rows']:continue
                    rows=self._mark(section,source,[dict(i) for i in state['rows']])
                    # Bootstrap the on-disk index from already loaded pages
                    # when this feature is deployed to a running bridge.
                    if hasattr(source,'remember_page'):
                        source.remember_page({'Items':rows,'TotalRecordCount':state['total']},
                                             0,query[2] if query[0]=='library' else None,query[3])
                    self._catalog_queries[(section,query)]=dict(rows=rows,total=state['total'],
                        updated=state['updated'],retry=0,future=None)

    def _catalog_page(self, operation, offset, limit, *, text=None, kinds=None, series_id=None,
                      search_sort='relevance'):
        bounded(limit)
        if offset<0:raise ValueError('Negative page offset')
        sources=self.sources
        if series_id:
            owner=self.source_for(series_id)
            sources=[pair for pair in sources if pair[1] is owner]
        values=[];total=0;pending=False;missing=[];used=False
        for section,source in sources:
            # Query each provider's local sorted prefix, then merge globally.
            # Even a partially built index is immediately useful after reboot.
            # SQL has no public page-size cap; the outward page stays bounded.
            read=getattr(source,'cached_page',None)
            cached=read(0,offset+limit,text=text if operation=='search' else None,
                        kinds=kinds,series_id=series_id,
                        **({'search_sort':search_sort} if operation=='search' and search_sort!='relevance' else {})) if read else None
            if cached is None:
                missing.append((section,source));continue
            used=True;pending|=cached['Pending'];total+=cached['TotalRecordCount']
            values.extend(self._mark(section,source,cached['Items']))
            if series_id and cached['Pending']:
                missing.append((section,source))
        if not used:
            return self._network_catalog_page(operation,offset,limit,text=text,kinds=kinds,series_id=series_id,search_sort=search_sort)
        if missing:
            # No network wait is charged to a request with usable disk data.
            network=self._network_catalog_page(operation,0,offset+limit,text=text,kinds=kinds,
                                               series_id=series_id,sources=missing,wait_budget=0,search_sort=search_sort)
            values.extend(network['Items'])
            total=max(total,network['TotalRecordCount']) if series_id else total+network['TotalRecordCount']
            pending|=network['Pending']
        unique={(i.get('_server'),i['Id']):i for i in values}
        values=list(unique.values())
        if not series_id:
            if operation=='search' and search_sort=='relevance':
                from jellyfin_titles import search_order
                values.sort(key=lambda item:search_order(item,text or ''))
            else:values.sort(key=lambda i:((i.get('SortName') or i.get('Name') or '').casefold(),i['Id']))
        return dict(Items=values[offset:offset+limit],TotalRecordCount=max(total,len(values)),
                    StartIndex=offset,Pending=pending,Cached=True)

    def _network_catalog_page(self, operation, offset, limit, *, text=None, kinds=None,
                              series_id=None, sources=None, wait_budget=None,search_sort='relevance'):
        """Single-flight provider prefixes, with a shared UI wait budget.

        Network work keeps running after that budget. An incomplete or failed
        provider stays Pending instead of turning a primary-only result into
        the complete catalog. Later requests consume the same finished work.
        """
        query=operation,text,tuple(kinds or ()),series_id
        if search_sort!='relevance':query=(*query,search_sort)
        wanted=offset+limit;now=time.monotonic();states=[];started=[]
        sources=sources if sources is not None else self.sources
        if series_id:
            owner=self.source_for(series_id)
            sources=[pair for pair in self.sources if pair[1] is owner]

        def gather(source,seed,state):
            rows=list(seed);total=None;partial=False;began=time.monotonic()
            # This longer deadline is used only by background catalog workers;
            # native replies still use the shared short catalog_budget above.
            timeout=15 if series_id else getattr(source,'catalog_request_timeout',None)
            network={'_timeout':timeout} if timeout else {}
            library={'kinds':kinds,**({'series_id':series_id} if series_id else {})}
            while len(rows)<wanted:
                size=min(25,wanted-len(rows))
                page=(source.search_page(text,len(rows),size,**network,
                         **({'search_sort':search_sort} if search_sort!='relevance' else {})) if operation=='search' else
                      source.library_page(len(rows),size,**library,**network))
                chunk=page.get('Items') or []
                total=int(page.get('TotalRecordCount') or 0)
                partial=bool(page.get('Pending'))
                if series_id and not chunk and total==0 and state['rows']:
                    known=getattr(source,'episode_count',lambda _:None)(series_id)
                    if known!=0:raise ValueError('Episode refresh did not confirm the known list')
                rows.extend(chunk)
                # Publish each fetched prefix, even if later pages are slow.
                # A failure on page two must not discard page one's titles.
                with self._catalog_lock:
                    state['rows']=list(rows);state['total']=total;state['pending']=partial
                    state['updated']=time.monotonic();state['retry']=time.monotonic()+3 if partial else 0
                if not seed and len(rows)==len(chunk):
                    print('OPENTE3_CATALOG_PAGE',getattr(source,'provider_section','provider'),
                          operation,'rows='+str(len(rows)),'total='+str(total),
                          'seconds='+str(round(time.monotonic()-began,3)),flush=True)
                if partial or not chunk or len(rows)>=total:break
            return rows,total,partial

        with self._catalog_lock:
            if operation=='search':
                # Don't queue every superseded keystroke behind an offline
                # provider. Running requests finish; unstarted old ones cancel.
                for key,old in list(self._catalog_queries.items()):
                    if key[1][0]=='search' and key[1]!=query and old['future'] is not None:
                        if old['future'].cancel():self._catalog_queries.pop(key)
            for section,source in sources:
                key=(section,query)
                state=self._catalog_queries.get(key)
                if state is None:
                    state=dict(rows=[],total=None,future=None,updated=0,retry=0,pending=False)
                    self._catalog_queries[key]=state
                future=state['future']
                if future is not None and future.done():
                    try:
                        state['rows'],state['total'],state['pending']=future.result()
                        state['updated']=now;state['retry']=now+3 if state['pending'] else 0
                    except (OSError,ValueError,concurrent.futures.CancelledError):state['retry']=now+3
                    state['future']=None
                fresh=now-state['updated']<300
                partial=state.get('pending',False)
                complete=not partial and state['total'] is not None and len(state['rows'])>=state['total']
                if state['future'] is None and now>=state['retry'] and (
                        not fresh or partial or not complete and len(state['rows'])<wanted):
                    # A recovered library can insert rows before the old
                    # prefix. Its merged offset must restart at zero.
                    seed=state['rows'] if fresh and not partial else []
                    state['future']=self._catalog_pools[section].submit(gather,source,seed,state)
                    started.append(state['future'])
                states.append((section,source,state))
            # Keep active work; evict only finished old query states.
            for key in list(self._catalog_queries):
                if len(self._catalog_queries)<=64:break
                old=self._catalog_queries[key]
                if all(old is not s for _,_,s in states):
                    future=old['future']
                    if future is None or future.done() or future.cancel():
                        self._catalog_queries.pop(key)
        # A subsequent request must not pay the same wait again for work
        # already in flight (for example every tile in a visible grid).
        concurrent.futures.wait(started,timeout=self.catalog_budget if wait_budget is None else wait_budget)
        values=[];total=0;pending=False
        with self._catalog_lock:
            for section,source,state in states:
                future=state['future']
                if future is not None and future.done():
                    try:
                        state['rows'],state['total'],state['pending']=future.result()
                        state['updated']=time.monotonic()
                        state['retry']=time.monotonic()+3 if state['pending'] else 0
                    except (OSError,ValueError,concurrent.futures.CancelledError):state['retry']=time.monotonic()+3
                    state['future']=None
                incomplete=(state.get('pending',False) or state['total'] is None or state['future'] is not None or state['retry']>0
                            or len(state['rows'])<min(wanted,state['total']))
                pending|=incomplete
                values.extend(self._mark(section,source,[dict(i) for i in state['rows']]))
                total+=state['total'] if state['total'] is not None else 1
        if not series_id:
            if operation=='search' and search_sort=='relevance':
                from jellyfin_titles import search_order
                values.sort(key=lambda item:search_order(item,text or ''))
            else:values.sort(key=lambda i:((i.get('SortName') or i.get('Name') or '').casefold(),i['Id']))
        return {'Items':values[offset:offset+limit],
                'TotalRecordCount':max(total,len(values)+(1 if pending else 0)),
                'StartIndex':offset,'Pending':pending}

    @property
    def client(self):
        # Startup may verify a local/secondary Live TV provider while the
        # saved primary is offline. Keep stable source ownership/order, but
        # run capability checks against the provider actually verified.
        return next((source.client for section,source in self.sources
                     if section==self.preferred_section),self.sources[0][1].client)

    def _mark(self, section, source, items):
        for item in items:
            item['_server'] = section
            for key in ('Id', 'SeriesId', 'ChannelId'):
                if item.get(key) and key == 'Id':
                    self.owner[uuid.UUID(item[key]).hex] = source
        return items

    def source_for(self, item_id):
        key = uuid.UUID(str(item_id)).hex
        if key in self.owner:
            return self.owner[key]
        for _,source in self.sources:
            cache=getattr(source,'library_cache',None)
            try:known=cache is not None and cache.contains(key)
            except (OSError,sqlite3.Error):known=False
            if known:
                self.owner[key]=source
                return source
        # Ask every server at once. One at a time, a stalled server cost 15
        # seconds and its film was then requested from the wrong server.
        replies=queue.SimpleQueue()
        def ask(source):
            client=source.client
            try:getattr(client,'steady_get',client.get)(f'Users/{client.user_id}/Items/{key}')
            except Exception:source=None
            replies.put(source)
        for _,source in self.sources:
            threading.Thread(target=ask,args=(source,),name='Find item owner',daemon=True).start()
        for _ in self.sources:
            source=replies.get()
            if source is not None:
                self.owner[key]=source
                return source
        return self.sources[0][1]

    def client_for(self, item_id):
        return self.source_for(item_id).client

    def discovery_items(self,limit=48):
        values=[]
        for section,source in self.sources:
            try:items=source.discovery_items(max(4,limit//len(self.sources)))
            except (OSError,ValueError):continue
            values.extend(self._mark(section,source,items))
        return values

    def _merged(self, call, offset, limit, sort_key, sections=None):
        items, total = [], 0
        for section, source in self.sources:
            if sections is not None and section not in sections:
                continue
            try:
                gathered=[];source_total=None
                # Each API caps a page at 200. Fetch enough of each sorted
                # source to produce the requested global slice; repeatedly
                # fetching page zero made every page after 200 empty.
                while len(gathered)<offset+limit:
                    page=call(source,len(gathered),min(200,offset+limit-len(gathered)))
                    source_total=int(page.get('TotalRecordCount') or 0)
                    chunk=page.get('Items') or []
                    if not chunk:break
                    gathered.extend(chunk)
                    if len(gathered)>=source_total:break
            except (OSError, ValueError) as error:
                print(f'OPENTE3_JELLYFIN_SERVER_UNAVAILABLE {section} {type(error).__name__}', flush=True)
                continue
            items.extend(self._mark(section, source, gathered))
            total += source_total or 0
        if sort_key:
            items.sort(key=sort_key)
        return {'Items': items[offset:offset + limit], 'TotalRecordCount': total, 'StartIndex': offset}

    def item(self, item_id):
        return self.source_for(item_id).item(item_id)

    def dvr_identities(self):
        result = set()
        for _, source in self.sources:
            try:
                result |= source.dvr_identities()
            except (OSError, ValueError):
                pass
        return frozenset(result)

    def library_page(self, offset=0, limit=100, series_id=None, kinds=None):
        return self._catalog_page('library',offset,limit,kinds=kinds,series_id=series_id)

    def search_page(self, text, offset=0, limit=100,*,search_sort='relevance'):
        return self._catalog_page('search',offset,limit,text=text,search_sort=search_sort)

    def recordings_page(self, offset=0, limit=100, series_id=None):
        bounded(limit)
        if offset<0:raise ValueError('Negative page offset')
        def gather(source):
            rows=[];total=None
            for start in range(0,2000,200):
                page=source.recordings_page(start,200);chunk=page.get('Items') or []
                count=int(page.get('TotalRecordCount') or 0)
                if page.get('Pending') or total is not None and count!=total:
                    raise ValueError('DVR inventory is incomplete')
                total=count;rows.extend(chunk)
                if len(rows)>=total:break
                if not chunk:raise ValueError('DVR inventory ended before its total')
            if len(rows)!=total or len({uuid.UUID(i['Id']).hex for i in rows})!=len(rows):
                raise ValueError('DVR inventory is incomplete or repeated')
            self._save_dvr_snapshot(source,rows)
            return rows,total

        def consume(section,state):
            future=state['future']
            if future is None or not future.done():return
            try:
                state['rows'],state['total']=future.result()
                state['updated']=time.monotonic();state['retry']=0
            except Exception as error:
                state['retry']=time.monotonic()+3
                print('OPENTE3_DVR_INVENTORY_UNAVAILABLE',section,type(error).__name__,flush=True)
            state['future']=None

        started=[];states=[]
        with self._dvr_lock:
            now=time.monotonic()
            for section,source in self.sources:
                state=self._dvr_states.get(section)
                if state is None:
                    saved=self._load_dvr_snapshot(source)
                    state=dict(rows=saved,total=len(saved) if saved is not None else None,
                               updated=0,retry=0,future=None)
                    self._dvr_states[section]=state
                # Consume finished work BEFORE considering a refresh. A slow
                # completed first request must not be discarded every 15s.
                consume(section,state)
                if state['future'] is None and now>=state['retry'] and (
                        state['rows'] is None or now-state['updated']>=15):
                    state['future']=self._dvr_pool.submit(gather,source);started.append(state['future'])
                states.append((section,source,state))
        # Existing in-flight work never charges this wait budget again.
        concurrent.futures.wait(started,timeout=self.dvr_budget)
        rows=[];total=0;pending=False
        with self._dvr_lock:
            for section,source,state in states:
                consume(section,state)
                pending|=state['rows'] is None or state['future'] is not None or bool(state['retry'])
                rows.extend(self._mark(section,source,[dict(i) for i in state['rows'] or []]))
                total+=state['total'] or 0
        rows.sort(key=lambda i:i.get('StartDate') or i.get('DateCreated') or '',reverse=True)
        return {'Items':rows[offset:offset+limit],'TotalRecordCount':total,'StartIndex':offset,'Pending':pending}

    @staticmethod
    def _dvr_snapshot_path(source):
        from jellyfin_library_cache import account_key,cache_root
        client=getattr(source,'client',None)
        if not all(getattr(client,key,None) for key in ('url','user_id','authorization')):return None
        return cache_root()/account_key(client)/'dvr-inventory.json'

    @classmethod
    def _load_dvr_snapshot(cls,source):
        from jellyfin_library_cache import share_cache_ownership
        path=cls._dvr_snapshot_path(source)
        if path is None:return None
        try:
            if path.is_symlink() or path.parent.resolve()!=path.parent.absolute():return None
            share_cache_ownership(path)
            if path.stat().st_size>8*1024*1024:return None
            value=json.loads(path.read_text(encoding='utf-8'));rows=value['items']
            if value.get('schema')!=1 or not isinstance(rows,list) or len(rows)>2000:return None
            if value.get('total')!=len(rows) or len({uuid.UUID(i['Id']).hex for i in rows})!=len(rows):return None
            return rows
        except (OSError,ValueError,KeyError,TypeError):return None

    @classmethod
    def _save_dvr_snapshot(cls,source,rows):
        import tempfile
        from jellyfin_library_cache import share_cache_ownership
        path=cls._dvr_snapshot_path(source);pending=None
        if path is None:return
        # Persist presentation metadata and identities only. Playback resolves
        # the actual item again; source paths/HTTP headers/tokens stay absent.
        fields=set(('Id Name Type Overview DateCreated ProductionYear RunTimeTicks SeriesId SeriesName SeasonId '
            'IndexNumber ParentIndexNumber PremiereDate StartDate EndDate ChannelId ChannelName ChannelNumber '
            'EpisodeTitle IsMovie IsSeries IsSports IsNews IsKids IsRepeat IsLive IsHD OfficialRating CommunityRating '
            'Genres ProviderIds UserData ImageTags PrimaryImageTag SeriesPrimaryImageTag ParentPrimaryImageTag '
            'ChannelPrimaryImageTag BackdropImageTags ParentBackdropImageTags Size Container MediaType Status '
            'RecordingStatus DateLastSaved').split())
        payload=json.dumps(dict(schema=1,total=len(rows),items=[{k:v for k,v in i.items() if k in fields} for i in rows]),
                           ensure_ascii=False,separators=(',',':')).encode('utf-8')
        if len(payload)>8*1024*1024:return
        try:
            path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
            if path.is_symlink() or path.parent.resolve()!=path.parent.absolute():return
            share_cache_ownership(path.parent)
            with tempfile.NamedTemporaryFile('wb',dir=path.parent,prefix='.dvr-',delete=False) as stream:
                pending=Path(stream.name);stream.write(payload);stream.flush();os.fsync(stream.fileno())
            pending.chmod(0o600);share_cache_ownership(pending);pending.replace(path)
        except OSError:pass # A fresh complete response remains authoritative.
        finally:
            if pending is not None:pending.unlink(missing_ok=True)

    def channels(self, offset=0, limit=100):
        # Preserve each account's last complete inventory during an outage.
        # Otherwise adding a local input while the network provider is off
        # would prune its native channel rows and shift collision numbers.
        import hashlib,re,tempfile
        from pathlib import Path
        from jellyfin_library_cache import share_cache_ownership
        now=time.monotonic();current=getattr(self,'_channel_inventory',None)
        if current and now-current[0]<15:
            values=current[1]
            return {'Items':values[offset:offset+limit],'TotalRecordCount':len(values),'StartIndex':offset}
        values=[];unavailable=getattr(self,'_live_unavailable',{});self.channels_incomplete=False
        root=Path(os.environ.get('OPENTE3_TRANSLATION_DATA','/var/lib/opente3'))/'jellyfin/channel-inventory'
        for section,source in self.sources:
            if section not in self.live_tv:continue
            client=getattr(source,'client',None)
            cacheable=all(getattr(client,key,None) for key in ('url','user_id','authorization'))
            authorization=str(getattr(client,'authorization',''))
            token=re.search(r'(?:^|,)\s*Token="([^"]+)"',authorization)
            identity='\n'.join((section,str(getattr(client,'url','')),str(getattr(client,'user_id','')),
                                token.group(1) if token else authorization))
            cache=root/(hashlib.sha256(identity.encode()).hexdigest()+'.json')
            share_cache_ownership(cache)
            rows=[]
            try:
                expected=None
                for start in range(0,10000,200):
                    page=source.channels(start,200);total=int(page.get('TotalRecordCount') or 0)
                    if expected is None:expected=total
                    if expected!=total:raise ValueError('Channel inventory changed during refresh')
                    rows.extend(page.get('Items') or [])
                    if len(rows)>=total:break
                else:raise ValueError('Live channel inventory exceeds bound')
                if len(rows)!=expected:raise ValueError('Incomplete channel inventory')
                rows=[{key:item[key] for key in ('Id','Name','ChannelNumber','Type','IsHD','Genres','Tags','ImageTags','PrimaryImageTag') if key in item} for item in rows]
                if len({uuid.UUID(row['Id']).hex for row in rows})!=len(rows):
                    raise ValueError('Repeated channel inventory rows')
                unavailable.pop(section,None)
            except (OSError,ValueError,KeyError,TypeError):
                unavailable[section]=now
                self.channels_incomplete=True
                try:
                    if not cacheable:raise ValueError('No account-scoped channel cache')
                    if cache.stat().st_size>8*1024*1024:raise ValueError('Oversized channel cache')
                    rows=json.loads(cache.read_text(encoding='utf-8'))
                    if not isinstance(rows,list) or len(rows)>10000:raise ValueError('Invalid channel cache')
                    for row in rows:uuid.UUID(row['Id'])
                except (OSError,ValueError,KeyError,TypeError):rows=[]
            else:
                # A full, fresh response is still authoritative when a full
                # disk prevents persistence. Do not restore stale channels
                # or mark a reachable provider offline for a cache failure.
                pending=None
                try:
                    if not cacheable:raise OSError('No account-scoped channel cache')
                    root.mkdir(parents=True,exist_ok=True)
                    share_cache_ownership(root)
                    with tempfile.NamedTemporaryFile('w',encoding='utf-8',dir=root,prefix='.channels-',delete=False) as stream:
                        pending=Path(stream.name);json.dump(rows,stream,ensure_ascii=False)
                    pending.chmod(0o600);share_cache_ownership(pending);pending.replace(cache)
                except OSError:pass
                finally:
                    if pending is not None:
                        try:pending.unlink(missing_ok=True)
                        except OSError:pass
            values.extend(self._mark(section,source,rows))
        self._live_unavailable=unavailable;self._channel_inventory=(now,values)
        return {'Items':values[offset:offset+limit],'TotalRecordCount':len(values),'StartIndex':offset}

    def programs(self, channel_ids, start, end, offset=0, limit=200):
        bounded(limit)
        if offset < 0 or offset + limit > 2000:
            raise ValueError('Merged guide page exceeds bounded window')
        groups = {}
        for channel in channel_ids:
            groups.setdefault(id(self.source_for(channel)), (self.source_for(channel), []))[1].append(channel)
        items = [];total = 0;incomplete=False
        for source, ids in groups.values():
            section=next((section for section,candidate in self.sources if candidate is source),None)
            if time.monotonic()-getattr(self,'_live_unavailable',{}).get(section,-1e9)<30:
                incomplete=True;continue
            try:
                if len(groups)==1:
                    page=source.programs(ids,start,end,offset,limit)
                    count=int(page.get('TotalRecordCount') or 0);values=page.get('Items') or []
                    if count<0 or len(values)>limit or (values and offset+len(values)>count) or (not values and offset<count):
                        raise ValueError('Incomplete provider guide page')
                    return {'Items':sorted(values,key=lambda item:item.get('StartDate') or ''),
                            'TotalRecordCount':count,'StartIndex':offset,'Incomplete':False}
                # A provider's first page is not its whole guide. Native PgDb
                # imports request later pages too; dropping its real total
                # silently left short-episode channels without banner data.
                # Prefixes from each provider suffice for the merged page.
                values=[];expected=None;seen=set();wanted=offset+limit
                while len(values)<wanted:
                    size=min(200,wanted-len(values))
                    page=source.programs(ids,start,end,len(values),size)
                    count=int(page.get('TotalRecordCount') or 0)
                    if count<0 or (expected is not None and count!=expected):
                        raise ValueError('Guide inventory changed during page merge')
                    expected=count;chunk=page.get('Items') or []
                    if len(chunk)>size or len(values)+len(chunk)>count or (not chunk and len(values)<count):
                        raise ValueError('Incomplete provider guide page')
                    for item in chunk:
                        key=item.get('Id') or (item.get('ChannelId'),item.get('StartDate'),item.get('EndDate'))
                        if key in seen:raise ValueError('Repeated provider guide row')
                        seen.add(key)
                    values.extend(chunk)
                    if len(values)>=count:break
                items.extend(values);total+=expected or 0
            except (OSError,ValueError,KeyError,TypeError):
                incomplete=True
                if not hasattr(self,'_live_unavailable'):self._live_unavailable={}
                self._live_unavailable[section]=time.monotonic()
        items.sort(key=lambda i: i.get('StartDate') or '')
        return {'Items': items[offset:offset + limit], 'TotalRecordCount': total, 'StartIndex': offset, 'Incomplete':incomplete}

    def provider_image(self, item_id, landscape):
        return self.source_for(item_id).provider_image(item_id, landscape)

    def provider_image_for_browse(self,item_id,landscape=True):
        owner=self.source_for(item_id)
        lookup=getattr(owner,'provider_image_for_browse',owner.provider_image)
        return lookup(item_id,landscape)

    def provider_image_candidates_for_browse(self,item_id,landscape=True):
        owner=self.source_for(item_id)
        lookup=getattr(owner,'provider_image_candidates_for_browse',None)
        if lookup:return lookup(item_id,landscape)
        result=owner.provider_image(item_id,landscape)
        return [result] if result else []

    def enrich_metadata(self, item, wait=0):
        # DVR folder IDs may be generated locally. Their recorded provider is
        # already known; probing every server for that synthetic ID can block
        # My Shows on an unrelated slow provider before async enrichment starts.
        source=next((s for section,s in self.sources if item.get('_opentivo_dvr') and
                     section==item.get('_server')),None)
        if source is None:source=self.source_for(item['Id'])
        value = source.enrich_metadata(item, wait)
        art = value.get('_verified_art_item')
        if art:
            section = next(section for section,candidate in self.sources if candidate is source)
            self._mark(section, source, [art])
        return value

    def art_for_title(self, title):
        for _, source in self.sources:
            found = source.art_for_title(title)
            if found:
                return found
        return None


def configured_source(mode=None):
    load_local_config()
    preferred=os.environ.get('OPENTE3_JELLYFIN_PROVIDER_SECTION','jellyfin')
    # The environment names the currently verified provider. A local
    # failover must not silently turn that account into the saved primary.
    saved=[];settings=None
    try:
        from debian_config import read_settings,jellyfin_servers
        settings=read_settings();saved=jellyfin_servers(settings)
    except (OSError,KeyError,ValueError):pass
    mode = mode or os.environ.get('OPENTE3_JELLYFIN_MODE', 'api')
    if mode == 'api':
        if not saved:
            saved=[dict(section=preferred,url=os.environ['OPENTE3_JELLYFIN_URL'],
                        token=os.environ['OPENTE3_JELLYFIN_TOKEN'],user_id=os.environ.get('OPENTE3_JELLYFIN_USER_ID'),
                        name='Local Channels' if preferred=='jellyfin.local' else 'Jellyfin')]
        sources=[]
        for server in saved:
            # Only the verified account gets its runtime address override
            # (for example the Windows gateway under WSL). Saved accounts
            # retain their own tokens, names and section exactly once.
            address=server['url']
            if (server['section']==preferred and os.environ.get('OPENTE3_JELLYFIN_TOKEN')==server['token']):
                address=os.environ.get('OPENTE3_JELLYFIN_URL') or address
            source=ApiSource(Jellyfin(address,server['token'],server['user_id'],
                             **({'server_type':server['type']} if server.get('type') in ('emby','plex') else {})))
            source.provider_section,source.provider_name=server['section'],server['name']
            source.client.provider_section=server['section']
            source.enable_library_cache();sources.append((server['section'],source))
        if len(sources)>1:
            from debian_config import live_tv_servers
            return MultiSource(sources,live_tv_servers(settings) if settings is not None else None,preferred_section=preferred)
        return sources[0][1]
    if mode == 'local-db':
        client=Jellyfin(os.environ['OPENTE3_JELLYFIN_URL'],os.environ['OPENTE3_JELLYFIN_TOKEN'],
                       os.environ.get('OPENTE3_JELLYFIN_USER_ID'))
        client.provider_section=preferred
        return LocalDatabaseSource(client, os.environ.get('OPENTE3_JELLYFIN_DB',
                                   'C:/ProgramData/Jellyfin/Server/data/jellyfin.db'))
    raise ValueError('Jellyfin mode must be api or local-db')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mode', choices=('api', 'local-db'))
    parser.add_argument('--check', action='store_true', help='check bounded library and guide reads without printing titles or credentials')
    args = parser.parse_args()
    source = configured_source(args.mode)
    before = time.monotonic()
    library = source.library_page(limit=20)
    channels = source.channels(limit=8)
    start = datetime.now(timezone.utc)
    programs = source.programs([i['Id'] for i in channels['Items']], start, start + timedelta(hours=3)) if channels['Items'] else {'Items': []}
    print(json.dumps({'source': type(source).__name__, 'library_total': library['TotalRecordCount'],
          'library_page': len(library['Items']), 'channels_total': channels['TotalRecordCount'],
          'channel_page': len(channels['Items']), 'guide_page': len(programs['Items']),
          'elapsed_seconds': round(time.monotonic() - before, 3)}))


if __name__ == '__main__':
    main()
