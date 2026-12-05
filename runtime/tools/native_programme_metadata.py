"""Retain provider-supplied broadcast facts for original native recordings.

Match the configured account, exact channel, programme title and airing time.
This private cache contains no credentials and never writes the firmware DBs.
"""
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sqlite3
import unicodedata


def title_key(value):
    value=re.sub(r'^Manual:\s*','',str(value),flags=re.I)
    return re.sub(r'[^\w]+',' ',unicodedata.normalize('NFKC',value).casefold()).strip()


def stamp(value):
    try:
        parsed=datetime.fromisoformat(str(value).replace('Z','+00:00'))
        return int(parsed.replace(tzinfo=parsed.tzinfo or timezone.utc).timestamp())
    except (ValueError,TypeError,OverflowError):return None


def path(root):
    if root is None:
        from setup_linux_translation import data_root
        root=data_root()
    return Path(root)/'jellyfin/native-programme-metadata.sqlite'


def fields(item):
    from myshows_metadata import TV,MPAA
    result={};rating=str(item.get('OfficialRating') or '').upper().strip()
    if rating in TV:result['tvRating']=TV[rating]
    elif rating in MPAA:result['mpaaRating']=MPAA[rating]
    for source,target in (('ParentIndexNumber','seasonNumber'),('IndexNumber','episodeNum')):
        value=item.get(source)
        if type(value) is int and 0<=value<=9999:result[target]=[value] if target=='episodeNum' else value
    if isinstance(item.get('EpisodeTitle'),str) and item['EpisodeTitle'].strip():
        result['episodeTitle']=item['EpisodeTitle'][:1000]
    genres=item.get('Genres') or []
    genres=list(dict.fromkeys(value.strip() for value in genres
        if isinstance(value,str) and value.strip() and '\n' not in value and '\r' not in value))[:12]
    if genres:result['_genres']=genres
    if type(item.get('IsHD')) is bool:result['hdtv']=item['IsHD']
    return result


def remember(items,client,root=None):
    from jellyfin_library_cache import account_key,share_cache_ownership
    rows=[];account=account_key(client)
    for item in items:
        facts=fields(item);begin=stamp(item.get('StartDate'));end=stamp(item.get('EndDate'))
        channel=str(item.get('ChannelId') or '').replace('-','').lower()
        identity=str(item.get('Id') or '').replace('-','').lower()
        title=title_key(item.get('SeriesName') or item.get('Name') or '')
        if (not facts or not title or begin is None or end is None or end<=begin
                or not re.fullmatch('[0-9a-f]{32}',channel) or not re.fullmatch('[0-9a-f]{32}',identity)):continue
        rows.append((account,identity,channel,begin,end,title,json.dumps(facts)))
    if not rows:return
    database=path(root)
    try:
        database.parent.mkdir(parents=True,exist_ok=True)
        with sqlite3.connect(database,timeout=.2) as connection:
            connection.execute('CREATE TABLE IF NOT EXISTS fact(account TEXT, id TEXT, channel TEXT, begin INTEGER, end INTEGER, title TEXT, metadata TEXT, PRIMARY KEY(account,id))')
            connection.execute('CREATE INDEX IF NOT EXISTS airing ON fact(account,channel,begin,end)')
            connection.executemany('INSERT OR REPLACE INTO fact VALUES(?,?,?,?,?,?,?)',rows)
            connection.execute('DELETE FROM fact WHERE rowid IN (SELECT rowid FROM fact ORDER BY end DESC LIMIT -1 OFFSET 20000)')
        database.chmod(0o600)
        share_cache_ownership(database)
    except (OSError,sqlite3.Error):pass


def lookup(recording,channel,client,root=None):
    from jellyfin_library_cache import account_key
    database=path(root)
    if not database.is_file():return {}
    point=next((value for key in ('scheduledStartTime','requestedStartTime','startTime','actualStartTime')
                if (value:=stamp(recording.get(key))) is not None),None)
    if point is None:return {}
    title=title_key(recording.get('collectionTitle') or recording.get('title') or '')
    try:
        with sqlite3.connect(database.as_uri()+'?mode=ro',uri=True,timeout=.1) as connection:
            rows=connection.execute('SELECT metadata FROM fact WHERE account=? AND channel=? AND begin<=? AND end>? AND title=? LIMIT 2',
                (account_key(client),str(channel).replace('-','').lower(),point,point,title)).fetchall()
        # Conflicting/overlapping guide airings cannot establish an episode.
        return json.loads(rows[0][0]) if len(rows)==1 else {}
    except (OSError,sqlite3.Error,ValueError):return {}
