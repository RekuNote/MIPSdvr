"""Fill missing broadcast/DVR metadata only through verified Jellyfin identities.

Title searches produce candidates, never proof. Shared external IDs (with no
conflicts), or an explicit Jellyfin series relationship, establish the match.
Work runs outside the firmware's menu-response thread.
"""
from concurrent.futures import ThreadPoolExecutor, TimeoutError
import threading
import time

_pool = ThreadPoolExecutor(max_workers=3, thread_name_prefix='Verified metadata')
_jobs = {}
_lock = threading.Lock()
_providers = {'imdb', 'tmdb', 'tvdb'}


def identifiers(item):
    return {str(k).casefold():str(v).strip().casefold() for k,v in (item.get('ProviderIds') or {}).items()
            if str(k).casefold() in _providers and v}


def same_identity(item, candidate):
    left, right = identifiers(item), identifiers(candidate)
    common = left.keys() & right.keys()
    if not common or any(left[k] != right[k] for k in common):
        return False
    if item.get('ProductionYear') and candidate.get('ProductionYear') and item['ProductionYear'] != candidate['ProductionYear']:
        return False
    kind = item.get('Type')
    if kind in ('Movie','Episode','Series'):
        return candidate.get('Type') == kind
    if item.get('IsMovie'):
        return candidate.get('Type') == 'Movie'
    if item.get('IsSeries'):
        return candidate.get('Type') in ('Episode','Series')
    return False


def resolve(source, item):
    series = None
    if item.get('SeriesId') and item.get('SeriesName'):
        try:
            candidate = source.item(item['SeriesId'])
        except (OSError, ValueError, KeyError):
            candidate = {}
        if candidate.get('Type') == 'Series' and (candidate.get('Name') or '').strip().casefold() == item['SeriesName'].strip().casefold():
            series = candidate
    match = None
    if identifiers(item):
        page = source.client.get('Items', userId=source.client.user_id, recursive='true',
            searchTerm=item.get('SeriesName') or item.get('Name') or '',
            includeItemTypes='Movie,Series,Episode', limit=50,
            fields='ProviderIds,Overview,Genres,People,Studios')
        candidates = [c for c in page.get('Items') or [] if same_identity(item,c) and c.get('Id') != item.get('Id')]
        # Editions may share the same work identity. Conflicting external IDs
        # between candidates are not resolved by picking the first result.
        if candidates and all(same_identity(candidates[0],c) for c in candidates):
            match = candidates[0]
    data = match or series
    if not data:
        # Recordings can have a trusted provider identity without a matching
        # library file. Ask Jellyfin's configured free metadata providers,
        # and accept a year only when those identities agree exactly.
        kind = item.get('Type')
        if kind in ('Movie', 'Series') and identifiers(item) and not item.get('ProductionYear'):
            try:
                rows = source.client.post('Items/RemoteSearch/' + kind,
                    {'SearchInfo': {'Name': item.get('Name') or '', 'ProviderIds': item['ProviderIds']},
                     'IncludeDisabledProviders': False})
                candidates = [{**row, 'Type': kind} for row in rows[:20]
                              if same_identity(item, {**row, 'Type': kind})]
                years = {row['ProductionYear'] for row in candidates if row.get('ProductionYear')}
                if len(years) == 1:
                    return {'ProductionYear': years.pop()}
            except (OSError, ValueError, KeyError, AttributeError):
                pass
        return {}
    result = {'_verified_art_item':data}
    for field in ('Genres','OfficialRating','CommunityRating','People','Studios'):
        if data.get(field):result[field] = data[field]
    # A series overview is not an episode synopsis. Episode-specific fields
    # are filled only when the episode's own external identity matched.
    if match:
        for field in ('Overview','ProductionYear','PremiereDate','IndexNumber','ParentIndexNumber'):
            if match.get(field) is not None:result[field] = match[field]
    return result


def enrich(source, item, wait=0):
    if item.get('_metadata_only') or not (identifiers(item) or (item.get('SeriesId') and item.get('SeriesName'))):
        return item
    client = source.client
    key = (client.url, client.user_id, item['Id'], tuple(sorted(identifiers(item).items())), item.get('SeriesId'))
    with _lock:
        now = time.monotonic()
        cached = _jobs.get(key)
        if cached is None or (now-cached[0]>600 and cached[1].done()):
            # Do not queue an entire multi-day EPG. A later refresh can retry.
            if sum(not job[1].done() for job in _jobs.values()) >= 24:
                return item
            cached = now, _pool.submit(resolve,source,dict(item))
            _jobs[key] = cached
        for old in list(_jobs):
            if len(_jobs)<=256:break
            if _jobs[old][1].done() and old!=key:_jobs.pop(old)
    try:
        metadata = cached[1].result(timeout=wait)
    except (TimeoutError, OSError, ValueError, KeyError):
        return item
    result = dict(item)
    for field,value in metadata.items():
        if field.startswith('_') or result.get(field) in (None,'',[]):
            result[field] = value
    return result
