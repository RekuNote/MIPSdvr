"""User-visible library choices, fetched without walking the whole server."""
import json
import threading
import time
import uuid
from jellyfin_library_cache import cache_root,account_key,share_cache_ownership

_lock=threading.Lock()
_jobs={}


class Libraries:
    def __init__(self,client,section):
        self.client,self.section=client,section
        self.path=cache_root()/account_key(client)/'libraries.json'
        share_cache_ownership(self.path)

    def read(self):
        try:
            value=json.loads(self.path.read_text())
            return value['libraries']
        except (OSError,ValueError,KeyError):return None

    def selected(self):
        from debian_config import read_settings
        config=read_settings()
        raw=config.get(self.section,'library_ids',fallback=None)
        rows=self.read()
        if rows is None:return None
        if raw is None:
            return [r for r in rows if r.get('CollectionType') in ('movies','tvshows')]
        try:selected={uuid.UUID(i).hex for i in json.loads(raw)}
        except (ValueError,TypeError):selected=set()
        return [r for r in rows if r['Id'] in selected]

    def refresh(self,force=False):
        with _lock:
            job=_jobs.get(str(self.path))
            if job and job[0].is_alive():return
            if not force and self.path.exists() and time.time()-self.path.stat().st_mtime<6*3600:return
            if not force and job and time.time()-job[1]<60:return
            def fetch():
                try:
                    rows=[]
                    for offset in range(0,1000,100):
                        page=self.client.get('Items',userId=self.client.user_id,recursive='false',
                                             startIndex=offset,limit=100,enableTotalRecordCount='false',_timeout=60)
                        chunk=page.get('Items') or []
                        rows.extend(dict(Id=uuid.UUID(i['Id']).hex,Name=i.get('Name') or 'Unnamed library',
                                         CollectionType=i.get('CollectionType')) for i in chunk
                                    if i.get('Type') in ('CollectionFolder','UserView','Folder'))
                        if len(chunk)<100:break
                    self.path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
                    share_cache_ownership(self.path.parent)
                    pending=self.path.with_suffix('.'+uuid.uuid4().hex+'.tmp')
                    pending.write_text(json.dumps({'libraries':rows,'updated':time.time()}))
                    pending.chmod(0o600);share_cache_ownership(pending);pending.replace(self.path)
                except (OSError,ValueError):
                    pass  # Keep the last successful, account-scoped list.
            worker=threading.Thread(target=fetch,daemon=True,name='Jellyfin library list')
            _jobs[str(self.path)]=worker,time.time();worker.start()


def relevant(rows,kinds):
    result=[]
    for row in rows:
        collection=row.get('CollectionType')
        if collection=='movies' and not set(kinds)&{'Movie','Episode'}:continue
        if collection=='tvshows' and not set(kinds)&{'Series','Episode'}:continue
        if collection in ('music','books','playlists','boxsets','photos'):continue
        result.append(row)
    return result
