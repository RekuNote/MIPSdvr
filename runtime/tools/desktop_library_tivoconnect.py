"""TiVoConnect (calypso) shares for registered MIPSdvr Desktop PCs.

The original firmware lists PC video shares in My Shows > Devices and browses
them with its classic "Now Playing" remote list, using the TiVoConnect HTTP
protocol (the protocol TiVo Desktop and pyTivo serve). The firmware learns
about this server from a connected beacon held by tools/pc_share_beacon.py.

Each registered PC with Movies or TV Shows libraries is one share, named after
the PC. Containers are opaque ids from the PC registry; no Windows paths or PC
credentials ever appear. Media is served from the existing private PC proxy.
"""
import time
from html import escape
from urllib.parse import quote

ROOT_TITLE = 'OpenTiVo'
VIDEO_KINDS = ('movies', 'shows')
FOLDER_TYPES = ('Folder', 'Series', 'Season')
VIDEO_TYPES = ('Movie', 'Episode')
TRANSFER_TYPE = 'video/x-tivo-mpeg-ts'
MAX_PAGE = 50
MAX_RECURSE = 2000


def uuid_of(identity):
    h = identity.lower()
    return f'{h[0:8]}-{h[8:12]}-{h[12:16]}-{h[16:20]}-{h[20:32]}'


def x(value):
    return escape(str(value), quote=False)


def container_url(path):
    return '/TiVoConnect?Command=QueryContainer&amp;Container=' + quote(path, safe='')


class Shares:
    def __init__(self, registry, rooms=None):
        self.registry = registry
        self.rooms = rooms

    def waiting(self):
        """Other MIPSdvr boxes that have not allowed this one yet."""
        if self.rooms is None:
            return {}
        ready = {pc['id'] for pc in self.pcs()}
        return {key: row for key, row in self.rooms.known().items() if key not in ready}

    # ---- data -----------------------------------------------------------
    def pcs(self):
        result = []
        for pc in self.registry.devices()['items']:
            if any(kind in pc.get('capabilities', ()) for kind in VIDEO_KINDS):
                result.append(pc)
        return result

    def libraries(self, pc):
        return [lib for lib in self.registry.libraries(pc)['items'] if lib['kind'] in VIDEO_KINDS]

    def children(self, pc, library, parent):
        items, offset = [], 0
        while len(items) < MAX_RECURSE:
            page = self.registry.items(pc, library, parent, offset, 200)
            items += page['items']
            offset += len(page['items'])
            if not page['items'] or offset >= page['total']:
                break
        return items

    def entries(self, path, recurse):
        """(title, [entry]) for a container path: '', '<pc>', '<pc>/<lib>' or
        '<pc>/<lib>/<folder>'. Entries are ('folder', title, path, count) or
        ('video', item)."""
        parts = [p for p in path.strip('/').split('/') if p]
        if not parts:
            return ROOT_TITLE, ([('share', pc['name'], pc['id'], None) for pc in self.pcs()] +
                                [('share', row['name'], key, None) for key, row in self.waiting().items()])
        pc = parts[0]
        if pc in self.waiting():
            # Opening the box asks it; its owner answers on that TiVo Central.
            name, rows = self.rooms.details(pc)
            return name, [('folder', row, f'{pc}/{number}', None) for number, row in enumerate(rows)]
        name = next((p['name'] for p in self.pcs() if p['id'] == pc), None)
        if name is None:
            raise KeyError('Unknown PC share')
        if len(parts) == 1:
            libraries = self.libraries(pc)
            if recurse:
                videos = []
                for lib in libraries:
                    videos += self.flatten(pc, lib['id'], '')
                return name, videos
            return name, [('folder', lib['name'], f"{pc}/{lib['id']}", lib.get('item_count')) for lib in libraries]
        library, parent = parts[1], (parts[2] if len(parts) > 2 else '')
        if recurse:
            return name, self.flatten(pc, library, parent)
        out = []
        for item in self.children(pc, library, parent):
            if item['type'] in FOLDER_TYPES:
                out.append(('folder', item['title'], f"{pc}/{library}/{item['id']}", None))
            elif item['type'] in VIDEO_TYPES:
                out.append(('video', item))
        title = next((lib['name'] for lib in self.libraries(pc) if lib['id'] == library), name) if not parent else name
        return title, out

    def flatten(self, pc, library, parent, depth=0):
        out = []
        for item in self.children(pc, library, parent):
            if len(out) >= MAX_RECURSE:
                break
            if item['type'] in FOLDER_TYPES and depth < 4:
                out += self.flatten(pc, library, item['id'], depth + 1)
            elif item['type'] in VIDEO_TYPES:
                out.append(('video', item))
        return out

    # ---- XML ------------------------------------------------------------
    def video_xml(self, item):
        title = item.get('series_title') if item['type'] == 'Episode' and item.get('series_title') else item['title']
        episode = item['title'] if item['type'] == 'Episode' and item['title'] != title else ''
        captured = self.capture(item)
        details = [f'<Title>{x(title)}</Title>', f'<ContentType>video/x-tivo-mpeg</ContentType>',
                   f'<SourceFormat>video/x-tivo-mpeg</SourceFormat>',
                   f"<SourceSize>{int(item.get('size_bytes') or 0)}</SourceSize>",
                   f"<Duration>{int(item.get('duration_seconds') or 0) * 1000}</Duration>",
                   f'<CaptureDate>0x{captured:X}</CaptureDate>']
        if item.get('description'):
            details.append(f"<Description>{x(item['description'])}</Description>")
        if episode:
            details.append(f'<EpisodeTitle>{x(episode)}</EpisodeTitle>')
        if item.get('year'):
            details.append(f"<MovieYear>{int(item['year'])}</MovieYear>")
        key = item['native_id']
        return ('<Item><Details>' + ''.join(details) + '</Details><Links>'
                f'<Content><Url>/TiVoConnect/OpenTiVo/{key}.ts</Url><ContentType>video/x-tivo-mpeg</ContentType>'
                '<AcceptsParams>No</AcceptsParams></Content>'
                # Shown as "kept until you delete it" (not "deleted within 24 hours").
                '<CustomIcon><Url>urn:tivo:image:save-until-i-delete-recording</Url><ContentType>image/*</ContentType>'
                '<AcceptsParams>No</AcceptsParams></CustomIcon>'
                f'<TiVoVideoDetails><Url>/TiVoConnect?Command=TVBusQuery&amp;Item={key}</Url>'
                '<ContentType>text/xml</ContentType><AcceptsParams>No</AcceptsParams></TiVoVideoDetails>'
                '</Links></Item>')

    @staticmethod
    def capture(item):
        try:
            stamp = time.mktime(time.strptime(str(item.get('modified_at', ''))[:19], '%Y-%m-%dT%H:%M:%S'))
        except (ValueError, OverflowError):
            stamp = time.time()
        return int(stamp)

    def folder_xml(self, kind, title, path, count):
        content = 'x-tivo-container/tivo-videos' if kind == 'share' else 'x-tivo-container/folder'
        extra = f'<Uuid>{uuid_of(path)}</Uuid>' if kind == 'share' else ''
        total = f'<TotalItems>{int(count)}</TotalItems>' if count is not None else ''
        return (f'<Item><Details><Title>{x(title)}</Title><ContentType>{content}</ContentType>'
                f'<SourceFormat>x-tivo-container/folder</SourceFormat>{total}{extra}</Details>'
                f'<Links><Content><Url>{container_url(path)}</Url><ContentType>{content}</ContentType>'
                '</Content></Links></Item>')

    def query_container(self, query):
        path = query.get('Container', ['/'])[0]
        recurse = query.get('Recurse', ['No'])[0].lower() == 'yes'
        title, entries = self.entries(path, recurse)
        if path.strip('/') == '':
            kind = 'x-tivo-container/tivo-server'
        else:
            kind = 'x-tivo-container/tivo-videos' if path.count('/') == 0 else 'x-tivo-container/folder'
        if query.get('SortOrder', [''])[0].lstrip('!').lower() == 'capturedate':
            entries.sort(key=lambda e: self.capture(e[1]) if e[0] == 'video' else 0,
                         reverse=query['SortOrder'][0].startswith('!'))
        else:
            entries.sort(key=lambda e: (e[0] == 'video', (e[1]['title'] if e[0] == 'video' else e[1]).lower()))
        start = 0
        anchor = query.get('AnchorItem', [''])[0]
        if anchor:
            for index, entry in enumerate(entries):
                url = (f"/TiVoConnect/OpenTiVo/{entry[1]['native_id']}.ts" if entry[0] == 'video'
                       else container_url(entry[2]).replace('&amp;', '&'))
                if url == anchor:
                    start = index + 1
                    break
        try:
            start = max(0, start + int(query.get('AnchorOffset', ['0'])[0]))
            count = int(query.get('ItemCount', [str(MAX_PAGE)])[0])
        except ValueError:
            count = MAX_PAGE
        if count < 0:
            start, count = max(0, start + count), -count
        page = entries[start:start + min(MAX_PAGE, count)]
        body = ''.join(self.video_xml(e[1]) if e[0] == 'video' else self.folder_xml(*e) for e in page)
        return ('<?xml version="1.0" encoding="utf-8"?>\n<TiVoContainer xmlns="http://www.tivo.com/developer/calypso-protocol-1.6/">'
                f'<Details><Title>{x(title)}</Title><ContentType>{kind}</ContentType>'
                f'<SourceFormat>x-tivo-container/folder</SourceFormat><TotalItems>{len(entries)}</TotalItems></Details>'
                f'<ItemStart>{start}</ItemStart><ItemCount>{len(page)}</ItemCount>{body}</TiVoContainer>')

    @staticmethod
    def query_formats():
        return ('<?xml version="1.0" encoding="utf-8"?>\n<TiVoFormats>'
                f'<Format><ContentType>{TRANSFER_TYPE}</ContentType><Description/></Format>'
                '<Format><ContentType>video/x-tivo-mpeg</ContentType><Description/></Format></TiVoFormats>')

    def tvbus(self, key):
        _, item = self.registry.resolve(key)
        title = item.get('series_title') or item['title'] if item['type'] == 'Episode' else item['title']
        seconds = int(item.get('duration_seconds') or 0)
        duration = f'PT{seconds // 3600}H{seconds // 60 % 60}M{seconds % 60}S'
        episodic = 'true' if item['type'] == 'Episode' else 'false'
        episode = x(item['title']) if item['type'] == 'Episode' and item['title'] != title else ''
        return ('<?xml version="1.0" encoding="utf-8"?>\n'
                '<TvBusMarshalledStruct:TvBusEnvelope xmlns:xs="http://www.w3.org/2001/XMLSchema-instance" '
                'xmlns:TvBusMarshalledStruct="http://tivo.com/developer/xml/idl/TvBusMarshalledStruct" '
                'xmlns:TvPgdRecording="http://tivo.com/developer/xml/idl/TvPgdRecording" '
                'xmlns:TvDbShowType="http://tivo.com/developer/xml/idl/TvDbShowType" '
                'xs:type="TvPgdRecording:TvPgdRecording">'
                f'<recordedDuration>{duration}</recordedDuration><vActualShowing><element>'
                f'<duration>{duration}</duration><program>'
                f"<description>{x(item.get('description', ''))}</description>"
                f'<episodeTitle>{episode}</episodeTitle><isEpisode>{episodic}</isEpisode>'
                f'<series><isEpisodic>{episodic}</isEpisodic><seriesTitle>{x(title)}</seriesTitle></series>'
                f"<showType value=\"{'5' if episodic == 'true' else '8'}\">{'SERIES' if episodic == 'true' else 'MOVIE'}</showType>"
                f'<title>{x(title)}</title>'
                + (f"<movieYear>{int(item['year'])}</movieYear>" if item.get('year') else '') +
                '</program></element></vActualShowing></TvBusMarshalledStruct:TvBusEnvelope>')
