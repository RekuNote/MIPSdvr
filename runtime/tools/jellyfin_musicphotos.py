"""Central > Music & Photos from Jellyfin, in the firmware's own DLNA screens.

The firmware lists home media servers from knownHostItemSearch
(serviceRegex _tivo-DLNA._tcp) and browses one with mixMappingSearch
(parentMixId = the host's uniqueName, then a child mix id). Each child mix
carries its DLNA description in noteContainer.dlnaObjectForMix (trio
dlnaObject: objectClass audio/container/image..., childCount, creator,
thumbnailImageUrl, resource[accessURI, mimeType, size, duration, width,
height, protocolInfo]).

Per Jellyfin server two hosts are published: "Music on <server>" and
"Photos on <server>" (the firmware's "Media Player " prefix is blanked in
tools/central_menu_resources.py). Files are served by MIPSdvr's local media
server (jellyfin_artwork.Artwork.register_media), never with Jellyfin tokens.
"""
import uuid,time

HOST_TYPE = 1462            # trio type number of knownHostItem
KINDS = ('music', 'photos')


def _rank(key):
    return {'music': 1, 'photos': 2}[key]


class MusicPhotos:
    def __init__(self, source, artwork, index=0):
        self.source = source
        self.client = source.client
        self.artwork = artwork
        self.index = index          # server number (multiple Jellyfin servers)
        self._info = None
        self._dlna=(0,False)

    # ---- identity -------------------------------------------------------
    def info(self):
        if self._info is None:
            self._info = self.client.get('System/Info/Public')
        return self._info

    def server_uuid(self):
        return str(uuid.UUID(self.info()['Id']))

    def root(self, kind):
        return f'uuid:{self.server_uuid()}::{kind}'

    def object_id(self, kind):
        return str((HOST_TYPE << 32) | (self.index * 16 + _rank(kind)))

    def owns(self, mix_id):
        return isinstance(mix_id, str) and mix_id.startswith(f'uuid:{self.server_uuid()}::')

    # ---- known hosts ----------------------------------------------------
    def has_dlna(self):
        if time.monotonic()-self._dlna[0]<60:return self._dlna[1]
        from urllib.request import Request,urlopen
        from urllib.parse import quote
        available=False
        try:
            identity=quote(str(self.info()['Id']),safe='')
            request=Request(self.client.url+'/dlna/'+identity+'/description.xml',
                            headers={'Authorization':self.client.authorization})
            with urlopen(request,timeout=3) as response:
                data=response.read(65536)
            available=b'MediaServer' in data and b'device' in data
        except (OSError,ValueError,KeyError):pass
        self._dlna=(time.monotonic(),available)
        return available

    def hosts(self):
        if not self.has_dlna():return []
        from urllib.parse import urlparse
        info = self.info()
        url = urlparse(self.client.url)
        # The server name set in TiVo Settings (default "Jellyfin"); PCs
        # sharing folders through MIPSdvr Desktop are listed separately.
        name = getattr(self.source, 'provider_name', '') or 'Jellyfin'
        result = []
        for kind, label in (('music', 'Music on '), ('photos', 'Photos on ')):
            result.append({'type': 'knownHostItem', 'friendlyName': label + name,
                           'networkAddress': url.hostname, 'uniqueName': self.root(kind),
                           'platformName': 'Jellyfin', 'softwareVersion': info.get('Version', ''),
                           'objectIdAndType': self.object_id(kind),
                           'service': [{'type': 'knownHostService', 'name': '_tivo-DLNA._tcp',
                                        'port': url.port or 8096, 'protocol': 'http',
                                        'property': [{'type': 'keyValue', 'key': 'path',
                                                      'value': f"/dlna/{info['Id']}/description.xml"}]}]})
        return result

    # ---- browsing -------------------------------------------------------
    def _items(self, offset, count, **params):
        page = self.client.get('Items', userId=self.client.user_id, startIndex=offset, limit=count,
                               enableTotalRecordCount='true', fields='ChildCount,DateCreated,Width,Height',
                               **params)
        return page.get('Items') or [], int(page.get('TotalRecordCount') or 0)

    def _views(self, collection):
        views = self.client.get(f'Users/{self.client.user_id}/Views').get('Items') or []
        return [v for v in views if v.get('CollectionType') == collection]

    def _container(self, kind, key, title, count=None, image=None):
        dlna = {'type': 'dlnaObject', 'objectClass': 'container'}
        if count is not None:
            dlna['childCount'] = int(count)
        if image:
            dlna['thumbnailImageUrl'] = image
        return {'type': 'mix', 'mixType': 'dlna', 'mixId': f'{self.root(kind)}::{key}', 'title': title,
                'leaf': False, 'root': False, 'screenType': 'twoColumnList',
                'noteContainer': {'type': 'mixNoteContainer', 'dlnaObjectForMix': dlna}}

    def _art(self, item):
        try:
            return self.artwork.register({'Id': item['Id']}) if (item.get('ImageTags') or {}).get('Primary') else None
        except (KeyError, ValueError):
            return None

    def _track(self, item):
        url = self.artwork.register_media('music', item['Id'])
        seconds = int(item.get('RunTimeTicks') or 0) // 10_000_000
        dlna = {'type': 'dlnaObject', 'objectClass': 'audio',
                'creator': ', '.join(item.get('Artists') or []) or item.get('AlbumArtist', ''),
                'description': item.get('Album', ''),
                'resource': [{'type': 'dlnaResource', 'accessURI': url, 'mimeType': 'audio/mpeg',
                              'protocolInfo': 'http-get:*:audio/mpeg:*', 'duration': seconds}]}
        art = self._art(item) or (self.artwork.register({'Id': item['AlbumId']})
                                  if item.get('AlbumId') and item.get('AlbumPrimaryImageTag') else None)
        if art:
            dlna['thumbnailImageUrl'] = art
        return {'type': 'mix', 'mixType': 'dlna', 'mixId': f"{self.root('music')}::track:{item['Id']}",
                'title': item.get('Name', ''), 'leaf': True, 'root': False, 'leafObjectType': 'dlnaObject',
                'noteContainer': {'type': 'mixNoteContainer', 'dlnaObjectForMix': dlna}}

    def _photo(self, item):
        url = self.artwork.register_media('photo', item['Id'])
        dlna = {'type': 'dlnaObject', 'objectClass': 'image',
                'resource': [{'type': 'dlnaResource', 'accessURI': url, 'mimeType': 'image/jpeg',
                              'protocolInfo': 'http-get:*:image/jpeg:*',
                              'width': int(item.get('Width') or 1280), 'height': int(item.get('Height') or 720)}]}
        art = self._art(item)
        if art:
            dlna['thumbnailImageUrl'] = art
            dlna['previewImageUrl'] = url
        return {'type': 'mix', 'mixType': 'dlna', 'mixId': f"{self.root('photos')}::photo:{item['Id']}",
                'title': item.get('Name', ''), 'leaf': True, 'root': False, 'leafObjectType': 'dlnaObject',
                'noteContainer': {'type': 'mixNoteContainer', 'dlnaObjectForMix': dlna}}

    def children(self, mix_id, offset, count):
        """[(child mix)], total for one level of Music or Photos."""
        rest = mix_id[len(f'uuid:{self.server_uuid()}::'):]
        kind, _, key = rest.partition('::')
        if kind == 'music':
            if not key:
                tops = [self._container('music', 'albums', 'Albums'),
                        self._container('music', 'artists', 'Artists'),
                        self._container('music', 'songs', 'All Songs')]
                return tops[offset:offset + count], len(tops)
            if key == 'albums':
                items, total = self._items(offset, count, recursive='true', includeItemTypes='MusicAlbum',
                                           sortBy='SortName')
                return [self._container('music', f"album:{i['Id']}", i['Name'], i.get('ChildCount'),
                                        self._art(i)) for i in items], total
            if key == 'artists':
                page = self.client.get('Artists/AlbumArtists', userId=self.client.user_id, startIndex=offset,
                                       limit=count, enableTotalRecordCount='true')
                items = page.get('Items') or []
                return [self._container('music', f"artist:{i['Id']}", i['Name'], None, self._art(i))
                        for i in items], int(page.get('TotalRecordCount') or 0)
            if key.startswith('artist:'):
                items, total = self._items(offset, count, recursive='true', includeItemTypes='MusicAlbum',
                                           albumArtistIds=key[7:], sortBy='ProductionYear,SortName')
                return [self._container('music', f"album:{i['Id']}", i['Name'], i.get('ChildCount'),
                                        self._art(i)) for i in items], total
            if key.startswith('album:'):
                items, total = self._items(offset, count, parentId=key[6:], includeItemTypes='Audio',
                                           sortBy='ParentIndexNumber,IndexNumber,SortName')
                return [self._track(i) for i in items], total
            if key == 'songs':
                items, total = self._items(offset, count, recursive='true', includeItemTypes='Audio',
                                           sortBy='SortName')
                return [self._track(i) for i in items], total
        if kind == 'photos':
            if not key:
                views = self._views('photos')
                if len(views) == 1:
                    key = 'folder:' + views[0]['Id']
                else:
                    tops = [self._container('photos', f"folder:{v['Id']}", v['Name']) for v in views]
                    return tops[offset:offset + count], len(tops)
            if key.startswith('folder:'):
                items, total = self._items(offset, count, parentId=key[7:],
                                           includeItemTypes='Folder,PhotoAlbum,Photo', sortBy='IsFolder,SortName',
                                           sortOrder='Descending,Ascending')
                return [self._photo(i) if i.get('Type') == 'Photo'
                        else self._container('photos', f"folder:{i['Id']}", i['Name'], i.get('ChildCount'),
                                             self._art(i)) for i in items], total
        return [], 0

    def describe(self, mix_id):
        """One mix by id (mixSearch)."""
        rest = mix_id[len(f'uuid:{self.server_uuid()}::'):]
        kind, _, key = rest.partition('::')
        name = getattr(self.source, 'provider_name', '') or 'Jellyfin'
        if not key:
            mix = self._container(kind, '', ('Music on ' if kind == 'music' else 'Photos on ') + name)
            mix['mixId'] = self.root(kind)
            return mix
        fixed = {'albums': 'Albums', 'artists': 'Artists', 'songs': 'All Songs'}
        if key in fixed:
            return self._container(kind, key, fixed[key])
        prefix, _, item_id = key.partition(':')
        item = self.client.get(f'Users/{self.client.user_id}/Items/{item_id}')
        if prefix == 'track':
            return self._track(item)
        if prefix == 'photo':
            return self._photo(item)
        return self._container(kind, key, item.get('Name', ''), item.get('ChildCount'), self._art(item))

    def mapping_reply(self, mix_id, offset, count):
        children, total = self.children(mix_id, offset, count)
        mappings = [{'type': 'mixMapping', 'mixMappingId': child['mixId'] + '::map',
                     'parentMixId': mix_id, 'childMixId': child['mixId'], 'childMix': child,
                     'displayRank': offset + rank} for rank, child in enumerate(children)]
        return {'type': 'mixMappingList', 'mixMapping': mappings, 'isTop': offset == 0,
                'isBottom': offset + len(children) >= total}
