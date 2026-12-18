"""Jellyfin DVR provider for the original client's MyShowsItemSearch contract.

The contract was recovered from libtrio's vFieldInfo tables and observed MRPC
requests. Only LiveTv/Recordings supplies My Shows; the general library belongs
to On Demand. The firmware renders the records.
"""
from datetime import datetime, timedelta, timezone
import threading
import time
import uuid
import zlib
import importlib
import jellyfin_catalog
import jellyfin_ondemand
import jellyfin_versions
import jellyfin_source
import jellyfin_library_cache
import jellyfin_titles
import native_recording_metadata
import native_genres
import native_download_inventory
import native_preview_counts
import recording_channels
import art_crop
import jellyfin_torrents
torrents_scoped = importlib.reload(jellyfin_torrents).scoped


def native_dvr():
    """Native tuner DVR flag (see tools/dvr_lineup.py)."""
    try:
        from setup_linux_translation import data_root
        from pathlib import Path
        return (Path(data_root())/'native-tuners').is_file()
    except Exception:
        return False
import jellyfin_artwork
from jellyfin_myshows_display import title_year, recording_item, bookmark_row
from myshows_metadata import metadata as preview_metadata

import youtube_app
importlib.reload(youtube_app)
importlib.reload(jellyfin_catalog)
importlib.reload(jellyfin_library_cache)
configured_source = importlib.reload(jellyfin_source).configured_source
importlib.reload(jellyfin_titles)
importlib.reload(art_crop)
importlib.reload(jellyfin_artwork)
importlib.reload(native_recording_metadata)
importlib.reload(native_genres)
importlib.reload(native_download_inventory)
importlib.reload(native_preview_counts)
importlib.reload(recording_channels)
importlib.reload(jellyfin_versions)
# Provider revision: include local library playback offer entitlements.
# The live bridge reloads this provider without interrupting the firmware's
# authenticated socket. Reload its catalog contract at the same boundary.
OnDemand = importlib.reload(jellyfin_ondemand).OnDemand


CHANNEL_PARTNER_BASE=0x70000000


def guide_series_id(title, database=None):
    """Episodic guide series id for an exact (case-insensitive) title, or None."""
    import os,sqlite3
    from pathlib import Path
    title=' '.join(str(title or '').split())
    if not title:return None
    if database is None:
        from setup_linux_translation import data_root
        folder=data_root()/'linuxfs/runtime/db';link=folder/'PgDb.sqlite'
        try:target=Path(os.readlink(link))
        except OSError:target=link
        database=folder/target.name
    try:
        db=sqlite3.connect(f'file:{database}?mode=ro',uri=True,timeout=2)
        try:rows=db.execute('SELECT seriesId FROM series WHERE episodic=1 AND title=? COLLATE NOCASE ORDER BY seriesId DESC',(title,)).fetchall()
        finally:db.close()
    except sqlite3.Error:return None
    return rows[0][0] if rows else None


def channel_partner_ids(values):
    """Channel majors when every requested partner id is a recording channel."""
    if isinstance(values,str):values=[values]
    majors=[]
    for value in values or []:
        text=str(value)
        if not text.startswith('tivo:pt.') or not text[8:].isdigit():return []
        major=int(text[8:])-CHANNEL_PARTNER_BASE
        if not 1<=major<=65535:return []
        majors.append(major)
    return majors


def device_name():
    """The device name chosen in MIPSdvr setup (installer Device Name).

    Installs from before /etc/opentivo/device-name existed kept only the
    hostname derived from it; the installer's default name maps back exactly.
    """
    from pathlib import Path
    try:
        name = Path('/etc/opentivo/device-name').read_text(encoding='utf-8').strip()
    except OSError:
        name = ''
    if not name:
        try:
            host = Path('/etc/hostname').read_text().strip()
        except OSError:
            host = ''
        name = 'My OpenTiVo' if host == 'my-opentivo' else host
    name = ''.join(ch for ch in name if ch.isprintable())
    return name[:32]


def tivo_time(value):
    if not value:
        return None
    return datetime.fromisoformat(value.replace('Z', '+00:00')).replace(tzinfo=None).strftime('%Y-%m-%d %H:%M:%S')


class JellyfinMind:
    def torrents(self):
        provider = getattr(self, '_torrents', None)
        if provider is None:
            from jellyfin_torrents import Torrents
            self._torrents = provider = Torrents(self.on_demand)
        return provider

    def torrents_request(self, request):
        provider = getattr(self, '_torrents', None)
        if torrents_scoped(request):provider = self.torrents()
        if provider is None:return False
        provider.observe(request)
        return (torrents_scoped(request) or request.get('type') == 'unifiedItemSearch' and provider.search_active) and provider.handles(request)

    def native_downloads(self):
        helper=getattr(self,'_native_download_inventory',None)
        if helper is None:
            from native_download_inventory import NativeDownloads
            self._native_download_inventory=helper=NativeDownloads(self)
        return helper

    def _dvr_ids(self, request, fields):
        """True only when every requested ID is a known Jellyfin DVR recording.

        handles() also accepts On Demand IDs; routing on it sent library
        collections/offers into the DVR branch (KeyError / empty offers)."""
        values = []
        for field in fields:
            values.extend(self._numbers((request or {}).get(field)))
        return bool(values) and all(0x40000000<=n<0x50000000 and
                                   (n in self.records or n in self.restore) for n in values)

    def music_photos(self):
        """Music & Photos providers (one per Jellyfin server)."""
        if getattr(self, '_music_photos', None) is None:
            from jellyfin_musicphotos import MusicPhotos
            servers = [src for _, src in getattr(self.source, 'sources', [(None, self.source)])]
            self._music_photos = [MusicPhotos(src, self.on_demand.artwork, index)
                                  for index, src in enumerate(servers)]
        # PCs remain independent device-scoped inventories. Refresh only the
        # local registry list; no PC/network scanning runs in this menu reply.
        from desktop_libraries import Bridge,PCUnavailable
        from desktop_library_musicphotos import MusicPhotos as PCMusicPhotos
        try:pcs=[PCMusicPhotos(pc) for pc in Bridge().devices()]
        except PCUnavailable:pcs=[]
        return self._music_photos+pcs

    def music_photos_reply(self, request):
        kind = request.get('type')
        empty = {'type': 'idSequence', 'isTop': True, 'isBottom': True}
        if kind == 'knownHostItemSearch':
            hosts = []
            for provider in self.music_photos():
                try:
                    hosts.extend(provider.hosts())
                except Exception as error:
                    print(f'OPENTE3_MUSIC_PHOTOS_HOST_UNAVAILABLE {type(error).__name__}', flush=True)
            wanted = request.get('objectIdAndType') or []
            if isinstance(wanted, str): wanted = [wanted]
            if wanted:
                hosts = [h for h in hosts if h['objectIdAndType'] in [str(w) for w in wanted]]
            if request.get('format') == 'idSequence':
                return {**empty, 'objectIdAndType': [h['objectIdAndType'] for h in hosts], 'resolvedObject': hosts}
            return {'type': 'knownHostItemList', 'isTop': True, 'isBottom': True, 'knownHostItem': hosts}
        ids = request.get('parentMixId') or request.get('mixId') or []
        if isinstance(ids, str): ids = [ids]
        offset = max(0, int(request.get('offset', 0)))
        count = min(200, max(1, int(request.get('count', 50))))
        for provider in self.music_photos():
            if not provider.owns(ids[0]):
                continue
            if kind == 'mixMappingSearch':
                return provider.mapping_reply(ids[0], offset, count)
            return {'type': 'mixList', 'mix': [provider.describe(i) for i in ids]}
        return {'type': 'mixMappingList', 'mixMapping': [], 'isTop': True, 'isBottom': True}             if kind == 'mixMappingSearch' else {'type': 'mixList', 'mix': []}

    def handles(self, request_type, request=None):
        if request and self.torrents_request(request):return True
        if native_dvr() and self.native_downloads().claims(request_type,request):return True
        if request_type in ('episodeGuide1InfoGet','episodeGuide1ContentSearch'):
            if self.on_demand.handles(request or {}):return True
            values=self._numbers((request or {}).get('collectionId'))
            values+=self._numbers((request or {}).get('contentId'))
            values += [int(v)&0xffffffff for v in (request or {}).get('objectIdAndType',[])]
            if values and any(n not in self.records and 0x40000000<=n<0x50000000 for n in values):
                self.page(0,2000)
            return bool(values) and all(n in self.records or n in self.restore for n in values)
        if request_type in ('mixMappingSearch', 'mixSearch'):
            # Music & Photos (tools/jellyfin_musicphotos.py): ids are uuid:<server>::...
            r = request or {}
            ids = r.get('parentMixId') or r.get('mixId') or []
            if isinstance(ids, str): ids = [ids]
            if ids and all(str(i).startswith('uuid:') for i in ids):
                return True
        if request_type == 'knownHostItemSearch':
            r = request or {}
            if 'DLNA' in str(r.get('serviceRegex', '')):
                return True
            ids = r.get('objectIdAndType') or []
            if isinstance(ids, str): ids = [ids]
            return bool(ids) and all(int(i) >> 32 == 1462 for i in ids)
        if request_type == 'networkedResourceStateEventRegister':
            resources = (request or {}).get('resourceId', [])
            if isinstance(resources, str): resources = [resources]
            return bool(resources) and set(resources) <= {
                'com.tivo.trio.mind.local.default', 'com.tivo.trio.mind.cloud'}
        if request_type in ('contentSearch','collectionSearch','recordingUpdate'):
            values=[]
            for field in ('contentId','collectionId','recordingId'):
                values.extend(self._numbers((request or {}).get(field)))
            if values and all(n in self.records or n in self.restore for n in values):
                return True
        if request_type in ('offerSearch','assetSearch'):
            values=[]
            for field in ('assetId','offerId','contentId','collectionId'):
                values.extend(self._numbers((request or {}).get(field)))
            if values and all(n in self.records or n in self.restore for n in values):
                return True
        if request_type=='partnerInfoSearch' and channel_partner_ids((request or {}).get('partnerId')):
            return True
        my_shows=('myShowsItemSearch', 'recordingSearch', 'recordingFilterSearch')
        if request_type in my_shows and native_dvr():
            # Native tuner DVR: My Shows lists the firmware's own recordings.
            return False
        return request_type in my_shows+('serviceStateEventRegister',) or self.on_demand.handles(request or {})

    def __init__(self, mode=None):
        self.source = configured_source(mode)
        self.on_demand = OnDemand(self.source)
        from torrent_vod import Integration
        self.on_demand.torrent_vod = Integration(self.on_demand,self.torrents)
        # Discovery bar also features My Shows recordings (completed ones).
        self.on_demand.recording_candidates = self.discovery_recordings
        self.records = {}
        self.ids = {}
        self.cache = {}
        self.lock = threading.Lock()
        self.catalog_health = None
        self.restore = {}
        try:
            import json
            from pathlib import Path
            from setup_linux_translation import data_root
            root=data_root();session=json.loads((root/'viewer-session.json').read_text())['session_id']
            for line in (root/'linuxfs/sessions'/session/'etc/opente3-jellyfin-recording-map.tsv').read_text().splitlines():
                fields=line.split();self.restore[int(fields[0])]=fields[2]
        except (OSError,ValueError,KeyError,IndexError):pass

    def adapt_response(self,response):
        if native_dvr():
            from native_recording_metadata import NativeRecordingMetadata
            if response.get('type') in NativeRecordingMetadata.RESPONSE_TYPES:
                native = getattr(self, '_native_recording_metadata', None)
                if native is None:
                    self._native_recording_metadata = native = NativeRecordingMetadata(self.source,self.on_demand.artwork,
                        native_reader=getattr(self,'native_reader',None),
                        preview_counts=lambda item,metadata,owner,hd:self.native_downloads().native_preview_counts(item,metadata,owner,hd))
                return native.adapt(response)
        # The board has no physical RF input. Its authorized local IPTV adapter
        # nevertheless supplies live video. Advertising "tunerless" makes the
        # original Encore client use the Mini layout and suppress its window.
        kind=response.get('type')
        if kind not in ('bodyConfigList','tunerList','channelListStateEvent','spigotMap',
                        'applicationActivationList'):return response
        from pathlib import Path
        from setup_linux_translation import data_root
        if not (data_root()/'jellyfin/local-guide-policy.bin').is_file():return response
        if kind=='applicationActivationList':
            # Without a TiVo account every application is inactive, which
            # hides Central > Music & Photos. Activate only the features that
            # use the home network or USB (no TiVo service, no purchases).
            local={'musicPhotos','dlnaMusicphotos','dlnaVideo','usbMusicphotos','usbVideo'}
            items=response.get('applicationActivation')
            if not isinstance(items,list):return response
            updated=[{**a,'applicationActive':True} if isinstance(a,dict) and
                     a.get('applicationActivationType') in local and not a.get('applicationActive') else a
                     for a in items]
            return {**response,'applicationActivation':updated} if updated!=items else response
        if kind=='spigotMap':
            # The HD UI's TIVOPVR spigot map decides which DVR features exist
            # (VisibilityRequirement: MANAGE_RECORDING, WISHLIST, TODOLIST,
            # FIND_BY_TIME, ...). The local mind reports every control false
            # because no TiVo account is activated, although MIPSdvr's
            # installed local service policy grants them to tivoapp (see
            # native/banner_service.c). Report the same grant to Encore.
            spigot=response.get('spigot')
            if response.get('spigotMapType')!='SpigotMapTIVOPVR' or not isinstance(spigot,dict):return response
            granted={key:(key!='FNonDvrUpsellMessageFeature') for key,value in spigot.items()
                     if key.startswith('F') and isinstance(value,bool)}
            if all(spigot.get(k)==v for k,v in granted.items()):return response
            return {**response,'spigot':{**spigot,**granted}}
        if kind=='channelListStateEvent':
            # The local mind answers channelListStateEventRegister with
            # {isReady: false, reason: [startup]} and IsFinal, so it never
            # reports ready. The Jellyfin lineup is installed (the guide reads
            # it), and Encore hides every Central item that requires a channel
            # list (Manage Recordings, Find by Channel/Time, ...) until ready.
            state=response.get('state') or {}
            if state.get('isReady'):return response
            return {**response,'state':{'type':'channelListState','isReady':True}}
        if kind=='tunerList':
            if response.get('tuner'):return response
            # One local IP playback slot, backed by the same original controller
            # and decoder used by Guide. Do not invent physical RF inputs.
            return {**response,'tuner':[{'type':'tuner','tunerId':'tivo:tu.0'}]}
        changed=False;body=[]
        for original in response.get('bodyConfig',[]):
            value=dict(original);cap=original.get('capabilities',{})
            if 'tunerless' in cap.get('features',[]):
                value['capabilities']={**cap,'features':[v for v in cap['features'] if v!='tunerless']}
                changed=True
            from jellyfin_ondemand import PARTNER_ID
            if value.get('msoPartnerId') != PARTNER_ID:
                value['msoPartnerId']=PARTNER_ID
                changed=True
            name=device_name()
            if name and 'bodyName' in value and value['bodyName']!=name:
                # Settings > Account & System Info "DVR Name": the name chosen
                # in MIPSdvr setup, not the firmware default "DVR-0000".
                value['bodyName']=name
                changed=True
            body.append(value)
        return {**response,'bodyConfig':body} if changed else response

    def catalog_available(self):
        # This describes the local Mind provider, not one remote server's
        # current HTTP connectivity. A failed public-info probe used to latch
        # Encore into its TiVo activation screen, hiding discovery and every
        # other provider until restart. Each catalog/media operation still
        # uses its own authenticated Jellyfin client and permissions.
        return getattr(self, 'source', None) is not None

    def remember_inventory(self,item):
        """Index metadata without rebuilding every native playback file."""
        return self.remember(item,publish=False)

    def remember(self, item, *, publish=True):
        item = {**item, '_opentivo_dvr': True}
        enrich = getattr(self.source,'enrich_metadata',None)
        if enrich and not item.get('_local_download') and not item.get('_torrent_download') and not item.get('_pc_device'):item = enrich(item)
        key = uuid.UUID(item['Id']).hex
        number = self.ids.get(key)
        if number is None:
            # DbRecordingUtil::TrioIdToRecordingId (IDA 0x24d3cf0) parses
            # "tivo:rc.<n>" with 32-bit strtol, so DVR IDs must stay below
            # 2^31. 0x40000000-0x4fffffff is disjoint from On Demand
            # (0x2/0x3xxxxxxx) and native EPG (0x5/0x6xxxxxxx) identities.
            number = 0x40000000 | (zlib.crc32(uuid.UUID(key).bytes) & 0x0fffffff)
            while number in self.records and self.records[number]['Id'] != key:
                number = 0x40000000 | ((number + 1) & 0x0fffffff)
            self.ids[key] = number
        self.records[number] = {**item, 'Id': key}
        if publish:self.publish_recording_map(rating_numbers=(number,))
        return number

    def publish_recording_map(self,*,rating_numbers=()):
        # Share only recording IDs, media UUIDs and duration with the translated
        # firmware adapter. The player still requests the original Jellyfin
        # inventory item through the host's permission-checked /vod transport.
        import json, os
        from pathlib import Path
        from setup_linux_translation import data_root
        root = data_root()
        rating_numbers=set(rating_numbers)
        try:
            session = json.loads((root / 'viewer-session.json').read_text())['session_id']
            directory = (root / 'linuxfs/sessions' / session / 'etc').resolve(strict=True)
        except (OSError, KeyError, ValueError):
            return
        if directory.parent.parent != (root / 'linuxfs/sessions').resolve():
            return
        rows = []
        records = directory / 'opente3-jellyfin-recordings'
        records.mkdir(mode=0o755, exist_ok=True)
        records.chmod(0o755)
        for number, source in self.records.items():
            if source.get('Type') not in ('Movie', 'Episode', 'Video', 'Recording'):
                continue
            try:
                identity = uuid.UUID(source['Id']).hex
            except (KeyError, ValueError, TypeError):
                continue
            native_id = (18 << 32) | number
            duration = int(source.get('RunTimeTicks', 0) // 10_000_000)
            rows.append(f'{number} {native_id} {identity} {duration}\n')
            if rating_numbers and number not in rating_numbers:continue
            if source.get('_local_download') or source.get('_torrent_download'):
                # The same original IP player displays saved VOD. Publish
                # its native showing as well as the My Shows recording so
                # Info, duration and track menus receive the same metadata.
                self.on_demand.publish_asset(number,source,rating_wait=.75 if number in rating_numbers else None)
            try:
                local=source.get('_local_download') or source.get('_torrent_download')
                data = self.native_recording(number, source, duration,
                    rating_context=(root,session,.75 if number in rating_numbers and not local else None))
            except (KeyError, ValueError, TypeError, OSError):
                continue
            path = records / f'{number}.idl'
            if not path.is_file() or path.read_bytes() != data:
                part = records / f'.{number}.{os.getpid()}.tmp'
                part.write_bytes(data)
                part.chmod(0o644)
                part.replace(path)
        target = directory / 'opente3-jellyfin-recording-map.tsv'
        temporary = directory / ('opente3-jellyfin-recording-map.' + str(os.getpid()) + '.tmp')
        temporary.write_text(''.join(rows))
        temporary.chmod(0o644)
        temporary.replace(target)

    _codec = None

    def native_recording(self, number, source, duration,*,rating_context=None):
        """Marshal the original TvDbRecording the classic playback segue expects.

        TvAesClassicUiSegue::CreatePlaybackRequest (IDA 0x147fd60) resolves the
        trio ID and calls TvSqlMarshallers::MarshalRecording (0x2505668). The
        translated adapter answers that call for Jellyfin DVR IDs with this
        record; objectName "<n>/-1" is the DbObjectId::ToString form that
        TvVideoPlaybackScreen::CreatePlayRecordingRequest parses back into
        TvVideoMgrPlayRecordingRequest.idRecording. Metadata only, no secrets.
        """
        if JellyfinMind._codec is None:
            from idl_wire import Codec
            JellyfinMind._codec = Codec('/var/lib/opente3/linuxfs/firmware/tvlib/idl/all.tvbin')
        def stamp(value):
            if not value:
                return None
            return int(datetime.fromisoformat(value.replace('Z', '+00:00')).timestamp())
        start = stamp(source.get('DateCreated') if source.get('_local_download') or source.get('_torrent_download') else
                      source.get('StartDate') or source.get('PremiereDate') or source.get('DateCreated')) or int(time.time())
        seconds = max(1, duration)
        span = {'.type': 'TvBusDuration', 'nanoseconds': seconds * 1_000_000_000}
        when = {'.type': 'TvBusDateTime', 'nanoseconds': start * 1_000_000_000}
        until = {'.type': 'TvBusDateTime', 'nanoseconds': (start + seconds) * 1_000_000_000}
        episode = source.get('Type') == 'Episode'
        display_title, display_year = title_year(source, series_title=episode)
        program = {'.type': 'TvDbProgram', 'objectName': '', 'title': display_title,
                   'vActor': [], 'vAdvisory': [], 'vChoreographer': [], 'vDirector': [], 'vExecProducer': [],
                   'vProgramGenre': [], 'vGuestStar': [], 'vHost': [], 'vProducer': [], 'vWriter': [],
                   'description': (source.get('Overview') or '')[:2000], 'isEpisode': episode}
        if episode:
            program['episodeTitle'] = source.get('Name') or ''
            if source.get('IndexNumber') is not None:
                program['episodeNumber'] = int(source['IndexNumber'])
        if display_year and not episode:
            program['movieYear'] = display_year
        if rating_context is not None:
            from native_rating_client import enrich_program
            root,session,wait=rating_context
            program=enrich_program(program,source,root,session,wait=wait)
        name = f'{number}/-1'
        bookmarks=[]
        if source.get('_local_download') or source.get('_torrent_download'):
            # The classic recording segue discovers Resume through this
            # native relation, independently of Trio Content.bookmarkPosition.
            # Use the same account/item proof as the working VOD transport.
            position=self.on_demand.playback_position(source,native=True)
            if type(position) is int and 0<position<=0x7fffffff and position<seconds*1000:
                bookmarks=[{'.type':'TvDbBookmark','objectName':'',
                    'time':{'.type':'TvBusDuration','nanoseconds':position*1_000_000}}]
        value = {'.type': 'TvDbRecording', 'objectName': name, 'recordedDuration': span,
                 'vActualShowing': [], 'vBookmark': bookmarks, 'allocationPlan': [],
                 'vConflictsWithRecording': [], 'vPart': [],
                 'showing': {'.type': 'TvDbShowing', 'objectName': '', 'time': when, 'duration': span, 'program': program},
                 'startTime': when, 'stopTime': until,
                 'recordingState': 'IN_PROGRESS' if self._recording_state(source) == 'inProgress' else 'COMPLETE'}
        return JellyfinMind._codec.encode(value)

    def inventory(self):
        """DVR inventory only, before My Shows combines series into folders."""
        cached = self.cache.get('inventory')
        if cached and time.monotonic() - cached[0] < 3 and not getattr(self,'inventory_pending',False):
            return cached[1]
        result = [];pending=False;failed=False
        for start in range(0, 2000, 200):
            try:
                page = self.source.recordings_page(start, 200)
            except (OSError,ValueError):
                pending=True;failed=True
                break
            pending|=bool(page.get('Pending'))
            rows = page.get('Items') or []
            result.extend(rows)
            if not rows or len(result) >= page.get('TotalRecordCount', len(result)):
                break
        if failed and cached:
            previous=[self.records[n] for n in cached[1] if n in self.records and
                      not self.records[n].get('_local_download') and not self.records[n].get('_torrent_download')]
            by_id={item['Id']:item for item in previous};by_id.update((item['Id'],item) for item in result)
            result=list(by_id.values())
        result.extend(self.native_downloads().items())
        numbers = list(dict.fromkeys(self.remember_inventory(item) for item in result))
        self.inventory_pending=pending
        self.cache['inventory'] = time.monotonic(), numbers
        return numbers

    def page(self, offset, count, parent=None):
        numbers = self.inventory()
        groups = {}
        for number in numbers:
            item = self.records[number]
            if item.get('Type') != 'Episode' or not item.get('SeriesName'):
                continue
            identity = item.get('SeriesId') or uuid.uuid5(uuid.NAMESPACE_URL,
                'opentivo:dvr-series:' + str(item.get('_server', '')) + ':' + item['SeriesName'].strip().casefold()).hex
            identity = uuid.UUID(identity).hex
            groups.setdefault(identity, []).append(number)
        self.folders = groups
        if parent:
            selected = groups.get(uuid.UUID(parent).hex, [])
        else:
            folder_for = {}
            for identity, children in groups.items():
                if len(children) < 2:
                    continue
                latest = max((self.records[n] for n in children), key=lambda r:r.get('DateCreated') or r.get('StartDate') or '')
                folder = self.remember_inventory({**latest, 'Id': identity, 'Name': latest['SeriesName'], 'Type': 'Series',
                    'RecursiveItemCount': len(children), 'ChildCount': len(children),
                    'UserData': {'UnplayedItemCount': sum(not self.records[n].get('UserData', {}).get('Played', False) for n in children)},
                    '_children': children})
                for child in children:
                    folder_for[child] = folder
            selected = list(dict.fromkeys(folder_for.get(n, n) for n in numbers))
        return selected[offset:offset + count], len(selected)

    def item(self, number, body_id):
        source = recording_item(self.records[number], self.source)
        if source.get('_torrent_series'):
            from native_download_inventory import bookmark_projection
            record=dict(collectionId=f'tivo:cl.{number}',
                        createDate=tivo_time(source.get('DateCreated')) or '')
            return bookmark_projection(number,source,record,body_id,
                collection=self.on_demand.collection(number,offers=False,preview_offers=False),
                episode_count=len(source.get('_children') or []),
                availability=[dict(type='onDemandAvailability',deviceType='stb',
                    brandingPartnerId=[self.on_demand.torrent_playback_partner()['partnerId']])])
        display_title, display_year = title_year(source, series_title=source.get('Type')=='Episode')
        series = source['Type'] == 'Series'
        user = source.get('UserData', {})
        result = {'type': 'myShowsItem', 'bodyId': body_id,
                  # Encore classifies leaves by the ID type (MdoUtil.getIdTypeIdentifier /
                  # isRecordingId): a recording leaf opens its recording screen and
                  # WatchVideoPlayRecordingModel, not the broadband VOD offer path.
                  'myShowsItemId': f'tivo:cl.{number}' if series else f'tivo:rc.{number}',
                  'collectionId': f'tivo:cl.{number}',
                  'contentId': f'tivo:ct.{number}',
                  'collectionType': 'series' if source['Type'] in ('Series', 'Episode') else 'movie',
                  'title': display_title,
                  'description': source.get('Overview', ''),
                  'attribute': ['tvSeries' if source['Type'] in ('Series','Episode') else 'movie'],
                  'isFolder': series, 'count': source.get('RecursiveItemCount', 0) if series else 1,
                  'newItemCount': user.get('UnplayedItemCount', 0), 'levelOfDetail': 'medium'}
        if source.get('_torrent_download'):
            # Finished torrent movies are native My Shows leaves as well as
            # playable local media.  Include the same verified cover used by
            # the recording detail response on the list row; otherwise the
            # stock My Shows card falls back to its blank placeholder.
            try:
                art = self.on_demand.images(source, landscape=True)
            except (OSError, ValueError, KeyError):
                art = {}
            if art.get('image'):
                result['image'] = art['image']
        if series and result['count']==0:result['title']+=' [0]'
        children=source.get('_children') or []
        example=self.recording(children[0] if children else number,body_id) if children or not series else None
        if example:
            result['myShowsItemExampleForMyShowsItemId']={
                'type':'recordingFolderItem','bodyId':body_id,
                'recordingFolderItemId':f'tivo:rf.{number}',
                'childRecordingId':example['recordingId'],
                'recordingForChildRecordingId':example,
                'contentId':example['contentId'],'collectionId':result['collectionId'],
                'collectionType':result['collectionType'],'title':result['title'],
                'folderItemCount':result['count'],'levelOfDetail':'high'}
        stamp = tivo_time(source.get('DateCreated') or source.get('PremiereDate'))
        if stamp:
            result['startTime'] = stamp
        if display_year and source['Type'] == 'Movie':
            result['movieYear'] = display_year
        if source['Type'] == 'Episode':
            for src, dst in (('IndexNumber', 'episodeNumber'), ('ParentIndexNumber', 'seasonOrYear')):
                if src in source:
                    result[dst] = source[src]
            result['episodeTitle'] = source['Name']
        ticks = source.get('RunTimeTicks', 0)
        if ticks:
            result['duration'] = ticks // 10_000_000
            result['percentWatched'] = min(100, round(100 * user.get('PlaybackPositionTicks', 0) / ticks))
        return result

    @staticmethod
    def recording_genres(item):
        base='TV Shows' if item.get('Type') in ('Episode','Series') else 'Movies'
        return list(dict.fromkeys([base]+[g for g in item.get('Genres') or [] if g and g.casefold()!='series']))

    @staticmethod
    def genre_id(label):
        return 'tivo:ca.'+str(0x1f000000|(zlib.crc32(label.casefold().encode())&0xffffff))

    def recording_filters(self):
        rows=[]
        for index,kind,label in [(1,'category','Kids'),(2,'episodicShows',None),(3,'category','Sports'),
                                 (4,'category','Movies'),(5,'suggestions',None),(6,'goingAwaySoon',None),
                                 (7,'videoProviders',None),(8,'otherBodies',None),(9,'partiallyViewed',None)]:
            row={'type':'recordingFilter','recordingFilterId':f'tivo:rfs.{index}',
                 'active':True,'filterType':kind}
            if label:
                # Encore casts this relation to RecordingFilterSource. A plain
                # Category parses but fails that interface cast and crashes the
                # original My Shows left-column model.
                row['source']={'type':'categoryFilterSource','categoryId':[self.genre_id(label)],'title':label}
            rows.append(row)
        return rows

    def filter_matches(self, number, categories, kinds):
        item = self.records[number]
        children = item.get('_children') or []
        if children:
            return any(self.filter_matches(n, categories, kinds) for n in children)
        genres = {g.casefold() for g in item.get('Genres') or []}
        labels = set(self.recording_genres(item))
        if item.get('IsKids') or genres & {'kids', 'children', "children's", 'family', 'animation'}:
            labels.add('Kids')
        if item.get('IsSports') or genres & {'sports', 'sport'}:
            labels.add('Sports')
        if categories and not set(categories) & {self.genre_id(g) for g in labels}:
            return False
        user = item.get('UserData') or {}
        for kind in kinds:
            if kind == 'episodicShows' and item.get('Type') != 'Episode':
                return False
            if kind == 'suggestions' and not item.get('IsSuggestion'):
                return False
            if kind == 'goingAwaySoon' and not item.get('ExpirationDate'):
                return False
            if kind == 'partiallyViewed' and not (user.get('PlaybackPositionTicks', 0) > 0 and not user.get('Played')):
                return False
            if kind in ('videoProviders', 'otherBodies'):
                return False
        return True

    @staticmethod
    def _numbers(value):
        if value is None:
            return []
        values = value if isinstance(value, (list, tuple)) else [value]
        result = []
        for value in values:
            text = str(value).strip()
            if '.' in text:
                text = text.rsplit('.', 1)[-1]
            try:
                number = int(text, 0) if text.lower().startswith('0x') else int(text, 10)
            except (TypeError, ValueError):
                continue
            result.append(number & 0xffffffff)
        return result

    @staticmethod
    def _recording_state(source):
        status = str(source.get('Status') or '').casefold().replace('_', '').replace(' ', '')
        if source.get('IsInProgress') or status in ('inprogress', 'recording'):
            return 'inProgress'
        if source.get('IsScheduled') or status in ('new', 'scheduled'):
            return 'scheduled'
        if status in ('cancelled', 'canceled'):
            return 'cancelled'
        if status in ('error', 'failed'):
            return 'error'
        return 'complete'

    def recording(self, number, body_id):
        source = recording_item(self.records[number], self.source)
        kind = source.get('Type')
        episode = kind == 'Episode'
        display_title, display_year = title_year(source, series_title=episode)
        state = self._recording_state(source)
        ticks = int(source.get('RunTimeTicks') or 0)
        if not ticks and state=='inProgress' and source.get('StartDate'):
            begin=datetime.fromisoformat(source['StartDate'].replace('Z','+00:00')).timestamp()
            ticks=max(1,int(time.time()-begin))*10_000_000
        result = {
            'type': 'recording', 'bodyId': body_id,
            # Trio ID form: Encore forwards this unchanged as the
            # x-tivo:classicui:playback recordingId argument.
            'recordingId': f'tivo:rc.{number}',
            'contentId': f'tivo:ct.{number}',
            'collectionId': f'tivo:cl.{number}',
            'collectionType': 'series' if episode else 'movie',
            'contentType': 'video', 'isEpisode': episode, 'episodic': episode,
            'state': state, 'desiredState': 'record' if state in ('inProgress','scheduled') else 'erase' if state=='deleted' else 'keep',
            'title': display_title,
            'shortTitle': display_title,
            'description': source.get('Overview') or '',
            'collectionDescription': source.get('Overview') or '',
            'collectionTitle': display_title,
            'duration': ticks // 10_000_000,
            **preview_metadata(source,self.source),
        }
        # Cover art: My Shows' recording screen asks recordingSearch for
        # showcaseBanner / tvShowSeriesLogo images (EncoreImages ruleset).
        try:
            art = self.on_demand.images(source, landscape=True)
        except (OSError, ValueError, KeyError):
            art = {}
        if art.get('imageUrl'):
            url = art['imageUrl']
            result['image'] = [{'type': 'image', 'imageUrl': url, 'imageType': kind_,
                                'width': 480, 'height': 360}
                               for kind_ in ('tvShowSeriesLogo', 'showcaseBanner', 'moviePoster')]
        start = tivo_time(source.get('DateCreated') if source.get('_local_download') or source.get('_torrent_download') else
                         source.get('StartDate') or source.get('PremiereDate') or source.get('DateCreated'))
        end = tivo_time(source.get('EndDate'))
        if start:
            result['startTime'] = start
            result['actualStartTime'] = start
        if end:
            result['actualEndTime'] = end
        if display_year:
            result['movieYear'] = display_year
        if episode:
            if source.get('IndexNumber') is not None:
                result['episodeNum'] = [source['IndexNumber']]
            if source.get('ParentIndexNumber') is not None:
                result['seasonNumber'] = source['ParentIndexNumber']
            result['episodeTitle'] = source.get('Name') or ''
        airdate = tivo_time(source.get('OriginalAirDate') or source.get('PremiereDate'))
        if airdate:
            result['originalAirdate'] = airdate
        return result

    def recording_search(self, request, body_id):
        offset = max(0, int(request.get('offset', 0)))
        count = min(1000, max(1, int(request.get('count', 100))))
        fields = ('collectionId', 'contentId', 'recordingId',
                  'recordingIdForResolve', 'objectIdAndType')
        has_filter = any(request.get(field) not in (None, '', []) for field in fields)
        requested = []
        for field in fields:
            requested.extend(self._numbers(request.get(field)))
        requested = list(dict.fromkeys(requested))
        raw_states = request.get('state')
        states = raw_states if isinstance(raw_states, (list, tuple)) else ([raw_states] if raw_states else [])
        aliases = {'completed': 'complete', 'complete': 'complete',
                   'inprogress': 'inProgress', 'scheduled': 'scheduled',
                   'cancelled': 'cancelled', 'canceled': 'cancelled',
                   'error': 'error', 'deleted': 'deleted'}
        states = {aliases.get(str(value).casefold().replace('_', ''), str(value)) for value in states}
        with self.lock:
            if has_filter:
                if any(number not in self.records for number in requested):
                    self.page(0, 1000)
                candidates = []
                for number in requested:
                    item = self.records.get(number)
                    if item:
                        candidates.extend(item.get('_children') or [number])
                candidates = list(dict.fromkeys(candidates))
                if states:
                    candidates = [number for number in candidates
                                  if self._recording_state(self.records[number]) in states]
                total = len(candidates)
                numbers = candidates[offset:offset + count]
            elif states:
                all_numbers = self.inventory()
                candidates = [number for number in all_numbers
                              if self._recording_state(self.records[number]) in states]
                total = len(candidates)
                numbers = candidates[offset:offset + count]
            else:
                all_numbers = self.inventory()
                numbers, total = all_numbers[offset:offset + count], len(all_numbers)
            is_top = offset == 0
            is_bottom = offset + len(numbers) >= total
            if request.get('format') == 'idSequence':
                return {'type': 'idSequence', 'isTop': is_top, 'isBottom': is_bottom,
                        'objectIdAndType': [str((18 << 32) | number) for number in numbers]}
            if has_filter and len(numbers)==1:
                # Refresh only the explicitly selected native recording. Bulk
                # My Shows inventories must not provision an entire catalog.
                self.publish_recording_map(rating_numbers=numbers)
            return {'type': 'recordingList', 'isTop': is_top, 'isBottom': is_bottom,
                    'recording': [self.recording(number, body_id) for number in numbers]}

    def resolve_recording(self, number):
        if number not in self.records:
            if number in self.restore:
                # Restore local completion provenance before an old recording
                # ID can enter playback or a destructive DVR update branch.
                identity=uuid.UUID(self.restore[number]).hex
                item=next((row for row in self.native_downloads().items()
                           if uuid.UUID(row['Id']).hex==identity),None)
                if item is None:
                    from desktop_libraries import Bridge,native_item
                    if Bridge.known(self.restore[number]):
                        value=Bridge().resolve(self.restore[number]);item=native_item(value['device_id'],value['item'])
                    else:item=self.source.item(self.restore[number])
                if self.remember(item)!=number:raise ValueError('Recording identity changed')
            else:self.page(0,1000)
        return self.records[number]

    def recording_content(self, number, collection=False, offers=True):
        item=recording_item(self.resolve_recording(number),self.source);episode=item.get('Type')=='Episode'
        display_title,display_year=title_year(item,series_title=episode)
        value={'type':'collection' if collection else 'content',
            'collectionId':f'tivo:cl.{number}','collectionType':'series' if item.get('Type') in ('Episode','Series') else 'movie',
            'title':display_title,'description':item.get('Overview') or '',
            'hasBroadbandOffers':False,**self.on_demand.images(item,landscape=True)}
        # These are original Trio fields consumed by the original preview
        # header/body. A Channel is valid on Recording/Offer, not Content.
        value.update({key:entry for key,entry in preview_metadata(item,self.source).items()
                      if key in ('tvRating','mpaaRating','hdtv')})
        if not collection:
            value.update(contentId=f'tivo:ct.{number}',contentType='video',isEpisode=episode)
            value['recordingForContentId']=[self.recording(number,'tsn:*UNSET*')]
            position=int(item.get('UserData',{}).get('PlaybackPositionTicks',0)//10000)
            if item.get('_local_download') or item.get('_torrent_download'):
                from setup_linux_translation import data_root
                from vod_resume import catalog_position
                position=catalog_position(data_root(),item,self.source,fallback=position)
            value['bookmarkPosition']=position or 0
            if offers:
                value['hasBroadbandOffers']=True
                value['broadbandOfferGroupForContentId']=[{'type':'offerGroup','count':1,
                    'example':self.recording_offer(number)}]
        ticks=item.get('RunTimeTicks')
        if ticks:value['duration']=int(ticks)//10000000
        if display_year:value['movieYear']=display_year
        if episode and not collection:
            value['episodeTitle']=item['Name']
            if item.get('IndexNumber') is not None:value['episodeNum']=[item['IndexNumber']]
            if item.get('ParentIndexNumber') is not None:value['seasonNumber']=item['ParentIndexNumber']
        return value

    def recording_asset(self, number):
        item=self.resolve_recording(number)
        if item.get('Type') not in ('Movie','Episode','Video','Recording'):
            raise ValueError('Jellyfin DVR item has no playable media')
        identity=uuid.UUID(item['Id']).hex
        return {'type':'asset','assetId':f'tivo:as.{number}',
            'contentId':f'tivo:ct.{number}',
            'encodingType':'mpeg2TransportStream',
            'transportEncodingType':'mpeg2TransportStream',
            'url':f'http://10.0.2.2:11408/vod/{identity}.ts',
            'duration':int(item.get('RunTimeTicks') or 0)//10_000_000}

    def channel_partner(self, major, name=None):
        """Partner whose logo is a DVR recording's source channel (Release52)."""
        artwork=getattr(self.on_demand,'artwork',None)
        image=artwork.channel_partner_logo(major) if artwork is not None else None
        if not image:return None
        names=self.__dict__.setdefault('_channel_partner_names',{})
        if name:names[major]=name
        label=names.get(major) or f'Channel {major}'
        return {'type':'partnerInfo','partnerId':f'tivo:pt.{CHANNEL_PARTNER_BASE+major}',
                'name':label,'displayName':label,'partnerType':['videoProvider'],
                'vodAppName':label,'vodAppNameMedium':label,'vodAppNameShort':label,
                'displayRank':2000+major,'image':[image]}

    def recording_partner(self, item):
        """A recording shows its channel's logo; VOD keeps the provider's."""
        channel=preview_metadata(recording_item(item,self.source),self.source).get('channel') or {}
        major=channel.get('logoIndex');name=channel.get('callSign') or channel.get('name')
        if not major:
            # Jellyfin keeps no channel on M3U/HLS recordings: use the cached
            # guide attribution (looked up off this request thread).
            name=self.recording_channels().name(item) or name
            major=self.channel_major(name,item.get('_server') or 'jellyfin') if name else None
        partner=self.channel_partner(major,name) if major else None
        return partner or self.on_demand.partner()

    def discovery_recordings(self):
        """Completed recordings for the discovery bar; pre-warms channel logos."""
        rows=[(number, self.records[number]) for number in self.inventory()[:100]
              if self._recording_state(self.records[number]) == 'complete']
        channels=self.recording_channels()
        for _,item in rows:
            try:channels.name(item)
            except (OSError,ValueError,KeyError,TypeError):pass
        return rows

    def adapt_request(self, kind, body):
        """On Demand OnePass -> the guide series the native scheduler knows.

        A OnePass created from an On Demand series page carries the Jellyfin
        collection id, which the original scheduler rejects ("Unknown
        collection."). When the guide has an episodic series with the same
        title, subscribe to that series instead (Release54)."""
        if kind!='subscribe':return None
        source=body.get('idSetSource') or {}
        if source.get('type')!='seasonPassSource':return None
        numbers=self._numbers(source.get('collectionId'))
        if len(numbers)!=1 or not self.on_demand.knows(f'tivo:cl.{numbers[0]}','tivo:cl.'):return None
        item=self.on_demand.items.get(numbers[0]) or {}
        series=guide_series_id(item.get('SeriesName') or item.get('Name'))
        if series is None:return None
        print(f'OPENTE3_ONEPASS_GUIDE_SERIES vod={numbers[0]} guide={series}',flush=True)
        return {**body,'idSetSource':{**source,'collectionId':f'tivo:cl.{series}'}}

    def recording_channels(self):
        value=self.__dict__.get('_recording_channels')
        if value is None:
            from setup_linux_translation import data_root
            value=self._recording_channels=recording_channels.RecordingChannels(
                self.source,data_root()/'jellyfin/recording-channels.json')
        return value

    def channel_major(self, name, section):
        """Native channel number (and logo) for a recording's channel name."""
        from setup_linux_translation import data_root
        import myshows_metadata
        path=data_root()/'jellyfin/import-channels.json'
        try:
            info=path.stat();rows=myshows_metadata._native_entries(str(path),info.st_mtime_ns,info.st_size)
        except OSError:return None
        artwork=getattr(self.on_demand,'artwork',None)
        if artwork is None:return None
        return recording_channels.logo_major(name,section,rows,lambda major:bool(artwork.channel_partner_png(major)))

    def recording_offer(self, number):
        item=self.resolve_recording(number)
        partner=self.recording_partner(item)
        content=self.recording_content(number,offers=False)
        asset=self.recording_asset(number)
        now=datetime.now(timezone.utc)
        ignored={'type','recordingForContentId','bookmarkPosition'}
        metadata={k:v for k,v in content.items() if k not in ignored}
        metadata['hasBroadbandOffers']=True
        return {**metadata,'type':'offer','offerId':f'tivo:of.{number}',
            'transportType':'ipVod',
            'transport':[{'type':'ipVodTransport','assetId':asset['assetId'],
                          'assetForAssetId':asset}],
            'assetForAssetId':asset,
            'partnerId':partner['partnerId'],
            'partnerInfo':partner,
            'entitlement':'free','purchasableFrom':['dvr'],
            'availableStartTime':(now-timedelta(days=1)).strftime('%Y-%m-%d %H:%M:%S'),
            'availableEndTime':(now+timedelta(days=7)).strftime('%Y-%m-%d %H:%M:%S')}

    def recording_offer_search(self, request):
        fields=('assetId','offerId','contentId','collectionId')
        values=[]
        for field in fields: values.extend(self._numbers(request.get(field)))
        numbers=list(dict.fromkeys(values))
        if not numbers:
            offset=max(0,int(request.get('offset',0)))
            count=min(200,max(1,int(request.get('count',50))))
            page,total=self.page(offset,count)
            numbers=page
        else:
            total=len(numbers)
            offset=0
        numbers=[n for n in numbers if n in self.records or n in self.restore]
        if request.get('type')=='assetSearch':
            return {'type':'assetList','asset':[self.recording_asset(n) for n in numbers]}
        # DVR recordings play through the recording screen and the original
        # playback segue. They are not broadband/On Demand offers.
        return {'type':'offerList','offer':[],
                'isTop':offset==0,'isBottom':offset+len(numbers)>=total}

    def recording_update(self, request):
        from torrent_media import owned as torrent_owned,local_owner,managed_path
        numbers=self._numbers(request.get('recordingId'))
        if not numbers:raise ValueError('Missing recording identity')
        state=request.get('state')
        for number in numbers:
            item=self.resolve_recording(number)
            if item.get('_local_download'):
                from jellyfin_downloads import Downloads
                downloads=Downloads();row=downloads.read(item['Id'])
                if state=='deleted':
                    downloads.remove(item['Id']);self.records.pop(number,None)
                elif request.get('bookmarkPosition') is not None:
                    row.setdefault('user_data',{})['PlaybackPositionTicks']=int(request['bookmarkPosition'])*10000
                    downloads.save(row)
                elif state not in (None,'complete','cancelled'):
                    raise ValueError('Unsupported local download update')
                continue
            if item.get('_torrent_download'):
                # A torrent is a library movie/episode on the managed local
                # server, never a LiveTv recording. Recheck the exact owner
                # and file provenance before deleting this one media item.
                if not torrent_owned(item):raise ValueError('Invalid managed download')
                owner=local_owner(self.source)
                if owner is None:raise ValueError('Local download owner is unavailable')
                current=owner.item(item['Id'])
                current={**current,'_server':'jellyfin.local','_torrent_download':True}
                if uuid.UUID(current['Id']).hex!=item['Id'] or not torrent_owned(current):
                    raise ValueError('Managed download identity changed')
                if state=='deleted':
                    if current.get('CanDelete') is False:raise ValueError('Download deletion is unavailable')
                    owner.client.delete('Items/'+item['Id'])
                    self.records.pop(number,None)
                elif state not in (None,'complete','cancelled') or request.get('bookmarkPosition') is not None:
                    raise ValueError('Unsupported managed download update')
                continue
            if managed_path(item):raise ValueError('Managed download ownership could not be verified')
            if state in ('complete','cancelled'):
                timer=item.get('TimerId')
                if timer:self.source.client_for(item['Id']).delete('LiveTv/Timers/'+timer)
                elif self._recording_state(item) not in ('complete','cancelled'):
                    raise ValueError('Recording has no active DVR timer')
            elif state=='deleted':self.source.client_for(item['Id']).delete('LiveTv/Recordings/'+item['Id'])
            else:raise ValueError('Unsupported recording state change')
        self.cache.clear()
        if state=='deleted':self.publish_recording_map()
        return {'type':'success'}

    def episode_guide_reply(self,request,body_id):
        """The stock My Shows group screen uses the episode-guide contract."""
        with self.lock:
            self.page(0,2000)
            parents=self._numbers(request.get('collectionId'))
            numbers=[]
            for parent in parents:
                item=self.records.get(parent,{})
                numbers.extend(item.get('_children') or ([parent] if item else []))
            numbers=list(dict.fromkeys(numbers))
            if request['type']=='episodeGuide1InfoGet':
                seasons=sorted({int(self.records[n]['ParentIndexNumber']) for n in numbers
                                if self.records[n].get('ParentIndexNumber') is not None})
                return {'type':'episodeGuide1Info','availableEpisodeCount':len(numbers),
                        'availableSeasonOrYear':seasons,'episodeGuideType':'none',
                        'hasMissingSeasonOrYear':any(self.records[n].get('ParentIndexNumber') is None for n in numbers)}
            wanted=self._numbers(request.get('contentId'))
            wanted += [int(v)&0xffffffff for v in request.get('objectIdAndType',[])]
            if wanted:numbers=[n for n in wanted if n in self.records and not self.records[n].get('_children')]
            numbers.sort(key=lambda n:self.records[n].get('DateCreated') or '',reverse=True)
            offset=max(0,int(request.get('offset',0)));count=min(1000,max(1,int(request.get('count',100))))
            bounds={'isTop':offset==0,'isBottom':offset+count>=len(numbers)}
            numbers=numbers[offset:offset+count]
            if request.get('format')=='idSequence':
                return {'type':'idSequence','objectIdAndType':[str((320<<32)|n) for n in numbers],**bounds}
            rows=[]
            for n in numbers:
                item=self.records[n]
                value={'type':'episodeGuide1Content','contentId':f'tivo:ct.{n}',
                       'title':item.get('SeriesName') or item['Name'],'episodeTitle':item['Name'],
                       'myShowsItem':[self.item(n,body_id)]}
                if item.get('IndexNumber') is not None:value['episodeNumber']=item['IndexNumber']
                if item.get('ParentIndexNumber') is not None:value['seasonOrYear']=item['ParentIndexNumber']
                date=tivo_time(item.get('DateCreated'))
                if date:value['mostRecentOfferDate']=date
                rows.append(value)
            return {'type':'episodeGuide1ContentList','episodeGuide1Content':rows,**bounds}

    def reply(self, request, body_id='tsn:*UNSET*'):
        if request.get('type')=='uiElementSearch' and request.get('displayArea')=='showcasesAndAppsRightPaneOptions':
            from youtube_app import ui_reply
            from native_apps import ui_reply as native_ui_reply
            rows=self.torrents().ui_elements()
            for row in rows:row['displayArea']=request['displayArea']
            return dict(type='uiElementList',uiElement=ui_reply(request)+native_ui_reply(request)+rows)
        if self.torrents_request(request):return self.torrents().reply(request)
        if native_dvr() and self.native_downloads().claims(request.get('type'),request):
            return self.adapt_response(self.native_downloads().reply(request,body_id))
        kind=request.get('type')
        if kind=='partnerInfoSearch' and channel_partner_ids(request.get('partnerId')):
            rows=[self.channel_partner(major) for major in channel_partner_ids(request.get('partnerId'))]
            return {'type':'partnerInfoList','partnerInfo':[row for row in rows if row],'isTop':True,'isBottom':True}
        if kind in ('episodeGuide1InfoGet','episodeGuide1ContentSearch'):
            if self.on_demand.handles(request):return self.on_demand.reply(request)
            return self.episode_guide_reply(request,body_id)
        if kind=='recordingFilterSearch':
            with self.lock:
                rows=self.recording_filters()
                return {'type':'recordingFilterList','recordingFilter':rows,'isTop':True,'isBottom':True}
        ids=request.get('parentMixId') or request.get('mixId') or []
        if isinstance(ids,str):ids=[ids]
        if kind=='knownHostItemSearch' or (kind in ('mixMappingSearch','mixSearch') and ids and
                                          all(str(value).startswith('uuid:') for value in ids)):
            return self.music_photos_reply(request)
        if request.get('type') == 'serviceStateEventRegister':
            # The UI's catalog service is implemented by the local Jellyfin
            # provider, rather than TiVo's original middlemind endpoint.
            # serviceState must be a schema value: 'unknown' is not one, and
            # the banner then shows "TiVo Service Unavailable" as its title.
            from jellyfin_downloads import Downloads
            ready = bool(Downloads().items()) or self.catalog_available()
            return {'type': 'serviceStateEvent', 'easModeEnabled': False,
                    'hardDriveFunctional': True, 'serviceEnabled': ready,
                    'mindAvailability': 'available' if ready else 'hostUnreachable', 'serviceState': 'lifetime'}
        if request.get('type') == 'networkedResourceStateEventRegister':
            resources = request.get('resourceId', [])
            if isinstance(resources, str): resources = [resources]
            ready = self.catalog_available()
            return [{'type': 'networkedResourceStateEvent', 'resourceId': resource,
                     'state': {'type': 'networkedResourceState',
                               'connected': resource == 'com.tivo.trio.mind.local.default' or ready}}
                    for resource in resources]
        if request.get('type') == 'recordingUpdate':
            return self.recording_update(request)
        if request.get('type') in ('contentSearch','collectionSearch') and self._dvr_ids(request,('contentId','collectionId','recordingId')):
            collection=request['type']=='collectionSearch'
            field='collectionId' if collection else 'contentId'
            numbers=self._numbers(request.get(field) or request.get('collectionId'))
            kind='collection' if collection else 'content'
            values=[self.recording_content(n,collection,offers=False) for n in numbers]
            if collection and 'broadbandOfferGroupForCollectionId' in (request.get('note') or []):
                # The discovery bar's info box reads availability from this
                # note; without it a recording shows "Not currently available".
                for n,value in zip(numbers,values):
                    value['hasBroadbandOffers']=True
                    value['broadbandOfferGroupForCollectionId']=[{'type':'offerGroup','count':1,
                        'example':self.recording_offer(n)}]
            return {'type':kind+'List',kind:values}
        if request.get('type') == 'recordingSearch':
            return self.recording_search(request, body_id)
        if request.get('type') in ('offerSearch','assetSearch') and self._dvr_ids(request,('assetId','offerId','contentId','collectionId')):
            return self.recording_offer_search(request)
        if request.get('type') != 'myShowsItemSearch':
            return self.on_demand.reply(request)
        with self.lock:
            object_ids = request.get('objectIdAndType')
            item_ids = request.get('myShowsItemId')
            bookmarks=[bookmark_row(row) for row in self.on_demand.bookmark_rows(body_id)]
            by_number={int(row['myShowsItemId'].rsplit('.',1)[1]):row for row in bookmarks}
            selected=[]
            if object_ids is not None:
                selected=[by_number[int(value)&0xffffffff] for value in object_ids
                          if int(value)>>32==12 and int(value)&0xffffffff in by_number]
                numbers = [int(value) & 0xffffffff for value in object_ids if int(value)>>32!=12]
                if any(n not in self.records for n in numbers):
                    self.page(0,2000)
                numbers = [n for n in numbers if n in self.records]
                total, offset = len(numbers), 0
            elif item_ids:
                if isinstance(item_ids, str):
                    item_ids = [item_ids]
                selected=[by_number[int(value.rsplit('.',1)[1])] for value in item_ids
                          if value.startswith('tivo:ctl.') and int(value.rsplit('.',1)[1]) in by_number]
                numbers = [int(value.rsplit('.', 1)[-1]) for value in item_ids if not value.startswith('tivo:ctl.')]
                if any(n not in self.records for n in numbers):
                    self.page(0,2000)
                numbers = [n for n in numbers if n in self.records]
                total, offset = len(numbers), 0
            else:
                offset = max(0, int(request.get('offset', 0)))
                count = min(1000, max(1, int(request.get('count', 100))))
                parent = request.get('parentMyShowsItemId')
                if parent:
                    number = int(parent.rsplit('.', 1)[-1])
                    if number not in self.records:
                        self.page(0,2000)
                    item = self.records.get(number)
                    parent = item['Id'] if item and item['Type'] == 'Series' else None
                    if parent is None:
                        return {'type': 'myShowsItemList', 'myShowsItem': []}
                all_numbers, _ = self.page(0, 2000, parent)
                category=request.get('categoryId') or []
                if isinstance(category,str):category=[category]
                category=list(category)
                kinds=[]
                filters=request.get('filter') or []
                if isinstance(filters,(dict,str)):filters=[filters]
                for entry in filters:
                    if isinstance(entry,str) and entry.startswith('tivo:rfs.'):
                        entry=next((f for f in self.recording_filters() if f['recordingFilterId']==entry),{})
                    if isinstance(entry,dict):
                        if entry.get('filterType'):kinds.append(entry['filterType'])
                        src=entry.get('source') or {}
                        if isinstance(src,list):
                            category.extend(s['categoryId'] for s in src if isinstance(s,dict) and s.get('categoryId'))
                        if isinstance(src,dict) and src.get('categoryId'):
                            values=src['categoryId']
                            category.extend(values if isinstance(values,list) else [values])
                        elif isinstance(src,str) and src.startswith('tivo:ca.'):category.append(src)
                allowed=[n for n in all_numbers if self.filter_matches(n,category,kinds)]
                if 'title' in (request.get('orderBy') or []):
                    allowed.sort(key=lambda n:(self.records[n].get('SeriesName') if self.records[n].get('Type')=='Episode' else self.records[n].get('Name') or '').casefold())
                else:
                    allowed.sort(key=lambda n:self.records[n].get('StartDate') or self.records[n].get('DateCreated') or '',reverse=True)
                numbers,total=allowed[offset:offset+count],len(allowed)
                if not parent and not category and (not kinds or set(kinds)<={'videoProviders'}):
                    selected=bookmarks[max(0,offset-total):max(0,offset-total)+max(0,count-len(numbers))]
                    total+=len(bookmarks)
            if request.get('format') == 'idSequence':
                return {'type': 'idSequence', 'isTop': offset == 0,
                        'isBottom': offset + len(numbers)+len(selected) >= total and not (
                            object_ids is None and not item_ids and getattr(self,'inventory_pending',False)),
                        'objectIdAndType': [str(((313 if self.records[number].get('Type')=='Series' else 18) << 32) | number) for number in numbers]+
                            [str((12<<32)|int(row['myShowsItemId'].rsplit('.',1)[1])) for row in selected]}
            return {'type': 'myShowsItemList', 'myShowsItem': [self.item(n, body_id) for n in numbers]+selected}
