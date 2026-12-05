"""Build private account-scoped Browse picks away from firmware request threads."""
from collections import Counter
import hashlib
import heapq
import json
import math
import time
import unicodedata
import uuid

REFRESH_SECONDS = 600
HISTORY_LIMIT = 80
POOL_PER_KIND = 600
PICKS_PER_KIND = 300


def normalized(value):
    return ' '.join(unicodedata.normalize('NFKC', str(value or '')).casefold().split())


def scope_key(selection):
    values = None if selection is None else sorted(str(row['Id']) for row in selection or [])
    return hashlib.sha256(json.dumps(values, separators=(',', ':')).encode()).hexdigest()


def directors(item):
    return {normalized(person.get('Name')) for person in item.get('People') or []
            if person.get('Type') == 'Director' and person.get('Name')}


def watched(item):
    data = item.get('UserData') or {}
    return data.get('Played') is True or (item.get('Type') == 'Movie' and
           type(data.get('PlayCount')) is int and data['PlayCount'] > 0)


def profile(history):
    """One vote per watched work: a long episode binge cannot drown out films."""
    genres, people = Counter(), Counter()
    seen, played = set(), set()
    for item in history[:HISTORY_LIMIT]:
        data = item.get('UserData') or {}
        if not (data.get('Played') is True or type(data.get('PlayCount')) is int and data['PlayCount'] > 0):
            continue
        identity = item.get('SeriesId') or item.get('Id')
        if item.get('Id'):
            played.add(item['Id'])
        if not identity or identity in seen:
            continue
        weight = 1 / (1 + len(seen) / 20)
        seen.add(identity)
        genres.update({normalized(value): weight for value in item.get('Genres') or [] if normalized(value)})
        people.update({value: weight for value in directors(item)})
    return {'genres': dict(genres.most_common(24)), 'directors': dict(people.most_common(24)),
            'played': sorted(played), 'samples': len(seen)}


def affinity(item, taste):
    genres = {normalized(value) for value in item.get('Genres') or [] if normalized(value)}
    preferences = taste.get('genres') or {}
    maximum = max(preferences.values(), default=0)
    genre = (sum(preferences.get(value, 0) for value in genres) / (maximum * max(1, len(genres)))) if maximum else 0
    preferences = taste.get('directors') or {}
    maximum = max(preferences.values(), default=0)
    director = max((preferences.get(value, 0) / maximum for value in directors(item)), default=0) if maximum else 0
    return 2.5 * genre + 1.5 * director


def critic(item):
    value = item.get('CriticRating')
    return float(value) / 10 if type(value) in (int, float) and math.isfinite(value) and 0 <= value <= 100 else -1


def rank(items, taste):
    """Scan the complete permitted index, retaining bounded candidate heaps."""
    from jellyfin_browse import available, score
    pools = {'Movie': [], 'Series': []}
    played = set(taste.get('played') or [])
    for item in items:
        if not available(item) or watched(item) or item.get('Id') in played:
            continue
        rating = score(item)
        relevance = affinity(item, taste)
        priority = (rating if rating is not None else -100) + relevance
        key = (priority, critic(item), str(item['Id']))
        entry = key, item, relevance
        pool = pools[item['Type']]
        if len(pool) < POOL_PER_KIND:
            heapq.heappush(pool, entry)
        elif key > pool[0][0]:
            heapq.heapreplace(pool, entry)
    result = []
    for pool in pools.values():
        candidates = list(pool)
        counts = Counter()
        for _ in range(min(PICKS_PER_KIND, len(candidates))):
            def adjusted(entry):
                key, item, _ = entry
                genres = {normalized(value) for value in item.get('Genres') or [] if normalized(value)}
                # Diversity applies only to an actual personal profile. Keep
                # rating-only ordering exact when this user has no history.
                penalty = (min(1.5, .22 * max((counts[g] for g in genres), default=0))
                           if taste.get('samples') else 0)
                return key[0] - penalty, key[1], key[2]
            selected = max(candidates, key=adjusted)
            priority = adjusted(selected)[0]
            _, item, relevance = selected
            result.append((item['Id'], priority, relevance))
            counts.update({normalized(value) for value in item.get('Genres') or [] if normalized(value)})
            candidates.remove(selected)
    return result


def refresh(source, cache, stop, force=False):
    """One bounded authenticated history read; no network on a Browse request."""
    if stop.is_set() or cache.selection is False:
        return False
    scope = scope_key(cache.selection)
    state = cache.browse_snapshot()
    if not force and state and state.get('scope') == scope and time.time() - state.get('updated', 0) < REFRESH_SECONDS:
        return False
    client = getattr(source, 'client', None)
    if client is None:
        return False
    response = client.get('Items', userId=client.user_id, recursive='true',
                          includeItemTypes='Movie,Episode', isPlayed='true',
                          sortBy='DatePlayed', sortOrder='Descending', startIndex=0,
                          limit=HISTORY_LIMIT, fields='Genres,People,ProviderIds,ParentId',
                          enableUserData='true', enableTotalRecordCount='false', _timeout=5)
    if not isinstance(response, dict) or not isinstance(response.get('Items'), list):
        raise ValueError('Watch history response is incomplete')
    history = []
    for item in response['Items'][:HISTORY_LIMIT]:
        if not isinstance(item, dict):
            continue
        item=dict(item)
        try:
            for key in ('Id','SeriesId'):
                if item.get(key):item[key]=uuid.UUID(str(item[key])).hex
        except ValueError:continue
        identity = item.get('SeriesId') or item.get('Id')
        if not identity:
            continue
        if cache.selection is not None and not cache.library_for(identity):
            continue
        # Episode genres/directors can be absent; use the permitted indexed
        # series metadata, never a title guess or another provider's history.
        parent = cache.item_metadata(identity) or {}
        history.append({**parent, **item,
                        'Genres': item.get('Genres') or parent.get('Genres') or [],
                        'People': item.get('People') or parent.get('People') or []})
    taste = profile(history)
    picks = rank(cache.browse_items(), taste)
    if stop.is_set() or scope_key(cache.selection) != scope:
        return False
    cache.publish_browse(scope, taste, picks)
    return True
