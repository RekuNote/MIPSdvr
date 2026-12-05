"""My Shows presentation preferences; never alter source identity/metadata."""
import re
from setup_linux_translation import data_root

SUFFIX = re.compile(r'^(?P<title>.+?)\s+\((?P<year>[12]\d{3})\)\s*$')


def preference_path():
    return data_root() / 'jellyfin/myshows-release-year'


def ensure_preference():
    path = preference_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open('x', encoding='ascii') as output:
            output.write('0\n')
        path.chmod(0o600)
    except FileExistsError:
        pass
    return path


def show_year():
    try:
        return preference_path().read_text(encoding='ascii').strip() == '1'
    except OSError:
        return False


def title_year(item, series_title=False, enabled=None):
    title = (item.get('SeriesName') if series_title else None) or item.get('Name') or 'Recording'
    match = SUFFIX.match(title)
    year = match['year'] if match else item.get('ProductionYear')
    if match:
        title = match['title']
    try:
        year = int(year)
        if not 1000 <= year <= 2999:
            year = None
    except (TypeError, ValueError):
        year = None
    if not (show_year() if enabled is None else enabled):
        return title, None
    # The original movie formatter appends movieYear itself. Series do not.
    if item.get('Type') == 'Movie':
        return title, year
    return (f'{title} ({year})' if year else title), None


def recording_item(item, source=None):
    # PC metadata was matched through its own device scope; completed copies
    # carry that metadata offline. Never probe another server for their IDs.
    if item.get('_pc_device') or item.get('_local_download'):return item
    if show_year() and not item.get('ProductionYear') and source:
        enrich = getattr(source, 'enrich_metadata', None)
        if enrich:
            try:
                return enrich(item, wait=0)
            except (OSError, ValueError):
                pass
    return item


def bookmark_row(row):
    result = dict(row)
    result['title'], year = title_year({'Name': row.get('title'),
        'Type': 'Movie' if row.get('collectionType') == 'movie' else 'Series',
        'ProductionYear': row.get('movieYear')})
    result.pop('movieYear', None)
    if year:
        result['movieYear'] = year
    return result
