"""Optional Torrents data for original Encore Mix/Collection/DOD screens.

This module supplies records, never screen pixels or HTML. Its explicit entry
point and private IDs prevent torrent searches from changing normal On Demand
or DVR requests. A release is a DOD offer, never an IP-VOD playback offer.
Finished files resolve back to the selected user's local Jellyfin inventory.
"""
import json
import math
import threading
import uuid
import zlib
from datetime import datetime, timedelta, timezone
from pathlib import Path

ENTRY_POINT = 'torrentsRoot'
BASE = 0x60000000
ROOT = BASE
SEARCH, PROGRESS, FINISHED = BASE + 1, BASE + 2, BASE + 3
SEARCH_LAUNCH = BASE + 4
PARTNER_ID = f'tivo:pt.{BASE}'
VERSION_PARTNER_BASE = BASE + 256
VERSION_PARTNERS = 60
UI_ELEMENT_ID = f'tivo:ue.{BASE}'
DESTINATION_ID = f'tivo:ud.{BASE}'
DESTINATION_INSTANCE_ID = f'tivo:udi.{BASE}'
TRANSITION_ID = f'tivo:ut.{BASE}'
NATIVE_URI = 'x-tivo:flash:tivo_hdui?screenName=vod&entryPoint=' + ENTRY_POINT
SEARCH_URI = 'x-tivo:flash:tivo_hdui?screenName=search&partnerId=' + PARTNER_ID + '&entryPoint=' + ENTRY_POINT
TABS = {SEARCH: 'Search', PROGRESS: 'In progress', FINISHED: 'Finished'}


class Unavailable(Exception):
    pass


def call(action, **arguments):
    """Call the private root helper; no service keys cross into firmware."""
    from torrents import request
    return request(action, timeout=120, **arguments)


def values(value):
    return value if isinstance(value, list) else [] if value is None else [value]


def number(value):
    try:
        return int(str(value).rsplit('.', 1)[-1])
    except (TypeError, ValueError):
        return None


def scoped(request):
    """Cheap guard: ordinary Mind traffic must not open optional state files."""
    if request.get('entryPoint') == ENTRY_POINT or request.get('parentEntryPoint') == ENTRY_POINT:
        return True
    for field in ('partnerId', 'includePartnerId'):
        if PARTNER_ID in values(request.get(field)):
            return True
    ids = []
    if request.get('displayArea') == 'findTvMoviesVideos':
        return True
    for field in ('mixId', 'parentMixId', 'mixMappingId', 'collectionId', 'contentId', 'offerId', 'assetId',
                  'uiElementId', 'uiDestinationId', 'uiDestinationInstanceId', 'uiTransitionId'):
        ids.extend(values(request.get(field)))
    ids.extend(values((request.get('idSetSource') or {}).get('offerId')))
    for value in values(request.get('objectIdAndType')):
        try:
            ids.append(str(int(value) & 0xffffffff))
        except (TypeError, ValueError):
            pass
    return any(n is not None and BASE <= n <= 0x6fffffff for n in map(number, ids))


class Torrents:
    def __init__(self, on_demand, client=call, path=None, finished_resolver=None):
        self.on_demand, self.call = on_demand, client
        self.lock = threading.RLock()
        self.identities, self.rows, self.releases = {}, {}, {}
        self.search_candidate = self.search_active = False
        self.finished_resolver = finished_resolver or self.local_item
        if path is None and getattr(on_demand, 'identity_path', None):
            path = on_demand.identity_path.with_name('torrent-identities.json')
        self.path = Path(path) if path else None
        if self.path:
            try:
                self.identities = {int(k): v for k, v in json.loads(self.path.read_text()).items()
                                   if BASE + 16 <= int(k) <= 0x6fffffff}
            except (OSError, ValueError, TypeError):
                pass

    def remember(self, identity, row=None):
        with self.lock:
            result = next((n for n, v in self.identities.items() if v == identity), None)
            if result is None:
                result = BASE | (zlib.crc32(identity.encode()) & 0x0fffffff)
                while result < BASE + 16 or result in self.identities:
                    result = BASE | ((result + 1) & 0x0fffffff)
                self.identities[result] = identity
                if self.path:
                    temporary = self.path.with_suffix('.tmp')
                    temporary.write_text(json.dumps(self.identities))
                    temporary.chmod(0o600)
                    temporary.replace(self.path)
            if row is not None:
                self.rows[result] = row
            return result

    def owns(self, value):
        n = number(value)
        return n in (ROOT, SEARCH, PROGRESS, FINISHED, SEARCH_LAUNCH) or n in self.identities

    def observe(self, request):
        """Bind the stock keyboard to its actual parent screen lifecycle.

        Encore's Search URI drops partnerId. Central/My Shows/other screens
        terminate this scope; returning to Browse suspends typed requests.
        """
        if request.get('type') == 'mixSearch' and request.get('entryPoint'):
            self.search_candidate = request['entryPoint'] == ENTRY_POINT
            self.search_active = False
        if request.get('type') == 'candyBarGet':
            screen = (request.get('screenIdentifier') or {}).get('screenName')
            if screen == 'searchScreen':
                self.search_active = self.search_candidate
            elif screen == 'browseScreen':
                self.search_active = False
            elif screen:
                self.search_candidate = self.search_active = False

    def handles(self, request):
        kind = request.get('type')
        if kind == 'uiElementSearch':
            return request.get('displayArea') == 'findTvMoviesVideos' or values(request.get('uiElementId')) == [UI_ELEMENT_ID]
        if kind == 'uiDestinationSearch':
            return values(request.get('uiDestinationId')) == [DESTINATION_ID]
        if kind == 'uiTransitionSearch':
            return values(request.get('uiTransitionId')) == [TRANSITION_ID]
        if kind == 'uiDestinationInstanceSearch':
            return (values(request.get('uiDestinationId')) == [DESTINATION_ID] or
                    values(request.get('uiDestinationInstanceId')) == [DESTINATION_INSTANCE_ID])
        if kind in ('mixSearch', 'mixMappingSearch') and (
                request.get('entryPoint') == ENTRY_POINT or
                request.get('parentEntryPoint') == ENTRY_POINT):
            return True
        if kind == 'unifiedItemSearch':
            # A native search controller must explicitly carry our partner.
            # Never hijack the firmware's ordinary global/library search.
            partners = values(request.get('partnerId')) + values(request.get('includePartnerId'))
            return self.search_active or bool(partners) and set(partners) == {PARTNER_ID}
        if kind == 'subscribe':
            source = request.get('idSetSource') or {}
            return source.get('type') == 'singleOfferSource' and self.owns(source.get('offerId'))
        if kind == 'partnerInfoSearch':
            return bool(values(request.get('partnerId'))) and all(v==PARTNER_ID or
                VERSION_PARTNER_BASE<= (number(v) or 0) < VERSION_PARTNER_BASE+VERSION_PARTNERS or
                self.identities.get(number(v),'').startswith('release:') for v in values(request.get('partnerId')))
        if kind not in ('mixSearch', 'mixMappingSearch', 'collectionSearch', 'contentSearch',
                        'offerSearch', 'assetSearch'):
            return False
        if kind == 'mixMappingSearch':
            parents = values(request.get('parentMixId'))
            if parents and all(self.owns(v) for v in parents):
                return True
        ids = []
        for key in ('mixId', 'parentMixId', 'mixMappingId', 'collectionId', 'contentId', 'offerId', 'assetId'):
            ids.extend(values(request.get(key)))
        objects = values(request.get('objectIdAndType'))
        if objects:
            try:
                ids.extend(str(int(v) & 0xffffffff) for v in objects
                           if int(v) >> 32 in (313, 320, 402, 404, 423))
            except (TypeError, ValueError):
                return False
            if len(ids) < len(objects):
                return False
        return bool(ids) and all(self.owns(v) for v in ids)

    @staticmethod
    def partner():
        from jellyfin_ondemand import OnDemand, DESTINATION_ID as VOD_DESTINATION_ID
        return dict(type='partnerInfo', partnerId=PARTNER_ID, name='Torrents',
                    displayName='Torrents', vodAppName='Torrents',
                    vodAppNameMedium='Torrents', vodAppNameShort='Torrents',
                    partnerType=['videoProvider'],
                    uiDestinationId=VOD_DESTINATION_ID,
                    uiDestinationForUiDestinationId=OnDemand.destination(),
                    uiDestinationInstanceForUiDestinationId=[OnDemand.destination_instance()])

    @staticmethod
    def name():
        try:
            from torrents import label
            return label()
        except (OSError, ImportError, ValueError):
            return 'Torrents'

    @classmethod
    def version_partner(cls, index):
        # Encore groups quick-menu choices by provider and filters providers
        # against its startup inventory. Reserve a bounded delivery slot for
        # each explicit version; these are not additional browse providers.
        if not 0 <= index < VERSION_PARTNERS:raise Unavailable('Choose a torrent version.')
        return dict(cls.partner(),partnerId=f'tivo:pt.{VERSION_PARTNER_BASE+index}',
                    partnerType=[],displayRank=10000+index)

    @classmethod
    def partners(cls):
        return [cls.partner()]+[cls.version_partner(i) for i in range(VERSION_PARTNERS)]

    def ui_elements(self):
        from torrents import status
        state = status()
        if not state.get('ready') or not state.get('enabled'):
            return []
        return [dict(type='uiElement', uiElementId=UI_ELEMENT_ID, displayName=self.name(),
                     displayRank=1100, displayArea='findTvMoviesVideos', buttonType='simpleRotatingAd',
                     action=dict(type='uiNavigateAction', uri=NATIVE_URI))]

    @staticmethod
    def search_destination():
        return dict(type='uiDestination', uiDestinationId=DESTINATION_ID, name='opentivoTorrentsSearch',
                    uiDestinationType='flash', hasUiDestinationInstance=True)

    @staticmethod
    def search_instance():
        return dict(type='uiDestinationInstance', uiDestinationId=DESTINATION_ID,
                    uiDestinationInstanceId=DESTINATION_INSTANCE_ID, uiDestinationType='flash',
                    uri=SEARCH_URI, deviceType='stb')

    def search_transition(self):
        return dict(type='uiTransition', uiTransitionId=TRANSITION_ID,
                    uiDestinationId=DESTINATION_ID, uiDestinationInstanceId=DESTINATION_INSTANCE_ID,
                    uiDestinationForUiDestinationId=self.search_destination(),
                    uiDestinationInstanceForUiDestinationInstanceId=self.search_instance())

    def search_mix(self):
        return dict(type='mix', mixId=f'tivo:mx.{SEARCH_LAUNCH}', title='Search for movies & shows',
                    root=False, leaf=True, mixType='browse', gridItemType='application',
                    leafObjectType='uiTransition', uiTransitionForUiTransitionId=self.search_transition(),
                    uiDestinationForUiDestinationId=self.search_destination(),
                    uiDestinationInstanceForUiDestinationInstanceId=self.search_instance())

    def node(self, n):
        return dict(type='mix', mixId=f'tivo:mx.{n}', title=self.name() if n == ROOT else TABS[n],
                    root=n == ROOT, leaf=False, mixType='browse', entryPoint=ENTRY_POINT,
                    screenType='leftNavigation' if n == ROOT else
                    'threeColumnTextList' if n in (PROGRESS, FINISHED) else 'textList',
                    gridItemType='category' if n == ROOT else 'folder',
                    filterUnavailableChildren=False, hasContentLeafChildren=n != ROOT)

    def title(self, n):
        identity = self.identities[n]
        if not identity.startswith('title:'):
            raise Unavailable('Choose a title from Search.')
        row = self.rows.get(n)
        if row is None:
            row = self.call('releases', key=identity[6:])
            self.rows[n] = row
        return row

    def images(self, row):
        poster = row.get('poster') or ''
        art = getattr(self.on_demand, 'artwork', None)
        if not art or not poster.startswith('https://'):
            return {}
        url = art.register_url(poster, crop=False, title=row.get('title'))
        return dict(imageUrl=url, image=[dict(type='image', imageUrl=url, imageType=kind,
                    width=480, height=360) for kind in ('moviePoster', 'tvShowSeriesLogo', 'showcaseBanner')])

    def publish_preview_art(self, n, url):
        # Embedded offer summaries discard some image notes in this firmware.
        # The adapter can read a token-free art pointer through the existing
        # system-info bind without waiting for any network request on highlight.
        if (not self.path and not getattr(self.on_demand,'source',None)) or not url or len(url)>=2048 or '\n' in url or '\r' in url:return
        from setup_linux_translation import data_root
        folder=Path(data_root())/'system-info/torrent-preview'
        with self.lock:
            try:
                folder.mkdir(parents=True,exist_ok=True)
                target=folder/(str(n)+'.tsv');value=url+'\n'
                if target.exists() and target.read_text()==value:return
                pending=target.with_suffix('.'+str(threading.get_ident())+'.tmp')
                pending.write_text(value);pending.chmod(0o644);pending.replace(target)
            except OSError:pass

    def collection(self, n, offers=False):
        row = self.title(n)
        from jellyfin_browse import details
        result = dict(type='collection', collectionId=f'tivo:cl.{n}', title=row['title'],
                      description=row.get('overview') or '',
                      collectionType='series' if row['type'] == 'Series' else 'movie',
                      hasBroadbandOffers=False, **self.images(row))
        result.update(details(dict(Genres=row.get('genres') or [], OfficialRating=row.get('rating'))))
        if row.get('year'):
            result['movieYear'] = row['year']
        if offers:
            versions = self.versions(n)
            result['hasBroadbandOffers'] = bool(versions)
            result['broadbandOfferGroupForCollectionId'] = [
                dict(type='offerGroup', count=1, example=self.offer(v)) for v in versions]
        return result

    def content(self, n, offers=False):
        row = self.title(n)
        result = self.collection(n, offers=False)
        result.update(type='content', contentId=f'tivo:ct.{n}', contentType='video', isEpisode=False)
        if row.get('minutes'):
            result['duration'] = int(row['minutes']) * 60
        if offers:
            versions = self.versions(n)
            result['hasBroadbandOffers'] = bool(versions)
            result['broadbandOfferGroupForContentId'] = [
                dict(type='offerGroup', count=1, example=self.offer(v)) for v in versions]
        return result

    def title_mix(self, n):
        row = self.title(n)
        return dict(type='mix', mixId=f'tivo:mx.{n}', title=row['title'],
                    description=row.get('overview') or '', root=False, leaf=True, mixType='browse',
                    leafObjectType='collection', gridItemType='tvShow' if row['type'] == 'Series' else 'movie',
                    collectionId=f'tivo:cl.{n}', collectionForCollectionId=self.collection(n),
                    **self.images(row))

    def versions(self, n):
        row = self.title(n)
        release = self.call('releases', key=row['key'])
        result = []
        self.releases = {key: value for key, value in self.releases.items() if value[0] != n}
        for version in release.get('versions') or []:
            # Persist the exact selection as well as the title. Cached native
            # offers survive provider reloads without borrowing other IDs.
            identity = 'release:' + json.dumps([row['key'], version['name'],
                        version.get('size'), version.get('indexer')], separators=(',', ':'))
            key = self.remember(identity)
            self.releases[key] = (n, version)
            result.append(key)
        return result

    def release(self, n):
        if n not in self.releases:
            identity = self.identities.get(n, '')
            if not identity.startswith('release:'):
                raise Unavailable('Choose a torrent version.')
            key = json.loads(identity[8:])[0]
            title = self.remember('title:' + key)
            self.versions(title)
            if n not in self.releases:
                raise Unavailable('That torrent version is no longer available.')
        return self.releases[n]

    def job(self, n, row=None):
        if row is None:
            job_id = self.identities[n][4:]
            row = next((v for v in self.call('progress') if v['id'] == job_id), None)
            if row is None:
                raise Unavailable('That torrent is no longer in progress.')
        return row

    @staticmethod
    def preview_size(value):
        value = max(0, int(value or 0))
        for unit, threshold in (('TiB', 1 << 40), ('GiB', 1 << 30),
                                ('MiB', 1 << 20), ('KiB', 1 << 10)):
            if value >= threshold:
                return f'{value / threshold:.1f} {unit}'
        return f'{value} B'

    @staticmethod
    def preview_length(minutes):
        minutes = max(0, int(minutes or 0))
        if not minutes:
            return ''
        hours, minutes = divmod(minutes, 60)
        return f'Length: {hours}h {minutes}m' if hours else f'Length: {minutes}m'

    @classmethod
    def job_status(cls, row):
        """Use the client's measured values, without guessing downloaded bytes."""
        def measured(field):
            value = row.get(field)
            try:
                return int(value) if value is not None and math.isfinite(float(value)) else None
            except (TypeError, ValueError, OverflowError):
                return None
        percent = measured('percent')
        state = dict(starting='Starting', downloading='Downloading', filing='Importing',
                     paused='Paused', problem='Needs attention', unknown='Status unavailable').get(
                         row.get('state'), 'Status unavailable')
        status = (f'{max(0, min(100, percent))}% - ' if percent is not None else '') + state

        transfer = []
        if row.get('state') == 'downloading':
            rate = measured('rate')
            if rate is not None and rate >= 0:
                transfer.append(cls.preview_size(rate) + '/s')
            seconds = measured('eta')
            if seconds is not None and seconds > 0:
                minutes = (seconds + 59) // 60
                hours, minutes = divmod(minutes, 60)
                eta = f'{hours}h {minutes}m' if hours else f'{minutes}m'
                transfer.append(eta + ' remaining')
        peers = measured('peers')
        if peers is not None and peers >= 0 and row.get('state') in ('starting', 'downloading'):
            transfer.append(f'{peers} peer' + ('' if peers == 1 else 's'))
        lines = [status]
        if transfer:
            lines.append(' | '.join(transfer))
        if row.get('size'):
            lines.append('Size: ' + cls.preview_size(row['size']))
        length = cls.preview_length(row.get('minutes'))
        if length:
            lines.append(length)
        if row.get('message'):
            lines.append(row['message'])
        # The native preview strips line breaks rather than adding spaces.
        return status, ' | '.join(' '.join(line.split()) for line in lines)

    def finished_preview(self, n, row, item):
        # Keep local library identity/playback/bookmarks intact. Only this
        # private mapping's collection note gains its measured file details.
        # Browse needs metadata, not an episode's playable transport. Preparing
        # offers for every finished title can time out the whole native list.
        result = dict(self.on_demand.collection(n, offers=False, preview_offers=False))
        seconds = max(0, int(item.get('RunTimeTicks') or 0)) // 10_000_000
        length = self.preview_length((seconds + 59) // 60 if seconds else row.get('minutes'))
        size = max(0, int(row.get('size') or 0))
        if not size:
            size = sum(max(0, int(media.get('Size') or 0)) for media in item.get('MediaSources') or [])
        # The original image-and-text mix pane reads these facts from the mix
        # description, rather than the movie pane's separate runtime header.
        facts = [length] if length else []
        if size:
            facts.append('Size: ' + self.preview_size(size))
        overview = ' '.join((result.get('description') or row.get('overview') or '').split())
        result['description'] = ' | '.join(facts) + ('. ' if facts and overview else '') + overview
        return result

    def job_collection(self, n, row=None):
        # Browse's original preview reads a collection note, not just the mix's
        # description. This is metadata only: no content/offer/asset or encoding.
        row = self.job(n, row)
        _, description = self.job_status(row)
        from jellyfin_browse import details
        result = dict(type='collection', collectionId=f'tivo:cl.{n}', title=row['title'],
                      description=description + ('. ' + ' '.join(row['overview'].split()) if row.get('overview') else ''),
                      collectionType='series' if row['type'] == 'Series' else 'movie',
                      hasBroadbandOffers=False, **self.images(row))
        result.update(details(dict(Genres=row.get('genres') or [], OfficialRating=row.get('rating'))))
        if row.get('year'):
            result['movieYear'] = row['year']
        return result

    def job_mix(self, n, row=None):
        row = self.job(n, row)
        status, description = self.job_status(row)
        preview = self.job_collection(n, row)
        return dict(type='mix', mixId=f'tivo:mx.{n}', title=row['title'],
                    description=preview['description'], shortDescription=status,
                    subtitle=status, leaf=False, root=False, mixType='browse',
                    screenType='textList', gridItemType='folder', filterUnavailableChildren=False,
                    collectionId=f'tivo:cl.{n}', collectionForCollectionId=preview,
                    childMixOfferSummaryForMixId=dict(type='childMixOfferSummary',
                        collectionId=f'tivo:cl.{n}', encodingType=[]),
                    **self.images(row))

    def offer(self, n):
        title, version = self.release(n)
        row = self.title(title)
        now = datetime.now(timezone.utc)
        # No stream URI, IP-VOD transport or playable asset is manufactured.
        artwork=self.images(row)
        self.publish_preview_art(n,artwork.get('imageUrl'))
        asset = dict(type='asset', assetId=f'tivo:as.{n}', contentId=f'tivo:ct.{title}',**artwork)
        size=max(0,int(version.get('size') or 0))
        human=f'{size/(1<<30):.1f}GiB' if size>=1<<30 else f'{size/(1<<20):.0f}MiB'
        seeds=version.get('seeders');leeches=version.get('leechers')
        label=f"{version.get('quality') or 'Torrent'} {human}"
        metadata=f"Seeders: {seeds if seeds is not None else '?'}\nLeechers: {leeches if leeches is not None else '?'}\n{version.get('indexer','')}\n{version['name']}"
        return dict(type='offer', offerId=f'tivo:of.{n}', collectionId=f'tivo:cl.{title}',
                    contentId=f'tivo:ct.{title}', title=row['title'],
                    contentType='video', isEpisode=False,
                    duration=int(row.get('minutes') or 0)*60,
                    collectionType='series' if row['type'] == 'Series' else 'movie',
                    description=metadata, subtitle='Version: '+label, sourceName='Download Torrent',
                    transportType='dod', subscribable=True, entitlement='free',
                    purchasableFrom=['dvr'],
                    availableStartTime=(now-timedelta(days=1)).strftime('%Y-%m-%d %H:%M:%S'),
                    availableEndTime=(now+timedelta(days=7)).strftime('%Y-%m-%d %H:%M:%S'),
                    partnerId=self.version_partner(version['id'])['partnerId'],
                    partnerInfo=self.version_partner(version['id']),
                    transport=[dict(type='dodTransport', assetId=asset['assetId'], assetForAssetId=asset)],
                    assetForAssetId=asset,**artwork)

    def release_partner(self, n):
        _,version=self.release(n);size=max(0,int(version.get('size') or 0))
        human=(f'{size/(1<<30):.1f} GiB' if size>=1<<30 else f'{size/(1<<20):.0f} MiB')
        seeds=version.get('seeders');leechers=version.get('leechers')
        name=f"{version.get('quality') or 'Torrent'} | {human} | {seeds if seeds is not None else '?'} seeders / {leechers if leechers is not None else '?'} leechers"
        return dict(self.partner(),partnerId=f'tivo:pt.{n}',name=name,displayName=name,vodAppName=name,vodAppNameMedium=name,vodAppNameShort=name)

    def local_item(self, row):
        """Find only an identified, playable local copy visible to this user."""
        app, _, provider_id = row['key'].partition(':')
        field = 'Tmdb' if app == 'radarr' else 'Tvdb'
        source = self.on_demand.source
        owner = next((value for section, value in getattr(source, 'sources', [])
                      if section == 'jellyfin.local'), None)
        if owner is None:
            if getattr(source, 'provider_section', None) != 'jellyfin.local':
                return None
            owner = source
        # Finished torrents have their own local libraries. The ordinary VOD
        # library selection/cache can predate those libraries and omit them.
        client = getattr(owner, 'client', None)
        if client is not None:
            from jellyfin_source import LIBRARY_FIELDS
            page = client.get('Items', userId=client.user_id, recursive='true',
                              anyProviderIdEquals=field.lower()+'.'+provider_id,
                              includeItemTypes=row['type'], fields=LIBRARY_FIELDS,
                              limit=100, enableUserData='true')
        else:
            page = owner.search_page(row['title'], 0, 100)
        rows = page.get('Items') or []
        marker = getattr(source, '_mark', None)
        if marker:
            rows = marker('jellyfin.local', owner, rows)
        matches = []
        for item in rows:
            providers = {str(k).lower(): str(v) for k, v in (item.get('ProviderIds') or {}).items()}
            if (item.get('Type') == row['type'] and providers.get(field.lower()) == provider_id and
                    not item.get('_metadata_only') and item.get('CanPlay') is not False and
                    item.get('PlayAccess') not in ('None', 'Denied')):
                matches.append({**item,'_server':'jellyfin.local','_torrent_download':True})
        from torrent_media import managed_path
        item = next((item for item in matches if managed_path(item, exclusive=True)),
                    matches[0] if matches else None)
        if item is None:
            return None
        # The torrent helper has already verified the release and carries a
        # provider synopsis/poster.  Preserve Jellyfin's account-scoped fields
        # when present, but fill holes left by older Jellyfin field selections
        # so a finished title still has a useful My Shows card.
        result = dict(item)
        if not result.get('Overview') and row.get('overview'):
            result['Overview'] = row['overview']
        if not result.get('Name') and row.get('title'):
            result['Name'] = row['title']
        if not result.get('ProductionYear') and row.get('year'):
            result['ProductionYear'] = row['year']
        if not result.get('Genres') and row.get('genres'):
            result['Genres'] = list(row['genres'])
        if not result.get('OfficialRating') and row.get('rating'):
            result['OfficialRating'] = row['rating']
        if not result.get('RunTimeTicks') and row.get('minutes'):
            result['RunTimeTicks'] = int(row['minutes']) * 60 * 10_000_000
        poster = row.get('poster')
        if isinstance(poster, str) and poster.startswith('https://'):
            result['_torrent_poster'] = poster
        # Keep the exact provider identity available when the local library
        # row was imported before Radarr/Sonarr wrote its IDs.
        app, _, provider_id = row.get('key', '').partition(':')
        if provider_id:
            providers = dict(result.get('ProviderIds') or {})
            providers.setdefault('Tmdb' if app == 'radarr' else 'Tvdb', provider_id)
            result['ProviderIds'] = providers
        return result

    def finished_items(self):
        """Fresh, completed managed files for the native recording inventory.

        The selected user's general library cache may predate the completion.
        Query the local owner directly, and never claim another local edition
        merely because its provider ID matches a completed torrent title.
        """
        from torrent_media import local_owner, owned
        source = self.on_demand.source
        owner = local_owner(source)
        if owner is None:
            return []
        marker = getattr(source, '_mark', None)
        result, seen = [], set()
        def pages(item):
            if item.get('Type') == 'Movie':
                yield [item]
            elif item.get('Type') == 'Series' and getattr(owner, 'client', None) is not None:
                from jellyfin_source import LIBRARY_FIELDS
                for offset in range(0, 512, 100):
                    limit = min(100, 512 - offset)
                    page = owner.client.get('Items', userId=owner.client.user_id,
                        parentId=item['Id'], recursive='true', includeItemTypes='Episode',
                        fields=LIBRARY_FIELDS, enableUserData='true',
                        startIndex=offset, limit=limit)
                    rows = page.get('Items') or []
                    yield rows
                    if len(rows) < limit:
                        break
        for row in self.call('finished')[:512]:
            try:
                item = self.finished_resolver(row)
                if not item:
                    continue
                if item.get('Type')=='Series' and callable(getattr(self.on_demand,'remember',None)):
                    with self.on_demand.lock:self.on_demand.remember(item)
                for page in pages(item):
                    rows = marker('jellyfin.local', owner, page) if marker else page
                    for media in rows:
                        media = {**media, '_server': 'jellyfin.local', '_torrent_download': True}
                        if not owned(media):
                            continue
                        try:
                            identity = uuid.UUID(str(media.get('Id'))).hex
                        except (ValueError, TypeError, AttributeError):
                            continue
                        if identity not in seen:
                            seen.add(identity)
                            result.append(dict(media, Id=identity))
                            if len(result) == 512:
                                return result
            except (OSError, ValueError, KeyError):
                # An indexing/outage race for one title must not erase other
                # already verified local completions. Retry it next request.
                continue
        return result

    def mappings(self, parent, request):
        rows = []
        notes = {}
        if parent == ROOT:
            rows = [self.node(n) for n in TABS]
        elif parent == SEARCH:
            query = self.on_demand.search_text(request)
            if query:
                rows = [self.title_mix(self.remember('title:' + row['key'], row))
                        for row in self.call('search', query=query)]
            else:
                rows = [self.search_mix()]
        elif parent == PROGRESS:
            for row in self.call('progress'):
                n = self.remember('job:' + row['id'], row)
                # Keep the normal preview notes on both the child and mapping,
                # as the original Browse queries use both detail levels.
                mix = self.job_mix(n, row)
                rows.append(mix)
                notes[mix['mixId']] = dict(collectionForCollectionId=mix['collectionForCollectionId'],
                    childMixOfferSummaryForMixId=mix['childMixOfferSummaryForMixId'])
        elif parent == FINISHED:
            for row in self.call('finished'):
                item = self.finished_resolver(row)
                if item:
                    n = self.on_demand.remember(item)
                    preview = self.finished_preview(n, row, item)
                    mix = dict(self.on_demand.mix(n, details=False, preview_offers=False), collectionForCollectionId=preview,
                               description=preview['description'])
                    rows.append(mix)
                    notes[mix['mixId']] = dict(collectionForCollectionId=preview,
                                               childMixOfferSummaryForMixId=self.on_demand.availability(n))
        result = [dict(type='mixMapping', mixMappingId='tivo:mm.' + str(self.remember('mapping:'+str(parent)+':'+mix['mixId'])),
                     parentMixId=f'tivo:mx.{parent}', childMixId=mix['mixId'], childMix=mix, displayRank=i, **notes.get(mix['mixId'], {}))
                for i, mix in enumerate(rows)]
        if parent == SEARCH:
            for mapping in result:
                for key in ('uiDestinationForUiDestinationId', 'uiDestinationInstanceForUiDestinationInstanceId',
                            'uiTransitionForUiTransitionId'):
                    if key in mapping['childMix']:
                        mapping[key] = mapping['childMix'][key]
        return result

    def reply(self, request):
        try:
            return self._reply(request)
        except (OSError, ValueError, KeyError, Unavailable):
            # Exception text can contain private indexer/connection details.
            return dict(type='error', code='operationFailed', text='Torrents is unavailable. Check Settings, Torrents.')

    def _reply(self, request):
        kind = request['type']
        offset = max(0, int(request.get('offset', 0)))
        count = max(1, min(200, int(request.get('count', 50))))
        if kind == 'uiElementSearch':
            return dict(type='uiElementList', uiElement=self.ui_elements())
        if kind == 'uiDestinationSearch':
            return dict(type='uiDestinationList', uiDestination=[self.search_destination()])
        if kind == 'uiTransitionSearch':
            return dict(type='uiTransitionList', uiTransition=[self.search_transition()])
        if kind == 'uiDestinationInstanceSearch':
            return dict(type='uiDestinationInstanceList', uiDestinationInstance=[self.search_instance()], isTop=True, isBottom=True)
        if kind == 'partnerInfoSearch':
            return dict(type='partnerInfoList',partnerInfo=[self.partner() if v==PARTNER_ID else
                self.version_partner(number(v)-VERSION_PARTNER_BASE) if VERSION_PARTNER_BASE<=number(v)<VERSION_PARTNER_BASE+VERSION_PARTNERS else
                self.release_partner(number(v)) for v in values(request.get('partnerId'))])
        if kind == 'subscribe':
            n = number(request['idSetSource']['offerId'])
            identity = self.identities[n]
            if not identity.startswith('release:'):
                raise Unavailable('Choose a torrent version.')
            key = json.loads(identity[8:])[0]
            title = self.remember('title:' + key)
            self.versions(title)
            title, version = self.release(n)
            row = self.title(title)
            self.call('download', key=row['key'], id=version['id'])
            return dict(type='subscribeResult', subscription=dict(type='subscription',
                        subscriptionId=f'tivo:sb.{n}', bodyId=request.get('bodyId', '-'),
                        title=row['title'], autoRecord=True, maxRecordings=1,
                        idSetSource=request['idSetSource'],
                        createDate=datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')))
        if kind == 'unifiedItemSearch':
            rows = self.call('search', query=self.on_demand.search_text(request))
            results = [self.collection(self.remember('title:' + row['key'], row)) for row in rows]
            return dict(type='unifiedItemList', unifiedItem=results[offset:offset + count],
                        isTop=offset == 0, isBottom=offset + count >= len(results))
        if kind == 'mixSearch':
            ids = values(request.get('mixId')) or [f'tivo:mx.{ROOT}']
            return dict(type='mixList', mix=[self.node(number(v)) if number(v) in (ROOT, *TABS)
                        else self.search_mix() if number(v) == SEARCH_LAUNCH
                        else self.job_mix(number(v)) if self.identities[number(v)].startswith('job:')
                        else self.title_mix(number(v)) for v in ids])
        if kind == 'mixMappingSearch':
            wanted = values(request.get('mixMappingId'))
            if request.get('objectIdAndType'):
                wanted = [f'tivo:mm.{int(v) & 0xffffffff}' for v in values(request['objectIdAndType'])]
            parents = values(request.get('parentMixId'))
            if parents:
                parents = [number(v) for v in parents]
            elif wanted:
                parents = []
                for value in wanted:
                    identity = self.identities.get(number(value), '')
                    if identity.startswith('mapping:'):
                        parents.append(int(identity.split(':',2)[1]))
                parents = list(dict.fromkeys(parents))
            else:
                parents = [ROOT]
            mappings = [row for parent in parents for row in self.mappings(parent, request)]
            if wanted:
                mappings = [row for row in mappings if row['mixMappingId'] in wanted]
            bounds = dict(isTop=offset == 0, isBottom=offset + count >= len(mappings))
            mappings = mappings[offset:offset + count]
            if request.get('format') == 'idSequence':
                return dict(type='idSequence', objectIdAndType=[str((404 << 32) | number(m['mixMappingId']))
                            for m in mappings], resolvedObject=mappings, **bounds)
            return dict(type='mixMappingList', mixMapping=mappings, **bounds)
        field = {'collectionSearch': 'collectionId', 'contentSearch': 'contentId',
                 'assetSearch': 'assetId', 'offerSearch': 'offerId'}[kind]
        ids = values(request.get(field))
        if kind == 'offerSearch':
            ids = ids or values(request.get('contentId')) or values(request.get('collectionId'))
            offers = []
            for value in ids:
                n = number(value)
                offers.extend([self.offer(n)] if self.identities.get(n, '').startswith('release:') else
                              [self.offer(v) for v in self.versions(n)])
            return dict(type='offerList', offer=offers[offset:offset + count], isTop=offset == 0,
                        isBottom=offset + count >= len(offers))
        if kind == 'assetSearch':
            return dict(type='assetList', asset=[self.offer(number(v))['assetForAssetId'] for v in ids])
        method = self.collection if kind == 'collectionSearch' else self.content
        if not ids:
            ids = values(request.get('collectionId'))
        rows = [self.job_collection(number(v)) if kind == 'collectionSearch' and
                self.identities.get(number(v), '').startswith('job:') else
                method(number(v), offers=True) for v in ids]
        name = 'collection' if kind == 'collectionSearch' else 'content'
        return dict(type=name + 'List', **{name: rows}, isTop=True, isBottom=True)
