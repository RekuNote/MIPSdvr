"""Paired Desktop view of the DVR's optional torrent services.

Only catalog identities cross the API. Engine keys, indexer links and filesystem
paths stay on the DVR; finished playback uses the existing account-scoped media.
"""
import hashlib
import json
import re
import threading
from types import SimpleNamespace
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

KEY = re.compile(r'(?:radarr|sonarr):[1-9][0-9]{0,14}')
JOB = re.compile(r'[0-9a-fA-F]{40}')
FIELDS = ('key', 'type', 'title', 'year', 'overview', 'genres', 'minutes', 'rating',
          'score', 'imdb', 'id', 'name', 'quality', 'size', 'seeders', 'leechers',
          'indexer', 'season', 'episode', 'percent', 'rate', 'eta', 'peers', 'state',
          'message', 'added', 'episodes', 'names')
IMAGE_HOSTS = frozenset(('image.tmdb.org', 'artworks.thetvdb.com', 'thetvdb.com',
                         'www.thetvdb.com', 'images.thetvdb.com'))


def image_url(value):
    try:
        parsed = urlsplit(str(value or ''))
        return (parsed.scheme == 'https' and parsed.hostname in IMAGE_HOSTS and
                parsed.port in (None, 443) and not parsed.username and not parsed.password)
    except ValueError:
        return False


class ImagesOnly(HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, url):
        if not image_url(url):
            raise ValueError('Artwork is not available')
        return super().redirect_request(request, response, code, message, headers, url)


class Torrents:
    def __init__(self, media, client=None):
        if client is None:
            from torrents import request
            client = request
        self.media, self.call = media, client
        self.images = {}
        self.lock = threading.Lock()

    @staticmethod
    def key(value):
        if not isinstance(value, str) or not KEY.fullmatch(value):
            raise ValueError('Choose a title from the list')
        return value

    def row(self, value):
        if not isinstance(value, dict):
            raise ValueError('Invalid torrent entry')
        key = self.key(value.get('key'))
        result = {name: value[name] for name in FIELDS if name in value}
        poster = value.get('poster')
        if image_url(poster):
            with self.lock:
                self.images[key] = poster
                while len(self.images) > 1024:
                    self.images.pop(next(iter(self.images)))
            result['art_url'] = '/v1/torrents/art?key=' + quote(key, safe='')
        else:
            result['art_url'] = ''
        return result

    @staticmethod
    def selection(row):
        return hashlib.sha256(json.dumps([row.get('name'), row.get('size'), row.get('indexer')],
                                        separators=(',', ':')).encode()).hexdigest()

    def get(self, action, query='', key=''):
        if action == 'status':
            value = self.call('status', timeout=10)
            return {name: value.get(name) for name in ('ready', 'enabled', 'busy', 'phase', 'message')}
        if action == 'indexers':
            values = self.call('indexers', configured=True)
            return {'items': [{name: row.get(name) for name in ('id', 'name')}
                              for row in values if isinstance(row, dict)]}
        if action == 'search':
            if not isinstance(query, str) or not 1 <= len(query.strip()) <= 200:
                raise ValueError('Enter a search')
            return {'items': [self.row(row) for row in self.call('search', query=query.strip())]}
        if action == 'releases':
            value = self.call('releases', key=self.key(key))
            result = self.row(value)
            result['versions'] = [{name: row[name] for name in FIELDS if name in row}
                                  for row in value.get('versions', [])[:60]]
            for source, target in zip(value.get('versions', []), result['versions']):
                target['selection'] = self.selection(source)
            return result
        if action in ('progress', 'finished'):
            return {'items': [self.row(row) for row in self.call(action)]}
        if action == 'files':
            return self.files(self.key(key))
        raise ValueError('Unknown torrent action')

    def post(self, action, values):
        if not isinstance(values, dict):
            raise ValueError('Choose an action')
        if action == 'download':
            if (set(values) != {'key', 'id', 'selection'} or type(values['id']) is not int or not 0 <= values['id'] < 60 or
                    not isinstance(values['selection'], str) or not re.fullmatch('[0-9a-f]{64}', values['selection'])):
                raise ValueError('Choose a release')
            result = self.call(action, key=self.key(values['key']), id=values['id'], expected=values['selection'])
        elif action in ('pause', 'resume', 'cancel'):
            if set(values) != {'id'} or not isinstance(values['id'], str) or not JOB.fullmatch(values['id']):
                raise ValueError('Choose a download')
            result = self.call(action, id=values['id'])
        elif action == 'remove':
            if set(values) != {'key'}:
                raise ValueError('Choose a finished title')
            result = self.call(action, key=self.key(values['key']))
        else:
            raise ValueError('Unknown torrent action')
        return {'ok': bool(isinstance(result, dict) and result.get('ok'))}

    def files(self, key):
        # Re-resolve against the local account, never an arbitrary path or a
        # similarly named title from another configured Jellyfin server.
        row = next((row for row in self.call('finished') if row.get('key') == key), None)
        if row is None:
            raise KeyError('The download is no longer available')
        from jellyfin_torrents import Torrents as NativeTorrents
        source = self.media.source()
        item = NativeTorrents(SimpleNamespace(source=source)).local_item(row)
        if item is None:
            return {'items': [], 'message': 'The local library is still importing this download. Refresh shortly.'}
        items = [item]
        if item.get('Type') == 'Series':
            owner = next((value for name, value in getattr(source, 'sources', []) if name == 'jellyfin.local'), None)
            owner = owner or (source if getattr(source, 'provider_section', None) == 'jellyfin.local' else None)
            if owner is None:
                raise PermissionError('The local provider is unavailable')
            from jellyfin_source import LIBRARY_FIELDS
            items = []
            for offset in range(0, 1000, 200):
                page = owner.client.get('Items', userId=owner.client.user_id, parentId=item['Id'],
                    recursive='true', includeItemTypes='Episode', fields=LIBRARY_FIELDS,
                    startIndex=offset, limit=200, sortBy='ParentIndexNumber,IndexNumber', sortOrder='Ascending')
                part = page.get('Items') or []
                items.extend(part)
                if len(part) < 200 or len(items) >= page.get('TotalRecordCount', len(items)):
                    break
        result = []
        for item in items:
            if (item.get('Type') not in ('Movie', 'Episode') or item.get('_metadata_only') or
                    item.get('CanPlay') is False or item.get('PlayAccess') in ('None', 'Denied')):
                continue
            value = self.media.remember(dict(item, _server='jellyfin.local', _torrent_download=True), source_context=source)
            value['provider'] = 'From Downloads'
            result.append(value)
        return {'items': result}

    def art(self, key):
        key = self.key(key)
        with self.lock:
            url = self.images.get(key)
        if not url or not image_url(url):
            raise KeyError('Artwork is not available')
        with build_opener(ProxyHandler({}), ImagesOnly()).open(Request(url), timeout=15) as response:
            body = response.read((4 << 20) + 1)
            kind = response.headers.get_content_type()
        if not body or len(body) > 4 << 20 or kind not in ('image/jpeg', 'image/png', 'image/webp'):
            raise ValueError('Artwork is not available')
        return body, kind
