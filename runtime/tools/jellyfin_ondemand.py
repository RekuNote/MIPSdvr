"""Jellyfin library records for the firmware's original Mix/Collection schema.

Only this provider's explicit IDs are handled. DVR and TiVo's own catalog
queries continue to their existing service. Library pages are bounded.
"""
import time
import threading
import logging
import math
import json
import os
import uuid
import zlib
from datetime import datetime,timedelta,timezone
from jellyfin_artwork import shared_artwork
import jellyfin_artwork
from jellyfin_titles import Titles
from episode_display import episode_title
from jellyfin_browse import CATEGORIES as BROWSE_CATEGORIES
import catchup_catalog

ROOT_ID = 'tivo:mx.2147482999'
# Central > Find > Browse TV & Movies categories (children of "browseRoot").
PARTNER_ID = 'tivo:pt.2147483000'
DESTINATION_ID = 'tivo:ud.2147483000'
NATIVE_VOD_URI = 'x-tivo:flash:tivo_hdui?screenName=vod'
# Explicit native UK Home menu routes. The URI is consumed by the same stock
# Browse controller used by the existing Torrents UiElement; aliases resolve
# only to this adapter's existing catalog mixes, never a retired partner app.
HOME_ENTRY_POINTS = {
    **catchup_catalog.ENTRY_POINTS,
    'opente3OnDemand': ROOT_ID,
    'opente3Movies': 'tivo:mx.2147482998',
    'opente3TVShows': 'tivo:mx.2147482997',
    'opente3RecentlyAdded': 'tivo:mx.2147482995',
    'opente3TopRated': 'tivo:mx.2147482994',
}
TORRENT_PLAYBACK_PARTNER_ID = 'tivo:pt.1610613248'  # 0x60000200, beyond torrent delivery slots.


def resume_position(item):
    """Original Content.bookmarkPosition is milliseconds, Jellyfin uses ticks."""
    if item.get('_metadata_only') or item.get('Type') not in ('Movie','Episode'):return None
    user=item.get('UserData') or {}
    if not isinstance(user,dict):return None
    if user.get('Played'):return None
    position=user.get('PlaybackPositionTicks');duration=item.get('RunTimeTicks')
    if type(position) not in (int,float) or not 10000<=position<2**63 or not math.isfinite(position):return None
    if duration is not None and (type(duration) not in (int,float) or
            not position<duration<2**63 or not math.isfinite(duration)):return None
    return int(position//10000)


def torrent_download(item,section=None):
    """Brand only verified finished items or the local managed torrent media."""
    if (section or item.get('_server'))!='jellyfin.local':return False
    if item.get('_torrent_download') is True:return True
    from torrent_media import managed_path
    return managed_path(item)


class EpisodeList(list):
    def __init__(self,rows=(),*,pending=False,total=0):
        super().__init__(rows)
        self.pending=pending
        self.total=total


MIN_DOWNLOAD_BYTES=64<<20
DOWNLOAD_STATES={'queued':'scheduled','started':'inProgress','completed':'complete','failed':'deleted','cancelled':'cancelled'}


class OnDemand:
    def __init__(self, source):
        self.source = source
        self.items = {}
        self.numbers = {}
        self.episode_versions = {}
        self.lock = threading.Lock()
        # Keep already authenticated ready pages when the bridge reloads its
        # provider; the surviving artwork transport still owns the old source.
        adopt=getattr(source,'adopt_catalog',None)
        if adopt:adopt(getattr(jellyfin_artwork._shared,'source',None))
        self.artwork = shared_artwork(source)
        if self.artwork:
            # Queue public provider icons before catalog artwork fills the
            # shared bounded pool. Native source-logo rows need real images.
            for section,provider in getattr(source,'sources',[('jellyfin',source)]):
                client=getattr(provider,'client',None)
                if client is not None:self.artwork.provider_logo(client,section)
        self.restore = {}
        self.identity_path = None
        self.persist_lock = threading.Lock()
        if hasattr(source, 'client'):
            from setup_linux_translation import data_root
            self.identity_path = data_root() / 'jellyfin/on-demand-identities.json'
            try:
                saved = json.loads(self.identity_path.read_text())
                for number, identity in saved.items():
                    number = int(number)
                    if 0x20000000 <= number < 0x40000000:
                        self.restore[number] = uuid.UUID(identity).hex
            except (OSError, ValueError, TypeError, AttributeError):
                pass
        self.discovery_cache=None
        if self.artwork:
            # The client caches IDs across provider reloads. Retain identity
            # alongside the already persistent artwork transport; otherwise a
            # cached detail click can incorrectly fall through to TiVo's cloud.
            state = getattr(self.artwork, 'on_demand_state', None)
            if state is None:
                state = self.items, self.numbers, self.lock
                self.artwork.on_demand_state = state
                self.artwork.on_demand_restore = self.restore
            self.items, self.numbers, self.lock = state
            self.restore.update(getattr(self.artwork, 'on_demand_restore', {}))
            self.artwork.on_demand_restore = self.restore
        # The HD UI keeps discovery tiles across a bridge-process restart.
        # Persist only their opaque identity mapping; item details are always
        # resolved through the currently authenticated user's catalog.
        self.numbers.update({identity: number for number, identity in self.restore.items()})
        self.titles=Titles(source,self.identity_path.with_name('metadata-search-items.json') if self.identity_path else None)
        for item in self.items.values():self.titles.add(item)
        self.bookmark_path=self.identity_path.with_name('watchlist.json') if self.identity_path else None
        self.bookmarks={}
        self.download_offers={}
        self.download_offer_path=self.identity_path.with_name('download-offer-identities.json') if self.identity_path else None
        if self.download_offer_path:
            try:self.download_offers={int(k):v for k,v in json.loads(self.download_offer_path.read_text()).items()}
            except (OSError,ValueError,TypeError):pass
        if hasattr(source,'client'):
            from jellyfin_downloads import Downloads
            Downloads(source,self.artwork).resume_pending()
        if self.bookmark_path:
            try:self.bookmarks=json.loads(self.bookmark_path.read_text())
            except (OSError,ValueError):pass
        self.discovery_refresh_lock=threading.Lock()
        warm=getattr(source,'warm_catalog',None)
        if warm:warm()
        if hasattr(source,'discovery_items'):self.refresh_discovery()

    @staticmethod
    def discovery_candidates(candidates):
        values=[item for item in candidates if item.get('Type') in ('Movie','Series')]
        illustrated=[item for item in values if (item.get('ImageTags') or {}).get('Primary')
                     or item.get('SeriesPrimaryImageTag') or item.get('ParentPrimaryImageTag')]
        return illustrated

    def refresh_discovery(self):
        if not self.discovery_refresh_lock.acquire(False):return
        def work():
            try:
                sampler=getattr(self.source,'discovery_items',None)
                candidates=sampler() if sampler else self.source.library_page(0,200)['Items']
                self.discovery_cache=(time.monotonic(),self.discovery_candidates(candidates))
            except (OSError,ValueError):pass
            finally:self.discovery_refresh_lock.release()
        threading.Thread(target=work,name='Discovery catalog',daemon=True).start()

    def ensure_item(self, number):
        if number not in self.items:
            identity=self.restore[number]
            item = self.titles.remote.get(identity) or self.source.item(identity)
            if item.get('Type') not in ('Movie', 'Series', 'Episode') or self.remember(item) != number:
                raise ValueError('Cached library identity changed')

    def remember(self, item):
        key = uuid.UUID(item['Id']).hex
        number = self.numbers.get(key)
        if number is None:
            number = 0x20000000 | (zlib.crc32(uuid.UUID(key).bytes) & 0x1fffffff)
            while ((number in self.items and self.items[number]['Id'] != key) or
                   (number in self.restore and self.restore[number] != key)):
                number = 0x20000000 | ((number + 1) & 0x1fffffff)
            self.numbers[key] = number
        old=self.items.get(number,{})
        self.items[number] = {**item, 'Id': key}
        # A later edition lookup can replace the DTO without our finished
        # resolver's marker. Keep verified ownership for this exact media ID.
        if old.get('_torrent_download') is True:self.items[number]['_torrent_download']=True
        if self.restore.get(number) != key:
            self.restore[number] = key
            if self.identity_path:
                with self.persist_lock:
                    try:
                        self.identity_path.parent.mkdir(parents=True, exist_ok=True)
                        pending = self.identity_path.with_suffix(f'.{os.getpid()}.{threading.get_ident()}.tmp')
                        pending.write_text(json.dumps(self.restore))
                        pending.chmod(0o600)
                        pending.replace(self.identity_path)
                    except OSError:
                        logging.warning('Could not save discovery item identities')
        return number

    def title_page(self,kind,offset,count,query=None,kinds=None,search_sort='relevance'):
        return self.titles.page(kind,offset,count,query,kinds,search_sort=search_sort)

    def title_variants(self,number):
        self.ensure_item(number)
        if number in getattr(self,'local_series',{}):return [number]
        from jellyfin_versions import best_first
        variants=self.titles.resolve(self.items[number])
        if self.items[number].get('Type')=='Movie':variants=best_first(variants)
        return sorted((self.remember(item) for item in variants),key=self.playback_priority)

    def playback_priority(self,number):
        """Finished managed downloads lead; all other version ordering stays intact."""
        self.ensure_item(number);item=self.items[number]
        owner=self.source.source_for(item['Id']) if hasattr(self.source,'source_for') else self.source
        section=getattr(owner,'provider_section',item.get('_server','jellyfin'))
        return not torrent_download(item,section)

    def name_servers(self,offers,numbers):
        """Add the server to each version's label when a list mixes servers.

        The HD menus take a provider's name from their own start-up inventory,
        so download_route.c prints the offer's version label in these rows.
        """
        from jellyfin_versions import version_info
        if len({offer['partnerId'] for offer in offers})<2:return offers
        return [{**offer,**version_info(self.items[number],offer['partnerInfo']['displayName'])}
                for offer,number in zip(offers,numbers)]

    def offer_groups(self,numbers):
        numbers=sorted(numbers,key=self.playback_priority)
        groups={}
        full=[n for n in numbers if self.media_size(n)>=MIN_DOWNLOAD_BYTES]
        for number in numbers:
            offers=[self.offer(number)]
            # Samples and loose disc clips are not worth a download row when a
            # full-size version of the same title exists.
            if hasattr(self.source,'client') and (not full or number in full):
                offers.append(self.download_offer(number))
            for offer in offers:
                # An example is the only offer serialized inside each group.
                # Hiding DOD behind an IP-VOD example makes the native chooser
                # omit Download even when the count says there are two offers.
                key=offer['partnerId'],offer['transportType']
                group=groups.setdefault(key,{'type':'offerGroup','count':0,'example':offer})
                group['count']+=1
        return list(groups.values())

    def download_number(self, number):
        self.ensure_item(number);item=self.items[number]
        mapping=self.__dict__.setdefault('download_offers',{})
        for key,value in mapping.items():
            if value['number']==number:return key
        key=0x70000000|(zlib.crc32(uuid.UUID(item['Id']).bytes)&0x0fffffff)
        while key in mapping:key=0x70000000|((key+1)&0x0fffffff)
        mapping[key]={'number':number,'identity':item['Id'],'section':item.get('_server','jellyfin')}
        path=getattr(self,'download_offer_path',None)
        if path:
            pending=path.with_suffix('.tmp');pending.write_text(json.dumps(mapping));pending.chmod(0o600);pending.replace(path)
        return key

    def download_offer(self, number):
        offer=self.offer(number);key=self.download_number(number)
        asset=offer['assetForAssetId']
        item=self.items[number]
        owner=self.source.source_for(item['Id']) if hasattr(self.source,'source_for') else self.source
        delivery=self.download_partner(getattr(owner,'provider_section',item.get('_server','jellyfin')))
        offer.update(offerId=f'tivo:of.{key}',transportType='dod',subscribable=True,
            transport=[{'type':'dodTransport','assetId':asset['assetId'],'assetForAssetId':asset}],
            sourceName='Download to My Shows',partnerId=delivery['partnerId'],partnerInfo=delivery)
        from jellyfin_downloads import Downloads
        entry=self.download_offers[key]
        identity=uuid.uuid5(uuid.NAMESPACE_URL,'opentivo:download:'+entry['section']+':'+entry['identity']).hex
        row=Downloads().read(identity)
        if row:
            offer['mostRecentDownloadForOfferId']={'type':'download','downloadId':f'tivo:dl.{key}',
                'offerId':offer['offerId'],'assetId':asset['assetId'],
                # Trio DownloadState enum: scheduled, inProgress, complete, deleted,
                # cancelled, contentDeleted, reset. Other values fail the whole
                # reply (Search showed "results are temporarily unavailable").
                'state':DOWNLOAD_STATES.get(row['state'],'inProgress'),
                'percentComplete':min(100,int(100*row.get('bytes',0)/max(1,row.get('total',0))))}
        return offer

    def download_subscribe_number(self, request):
        source=request.get('idSetSource') or {}
        if source.get('type')!='singleOfferSource':return None
        try:number=int(str(source.get('offerId')).rsplit('.',1)[1])
        except (TypeError,ValueError,IndexError):return None
        return number if number in getattr(self,'download_offers',{}) else None

    def download_subscribe(self, request):
        key=self.download_subscribe_number(request)
        number=self.download_offers[key]['number'];self.ensure_item(number)
        from jellyfin_downloads import Downloads
        try:row=Downloads(self.source,self.artwork).queue(self.items[number])
        except (OSError,ValueError) as error:
            return {'type':'error','code':'operationFailed','text':str(error)}
        return {'type':'subscribeResult','subscription':{'type':'subscription','subscriptionId':f'tivo:sb.{key}',
            'bodyId':request.get('bodyId','-'),'title':self.items[number]['Name'],'autoRecord':True,
            'idSetSource':request['idSetSource'],'maxRecordings':1,'createDate':row['created'].replace('T',' ')[:19]}}

    def knows(self, value, prefix):
        if prefix=='tivo:of.' and str(value).startswith(prefix):
            try:
                if int(value.rsplit('.',1)[1]) in getattr(self,'download_offers',{}):return True
            except ValueError:pass
        try:
            number = int(value.rsplit('.', 1)[1])
            known = number in self.items or number in self.restore
            if value.startswith(prefix) and 0x20000000 <= number < 0x40000000 and not known:
                logging.warning('Cached On Demand ID missing: items=%d authorized_restore=%d',
                                len(self.items), len(self.restore))
            return value.startswith(prefix) and known
        except (AttributeError, ValueError):
            return False

    def mapping_number(self, value):
        try:
            number = int(value)
            if number >> 32 == 404 and (number & 0xffffffff in self.items or number & 0xffffffff in self.restore):
                return number & 0xffffffff
        except (ValueError, TypeError):
            pass
        return None

    @staticmethod
    def category_object(value):
        """Mix id for a mixMapping objectIdAndType naming a browse category."""
        try:
            number = int(value)
        except (TypeError, ValueError):
            return None
        mix = f'tivo:mx.{number & 0xffffffff}'
        return mix if number >> 32 == 404 and mix in BROWSE_CATEGORIES else None

    @staticmethod
    def category_mappings():
        return {'tivo:mm.' + mix.rsplit('.', 1)[1]: mix for mix in BROWSE_CATEGORIES}

    @staticmethod
    def category_mix(mix_id):
        title, _, _ = BROWSE_CATEGORIES[mix_id]
        return {'type': 'mix', 'mixId': mix_id, 'title': title, 'description': '',
                'leaf': False, 'root': False, 'mixType': 'browse', 'partnerId': PARTNER_ID,
                'screenType':'posterBrowseMixed','gridItemType':'category',
                'hasContentLeafChildren':True,'filterUnavailableChildren':True}

    @staticmethod
    def browse_root():
        return {'type':'mix','mixId':ROOT_ID,'title':'Browse TV & Movies','root':True,
                'leaf':False,'mixType':'browse','screenType':'leftNavigation',
                'gridItemType':'category','filterUnavailableChildren':True}

    def category_reply(self, request, offset, count):
        """Browse TV & Movies: the categories, or one category's titles."""
        pending=False
        parents = request.get('parentMixId', [])
        if isinstance(parents, str):
            parents = [parents]
        if parents==[ROOT_ID]:parents=[]
        ids = request.get('mixMappingId', [])
        if isinstance(ids, str):
            ids = [ids]
        objects=request.get('objectIdAndType') or []
        # The original query list can resolve category and leaf mappings in
        # one batch. Preserve that exact order across the two local ID sets.
        if objects and any(self.category_object(v) for v in objects) or ids and any(v in self.category_mappings() for v in ids):
            requested=([('category',self.category_object(v)) if self.category_object(v) else ('item',self.mapping_number(v)) for v in objects]
                       if objects else [('category',self.category_mappings()[v]) if v in self.category_mappings() else
                                        ('item',int(v.rsplit('.',1)[1])) for v in ids])
            mappings=[]
            for rank,(kind,value) in enumerate(requested[offset:offset+count],offset):
                if value is None:raise ValueError('Unknown Browse mapping identity')
                if kind=='category':
                    mappings.append(dict(type='mixMapping',mixMappingId='tivo:mm.'+value.rsplit('.',1)[1],
                                         childMixId=value,childMix=self.category_mix(value),displayRank=rank))
                else:
                    self.ensure_item(value)
                    mappings.append(dict(type='mixMapping',mixMappingId=f'tivo:mm.{value}',childMixId=f'tivo:mx.{value}',
                        childMix=self.mix(value,details=False),collectionForCollectionId=self.collection(value,offers=False),
                        childMixOfferSummaryForMixId=self.availability(value),displayRank=rank))
            bounds=dict(isTop=offset==0,isBottom=offset+len(mappings)>=len(requested))
            if request.get('format')=='idSequence':
                return dict(type='idSequence',objectIdAndType=[str((404<<32)|int(m['childMixId'].rsplit('.',1)[1])) for m in mappings],**bounds)
            return dict(type='mixMappingList',mixMapping=mappings,**bounds)
        explicit=([self.mapping_number(v) for v in objects] if objects and not all(self.category_object(v) for v in objects) else
                  [int(v.rsplit('.',1)[1]) for v in ids] if ids and not all(v in self.category_mappings() for v in ids) else [])
        if explicit:
            if any(n is None for n in explicit):raise ValueError('Unknown browse item')
            numbers=explicit;total=len(numbers);parent=parents[0] if parents else ROOT_ID
            for number in numbers:self.ensure_item(number)
        elif parents and parents[0] not in BROWSE_CATEGORIES:
            numbers, total, parent = [], 0, parents[0]   # a title: no children
        elif parents:
            parent = parents[0]
            from jellyfin_browse import page as browse_page
            page = browse_page(self.source,self.titles,parent,offset,count)
            pending=bool(page.get('Pending'))
            numbers = [self.remember(item) for item in page['Items']]
            total = page.get('TotalRecordCount', offset + len(numbers))
        else:
            if objects:
                categories = [self.category_object(v) for v in objects]
            elif ids:
                categories = [self.category_mappings()[v] for v in ids]
            else:
                categories = list(BROWSE_CATEGORIES)
            mappings = [dict(type='mixMapping', mixMappingId='tivo:mm.' + mix.rsplit('.', 1)[1],
                             childMixId=mix, childMix=self.category_mix(mix), displayRank=rank)
                        for rank, mix in enumerate(categories)][offset:offset + count]
            bounds = dict(isTop=offset == 0, isBottom=offset + len(mappings) >= len(categories))
            if request.get('format') == 'idSequence':
                return dict(type='idSequence', objectIdAndType=[
                    str((404 << 32) | int(m['childMixId'].rsplit('.', 1)[1])) for m in mappings],
                    resolvedObject=mappings, **bounds)
            return dict(type='mixMappingList', mixMapping=mappings, **bounds)
        bounds = dict(isTop=offset == 0, isBottom=offset + len(numbers) >= total and not pending)
        if request.get('format') == 'idSequence':
            # Encore resolves only the visible slice in a subsequent request.
            # Do not create/prefetch hundreds of off-screen covers here.
            return dict(type='idSequence', objectIdAndType=[str((404 << 32) | n) for n in numbers], **bounds)
        mappings = [dict(type='mixMapping', mixMappingId=f'tivo:mm.{n}', parentMixId=parent,
                         childMixId=f'tivo:mx.{n}', childMix=self.mix(n, details=False),
                         collectionForCollectionId=self.collection(n, offers=False),
                         childMixOfferSummaryForMixId=self.availability(n), displayRank=offset + i)
                    for i, n in enumerate(numbers)]
        return dict(type='mixMappingList', mixMapping=mappings, **bounds)

    @staticmethod
    def search_text(request):
        """The typed text of a unifiedItemSearch keyword such as '"STAR W*"'."""
        keyword = request.get('keyword')
        if not isinstance(keyword, str):
            return ''
        return keyword.strip().strip('"').rstrip('*').strip()

    @staticmethod
    def search_sort(request):
        order=request.get('orderBy') or []
        if isinstance(order,str):order=[order]
        return 'title' if 'relevance' not in order and any(key in order for key in ('title','strippedTitle','sortTitle')) else 'relevance'

    def handles(self, request):
        if catchup_catalog.handles(request):return True
        if request.get('type') in ('episodeGuide1InfoGet','episodeGuide1ContentSearch'):
            return self.episode_guide_handles(request)
        if request.get('type')=='subscribe':return self.download_subscribe_number(request) is not None
        if request.get('type')=='subscriptionRemove':
            values=request.get('subscriptionId') or []
            if isinstance(values,str):values=[values]
            try:return bool(values) and all(int(v.rsplit('.',1)[1]) in getattr(self,'download_offers',{}) for v in values)
            except (ValueError,IndexError):return False
        if request.get('type') in ('contentLocatorStore','contentLocatorSearch','contentLocatorRemove'):
            values=request.get('contentLocatorId') or request.get('collectionId') or request.get('contentId') or []
            if isinstance(values,str):values=[values]
            if request['type']=='contentLocatorSearch' and not values:return True
            return bool(values) and all(self.knows(v,'tivo:ctl.' if v.startswith('tivo:ctl.') else
                                                  'tivo:cl.' if v.startswith('tivo:cl.') else 'tivo:ct.') for v in values)
        if request.get('type') == 'candyBarGet':return True
        if request.get('type') == 'partnerInfoSearch':
            # The action menu resolves provider labels from its global partner
            # inventory, rather than the offer's inline partnerInfo. Preserve
            # explicit lookups for other providers and the cable-MSO query.
            values=request.get('partnerId',[])
            if isinstance(values,str):values=[values]
            return (bool(values) and set(values)<={p['partnerId'] for p in self.partners()} or request.get('partnerType') in ('mso',['mso']) or
                    not request.get('partnerType') and not values and set(request)<={
                        'type','bodyId','noLimit','format','levelOfDetail','count','offset'})
        if request.get('type') in ('offerSearch','assetSearch'):
            for field,prefix in (('collectionId','tivo:cl.'),('contentId','tivo:ct.'),('offerId','tivo:of.'),('assetId','tivo:as.')):
                values=request.get(field,[])
                if isinstance(values,str):values=[values]
                if values:return all(self.knows(value,prefix) for value in values)
            return False
        if request.get('type') == 'uiDestinationSearch':
            return (request.get('name') == 'msoVodApp' or
                    request.get('uiDestinationId') == DESTINATION_ID)
        if request.get('type') == 'uiDestinationInstanceSearch':
            ids=request.get('uiDestinationId',[])
            if isinstance(ids,str):ids=[ids]
            return bool(ids) and set(ids)=={DESTINATION_ID} or request.get('uri')==NATIVE_VOD_URI
        if request.get('type') == 'partnerExclusionSearch':
            # No exclusions are configured for this local catalog. Explicit
            # native partner/object lookups continue to the original service.
            return set(request) <= {'type', 'bodyId', 'noLimit', 'format', 'levelOfDetail', 'count', 'offset'}
        if request.get('type') == 'uiElementSearch':
            from youtube_app import ui_request
            from native_apps import ui_request as native_ui_request
            return request.get('displayArea')=='tivoCentralGoldStar' or ui_request(request) or native_ui_request(request)
        if request.get('type') == 'unifiedItemSearch':
            # Central > Find > Search: keyword search of TiVo's online catalog.
            # The local Jellyfin library is the catalog here.
            return bool(self.search_text(request)) and 'collection' in request.get(
                'includeUnifiedItemType', ['collection'])
        if request.get('type') == 'mixMappingSearch':
            parents = request.get('parentMixId', [])
            if isinstance(parents, str):
                parents = [parents]
            ids = request.get('mixMappingId', [])
            if isinstance(ids, str):
                ids = [ids]
            objects = request.get('objectIdAndType', [])
            # Central > Find TV, Movies, & Videos > Browse TV & Movies asks for
            # the children of the "browseRoot" entry point (TiVo's online
            # catalogue). The local Jellyfin library is that catalogue here.
            return (parents == [ROOT_ID] or
                    not parents and not ids and request.get('parentEntryPoint') == 'browseRoot' or
                    len(parents) == 1 and parents[0] in BROWSE_CATEGORIES or
                    # A library title is a leaf mix: it has no child mixes.
                    bool(parents) and all(self.knows(v, 'tivo:mx.') for v in parents) or
                    bool(ids) and all(v in self.category_mappings() or self.knows(v,'tivo:mm.') for v in ids) or
                    bool(objects) and all(self.category_object(v) or self.mapping_number(v) is not None for v in objects))
        if request.get('type') == 'mixSearch':
            if request.get('entryPoint') in HOME_ENTRY_POINTS:return True
            values = request.get('mixId', [])
            if isinstance(values, str):
                values = [values]
            return (request.get('parentMixId') == ROOT_ID and not values or
                    bool(values) and all(v==ROOT_ID or v in BROWSE_CATEGORIES or self.knows(v,'tivo:mx.') for v in values))
        if request.get('type') in ('collectionSearch', 'contentSearch'):
            if request['type'] == 'collectionSearch' and request.get('correlatedCollectionId'):
                return self.knows(request['correlatedCollectionId'], 'tivo:cl.')
            values = request.get('collectionId', [])
            if isinstance(values, str):
                values = [values]
            if values:
                return all(self.knows(v, 'tivo:cl.') for v in values)
            ids = request.get('contentId', [])
            if isinstance(ids, str): ids = [ids]
            return request['type'] == 'contentSearch' and bool(ids) and all(
                self.knows(v, 'tivo:ct.') for v in ids)
        return False

    def discovery_picks(self, count):
        import random
        now = time.monotonic()
        if self.discovery_cache is None or now - self.discovery_cache[0] > 600:
            self.refresh_discovery()
            if self.discovery_cache is None:
                # A large remote provider may need seconds to sample its
                # catalog. Keep Central responsive using a small local seed.
                primary=getattr(self.source,'sources',[(None,self.source)])[0][1]
                values=self.discovery_candidates(primary.library_page(0,24)['Items'])
                if self.discovery_cache is None:self.discovery_cache=(now-601,values)
        from host_controls import discovery_preferences
        recordings,movies,series=discovery_preferences()
        available=[i for i in self.discovery_cache[1] if (i.get('Type')=='Movie' and movies) or (i.get('Type')=='Series' and series)]
        library = random.sample(available, min(len(available), count))
        recorded = []
        candidates = getattr(self, 'recording_candidates', None)
        if candidates and recordings:
            try:
                recorded = candidates()
            except (OSError, ValueError, KeyError):
                recorded = []
        recorded = random.sample(recorded, min(len(recorded), max(1, count // 3))) if recorded else []
        picks = [('ON DEMAND', 'On Demand', None, item) for item in library[:count - len(recorded)]]
        picks += [('IN MY SHOWS', 'In My Shows', number, item) for number, item in recorded]
        random.shuffle(picks)
        return picks

    def discovery(self, request):
        """Publish only successfully loaded thumbnails, retaining ready tiles."""
        from usb_update_state import active
        if active():
            return {'type':'candyBar','candy':[],'screenIdentifier':request['screenIdentifier'],
                    'cacheInterval':2,'cacheKey':'opentivo-update-progress'}
        import hashlib
        from discovery_cards import capable as native_cards_capable,publish as publish_card,scope as card_scope
        native_cards=native_cards_capable()
        now=time.monotonic()
        count=max(1,min(4,int(request.get('numberOfCandy',4))))
        screen=(request.get('screenIdentifier') or {}).get('screenName','')
        from host_controls import discovery_preferences
        preferences=discovery_preferences()
        if self.__dict__.get('_discovery_preferences')!=preferences:
            self._discovery_preferences=preferences;self._discovery_selections={};self._discovery_ready={};self._discovery_last_ready=[]
        selections=self.__dict__.setdefault('_discovery_selections',{})
        selection=selections.get(screen)
        if selection is None or now-selection[0]>600 or selection[1]!=count or len(selection)<4:
            selection=(now,count,self.discovery_picks(max(12,count*3)),[]);selections[screen]=selection
        elif len(selection[3])<count and now-selection[0]>15:
            # A permanently missing cover must not occupy a discovery slot for
            # ten minutes. Preserve already visible titles and try alternatives.
            kept=[p for p in selection[2] if (p[0],p[3]['Id']) in selection[3]]
            fresh=self.discovery_picks(max(12,count*3))
            seen={(p[0],p[3]['Id']) for p in kept}
            kept.extend(p for p in fresh if (p[0],p[3]['Id']) not in seen)
            selection=(now,count,kept[:24],selection[3]);selections[screen]=selection
        picks=selection[2]
        candies = []
        pending=False;ready={}
        with self.lock:
            for short, reason, number, item in picks:
                if number is None:
                    number = self.remember(item)
                identifier = {'type': 'collectionCandyIdentifier', 'collectionId': f'tivo:cl.{number}',
                              'collectionType': 'series', 'title': item.get('SeriesName') or item['Name']}
                candy = {'type': 'candy', 'identifier': identifier, 'reason': reason,
                         'shortReason': short, 'selectAction': {'type': 'collectionDetailUiAction',
                                                               'collectionId': f'tivo:cl.{number}'},
                         # The highlighted tile's info box (title, description,
                         # ...) is filled from a collectionSearch on this id.
                         'flyout': {'type': 'collectionUiFlyout', 'collectionId': f'tivo:cl.{number}',
                                    'collectionType': 'series' if item.get('Type') != 'Movie' else 'movie'}}
                card_profile=native_cards and card_scope(self.source,item) is not None
                images = (self.images(item,discovery=True) if card_profile else self.images(item)).get('image')
                status='unavailable'
                if images:
                    status=getattr(self.artwork,'status',lambda url:'unavailable')(images[0]['imageUrl'])
                    pending |= status=='loading'
                    if status=='ready':
                        if card_profile:
                            layout=getattr(self.artwork,'discovery_layout',lambda url:None)(images[0]['imageUrl'])
                            if not layout or not publish_card(number,images[0]['imageUrl'],layout['mode'],self.source,item):continue
                            # Real collection type is retained. The private
                            # receipt selects only the original card view.
                            identifier['collectionType']='movie' if item.get('Type')=='Movie' else 'series'
                            year=item.get('ProductionYear')
                            if item.get('Type')=='Movie' and type(year) is int and 1000<=year<=2999:identifier['movieYear']=year
                            images=[dict(picture,width=layout['width'],height=layout['height']) for picture in images]
                        images=[{**picture,'imageUrl':picture['imageUrl']+'?ready=1'} for picture in images]
                        candy['image'] = images
                        candy['authoredImage'] = images
                        ready[(short,item['Id'])]=candy
            visible=[key for key in selection[3] if key in ready]
            recorded_limit=max(1,count//3) if any(p[0]=='ON DEMAND' for p in picks) else count
            for key in ready:
                if key in visible:continue
                if key[0]=='IN MY SHOWS' and sum(k[0]=='IN MY SHOWS' for k in visible)>=recorded_limit:continue
                visible.append(key)
            selection[3][:]=visible[:count]
            published=[(key,ready[key]) for key in selection[3]]
            # Rotation must not discard four usable covers while their next
            # replacements are still downloading from a slow provider. Keep
            # the last ready cards in the unused slots, then replace each as
            # new art becomes ready. These remain normal native candy cards.
            pending=len(published)<count and pending
            # A newly visited screen has no per-screen cards yet. Reuse the
            # last complete visible bar while its own candidates load, too.
            previous=[*self.__dict__.setdefault('_discovery_ready',{}).get(screen,[]),
                      *self.__dict__.get('_discovery_last_ready',[])]
            for key,candy in previous:
                if len(published)>=count:break
                if any(key==current for current,_ in published):continue
                url=candy['image'][0]['imageUrl'].removesuffix('?ready=1')
                if self.artwork.status(url)=='ready':published.append((key,candy))
            self._discovery_ready[screen]=published
            if len(published)==count:self._discovery_last_ready=published
            candies=[candy for _,candy in published]
        # Only a visible card change should rebuild the original native bar.
        # Background candidates completing used to change this key even when
        # all four cards stayed identical, repeatedly discarding loaded images
        # while their replacement widgets fetched/decoded the same thumbnails.
        revision=hashlib.sha256(json.dumps(candies,sort_keys=True,separators=(',',':')).encode()).hexdigest()[:20]
        return {'type': 'candyBar', 'candy': candies, 'screenIdentifier': request['screenIdentifier'],
                'cacheInterval': 2 if pending else 60,
                'cacheKey': 'opente3-jellyfin-discovery-framed-' + revision}

    @staticmethod
    def native_discovery_updates():
        from jellyfin_discovery import capable
        return capable()

    @staticmethod
    def notify_discovery_ready(reply):
        from jellyfin_discovery import notify
        return notify(reply)

    def collection(self, number, offers=True, *, focus_title=False, preview_offers=True, preview_rating_wait=.75):
        self.ensure_item(number)
        item = self.items[number]
        result = {'type': 'collection', 'collectionId': f'tivo:cl.{number}',
                  'title': item['Name'], 'description': item.get('Overview', ''),
                  'collectionType': 'series' if item['Type'] == 'Series' else 'movie'}
        from jellyfin_browse import details as browse_details
        result.update(browse_details(item))
        if item.get('ProductionYear'):
            result['movieYear'] = item['ProductionYear']
        if number in getattr(self,'local_series',{}):variants=[number]
        elif offers:variants=self.title_variants(number)
        elif hasattr(self,'titles'):variants=[self.remember(variant) for variant in self.titles.variants(item)]
        else:variants=[] if item.get('_metadata_only') else [number]
        result['hasBroadbandOffers']=bool(variants)
        if not offers and item['Type']=='Series':
            result['hasBroadbandOffers']=any((self.known_episode_count(self.items[n]) or 0)>0 for n in variants)
            if preview_offers and hasattr(self.source,'client'):
                # The My Shows discovery flyout uses this fast path, and its
                # info box reads availability from the offer group only.
                # Without one, a playable series showed "Not currently
                # available". Prefer the cached first episode; otherwise one
                # bounded page (cache-backed, no retry on this fast path).
                first_episodes=self.__dict__.setdefault('_first_episode',{})
                groups=[]
                for variant in variants:
                    series=self.items[variant];known=self.known_episode_count(series)
                    if known==0:continue
                    episode=first_episodes.get(series['Id'])
                    if episode is None:
                        page=self.episode_page(series,0,1)
                        episode=(page.get('Items') or [None])[0]
                        if episode:first_episodes[series['Id']]=episode
                    if episode:
                        first=self.remember({**episode,'SeriesId':series['Id'],'SeriesName':series['Name']})
                        groups.append({'type':'offerGroup','count':max(1,known or 1),
                                       'example':self.offer(first,rating_wait=preview_rating_wait)})
                if groups:
                    result['broadbandOfferGroupForCollectionId']=sorted(groups,
                        key=lambda group:group['example'].get('partnerId')!=TORRENT_PLAYBACK_PARTNER_ID)
                    result['hasBroadbandOffers']=True
        if not offers and preview_offers and item['Type']=='Movie' and variants and hasattr(self.source,'client'):
            # The flyout reads this note, not hasBroadbandOffers alone. This
            # exact cached movie needs no edition search or network request.
            result['broadbandOfferGroupForCollectionId']=self.offer_groups([number])
        if offers and item['Type']=='Movie':
            result['broadbandOfferGroupForCollectionId']=self.offer_groups(variants)
        elif offers and item['Type']=='Series':
            # Encore marks a collection available from its offer group; a
            # series is available through its first playable library episode.
            groups=[];known_available=False
            # A transient episode-page failure (e.g. Jellyfin busy during
            # Refresh Guide) left the offer group empty, and the info screen
            # then showed "Not currently available" for a playable series.
            # Retry once, then reuse the last first episode seen for it.
            first_episodes=self.__dict__.setdefault('_first_episode',{})
            for variant in variants:
                series=self.items[variant];page=self.episode_page(series,0,1)
                if page.get('Pending'):time.sleep(.3);page=self.episode_page(series,0,1)
                known_available|=bool(page.get('Pending') and (self.known_episode_count(series) or 0)>0)
                episode=(page.get('Items') or [None])[0]
                if episode:first_episodes[series['Id']]=episode
                elif page.get('Pending'):episode=first_episodes.get(series['Id'])
                if episode:
                    first=self.remember({**episode,'SeriesId':series['Id'],'SeriesName':series['Name']})
                    groups.append({'type':'offerGroup','count':max(1,int(page.get('TotalRecordCount') or 1)),
                                   'example':self.offer(first)})
            result['broadbandOfferGroupForCollectionId']=sorted(groups,
                key=lambda group:group['example'].get('partnerId')!=TORRENT_PLAYBACK_PARTNER_ID)
            result['hasBroadbandOffers']=bool(groups) or known_available
        result.update(self.images(item,focus_title=True) if focus_title else self.images(item))
        if offers and getattr(self,'torrent_vod',None):result=self.torrent_vod.decorate(number,result)
        return result

    def art_source(self, item, landscape=True):
        """Where this item's picture comes from.

        Jellyfin's metadata providers first (the item, then its series),
        cached per item; then the art already in Jellyfin: own, parent/series,
        channel logo, and finally the same title elsewhere in Jellyfin."""
        cache = self.__dict__.setdefault('_provider_art', {})
        lookup = getattr(self.source, 'provider_image', None)
        for image_id in (item.get('Id'), item.get('SeriesId')):
            if not image_id or not lookup:
                continue
            key = (image_id, landscape)
            if key not in cache:
                cache[key] = lookup(image_id, landscape)
            if cache[key]:
                return cache[key]
        if (item.get('ImageTags') or {}).get('Primary'):
            return item['Id']
        for image_id, tag in ((item.get('ParentPrimaryImageItemId'), item.get('ParentPrimaryImageTag')),
                              (item.get('SeriesId'), item.get('SeriesPrimaryImageTag')),
                              (item.get('ChannelId'), item.get('ChannelPrimaryImageTag'))):
            if image_id and tag:
                return image_id
        title = item.get('SeriesName') or item.get('Name')
        titles = self.__dict__.setdefault('_title_art', {})
        if title not in titles:
            find = getattr(self.source, 'art_for_title', None)
            titles[title] = find(title) if find else None
        return titles[title] or item['Id']

    def images(self, item, landscape=True, *, focus_title=False, discovery=False):
        """Cover art for every TiVo slot: real 4:3 where a provider has it,
        else a text-protected 4:3 crop or a complete fitted image. Listed
        under each image type Encore asks for."""
        if not self.artwork:
            return {}
        # A managed torrent's completion record includes a verified public
        # poster from the local torrent service.  Use it when the Jellyfin
        # library row has not finished importing ImageTags yet; this keeps
        # finished titles useful in My Shows immediately after completion.
        torrent_poster=item.get('_torrent_poster')
        if (item.get('_torrent_download') and isinstance(torrent_poster,str)
                and torrent_poster.startswith('https://')):
            url=self.artwork.register_url(torrent_poster,crop=True,title=item.get('Name'),discovery=discovery)
        elif item.get('_metadata_only'):
            url=item.get('ImageUrl') or ''
            if not url.startswith('https://'):return {}
            url=(self.artwork.register_url(url,crop=True,title=item.get('Name'),discovery=True) if discovery else
                 self.artwork.register_url(url,crop=True,title=item.get('Name')))
        else:
            # Slow provider image searches belong to the artwork workers.
            url = (self.artwork.register(item,provider=True,discovery=True) if discovery else
                   self.artwork.register(item, provider=True,focus_title=True) if focus_title
                   else self.artwork.register(item, provider=True))
        return {'image': [{'type': 'image', 'imageUrl': url, 'imageType': kind,
                           'width': 480, 'height': 360}
                          for kind in ('showcaseBanner', 'tvShowSeriesLogo', 'moviePoster')],
                'imageUrl': url}

    def mix(self, number, details=True, *, preview_offers=True):
        self.ensure_item(number)
        item = self.items[number]
        return {'type': 'mix', 'mixId': f'tivo:mx.{number}', 'title': item['Name'],
                'description': item.get('Overview', ''), 'leaf': True, 'root': False,
                'mixType': 'browse', 'leafObjectType': 'collection',
                'gridItemType':'tvShow' if item['Type'] in ('Series','Episode') else 'movie',
                'partnerId': PARTNER_ID, 'collectionId': f'tivo:cl.{number}',
                'collectionForCollectionId': self.collection(number, offers=details,focus_title=True,preview_offers=preview_offers),
                # IDA 0x170c38: one 64-bit collection ID at +16 and a
                # TmkGenericIntArray of encoding types at +24.
                'childMixOfferSummaryForMixId': self.availability(number), **self.images(item,focus_title=True)}

    def availability(self, number):
        return {'type': 'childMixOfferSummary',
                'collectionId': f'tivo:cl.{number}',
                'encodingType': [] if self.items[number].get('_metadata_only') else ['mpeg2TransportStream']}

    def playback_position(self,item,*,native=False):
        position=resume_position(item)
        if getattr(self,'identity_path',None) is not None:
            from vod_resume import catalog_position
            position=catalog_position(self.identity_path.parent.parent,item,self.source,fallback=position)
        if native:
            seconds=int(item.get('RunTimeTicks',0)//10_000_000)
            # Original PlayUriRequest.positionMs is a signed 32-bit LONG.
            return position if type(position) is int and 0<position<=0x7fffffff and position<seconds*1000 else 0
        return position

    def publish_asset(self,number,item,*,rating_wait=.75):
        # Only already-resolved, permitted movies/episodes cross into the virtual
        # board's native transport adapter. IDs and duration contain no token.
        import json,os
        from pathlib import Path
        from setup_linux_translation import data_root
        root=data_root()
        try:
            session=json.loads((root/'viewer-session.json').read_text())['session_id']
            directory=(root/'linuxfs/sessions'/session/'etc').resolve(strict=True)
        except (OSError,KeyError,ValueError):return
        if directory.parent.parent != (root/'linuxfs/sessions').resolve():return
        # Caller already holds this provider's catalogue lock where necessary.
        values=getattr(self,'native_assets',{})
        values.pop(number,None)
        values[number]=(uuid.UUID(item['Id']).hex,int(item.get('RunTimeTicks',0)//10_000_000),
                        self.playback_position(item,native=True))
        while len(values)>512:del values[next(iter(values))]
        self.native_assets=values
        target=directory/'opente3-jellyfin-vod-map.tsv'
        temporary=directory/('opente3-jellyfin-vod-map.'+str(os.getpid())+'.tmp')
        temporary.write_text(''.join(f'{key} {value[0]} {value[1]} {value[2]}\n' for key,value in values.items()))
        temporary.chmod(0o644)
        temporary.replace(target)
        # Supply the original banner with the same permitted metadata as the
        # catalogue. The VOD segue carries a title but drops the description.
        from idl_wire import Codec
        codec=getattr(self,'_vod_codec',None)
        if codec is None:
            codec=self._vod_codec=Codec(root/'linuxfs/firmware/tvlib/idl/all.tvbin')
        episode=item.get('Type')=='Episode'
        program={'.type':'TvDbProgram','objectName':'',
                 'title':(item.get('SeriesName') if episode else None) or item['Name'],
                 'description':(item.get('Overview') or '')[:4000],'isEpisode':episode,
                 **{k:[] for k in ('vActor','vAdvisory','vChoreographer','vDirector','vExecProducer',
                     'vProgramGenre','vGuestStar','vHost','vProducer','vWriter')}}
        if episode:program['episodeTitle']=episode_title(item)
        elif item.get('ProductionYear'):program['movieYear']=int(item['ProductionYear'])
        from native_rating_client import enrich_program
        program=enrich_program(program,item,root,session,wait=rating_wait)
        showing={'.type':'TvDbShowing','objectName':'','program':program,
                 'time':{'.type':'TvBusDateTime','nanoseconds':int(time.time())*1_000_000_000},
                 'duration':{'.type':'TvBusDuration','nanoseconds':values[number][1]*1_000_000_000}}
        folder=directory/'opente3-jellyfin-vod';folder.mkdir(exist_ok=True)
        target=folder/(values[number][0]+'.idl')
        from native_rating_delivery import publish_showing
        publish_showing(root,session,item,target,showing,codec,allow_pending=rating_wait is not None)

    def asset(self,number,*,rating_wait=.75):
        self.ensure_item(number);item=self.items[number]
        if item.get('_metadata_only') or item['Type'] not in ('Movie','Episode'):
            raise ValueError('Only playable library items have an asset')
        self.publish_asset(number,item,rating_wait=rating_wait)
        return {'type':'asset','assetId':f'tivo:as.{number}','contentId':f'tivo:ct.{number}',
            'encodingType':'mpeg2TransportStream','transportEncodingType':'mpeg2TransportStream',
            'url':f'http://10.0.2.2:11408/vod/{uuid.UUID(item["Id"]).hex}.ts',
            'duration':item.get('RunTimeTicks',0)//10_000_000}

    @staticmethod
    def destination():
        return {'type':'uiDestination','uiDestinationId':DESTINATION_ID,
                'name':'msoVodApp','uiDestinationType':'flash','hasUiDestinationInstance':True}

    @staticmethod
    def destination_instance():
        return {'type':'uiDestinationInstance','uiDestinationId':DESTINATION_ID,
                'name':'msoVodApp','instanceName':'OpenTE3Jellyfin',
                'uiDestinationType':'flash','uri':NATIVE_VOD_URI,'deviceType':'stb'}

    def partners(self):
        sources=getattr(self.source,'sources',[('jellyfin',self.source)])
        streams=[self.partner(section) for section,_ in sources]
        # Local DVR downloads are a separate delivery service. Otherwise the
        # stock menu collapses streaming and downloading under one partner,
        # and silently substitutes Download for the quick Watch now action.
        return streams+[self.torrent_playback_partner()]+([self.download_partner(section) for section,_ in sources]
                        if hasattr(self.source,'client') else [])+(self.torrent_vod.partners() if getattr(self,'torrent_vod',None) else [])

    def media_size(self,number):
        try:
            self.ensure_item(number)
            sources=self.items[number].get('MediaSources') or []
            return int((sources[0] if sources else {}).get('Size') or 0)
        except (KeyError,ValueError,TypeError,OSError):return 0

    def download_partner(self,section='jellyfin'):
        stream=self.partner(section)
        suffix=section.partition('.')[2];index=int(suffix) if suffix.isdigit() else 1
        name='Download from '+stream['displayName']
        return {**stream,'partnerId':self.partner_identity(section,download=True),
                'name':name,'displayName':name,
                'vodAppName':name,'vodAppNameMedium':name,'vodAppNameShort':name,
                'partnerType':['videoProvider'],'displayRank':1000+index}

    def partner_identity(self,section,download=False):
        suffix=section.partition('.')[2]
        if section=='jellyfin' or suffix.isdigit():
            index=int(suffix) if suffix.isdigit() else 1
            return f'tivo:pt.{(0x60000000 if download else 2147482999)+index}'
        # Internal/named providers must not reuse primary's index1. Preserve
        # every existing numeric ID; use disjoint streaming/download ranges
        # for named sections. Sorting also makes collision resolution stable
        # when the configured provider iteration order changes.
        sections={key for key,_ in getattr(self.source,'sources',[]) }|{section}
        named=sorted(key for key in sections if key!='jellyfin' and not key.partition('.')[2].isdigit())
        used=set();assigned={}
        for key in named:
            value=zlib.crc32(key.encode('utf-8'))&0x0fffffff
            while value in used:value=(value+1)&0x0fffffff
            used.add(value);assigned[key]=value
        return f'tivo:pt.{(0x50000000 if download else 0x40000000)+assigned[section]}'

    def partner(self,section='jellyfin'):
        # The original VideoProviderModel selects its built-in VOD controller
        # only for the configured local provider with this firmware destination.
        source=next((s for key,s in getattr(self.source,'sources',[('jellyfin',self.source)]) if key==section),self.source)
        suffix=section.partition('.')[2];index=int(suffix) if suffix.isdigit() else 1
        identity=self.partner_identity(section)
        name=getattr(source,'provider_name','Jellyfin'+(' '+str(index) if index>1 else ''))
        result={'type':'partnerInfo','partnerId':identity,
                'name':name,'displayName':name,'partnerType':['videoProvider']+(['mso'] if section=='jellyfin' else []),
                # The older native actions menu reads these VOD-specific
                # names directly; displayName alone becomes the text "null".
                'vodAppName':name,'vodAppNameMedium':name,'vodAppNameShort':name,
                'displayRank':index,
                'uiDestinationId':DESTINATION_ID,
                'uiDestinationForUiDestinationId':OnDemand.destination(),
                'uiDestinationInstanceForUiDestinationId':[OnDemand.destination_instance()]}
        artwork=getattr(self,'artwork',None);client=getattr(source,'client',None)
        if artwork is not None and client is not None:
            image=artwork.provider_logo(client,section)
            if image:result['image']=[image]
        return result

    @staticmethod
    def torrent_playback_partner():
        name='From Downloads'
        return dict(type='partnerInfo',partnerId=TORRENT_PLAYBACK_PARTNER_ID,
                    name=name,displayName=name,vodAppName=name,vodAppNameMedium=name,vodAppNameShort=name,
                    partnerType=[],displayRank=0,uiDestinationId=DESTINATION_ID,
                    uiDestinationForUiDestinationId=OnDemand.destination(),
                    uiDestinationInstanceForUiDestinationId=[OnDemand.destination_instance()])

    def offer(self,number,*,rating_wait=.75):
        from jellyfin_versions import version_info
        content=self.content(number,offers=False)
        item=self.items[number]
        owner=self.source.source_for(item['Id']) if hasattr(self.source,'source_for') else self.source
        section=getattr(owner,'provider_section',item.get('_server','jellyfin'))
        partner=self.torrent_playback_partner() if torrent_download(item,section) else self.partner(section)
        position=self.playback_position(item,native=True)
        now=datetime.now(timezone.utc)
        asset=self.asset(number,rating_wait=rating_wait)
        return {**{k:v for k,v in content.items() if k not in ('type','bookmarkPosition')},'type':'offer',
            'offerId':f'tivo:of.{number}','transportType':'ipVod',
            'transport':[{'type':'ipVodTransport','assetId':f'tivo:as.{number}',
                'assetForAssetId':asset,
                # Original TransportUtil.hasSavedPosition reads the first
                # IpVodTransport.savedPosition STRING, not Content's bookmark.
                **({'savedPosition':str(position)} if position else {})}],
            'assetForAssetId':asset,
            'partnerId':partner['partnerId'],'partnerInfo':partner,**version_info(item),
            # Price uses Trio's Currency scalar, not a JSON number. This
            # local library has no purchase price; price:0 caused C501 in
            # the original parser during mixMappingSearch.
            'entitlement':'free','purchasableFrom':['dvr'],
            'availableStartTime':(now-timedelta(days=1)).strftime('%Y-%m-%d %H:%M:%S'),
            'availableEndTime':(now+timedelta(days=7)).strftime('%Y-%m-%d %H:%M:%S')}

    def root_mix(self, count):
        # Central's On Demand entry and Find's Browse entry use the same
        # native categories. Catalog prefetch already runs in the background.
        return {**self.browse_root(),'partnerId':PARTNER_ID}

    def content(self, number,offers=True):
        self.ensure_item(number)
        item = self.items[number]
        episode = item['Type'] == 'Episode'
        variants=(self._episode_version_numbers(number)
                  if episode and (offers or not self._episode_rank(item)[0]) else [number])
        if episode and variants:
            number=variants[0];item=self.items[number]
        parent = self.numbers[uuid.UUID(item['SeriesId']).hex] if episode else number
        result = {'type': 'content', 'contentId': f'tivo:ct.{number}',
                  'collectionId': f'tivo:cl.{parent}', 'contentType': 'video',
                  'collectionType': 'series' if episode else 'movie',
                  'title': item.get('SeriesName', item['Name']) if episode else item['Name'],
                  'description': item.get('Overview', ''), 'isEpisode': episode,
                  **self.images(item)}
        ticks = item.get('RunTimeTicks')
        if ticks: result['duration'] = ticks // 10_000_000
        position=self.playback_position(item)
        if position is not None:result['bookmarkPosition']=position
        if item.get('ProductionYear'): result['movieYear'] = item['ProductionYear']
        if episode:
            result['episodeTitle'] = episode_title(item)
            if item.get('IndexNumber') is not None: result['episodeNum'] = [item['IndexNumber']]
            if item.get('ParentIndexNumber') is not None: result['seasonNumber'] = item['ParentIndexNumber']
            premiere = str(item.get('PremiereDate') or '')[:10]
            if len(premiere) == 10 and premiere[4] == '-' and premiere[:4].isdigit():
                result['originalAirdate'] = premiere
        if offers:
            variants=variants if episode else self.title_variants(number)
            result['hasBroadbandOffers']=bool(variants)
            result['broadbandOfferGroupForContentId']=self.offer_groups(variants)
            if getattr(self,'torrent_vod',None):result=self.torrent_vod.decorate(number,result,content=True)
        return result

    @staticmethod
    def _season_values(request):
        values = []
        for field in ('seasonNumber', 'seasonOrYear'):
            value = request.get(field)
            if value is None or value == []:
                continue
            for entry in (value if isinstance(value, (list, tuple)) else [value]):
                try:
                    values.append(int(entry))
                except (TypeError, ValueError):
                    pass
        return set(values)

    def known_episode_count(self,item):
        if item.get('_metadata_only'):return 0
        if (item.get('CanPlay') is False or item.get('PlayAccess') in ('None','Denied')
                or any(item.get(key) is True for key in ('IsMissing','IsVirtualItem','IsPlaceHolder'))):return 0
        for key in ('RecursiveItemCount','ChildCount'):
            value=item.get(key)
            if type(value) is int and value>=0:return value
        owner=self.source
        if hasattr(owner,'sources'):
            # A preview availability check must never probe remote providers.
            owner=(getattr(owner,'owner',{}).get(uuid.UUID(item['Id']).hex)
                   or dict(owner.sources).get(item.get('_server')))
            if owner is None:return None
        count=getattr(owner,'episode_count',None)
        return count(item['Id']) if count else None

    def episode_page(self,item,offset,count):
        number=self.numbers.get(uuid.UUID(item['Id']).hex)
        if number in getattr(self,'local_series',{}):
            children=self.series_episodes(item)
            return dict(Items=children[offset:offset+count],TotalRecordCount=len(children),StartIndex=offset)
        try:return self.source.library_page(offset,count,series_id=item['Id'])
        except (OSError,ValueError):
            return dict(Items=[],TotalRecordCount=max(1,self.known_episode_count(item) or 0),
                        StartIndex=offset,Pending=True)

    @staticmethod
    def _episode_key(row):
        try:return int(row.get('ParentIndexNumber')),int(row.get('IndexNumber'))
        except (TypeError,ValueError):return None

    def _prepare_episode_rows(self,item,rows):
        """Keep one playable row while retaining editions for More Options."""
        if not isinstance(getattr(self,'episode_versions',None),dict):
            self.episode_versions={}
        enriched=[{**row,'SeriesId':item['Id'],'SeriesName':item['Name']}
                  for row in rows if isinstance(row,dict)]
        versions={}
        for row in enriched:
            key=self._episode_key(row)
            if key is not None:versions.setdefault(key,[]).append(row)
        selected=self._unique_episodes(enriched)
        for row in selected:
            key=self._episode_key(row)
            if key is not None and row.get('Id'):
                self.episode_versions[str(row['Id']).casefold()]=versions.get(key,[row])
        for row in enriched:
            key=self._episode_key(row)
            if key is not None and row.get('Id'):
                self.episode_versions[str(row['Id']).casefold()]=versions.get(key,[row])
        return selected

    def _hydrate_episode_versions(self,number):
        if not isinstance(getattr(self,'episode_versions',None),dict):
            self.episode_versions={}
        self.ensure_item(number);item=self.items[number]
        identity=str(item.get('Id') or '').casefold()
        if identity in self.episode_versions or item.get('Type')!='Episode':return
        series_id=item.get('SeriesId')
        try:parent_number=self.numbers.get(uuid.UUID(str(series_id)).hex)
        except (ValueError,TypeError,AttributeError):parent_number=None
        parent=self.items.get(parent_number) if parent_number is not None else None
        if parent is None and series_id:
            try:
                parent=self.source.item(series_id)
                if parent.get('Type')=='Series':parent_number=self.remember(parent)
            except (OSError,ValueError,KeyError):parent=None
        if not parent or parent.get('Type')!='Series':return
        try:
            owner=self.source.source_for(series_id) if hasattr(self.source,'source_for') else self.source
            try:page=owner.library_page(0,200,series_id=series_id,_timeout=15)
            except TypeError:page=owner.library_page(0,200,series_id=series_id)
        except (OSError,ValueError):
            try:page=self.episode_page(parent,0,200)
            except (OSError,ValueError):return
        rows=[row for row in page.get('Items') or []
              if self._episode_key(row)==self._episode_key(item)]
        if rows:self._prepare_episode_rows(parent,rows)

    def _episode_version_numbers(self,number):
        self._hydrate_episode_versions(number);self.ensure_item(number);item=self.items[number]
        rows=self.episode_versions.get(str(item.get('Id') or '').casefold(),[item])
        playable=[row for row in rows if self._episode_rank(row)[0]]
        rows=sorted(playable or rows,key=self._episode_rank,reverse=True)
        values=[]
        for row in rows:
            value=self.remember({**row,'SeriesId':item.get('SeriesId'),'SeriesName':item.get('SeriesName')})
            if value not in values:values.append(value)
        return values or [number]

    def series_episodes(self, item):
        """All episodes of one library series, bounded, season/episode order."""
        if item.get('_metadata_only'):return EpisodeList()
        number=self.numbers.get(uuid.UUID(item['Id']).hex)
        local=getattr(self,'local_series',{}).get(number)
        if local is not None:
            children=self._prepare_episode_rows(item,local)
            children=sorted(children,key=lambda child:(int(child.get('ParentIndexNumber') or 0),
                int(child.get('IndexNumber') or 0),child.get('Id','')))
            return EpisodeList(children,total=len(children))
        episodes=[];deadline=time.monotonic()+3.2;pending=False;total=0
        while len(episodes)<2000:
            page=self.episode_page(item,len(episodes),min(200,2000-len(episodes)))
            episodes.extend(page['Items'])
            total=max(total,int(page.get('TotalRecordCount') or 0))
            pending=bool(page.get('Pending')) or len(episodes)<total
            if page.get('Pending') or len(episodes)>=total or not page['Items'] or time.monotonic()>=deadline:break
        episodes=self._prepare_episode_rows(item,episodes)
        return EpisodeList(episodes,
                           pending=pending,total=len(episodes) if not pending else max(len(episodes),total))

    @staticmethod
    def _episode_rank(row):
        """Prefer a playable edition when a provider lists one episode twice."""
        sources=row.get('MediaSources') or []
        if not isinstance(sources,list):sources=[]
        streams=[]
        for source in sources:
            if isinstance(source,dict):streams.extend(source.get('MediaStreams') or [])
        if not streams:streams=row.get('MediaStreams') or []
        video=any(isinstance(stream,dict) and stream.get('Type')=='Video' and not stream.get('IsAttachedPic')
                  for stream in streams)
        audio={str(stream.get('Codec') or '').casefold() for stream in streams
               if isinstance(stream,dict) and stream.get('Type')=='Audio'}
        # AAC/AC-3 can pass through the TiVo transport; E-AC-3 requires a
        # server audio conversion.  Both are valid, but the compatible copy
        # is preferable when the episode has multiple editions.
        compatible=bool(audio & {'aac','ac3','mp2','mp3'})
        direct=any(isinstance(source,dict) and source.get('SupportsDirectPlay') for source in sources)
        size=max((int(source.get('Size') or 0) for source in sources if isinstance(source,dict)),default=0)
        return (int(video),int(compatible),int(direct),size)

    @staticmethod
    def _unique_episodes(rows):
        """Collapse provider release editions into one row per episode.

        Jellyfin can list every release edition as a separate row.  A bookmark's
        episode guide should still contain one row per numbered episode, with
        the most playable edition retained.  Stable IDs are preferred for rows
        without season and episode numbers.
        """
        result=[];seen_ids=set();seen_numbers={}
        for row in rows:
            if not isinstance(row,dict):continue
            identity=row.get('Id')
            if identity:
                key=str(identity).casefold()
                if key in seen_ids:continue
                seen_ids.add(key)
            season=row.get('ParentIndexNumber');episode=row.get('IndexNumber')
            if season is not None and episode is not None:
                try:semantic=(int(season),int(episode))
                except (TypeError,ValueError):semantic=None
                if semantic is not None:
                    prior=seen_numbers.get(semantic)
                    if prior is not None:
                        if OnDemand._episode_rank(row)>OnDemand._episode_rank(result[prior]):result[prior]=row
                        continue
                    seen_numbers[semantic]=len(result)
            result.append(row)
        return result

    def grouped_reply(self, request, offset, count):
        """contentSearch groupBy (seasonNumber / originalAirYear).

        Encore's series screen asks for one ContentGroup per season (field
        table "count, example, levelOfDetail", like offerGroup) and then lists
        a selected season's episodes. Jellyfin seasons map to ParentIndexNumber."""
        key = (request.get('groupBy') or ['seasonNumber'])[0]
        ids = request.get('collectionId') or []
        if isinstance(ids, str): ids = [ids]
        groups={};pending=False
        for value in ids[:4]:
            parent = int(value.rsplit('.', 1)[1]); self.ensure_item(parent); item = self.items[parent]
            children = self.series_episodes(item) if item['Type'] == 'Series' else [item]
            pending|=bool(getattr(children,'pending',False))
            for child in children:
                if key == 'originalAirYear':
                    stamp = child.get('PremiereDate') or ''
                    group = int(stamp[:4]) if stamp[:4].isdigit() else int(child.get('ProductionYear') or 0)
                else:
                    group = int(child.get('ParentIndexNumber') or 0)
                groups.setdefault(group, []).append(self.remember(child) if child is not item else parent)
        order = request.get('orderBy') or []
        descending = any(str(entry).startswith('-') for entry in order[:1])
        keys = sorted(groups, reverse=descending)
        page = keys[offset:offset + count]
        result = [{'type': 'contentGroup', 'count': len(groups[k]), 'example': self.content(groups[k][0],offers=False)} for k in page]
        return {'type': 'contentGroupList', 'contentGroup': result,
                'isTop':offset==0,'isBottom':offset+len(page)>=len(keys) and not pending}

    def content_reply(self, request, offset, count):
        if request.get('groupBy') and request.get('collectionId') and not request.get('contentId'):
            return self.grouped_reply(request, offset, count)
        pending=False
        ids = request.get('contentId')
        if ids:
            if isinstance(ids, str): ids = [ids]
            numbers = [int(v.rsplit('.', 1)[1]) for v in ids]
            total = len(numbers)
        else:
            ids = request['collectionId']
            if isinstance(ids, str): ids = [ids]
            # The observed movie/series detail query names one collection.
            # Multiple explicit collections remain bounded by the request count.
            numbers = []
            total = 0
            for value in ids[:count]:
                parent = int(value.rsplit('.', 1)[1]); self.ensure_item(parent); item = self.items[parent]
                if item['Type'] == 'Series':
                    if item.get('_metadata_only'):continue
                    seasons = self._season_values(request)
                    if seasons:
                        # One season's episodes, as selected on the series screen.
                        children=self.series_episodes(item)
                        pending|=children.pending
                        chosen = [child for child in children
                                  if int(child.get('ParentIndexNumber') or 0) in seasons]
                        total += len(chosen)
                        for child in chosen[offset:offset + count - len(numbers)]:
                            numbers.append(self.remember(child))
                        if len(numbers) >= count: break
                        continue
                    page=self.episode_page(item,offset,count-len(numbers))
                    pending|=bool(page.get('Pending'))
                    total += page.get('TotalRecordCount', len(page['Items']))
                    for child in page['Items']:
                        numbers.append(self.remember({**child, 'SeriesId': item['Id'], 'SeriesName': item['Name']}))
                elif item['Type'] == 'Movie':
                    total += 1
                    if offset == 0: numbers.append(parent)
                if len(numbers) >= count: break
        # Listing a season must not provision playback/rating identities for
        # every episode. Only an explicit leaf detail/offer prepares its asset.
        explicit=request.get('contentId')
        explicit=[explicit] if isinstance(explicit,str) else explicit
        detail=(len(numbers)==1 and request.get('format')!='idSequence' and
                (explicit and len(explicit)==1 or self.items[numbers[0]].get('Type')=='Movie'))
        contents = [self.content(n,offers=bool(detail)) for n in numbers]
        # Only an explicit resolved leaf detail gets native identity prefetch.
        # Search/grid and series episode pages must not provision a catalogue.
        if len(numbers)==1 and request.get('format')!='idSequence':
            explicit=request.get('contentId')
            collections=request.get('collectionId')
            if isinstance(explicit,str):explicit=[explicit]
            if isinstance(collections,str):collections=[collections]
            movie_detail=(collections and len(collections)==1 and self.items[numbers[0]].get('Type')=='Movie')
            if explicit and len(explicit)==1 or movie_detail:
                from native_rating_client import prefetch_program
                prefetch_program(self.items[numbers[0]])
        bounds=dict(isTop=offset==0,isBottom=offset+len(numbers)>=total and not pending)
        if request.get('format') == 'idSequence':
            return dict(type='idSequence', objectIdAndType=[str((320 << 32) | n) for n in numbers],
                        resolvedObject=contents, **bounds)
        return dict(type='contentList', content=contents, **bounds)

    def reply(self, request):
        if catchup_catalog.handles(request):return catchup_catalog.reply(self,request)
        if request.get('type')=='candyBarGet':return self.discovery(request)
        if not self.handles(request):
            raise ValueError('Query does not belong to the Jellyfin On Demand provider')
        if request.get('type')=='unifiedItemSearch' and (not request.get('offset') or self.titles.active_search is None):
            # Mark the newest text before entering the catalogue lock, so a
            # superseded slow search stops waiting rather than queues every
            # letter behind the previous provider response.
            scope=('Series','Episode') if request.get('entryPoint')=='opente3CatchUpSearch' else ()
            self.titles.active_search=('search',self.search_text(request),scope,self.search_sort(request))
        if request['type'] in ('episodeGuide1InfoGet','episodeGuide1ContentSearch'):
            return self.episode_guide_reply(request)
        if request['type'] == 'uiDestinationSearch':
            return dict(type='uiDestinationList', uiDestination=[self.destination()], isTop=True, isBottom=True)
        if request['type']=='uiDestinationInstanceSearch':
            return dict(type='uiDestinationInstanceList',uiDestinationInstance=[self.destination_instance()],isTop=True,isBottom=True)
        if request['type'] == 'partnerExclusionSearch':
            return dict(type='partnerExclusionList', partnerExclusion=[], isTop=True, isBottom=True)
        if request['type'] == 'partnerInfoSearch':
            wanted=request.get('partnerId') or []
            if isinstance(wanted,str):wanted=[wanted]
            kinds=request.get('partnerType') or []
            if isinstance(kinds,str):kinds=[kinds]
            return dict(type='partnerInfoList',partnerInfo=[p for p in self.partners()
                        if (not wanted or p['partnerId'] in wanted) and (not kinds or set(kinds)&set(p['partnerType']))],isTop=True,isBottom=True)
        if (request['type']=='collectionSearch' and request.get('filterUnavailable') is False
                and any(rule.get('height')==200 for rules in request.get('imageRuleset',[])
                        for rule in rules.get('rule',[]))):
            # Encore's discovery flyout already has an authorized catalog item.
            # Its title/plot must not wait for edition search or episode offers
            # on another provider. The watch page resolves those separately.
            values=request.get('collectionId') or []
            if isinstance(values,str):values=[values]
            return {'type':'collectionList','collection':[
                self.collection(int(value.rsplit('.',1)[1]),offers=False) for value in values]}
        with self.lock:
            if request['type']=='subscribe':return self.download_subscribe(request)
            if request['type']=='subscriptionRemove':
                from jellyfin_downloads import Downloads
                values=request.get('subscriptionId') or []
                if isinstance(values,str):values=[values]
                for value in values:
                    entry=self.download_offers[int(value.rsplit('.',1)[1])]
                    identity=uuid.uuid5(uuid.NAMESPACE_URL,'opentivo:download:'+entry['section']+':'+entry['identity']).hex
                    Downloads().cancel(identity)
                return {'type':'success'}
            if request['type'].startswith('contentLocator'):
                return self.bookmark_reply(request)
            if request['type'] == 'uiElementSearch':
                from usb_update_state import gold_star
                from youtube_app import ui_reply
                from native_apps import ui_reply as native_ui_reply
                area=request.get('displayArea')
                return {'type': 'uiElementList', 'uiElement': gold_star() if area=='tivoCentralGoldStar' else ui_reply(request)+native_ui_reply(request)}
            offset = max(0, int(request.get('offset', 0)))
            count = min(200, max(1, int(request.get('count', 50))))
            if request['type'] == 'unifiedItemSearch':
                scope=('Series','Episode') if request.get('entryPoint')=='opente3CatchUpSearch' else ()
                if self.titles.active_search!=('search',self.search_text(request),scope,self.search_sort(request)):
                    return {'type':'unifiedItemList','unifiedItem':[],
                            'isTop':offset==0,'isBottom':False}
                page = self.title_page('search',offset,count,query=self.search_text(request),kinds=scope or None,search_sort=self.search_sort(request))
                numbers = [self.remember(item) for item in page['Items']]
                total = page.get('TotalRecordCount', offset + len(numbers))
                result = {'type': 'unifiedItemList',
                        # Details/episode offers are fetched when a result is
                        # opened. Expanding every series blocks typed searches
                        # past the firmware's 20-second query deadline.
                        'unifiedItem': [self.collection(n, offers=False, preview_offers=False) for n in numbers],
                        'isTop': offset == 0, 'isBottom': offset + len(numbers) >= total and not page.get('Pending')}
                return self.torrent_vod.search(request,result) if getattr(self,'torrent_vod',None) else result
            if request['type'] in ('offerSearch','assetSearch'):
                values=[]
                for field in ('assetId','offerId','contentId','collectionId'):
                    values=request.get(field,[])
                    if values:break
                if isinstance(values,str):values=[values]
                numbers=[int(value.rsplit('.',1)[1]) for value in values[:200]]
                download_requests={n for n in numbers if n in getattr(self,'download_offers',{})} if field=='offerId' else set()
                numbers=[self.download_offers[n]['number'] if n in download_requests else n for n in numbers]
                playable=[];pending=False
                for number in numbers:
                    self.ensure_item(number);item=self.items[number]
                    if item['Type']=='Series':
                        for variant in self.title_variants(number):
                            page=self.episode_page(self.items[variant],offset,count)
                            pending|=bool(page.get('Pending'))
                            playable.extend(self.remember(episode) for episode in page['Items'])
                    elif field=='contentId' and item['Type']=='Episode':playable.extend(self._episode_version_numbers(number))
                    elif field in ('contentId','collectionId'):playable.extend(self.title_variants(number))
                    elif not item.get('_metadata_only'):playable.append(number)
                playable=sorted(dict.fromkeys(playable),key=self.playback_priority)
                if request['type']=='assetSearch':return {'type':'assetList','asset':[self.asset(n) for n in playable[:count]]}
                wanted=request.get('partnerId') or []
                if isinstance(wanted,str):wanted=[wanted]
                if download_requests:
                    offers=[self.download_offer(n) for n in playable]
                else:
                    offers=[self.offer(n) for n in playable]
                    if field in ('contentId','collectionId') and all(self.items[n].get('Type')=='Movie' for n in playable):
                        offers=self.name_servers(offers,playable)
                    if field in ('contentId','collectionId') and hasattr(self.source,'client'):
                        offers.extend(self.download_offer(n) for n in playable)
                if getattr(self,'torrent_vod',None):
                    for number in numbers:offers.extend(self.torrent_vod.offers(number))
                offers=[offer for offer in offers if not wanted or offer['partnerId'] in wanted]
                return {'type':'offerList','offer':offers[offset:offset+count],
                        'isTop':offset==0,'isBottom':offset+count>=len(offers) and not pending}
            if request['type'] == 'contentSearch':
                return self.content_reply(request, offset, count)
            parents = request.get('parentMixId', [])
            if isinstance(parents, str):
                parents = [parents]
            if request['type'] == 'mixMappingSearch' and (
                    parents or request.get('parentEntryPoint') == 'browseRoot' or
                    any(self.category_object(v) for v in request.get('objectIdAndType') or []) or
                    any(v in self.category_mappings() for v in (
                        [request['mixMappingId']] if isinstance(request.get('mixMappingId'), str)
                        else request.get('mixMappingId') or []))):
                return self.category_reply(request, offset, count)
            if request['type'] == 'mixSearch':
                home_mix=HOME_ENTRY_POINTS.get(request.get('entryPoint'))
                if home_mix:
                    value=self.root_mix(count) if home_mix==ROOT_ID else self.category_mix(home_mix)
                    return {'type':'mixList','mix':[value]}
                values = request.get('mixId', [])
                if isinstance(values, str):
                    values = [values]
                if values:
                    return {'type':'mixList','mix':[self.root_mix(count) if v==ROOT_ID else
                        self.category_mix(v) if v in BROWSE_CATEGORIES else
                        self.mix(int(v.rsplit('.',1)[1])) for v in values]}
            if request['type'] == 'mixMappingSearch':
                ids = request.get('mixMappingId')
                if request.get('objectIdAndType'):
                    numbers = [self.mapping_number(v) for v in request['objectIdAndType']]
                    total = len(numbers)
                elif ids:
                    if isinstance(ids, str): ids = [ids]
                    numbers = [int(v.rsplit('.', 1)[1]) for v in ids]
                    total = len(numbers)
                else:
                    page = self.source.library_page(offset, count)
                    numbers = [self.remember(item) for item in page['Items']]
                    total = page.get('TotalRecordCount', offset + len(numbers))
                bounds = dict(isTop=offset == 0, isBottom=offset + len(numbers) >= total)
                if request.get('format') == 'idSequence':
                    return dict(type='idSequence', objectIdAndType=[str((404 << 32) | n) for n in numbers], **bounds)
                mappings = [dict(type='mixMapping', mixMappingId=f'tivo:mm.{n}',
                                 parentMixId=ROOT_ID, childMixId=f'tivo:mx.{n}',
                                 childMix=self.mix(n, details=False), collectionForCollectionId=self.collection(n, offers=False),
                                 childMixOfferSummaryForMixId=self.availability(n),
                                 displayRank=offset + i)
                            for i, n in enumerate(numbers)]
                return dict(type='mixMappingList', mixMapping=mappings, **bounds)
            if request['type'] == 'collectionSearch':
                if request.get('correlatedCollectionId'):
                    # This provider has no TiVo correlation scores. A local
                    # empty result prevents each detail page waiting 9–17 s
                    # for the unavailable original middlemind catalog.
                    return {'type': 'collectionList', 'collection': []}
                ids = request['collectionId']
                if isinstance(ids, str): ids = [ids]
                return {'type': 'collectionList', 'collection':
                        [self.collection(int(v.rsplit('.', 1)[1])) for v in ids]}
            if request.get('parentMixId') == ROOT_ID:
                return {'type':'mixList','mix':[self.category_mix(v) for v in list(BROWSE_CATEGORIES)[offset:offset+count]]}
            ids = request.get('mixId', [])
            if isinstance(ids, str): ids = [ids]
            return {'type': 'mixList', 'mix': [
                self.root_mix(count)
                if value == ROOT_ID else self.mix(int(value.rsplit('.', 1)[1])) for value in ids]}

    def bookmark_reply(self,request):
        kind=request['type'];values=request.get('contentLocatorId') or request.get('contentId') or request.get('collectionId') or []
        if isinstance(values,str):values=[values]
        numbers=[int(v.rsplit('.',1)[1]) for v in values]
        if kind=='contentLocatorStore':
            number=numbers[0];self.ensure_item(number)
            self.bookmarks[str(number)]={'collectionId':request.get('collectionId') or f'tivo:cl.{number}',
                                        'createDate':datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')}
            # The native series action creates a collection-only locator.
            # Inventing a content ID for the collection routes My Shows to
            # an episode/content page that does not exist for the series.
            if self.items[number]['Type']!='Series':
                self.bookmarks[str(number)]['contentId']=request.get('contentId') or f'tivo:ct.{number}'
        elif kind=='contentLocatorRemove':
            for number in numbers:self.bookmarks.pop(str(number),None)
        if kind!='contentLocatorSearch' and self.bookmark_path:
            pending=self.bookmark_path.with_suffix('.tmp');pending.write_text(json.dumps(self.bookmarks))
            pending.chmod(0o600);pending.replace(self.bookmark_path)
        if kind=='contentLocatorRemove':return {'type':'success'}
        rows=[]
        for key,record in self.bookmarks.items():
            number=int(key)
            if numbers and number not in numbers:continue
            self.ensure_item(number);item=self.items[number]
            if item['Type']=='Series':record.pop('contentId',None)
            row={**record,'type':'contentLocator','contentLocatorId':f'tivo:ctl.{number}',
                 'title':item['Name'],'collectionType':'series' if item['Type']=='Series' else 'movie'}
            rows.append(row)
        return rows[0] if kind=='contentLocatorStore' else {'type':'contentLocatorList','contentLocator':rows}

    def bookmark_item(self,number,body_id):
        from native_download_inventory import bookmark_projection
        self.ensure_item(number);item=self.items[number];record=self.bookmarks[str(number)]
        if item['Type']=='Series':record.pop('contentId',None)
        return bookmark_projection(number,item,record,body_id,
            collection=self.collection(number,offers=False),
            episode_count=self.known_episode_count(item) if item['Type']=='Series' else None)

    def bookmark_rows(self,body_id):
        rows=[]
        for key,record in self.bookmarks.items():
            number=int(key);self.ensure_item(number);item=self.items[number]
            if item['Type']=='Series':record.pop('contentId',None)
            rows.append(self.bookmark_item(number,body_id))
        return rows

    def episode_guide_handles(self,request):
        fields=[key for key in ('collectionId','contentId','objectIdAndType') if request.get(key)]
        if not fields:return False
        parents=set()
        for field in fields:
            values=request[field];values=values if isinstance(values,list) else [values]
            if not values or len(values)>(4 if field=='collectionId' else 200):return False
            for value in values:
                try:
                    number=int(value)&0xffffffff if field=='objectIdAndType' else int(str(value).rsplit('.',1)[1])
                    if field=='objectIdAndType' and int(value)>>32!=320:return False
                    if field!='objectIdAndType' and not self.knows(value,'tivo:cl.' if field=='collectionId' else 'tivo:ct.'):return False
                    item=self.items.get(number)
                    # Inventory resolves saved series in its worker, never here.
                    if item is None:return False
                    if field=='collectionId':
                        if item.get('Type')!='Series' or not self.episode_series(number):return False
                        parents.add(number)
                    elif item.get('Type')!='Episode':return False
                    else:
                        parent=self.numbers.get(uuid.UUID(item['SeriesId']).hex)
                        if not self.episode_series(parent) or parents and parent not in parents:return False
                except (ValueError,KeyError,TypeError,IndexError):return False
        return True

    def episode_series(self,number):
        return str(number) in self.bookmarks or number in getattr(self,'local_series',{})

    def episode_guide_availability(self,item):
        """Original guide summary from cached playable media and its real owner."""
        if item.get('Type')!='Episode' or item.get('_metadata_only'):return []
        if any(item.get(key) is True for key in ('IsPlaceHolder','IsVirtualItem','IsMissing')):return []
        if item.get('CanPlay') is False or item.get('PlayAccess') in ('None','Denied') or item.get('LocationType')=='Virtual':return []
        for media in item.get('MediaSources') or []:
            kind=str(media.get('VideoType') or '').lower()
            if kind in ('dvd','bluray') or kind=='iso' and str(media.get('IsoType') or '').lower()!='bluray':continue
            if media.get('SupportsDirectPlay') is False and media.get('SupportsTranscoding') is False:continue
            if any(stream.get('Type')=='Video' and not stream.get('IsAttachedPic') for stream in media.get('MediaStreams') or item.get('MediaStreams') or []):break
        else:return []
        # source_for() may search remote servers. Episode-list summaries only
        # use the owner stamped by the authenticated scan or its cached map.
        section=item.get('_server')
        sources=getattr(self.source,'sources',None)
        if not section:
            owner=getattr(self.source,'owner',{}).get(item['Id'])
            if owner is not None:section=getattr(owner,'provider_section',None)
            elif sources is None:section=getattr(self.source,'provider_section','jellyfin')
        if not section or sources is not None and section not in {key for key,_ in sources}:return []
        if sources is None and section!=getattr(self.source,'provider_section','jellyfin'):return []
        partner=TORRENT_PLAYBACK_PARTNER_ID if torrent_download(item,section) else self.partner_identity(section)
        return [dict(type='onDemandAvailability',brandingPartnerId=[partner],deviceType='stb')]

    def episode_guide_reply(self,request):
        """Use the original episode-guide schema for a saved available series."""
        with self.lock:
            field=next(key for key in ('objectIdAndType','contentId','collectionId') if request.get(key))
            values=request[field];values=values if isinstance(values,list) else [values]
            numbers=[];pending=False;total=0
            for value in values:
                number=int(value)&0xffffffff if field=='objectIdAndType' else int(str(value).rsplit('.',1)[1])
                self.ensure_item(number);item=self.items[number]
                if field=='collectionId':
                    children=self.series_episodes(item);pending|=children.pending
                    total+=children.total if not children.pending else max(len(children),self.known_episode_count(item) or 0)
                    numbers.extend(self.remember(child) for child in children)
                else:numbers.append(number);total+=1
            numbers=list(dict.fromkeys(numbers));seasons=self._season_values(request)
            if seasons:
                numbers=[n for n in numbers if int(self.items[n].get('ParentIndexNumber') or 0) in seasons]
                total=len(numbers)
            if request['type']=='episodeGuide1InfoGet':
                return dict(type='episodeGuide1Info',availableEpisodeCount=total,
                    availableSeasonOrYear=sorted({self.items[n]['ParentIndexNumber'] for n in numbers
                                                 if type(self.items[n].get('ParentIndexNumber')) is int}),
                    episodeGuideType='none',hasMissingSeasonOrYear=pending or any(self.items[n].get('ParentIndexNumber') is None for n in numbers))
            offset=max(0,int(request.get('offset',0)));count=min(200,max(1,int(request.get('count',100))))
            selected=numbers[offset:offset+count]
            bounds=dict(isTop=offset==0,isBottom=offset+len(selected)>=len(numbers) and not pending)
            if request.get('format')=='idSequence':
                return dict(type='idSequence',objectIdAndType=[str((320<<32)|n) for n in selected],**bounds)
            rows=[]
            for n in selected:
                item=self.items[n]
                row=dict(type='episodeGuide1Content',contentId=f'tivo:ct.{n}',
                         title=item.get('SeriesName') or item['Name'],episodeTitle=episode_title(item),myShowsItem=[],
                         onDemandAvailability=self.episode_guide_availability(item))
                if item.get('IndexNumber') is not None:row['episodeNumber']=item['IndexNumber']
                if item.get('ParentIndexNumber') is not None:row['seasonOrYear']=item['ParentIndexNumber']
                rows.append(row)
            return dict(type='episodeGuide1ContentList',episodeGuide1Content=rows,**bounds)
