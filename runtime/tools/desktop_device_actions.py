"""Typed Desktop commands executed by the runtime-owned live Mind adapter.

The caller supplies an opaque media UUID and current provider section only.
Native navigation is constructed here, never accepted from the LAN or host.
"""
import threading
import json
import re
import uuid
from datetime import datetime,timezone
from urllib.parse import urlsplit

ACTIONS={'inspect','play','download','watchlist-add','watchlist-remove','wishlist'}

def recording_in_progress(item,now=None):
    # The firmware refuses to play an in-progress recording as a completed
    # clip ("NOT playing IN-PROGRESS content") and retries playback requests.
    # A recording whose scheduled end is still ahead is treated as in progress.
    end=item.get('EndDate')
    if not end:return False
    try:
        when=datetime.fromisoformat(str(end).replace('Z','+00:00'))
        if when.tzinfo is None:when=when.replace(tzinfo=timezone.utc)
    except ValueError:return False  # unknown dates never block playback
    return when>(now or datetime.now(timezone.utc))
PLAYABLE={'Movie','Episode','Video','Recording'}


class DeviceActions:
    def __init__(self,current_adapter,*,downloads_factory=None,play_verified=False,wishlist_verified=False):
        self.current_adapter=current_adapter;self.downloads_factory=downloads_factory
        self.play_verified=play_verified;self.wishlist_verified=wishlist_verified
        self.slots=threading.BoundedSemaphore(2)

    def _downloads(self,source=None):
        if self.downloads_factory:return self.downloads_factory(source)
        from jellyfin_downloads import Downloads
        return Downloads(source)

    @staticmethod
    def request(value):
        if not isinstance(value,dict) or set(value)-{'action','identity','section','metadata'}:
            raise ValueError('Unsupported device action')
        if value.get('action') not in ACTIONS:raise ValueError('Unsupported device action')
        if not isinstance(value.get('identity'),str) or not isinstance(value.get('section'),str):
            raise ValueError('Choose an item from the current device inventory')
        identity=uuid.UUID(value['identity']).hex
        section=value['section']
        if not section or len(section)>64:raise ValueError('Choose a configured provider')
        metadata=None
        if 'metadata' in value:
            if value['action'] not in ('inspect','watchlist-add','watchlist-remove','wishlist'):
                raise PermissionError('Metadata titles do not provide a playable file')
            metadata=DeviceActions.metadata(value['metadata'],identity)
        return value['action'],identity,section,metadata

    @staticmethod
    def metadata(value,identity):
        allowed={'Name','Type','ProductionYear','ProviderIds','Overview','PremiereDate','ImageUrl'}
        if not isinstance(value,dict) or set(value)-allowed:raise ValueError('Unsupported title metadata')
        if value.get('Type') not in ('Movie','Series'):raise ValueError('Unsupported metadata title type')
        for key,limit in (('Name',300),('Overview',4000),('PremiereDate',64),('ImageUrl',2048)):
            text=value.get(key,'')
            if not isinstance(text,str) or len(text)>limit or any(ord(c)<32 and not (key=='Overview' and c in '\n\t') for c in text):
                raise ValueError('Invalid title text')
        if not value.get('Name','').strip():raise ValueError('A title name is required')
        if 'ProductionYear' in value and (type(value['ProductionYear']) is not int or not 1000<=value['ProductionYear']<=2999):
            raise ValueError('Invalid title year')
        image=value.get('ImageUrl')
        if image:
            parsed=urlsplit(image);parsed.port
            if parsed.scheme!='https' or not parsed.hostname or parsed.username is not None or parsed.password is not None or parsed.fragment:
                raise ValueError('Invalid title image URL')
        ids=value.get('ProviderIds')
        if not isinstance(ids,dict) or not 1<=len(ids)<=3:raise ValueError('Invalid metadata provider IDs')
        seen=set()
        for key,entry in ids.items():
            if not isinstance(key,str) or key.casefold() not in ('imdb','tmdb','tvdb') or key.casefold() in seen:
                raise ValueError('Invalid metadata provider ID')
            if not isinstance(entry,str) or not re.fullmatch(r'tt[0-9]{4,12}' if key.casefold()=='imdb' else r'[1-9][0-9]{0,11}',entry,re.I):
                raise ValueError('Invalid metadata provider ID')
            seen.add(key.casefold())
        from jellyfin_titles import provider_ids
        expected=uuid.uuid5(uuid.NAMESPACE_URL,'opentivo:metadata:'+value['Type']+':'+json.dumps(provider_ids(value),sort_keys=True)).hex
        if expected!=identity:raise ValueError('The metadata title identity does not match')
        return {**value,'Id':identity,'_metadata_only':True}

    def _resolve(self,adapter,identity,section,metadata=None):
        source=adapter.source
        owner=next((candidate for key,candidate in getattr(source,'sources',
                    [(getattr(source,'provider_section','jellyfin'),source)]) if key==section),None)
        downloads=self._downloads(source);local=downloads.item(identity)
        if local:
            if local.get('_server')!=section:raise PermissionError('The item belongs to another provider')
            if owner is None:
                from types import SimpleNamespace
                owner=SimpleNamespace(client=None,provider_section=section)
            return local,owner,downloads,True
        if section.startswith('pc:'):
            if metadata is not None:raise PermissionError('Choose an actual PC media file')
            from desktop_library_downloads import PCDownloads
            downloads=PCDownloads(identity);owner=downloads.source
            if owner.provider_section!=section:raise PermissionError('The item belongs to another PC')
            return owner.item(identity),owner,downloads,False
        if owner is None:raise PermissionError('This provider is no longer configured')
        if metadata is not None:return {**metadata,'_server':section},owner,downloads,False
        catalog=adapter.on_demand
        with catalog.lock:
            cached=next((dict(item) for item in catalog.items.values()
                         if uuid.UUID(item['Id']).hex==identity and item.get('_server',section)==section),None)
            if cached is None:
                cached=getattr(getattr(catalog,'titles',None),'remote',{}).get(identity)
        if cached and cached.get('_metadata_only'):
            return {**cached,'_server':section},owner,downloads,False
        # Resolve through the exact account selected by the device's current
        # provider list, never whichever provider first recognizes a UUID.
        item=owner.item(identity)
        if uuid.UUID(item['Id']).hex!=identity:raise ValueError('The item identity changed')
        item={**item,'_server':section}
        # The authenticated local owner supplies the exact managed file.
        # Retain its completion provenance when registering native Resume and
        # Info metadata; an ordinary library file keeps its existing route.
        from torrent_media import owned
        candidate={**item,'_torrent_download':True}
        if owned(candidate):item=candidate
        return item,owner,downloads,False

    def prepare(self,request):
        if not self.slots.acquire(blocking=False):raise BlockingIOError('Device actions are busy')
        try:return self._prepare(request)
        finally:self.slots.release()

    def _prepare(self,request):
        action,identity,section,metadata=self.request(request)
        adapter=self.current_adapter()
        if adapter is None:raise ValueError('The native media service is not ready')
        item,owner,downloads,local=self._resolve(adapter,identity,section,metadata)
        if self.current_adapter() is not adapter:raise ValueError('The device inventory changed; refresh it')
        kind=item.get('Type');metadata_only=bool(item.get('_metadata_only'))
        # Original CreateWishListSearchRequest accepts titleKeyword strings.
        # Use the series title for an episode; callers cannot supply a URI or
        # arbitrary criteria, and this opens the firmware's confirmation flow.
        wishlist_title=re.sub(r'[\x00-\x1f\x7f]',' ',str(
            (item.get('SeriesName') if kind=='Episode' else '') or item.get('Name') or '')).strip()[:300]
        if action=='play' and kind=='Recording' and recording_in_progress(item):
            raise ValueError('This recording is still in progress. Play it from My Shows on the TV.')
        playable=kind in PLAYABLE and not metadata_only
        policy={}
        if playable and not local:
            policy=owner.client.get('Users/'+owner.client.user_id,_timeout=5).get('Policy') or {}
        enabled=not policy.get('IsDisabled')
        capabilities=dict(play=self.play_verified and playable and enabled and policy.get('EnableMediaPlayback',True),
                          download=not local and not metadata_only and kind in ('Movie','Episode') and enabled and policy.get('EnableContentDownloading') is not False,
                          watchlist=not local and not section.startswith('pc:') and kind in ('Movie','Series','Episode'),
                          wishlist=self.wishlist_verified and kind in ('Movie','Series','Episode','Recording') and bool(wishlist_title),
                          stream=playable and enabled and policy.get('EnableMediaPlayback',True),
                          transfer=playable and enabled and (local or policy.get('EnableContentDownloading') is not False))
        catalog=adapter.on_demand
        with catalog.lock:
            number=catalog.numbers.get(uuid.UUID(item.get('_downloaded_from') or identity).hex)
            watchlisted=number is not None and str(number) in catalog.bookmarks
        download_id=identity if local else uuid.uuid5(uuid.NAMESPACE_URL,'opentivo:download:'+section+':'+identity).hex
        row=downloads.read(download_id) or {}
        completed=bool(local or downloads.file(download_id))
        if completed or row.get('state') in ('queued','started','downloading'):capabilities['download']=False
        result=dict(capabilities=capabilities,watchlisted=watchlisted,
                    download=dict(state=row.get('state') or 'none',bytes=max(0,int(row.get('bytes') or 0)),
                                  completed=completed))
        if metadata_only:
            images=catalog.images(item)
            parsed=urlsplit(images.get('imageUrl') or '')
            if (parsed.scheme=='http' and parsed.hostname=='10.0.2.2' and parsed.port==11405 and
                    parsed.username is None and parsed.password is None and re.fullmatch(r'/art/[0-9a-f]{16,64}\.jpg',parsed.path)):
                result['art_path']=parsed.path
        if action=='inspect':return result
        if action=='wishlist':
            if not capabilities['wishlist']:raise ValueError('This item has no verified native WishList action')
            return {**result,'accepted':True,'_native_request':dict(type='uiNavigate',
                uri='x-tivo:classicui:wishlist',parameters={'titleKeyword':wishlist_title})}
        if action=='download':
            if not capabilities['download']:raise PermissionError('This item cannot be downloaded')
            row=downloads.queue(item)
            return {**result,'accepted':True,'download':dict(state=row['state'],bytes=max(0,int(row.get('bytes') or 0)),completed=bool(downloads.file(row['id'])))}
        if action in ('watchlist-add','watchlist-remove'):
            if not capabilities['watchlist']:raise ValueError('This item cannot be added to the Watchlist')
            with catalog.lock:
                if metadata is not None and action=='watchlist-add':catalog.titles._save_remote([item])
                number=catalog.remember(item)
                catalog.bookmark_reply(dict(type='contentLocatorStore' if action=='watchlist-add' else 'contentLocatorRemove',
                    contentId=f'tivo:ct.{number}',collectionId=f'tivo:cl.{number}'))
            return {**result,'accepted':True,'watchlisted':action=='watchlist-add'}
        if action=='play':
            if not capabilities['play']:raise PermissionError('Native playback has not been verified for this device')
            # This registers a transient playback lookup/map, not a new My
            # Shows inventory row. inventory() still reads only recordings
            # and completed local downloads from their existing sources.
            with adapter.lock:number=adapter.remember(item)
            return {**result,'accepted':True,'_native_request':dict(type='uiNavigate',
                uri='x-tivo:classicui:playback',parameters={'recordingId':f'tivo:rc.{number}'})}
        raise ValueError('Unsupported device action')
