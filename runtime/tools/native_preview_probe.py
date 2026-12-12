"""Exact-series cached facts only: no provider connection or credential output.

Usage: python3 native_preview_probe.py --modules /candidate/tools
       --data /installation/data --native-id <saved-folder-number> [--config <ini>]
Only currently configured account paths and the exact saved identity are read.
"""
import argparse,ast,hashlib,json,os,sqlite3,sys,time,uuid
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

def read_json(path,limit):
    if path.is_symlink() or path.stat().st_size>limit:raise ValueError('Invalid private metadata')
    return json.loads(path.read_text())

def locate(data,number,config=None):
    """Compute LibraryCache.path for current credentials without creating it.

    Jellyfin's client constructor may request Users/Me. The literal configured
    user/credential identity suffices for account_key and performs no request.
    """
    from debian_config import read_settings,jellyfin_servers
    from jellyfin_library_cache import account_key
    if type(number) is not int or not 0x20000000<=number<0x40000000:return dict(reason='not_saved_vod_identity')
    bookmarks=read_json(data/'jellyfin/watchlist.json',512*1024)
    record=bookmarks.get(str(number))
    if not isinstance(record,dict) or record.get('collectionId')!=f'tivo:cl.{number}':return dict(reason='not_saved')
    identities=read_json(data/'jellyfin/on-demand-identities.json',4*1024*1024)
    series=uuid.UUID(identities[str(number)]).hex
    section=record.get('_server');stamp=bool(section)
    metadata=data/'jellyfin/metadata-search-items.json'
    if not section and metadata.is_file() and not metadata.is_symlink() and metadata.stat().st_size<=4*1024*1024:
        cached=read_json(metadata,4*1024*1024).get(series,{})
        if isinstance(cached,dict):section=cached.get('_server');stamp=bool(section)
    settings=read_settings(config)
    servers=jellyfin_servers(settings)
    if len(servers)>32:return dict(reason='configured_accounts_exceed_bound')
    if section and section not in {server['section'] for server in servers}:return dict(reason='saved_owner_not_configured')
    root=Path(os.environ.get('OPENTE3_LIBRARY_CACHE') or data/'jellyfin/library-cache')
    candidates=[];missing_user=0
    for server in servers:
        if section and server['section']!=section:continue
        if server['type']!='jellyfin' or not server.get('user_id'):missing_user+=1;continue
        client=SimpleNamespace(url=server['url'].rstrip('/'),user_id=server['user_id'],
            # credential_identity extracts Token at header start or after a
            # comma, as in app_identity.authorization. No Client prefix is
            # needed for this non-network identity-only object.
            authorization='Token="'+server['token']+'"')
        path=root/account_key(client)/'library.sqlite3'
        if path.is_symlink() or path.parent.is_symlink() or not path.is_file():continue
        with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True,timeout=1)) as db:
            present=db.execute("SELECT 1 FROM items WHERE id=? AND kind='Series'",(series,)).fetchone()
        if present:candidates.append((path,server['section']))
    if len(candidates)!=1:return dict(reason='owner_ambiguous' if candidates else 'current_account_series_not_cached',owner_candidates=len(candidates),saved_server_stamp=stamp,unusable_accounts=missing_user)
    database,section=candidates[0]
    return dict(reason='located',database=database,series=series,section=section,saved_server_stamp=stamp)

def report(database,series,section,modules):
    sys.path.insert(0,str(modules))
    from native_preview_counts import available_episodes,episode_media_state
    # Load just the original pure availability predicate, not provider setup.
    tree=ast.parse((modules/'jellyfin_ondemand.py').read_text())
    catalog=next(node for node in tree.body if isinstance(node,ast.ClassDef) and node.name=='OnDemand')
    catalog.body=[node for node in catalog.body if isinstance(node,ast.FunctionDef) and node.name=='episode_guide_availability']
    context={'TORRENT_PLAYBACK_PARTNER_ID':'probe','torrent_download':lambda item,section:False}
    exec(compile(ast.fix_missing_locations(ast.Module(body=[catalog],type_ignores=[])),'pure-availability-predicate','exec'),context)
    demand=context['OnDemand'].__new__(context['OnDemand'])
    demand.source=SimpleNamespace(provider_section=section);demand.partner_identity=lambda section:'probe'
    with closing(sqlite3.connect(database.resolve().as_uri()+'?mode=ro',uri=True,timeout=1)) as db:
        parent=db.execute("SELECT body FROM items WHERE id=? AND kind='Series'",(series,)).fetchone()
        raw=db.execute("SELECT body FROM items WHERE kind='Episode' AND parent=? LIMIT 2001",(series,)).fetchall()
        scopes=db.execute('SELECT complete,finished FROM scans WHERE scope=? OR scope LIKE ?',('Episode:'+series,'%:Episode:'+series)).fetchall()
    item=json.loads(parent[0]) if parent else dict(Id=series,Type='Series')
    item['_server']=section
    rows=[dict(json.loads(body),_server=section) for (body,) in raw]
    class Rows(list):pass
    listing=Rows(rows);listing.pending=not scopes or any(not complete or time.time()-finished>=300 for complete,finished in scopes)
    listing.total=len(rows)
    demand.series_episodes=lambda item:listing
    states={key:sum(episode_media_state(row)==key for row in rows) for key in ('ready','blocked','unknown')}
    return dict(helper_sha256=hashlib.sha256((modules/'native_preview_counts.py').read_bytes()).hexdigest(),
        parent_found=bool(parent),series_type=item.get('Type'),series_can_play=item.get('CanPlay'),
        series_play_access=item.get('PlayAccess'),series_metadata_only=bool(item.get('_metadata_only')),
        metadata_recursive_count=item.get('RecursiveItemCount'),cached_rows=len(rows),bounded=len(rows)<=2000,
        complete_fresh_episode_scope=not listing.pending,scope_count=len(scopes),media_states=states,
        media_sources_absent=sum(not row.get('MediaSources') for row in rows),
        video_streams_absent=sum(not any(stream.get('Type')=='Video' and not stream.get('IsAttachedPic')
            for media in row.get('MediaSources') or [] for stream in media.get('MediaStreams') or row.get('MediaStreams') or []) for row in rows),
        original_availability_predicate_accepted=sum(bool(demand.episode_guide_availability(row)) for row in rows),
        verified_complete_count=available_episodes(demand,item),
        note='Cached DTO facts only. Metadata recursive count is not a playability count; live owner-map state is not inspected.')

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--modules',required=True,type=Path);parser.add_argument('--data',required=True,type=Path)
    parser.add_argument('--native-id',required=True,type=int);parser.add_argument('--config',type=Path)
    args=parser.parse_args()
    try:
        sys.path.insert(0,str(args.modules));location=locate(args.data,args.native_id,args.config)
        if location['reason']=='located':
            result=report(location['database'],location['series'],location['section'],args.modules)
            result.update(owner_location='exact_current_account_cache',saved_server_stamp=location['saved_server_stamp'])
        else:result=location
        print(json.dumps(result,sort_keys=True))
    except (OSError,ValueError,KeyError,TypeError,sqlite3.Error):
        raise SystemExit('Exact-series cached availability probe failed; no provider request was made.')
