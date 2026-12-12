"""Local managed-media provenance shared by native recording adapters."""
from pathlib import PurePosixPath

ROOTS = tuple(map(PurePosixPath, (
    '/var/lib/opentivo-torrents/media/movies',
    '/var/lib/opentivo-torrents/media/shows',
)))


def managed_path(item, *, exclusive=False):
    paths = [item.get('Path')]
    paths.extend(media.get('Path') for media in item.get('MediaSources') or [] if isinstance(media, dict))
    paths = [PurePosixPath(str(value)) for value in paths if value]
    matches = [bool('..' not in path.parts and any(path.is_relative_to(root) and path != root
                    for root in ROOTS)) for path in paths]
    return bool(matches) and (all(matches) if exclusive else any(matches))


def owned(item):
    """A verified completion owns only its local playable media, never a library."""
    return (item.get('_torrent_download') is True and item.get('_server') == 'jellyfin.local'
            and item.get('Type') in ('Movie', 'Episode') and not item.get('_metadata_only')
            and item.get('CanPlay') is not False and item.get('PlayAccess') not in ('None', 'Denied')
            and not any(item.get(key) for key in ('IsMissing', 'IsVirtualItem', 'IsPlaceHolder'))
            and managed_path(item, exclusive=True))


def local_owner(source):
    choices = [provider for section, provider in getattr(source, 'sources',
               [(getattr(source, 'provider_section', None), source)]) if section == 'jellyfin.local']
    return choices[0] if len(choices) == 1 else None
