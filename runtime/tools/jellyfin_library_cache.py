"""Private, account-scoped metadata index. No media files or credentials.

Readers use the last good snapshot while a separate service scans Jellyfin.
A scan publishes each page but only removes old titles after its final page.
The saved generation/cursor survives power loss and TiVo runtime restarts.
"""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import tempfile
import time
import unicodedata
import uuid


def legacy_account_key(client):
    """Previous cache identity, for the currently installed header only."""
    parts = (client.url.rstrip('/'), client.user_id, client.authorization)
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()


def account_key(client):
    # A client-version or DVR-name change does not change this account.
    # Include its credential identity without storing the credential itself.
    from media_server_http import credential_identity
    parts=(client.url.rstrip('/'),client.user_id,credential_identity(client))
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()


def _cache_owner_uid():
    if not hasattr(os,'geteuid'):return None
    if os.geteuid()!=0:return os.geteuid()
    from linux_host import runtime_account
    return runtime_account().pw_uid


def migrate_legacy_cache(client,root=None,legacy_key=None):
    """Snapshot the current-header legacy cache before replacing version.json.

    An explicit legacy_key is only for a locally verified account/address move;
    neither this helper nor the constructor discovers or guesses other accounts.
    """
    return migrate_cache_identity(legacy_key or legacy_account_key(client),account_key(client),root)


def migrate_cache_identity(source_key,target_key,root=None):
    """Publish a private consistent snapshot, preserving active legacy readers.

    Callers must verify account/server continuity before supplying an explicit
    source key. The old cache stays in place; no unknown directory is merged,
    overwritten, renamed, or deleted. No server access occurs.
    """
    root=Path(root) if root is not None else cache_root()
    if not all(isinstance(key,str) and re.fullmatch('[0-9a-f]{64}',key) for key in (source_key,target_key)):return False
    if source_key==target_key:return False
    old,new=root/source_key,root/target_key
    pending=None
    try:
        if root.is_symlink() or root.resolve()!=root.absolute():return False
        expected_uid=_cache_owner_uid()
        original=old.lstat()
        if not stat.S_ISDIR(original.st_mode) or old.is_symlink():return False
        if expected_uid is not None and (original.st_uid!=expected_uid or original.st_mode&0o077):return False
        try:new.lstat();return False
        except FileNotFoundError:pass
        # A cache contains SQLite state and image/JSON files, never links,
        # devices or another owner's files. Keep the work bounded.
        count=0;artwork=[]
        for directory,subdirs,files in os.walk(old,followlinks=False):
            for name in subdirs+files:
                path=Path(directory)/name;value=path.lstat();count+=1
                if count>50000 or stat.S_ISLNK(value.st_mode):return False
                if not stat.S_ISDIR(value.st_mode) and (not stat.S_ISREG(value.st_mode) or value.st_nlink!=1):return False
                if expected_uid is not None and (value.st_uid!=expected_uid or value.st_mode&0o077):return False
                if path.parent==old/'artwork' and re.fullmatch('[0-9a-f]{64}\\.jpg',name):artwork.append(path)
        current=old.lstat()
        if (current.st_dev,current.st_ino)!=(original.st_dev,original.st_ino):return False
        database=old/'library.sqlite3'
        if not database.is_file():return False
        pending=Path(tempfile.mkdtemp(prefix='.cache-migrate-',dir=root))
        def own(path,directory=False):
            path.chmod(0o700 if directory else 0o600)
            if hasattr(os,'geteuid') and os.geteuid()==0:os.chown(path,original.st_uid,original.st_gid)
        own(pending,True)
        # SQLite backup includes committed WAL records and leaves existing
        # database readers/writers and their open descriptors undisturbed.
        deadline=time.monotonic()+10
        page_size=4096
        def progress(status,remaining,total):
            if total*page_size>256*1024*1024 or time.monotonic()>deadline:raise TimeoutError('Cache snapshot exceeded its budget')
        source=sqlite3.connect(database.as_uri()+'?mode=ro',uri=True,timeout=1)
        destination=None
        try:
            page_size=source.execute('PRAGMA page_size').fetchone()[0]
            destination=sqlite3.connect(pending/'library.sqlite3',timeout=1)
            source.backup(destination,pages=256,progress=progress,sleep=0.025)
        finally:
            if destination is not None:destination.close()
            source.close()
        own(pending/'library.sqlite3')
        copied=0
        def copy_private(path,target,limit):
            nonlocal copied
            descriptor=os.open(path,os.O_RDONLY|getattr(os,'O_NOFOLLOW',0))
            try:
                value=os.fstat(descriptor)
                if not stat.S_ISREG(value.st_mode) or value.st_nlink!=1 or value.st_size>limit:raise ValueError('Unsafe cache file')
                if expected_uid is not None and (value.st_uid!=expected_uid or value.st_mode&0o077):raise ValueError('Nonprivate cache file')
                copied+=value.st_size
                if copied>258*1024*1024:raise ValueError('Cache snapshot exceeded its byte budget')
                with os.fdopen(descriptor,'rb',closefd=False) as incoming,target.open('xb') as outgoing:
                    shutil.copyfileobj(incoming,outgoing,128*1024)
                own(target)
            finally:os.close(descriptor)
        libraries=old/'libraries.json'
        if libraries.is_file():copy_private(libraries,pending/'libraries.json',2*1024*1024)
        if artwork:
            (pending/'artwork').mkdir(mode=0o700);own(pending/'artwork',True)
            for path in artwork:copy_private(path,pending/'artwork'/path.name,2*1024*1024)
        if (old.lstat().st_dev,old.lstat().st_ino)!=(original.st_dev,original.st_ino):return False
        if os.name=='posix':
            import ctypes
            libc=ctypes.CDLL(None,use_errno=True)
            rename=getattr(libc,'renameat2',None)
            if rename is None:return False
            rename.argtypes=[ctypes.c_int,ctypes.c_char_p,ctypes.c_int,ctypes.c_char_p,ctypes.c_uint]
            rename.restype=ctypes.c_int
            # RENAME_NOREPLACE atomically preserves a concurrently created
            # new cache rather than replacing even an empty directory.
            if rename(-100,os.fsencode(pending),-100,os.fsencode(new),1):return False
        elif os.name=='nt':os.rename(pending,new)  # Windows refuses an existing destination.
        else:return False
        pending=None
        return True
    except (OSError,ValueError,KeyError,sqlite3.Error):return False
    finally:
        if pending is not None:
            # Only the unique directory this call created is eligible.
            shutil.rmtree(pending,ignore_errors=True)


def cache_root():
    from setup_linux_translation import data_root
    return Path(os.environ.get('OPENTE3_LIBRARY_CACHE') or
                data_root() / 'jellyfin' / 'library-cache')


def share_cache_ownership(*paths):
    """Keep root companion writes usable by the native runtime account.

    Only cache objects below this installation's jellyfin data directory
    are eligible. Descriptor traversal refuses links and nonregular files;
    neither unrelated overrides nor a swapped symlink can redirect chown.
    """
    if not hasattr(os,'geteuid') or os.geteuid()!=0:return
    if not all(hasattr(os,key) for key in ('O_NOFOLLOW','O_DIRECTORY','fchown','fchmod')):return
    from setup_linux_translation import data_root
    from linux_host import runtime_account
    try:account=runtime_account()
    except (OSError,KeyError,ValueError):return
    anchor=Path(data_root()).absolute()/'jellyfin'
    def adjust(descriptor):
        value=os.fstat(descriptor)
        directory=stat.S_ISDIR(value.st_mode)
        if not directory and (not stat.S_ISREG(value.st_mode) or value.st_nlink!=1):return False
        if (value.st_uid,value.st_gid)!=(account.pw_uid,account.pw_gid):
            os.fchown(descriptor,account.pw_uid,account.pw_gid)
        mode=0o700 if directory else 0o600
        if value.st_mode&0o7777!=mode:os.fchmod(descriptor,mode)
        return True
    for path in paths:
        try:
            path=Path(path)
            if '..' in path.parts:continue
            relative=path.absolute().relative_to(anchor)
        except (ValueError,TypeError):continue
        opened=[]
        try:
            descriptor=os.open(anchor,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW);opened.append(descriptor)
            if not adjust(descriptor):continue
            for index,part in enumerate(relative.parts):
                flags=os.O_RDONLY|os.O_NOFOLLOW|getattr(os,'O_NONBLOCK',0)
                if index<len(relative.parts)-1:flags|=os.O_DIRECTORY
                descriptor=os.open(part,flags,dir_fd=descriptor);opened.append(descriptor)
                if not adjust(descriptor):break
        except OSError:pass  # Missing optional WAL/SHM files are ordinary.
        finally:
            for descriptor in reversed(opened):os.close(descriptor)


def normalized(value):
    return ' '.join(unicodedata.normalize('NFKC', value or '').casefold().split())


class LibraryCache:
    def __init__(self, client, root=None):
        self.root = Path(root) if root is not None else cache_root()
        migrate_legacy_cache(client,self.root)
        self.folder = self.root / account_key(client)
        self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self.folder.is_symlink():raise OSError('Library cache directory is a symbolic link')
        share_cache_ownership(self.folder)
        self.path = self.folder / 'library.sqlite3'
        self.selection = None  # None: legacy/test source; False: library list pending.
        with self.connect() as db:
            db.execute('PRAGMA journal_mode=WAL')
            db.executescript('''
                CREATE TABLE IF NOT EXISTS items (
                  id TEXT PRIMARY KEY, kind TEXT, parent TEXT, sort TEXT,
                  search TEXT, season INTEGER, episode INTEGER, body TEXT,
                  seen TEXT NOT NULL DEFAULT '');
                CREATE INDEX IF NOT EXISTS item_order ON items(kind,sort,id);
                CREATE INDEX IF NOT EXISTS episode_order ON items(parent,season,episode,sort,id);
                CREATE TABLE IF NOT EXISTS scans (
                  scope TEXT PRIMARY KEY, generation TEXT, cursor INTEGER,
                  total INTEGER, complete INTEGER, finished REAL);
                CREATE TABLE IF NOT EXISTS meta (name TEXT PRIMARY KEY, value TEXT);
                CREATE TABLE IF NOT EXISTS memberships (
                  item TEXT, library TEXT, seen TEXT, PRIMARY KEY(item,library));
                CREATE INDEX IF NOT EXISTS membership_library ON memberships(library,item);
                CREATE TABLE IF NOT EXISTS browse_picks (
                  item TEXT PRIMARY KEY, scope TEXT, priority REAL, affinity REAL);
            ''')
            # Enrich existing rows with source/episode facts used by Browse.
            # Preserve the current catalog while its next scan refreshes it.
            if db.execute("SELECT value FROM meta WHERE name='browse_metadata'").fetchone()!=('2',):
                db.execute('UPDATE scans SET finished=0 WHERE complete=1')
                db.execute("INSERT OR REPLACE INTO meta VALUES ('browse_metadata','2')")
        self.path.chmod(0o600)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=1)
        try:
            share_cache_ownership(self.path)
            with db:
                yield db
        finally:
            share_cache_ownership(self.path,self.path.with_name(self.path.name+'-wal'),
                                  self.path.with_name(self.path.name+'-shm'))
            db.close()

    def _rows(self, items, generation=''):
        for item in items:
            if item.get('Type') not in ('Movie', 'Series', 'Episode'):
                continue
            value = {k: v for k, v in item.items() if not k.startswith('_')}
            identity = uuid.UUID(value['Id']).hex
            parent=uuid.UUID(value['SeriesId']).hex if value.get('SeriesId') else ''
            yield (identity, value['Type'], parent,
                   normalized(value.get('SortName') or value.get('Name')),
                   normalized(value.get('Name')), value.get('ParentIndexNumber') or 0,
                   value.get('IndexNumber') or 0, json.dumps(value, separators=(',', ':')),
                   generation)

    def _put(self, db, items, generation='', library_id=None):
        items=list(items)
        db.executemany('''INSERT INTO items VALUES (?,?,?,?,?,?,?,?,?)
          ON CONFLICT(id) DO UPDATE SET kind=excluded.kind,parent=excluded.parent,
          sort=excluded.sort,search=excluded.search,season=excluded.season,
          episode=excluded.episode,body=excluded.body,
          seen=CASE WHEN excluded.seen='' THEN items.seen ELSE excluded.seen END''',
                       self._rows(items, generation))
        if library_id:
            db.executemany('''INSERT INTO memberships VALUES (?,?,?)
              ON CONFLICT(item,library) DO UPDATE SET
              seen=CASE WHEN excluded.seen='' THEN memberships.seen ELSE excluded.seen END''',
                           [(uuid.UUID(i['Id']).hex,library_id,generation) for i in items])

    def remember(self, items):
        """Keep foreground pages, including episodes, without deleting anything."""
        with self.connect() as db:
            self._put(db, items)

    def seed_page(self, items, kinds, offset, total, series_id=None, library_id=None):
        if series_id:series_id=uuid.UUID(str(series_id)).hex
        if series_id and offset==0 and not items and total==0:
            expected=self.series_episode_count(series_id)
            if expected is not None and expected>0:return
        with self.connect() as db:
            if series_id and offset==0 and not items and total==0:
                db.execute("DELETE FROM items WHERE kind='Episode' AND parent=?",(series_id,))
            self._put(db, items,library_id=library_id)
            scopes = ['Episode:' + series_id] if series_id else list(kinds or ())
            if library_id:scopes=[library_id+':'+s for s in scopes]
            # A complete single page is already an authoritative snapshot.
            # Partial prefixes do not advance the background scan's cursor.
            covered=offset == 0 and len(items) >= total
            if series_id and offset+len(items)>=total:
                covered=db.execute('SELECT count(*) FROM items WHERE parent=? AND kind=?',
                                   (series_id,'Episode')).fetchone()[0]>=total
            if len(scopes) == 1 and covered:
                state = db.execute('SELECT complete FROM scans WHERE scope=?', scopes).fetchone()
                if state is None or series_id:
                    db.execute('INSERT OR REPLACE INTO scans VALUES (?,?,?,?,?,?)',
                               (scopes[0], '', total, total, 1, time.time()))

    def contains(self, identity):
        if self.selection is False:return False
        with self.connect() as db:
            sql='SELECT 1 FROM items WHERE id=?';args=[uuid.UUID(str(identity)).hex]
            if self.selection is not None:
                ids=[i['Id'] for i in self.selection]
                if not ids:return False
                sql+=' AND EXISTS (SELECT 1 FROM memberships WHERE item=items.id AND library IN ('+','.join('?' for _ in ids)+'))'
                args+=ids
            return db.execute(sql,args).fetchone() is not None

    def library_for(self,identity):
        ids=[r['Id'] for r in self.selection or []]
        if not ids:return None
        with self.connect() as db:
            row=db.execute('SELECT library FROM memberships WHERE item=? AND library IN ('+
                           ','.join('?' for _ in ids)+') LIMIT 1',
                           [uuid.UUID(str(identity)).hex]+ids).fetchone()
            return row[0] if row else None

    def item_metadata(self,identity):
        with self.connect() as db:
            row=db.execute('SELECT body FROM items WHERE id=?',(uuid.UUID(str(identity)).hex,)).fetchone()
            return json.loads(row[0]) if row else None

    def series_episode_count(self,identity):
        if self.selection is False:return None
        identity=uuid.UUID(str(identity)).hex
        if self.selection is not None and not self.library_for(identity):return None
        with self.connect() as db:
            if db.execute("SELECT value FROM meta WHERE name='blocked'").fetchone():return None
            row=db.execute("SELECT body FROM items WHERE id=? AND kind='Series'",(identity,)).fetchone()
            item=json.loads(row[0]) if row else {}
            for key in ('RecursiveItemCount','ChildCount'):
                value=item.get(key)
                if type(value) is int and value>=0:return value
            count=db.execute("SELECT count(*) FROM items WHERE parent=? AND kind='Episode'",(identity,)).fetchone()[0]
            return count or None

    def browse_snapshot(self):
        with self.connect() as db:
            if db.execute("SELECT value FROM meta WHERE name='blocked'").fetchone():return None
            row=db.execute("SELECT value FROM meta WHERE name='browse_profile'").fetchone()
            try:return json.loads(row[0]) if row else None
            except (ValueError,TypeError):return None

    def browse_items(self):
        """Background-only full-index iterator, scoped exactly like Browse."""
        from jellyfin_browse import sql_query
        allowed,_=sql_query('quality')
        where="kind IN ('Movie','Series') AND ("+allowed+") AND EXISTS (SELECT 1 FROM json_each(body,'$.ProviderIds') WHERE trim(CAST(value AS TEXT))<>'')"
        args=[]
        if self.selection is False:return
        if self.selection is not None:
            ids=[row['Id'] for row in self.selection]
            if not ids:return
            where+=' AND EXISTS (SELECT 1 FROM memberships WHERE item=items.id AND library IN ('+','.join('?' for _ in ids)+'))'
            args+=ids
        with self.connect() as db:
            if db.execute("SELECT value FROM meta WHERE name='blocked'").fetchone():return
            for row in db.execute('SELECT body FROM items WHERE '+where,args):
                yield json.loads(row[0])

    def publish_browse(self,scope,taste,picks):
        from jellyfin_recommendations import scope_key
        if scope!=scope_key(self.selection):return
        with self.connect() as db:
            if db.execute("SELECT value FROM meta WHERE name='blocked'").fetchone():return
            db.execute('DELETE FROM browse_picks')
            db.executemany('INSERT INTO browse_picks VALUES (?,?,?,?)',
                           [(identity,scope,priority,relevance) for identity,priority,relevance in picks])
            state={'scope':scope,'updated':time.time(),'profile':taste,'count':len(picks)}
            db.execute("INSERT OR REPLACE INTO meta VALUES ('browse_profile',?)",(json.dumps(state,separators=(',',':')),))

    def page(self, offset, limit, *, kinds=None, text=None, series_id=None, curation=None,
             search_sort='relevance'):
        if series_id:series_id=uuid.UUID(str(series_id)).hex
        kinds = ('Episode',) if series_id else tuple(kinds or ('Movie', 'Series'))
        scopes = ['Episode:' + series_id] if series_id else list(kinds)
        if self.selection is False:return None
        where = 'kind IN (' + ','.join('?' for _ in kinds) + ')'
        args = list(kinds)
        if self.selection is not None:
            from jellyfin_libraries import relevant
            selected=relevant(self.selection,kinds)
            if not selected:
                return dict(Items=[],TotalRecordCount=0,StartIndex=offset,Pending=False,Cached=True)
            ids=[i['Id'] for i in selected]
            scopes=([library['Id']+':Episode:'+series_id for library in selected] if series_id else
                    [library['Id']+':'+kind for kind in kinds for library in relevant(selected,[kind])])
            if series_id:
                owner=self.library_for(series_id)
                if owner:scopes=[owner+':Episode:'+series_id]
            where+=' AND EXISTS (SELECT 1 FROM memberships WHERE item=items.id AND library IN ('+','.join('?' for _ in ids)+'))'
            args+=ids
        if series_id:
            where += ' AND parent=?'; args.append(series_id)
        elif text is None:
            # Browse requires provider metadata. An explicit title search must
            # still find ordinary selected-library items that lack those IDs.
            where += (" AND EXISTS (SELECT 1 FROM json_each(body,'$.ProviderIds') "
                      "WHERE trim(CAST(value AS TEXT))<>'')")
        if text:
            if search_sort not in ('relevance','title'):raise ValueError('Unknown search ordering')
            # instr treats % and _ literally and handles normalized Unicode.
            for word in normalized(text).split():
                where += ' AND instr(search,?)>0'; args.append(word)
        browse_order=None
        if curation is not None:
            if series_id or text:raise ValueError('Browse ordering requires a title category')
            from jellyfin_browse import sql_query
            available,browse_order=sql_query(curation)
            where+=' AND ('+available+')'
        with self.connect() as db:
            if db.execute("SELECT value FROM meta WHERE name='blocked'").fetchone():
                return None
            pick_fields='NULL,NULL';order_values=[]
            if curation in ('featured','rated'):
                from jellyfin_recommendations import scope_key
                scope=scope_key(self.selection)
                stored=db.execute("SELECT value FROM meta WHERE name='browse_profile'").fetchone()
                state=json.loads(stored[0]) if stored else None
                if state and state.get('scope')==scope:
                    pick_fields=("(SELECT priority FROM browse_picks WHERE item=items.id AND scope=?),"
                                 "(SELECT affinity FROM browse_picks WHERE item=items.id AND scope=?)")
                    if curation=='featured':
                        from jellyfin_browse import CRITIC_SQL
                        where+=' AND EXISTS (SELECT 1 FROM browse_picks WHERE item=items.id AND scope=?)'
                        args.append(scope)
                        browse_order=('(SELECT priority FROM browse_picks WHERE item=items.id AND scope=?) DESC,'
                                      '('+CRITIC_SQL+') DESC,id,sort')
                    else:
                        from jellyfin_browse import RATING_SQL,CRITIC_SQL
                        browse_order=('('+RATING_SQL+') IS NULL,('+RATING_SQL+') DESC,('+CRITIC_SQL+') DESC,'
                                      'COALESCE((SELECT affinity FROM browse_picks WHERE item=items.id AND scope=?),0) DESC,id,sort')
                    order_values=[scope]
                    select_values=[scope,scope]
                else:select_values=[]
            else:select_values=[]
            complete = all((row := db.execute('SELECT complete FROM scans WHERE scope=?',
                                               (scope,)).fetchone()) and row[0] for scope in scopes)
            total = db.execute('SELECT count(*) FROM items WHERE ' + where, args).fetchone()[0]
            if series_id:
                stamps=[row[0] for scope in scopes if (row:=db.execute('SELECT finished FROM scans WHERE scope=?',(scope,)).fetchone())]
                if not stamps or any(time.time()-stamp>=300 for stamp in stamps):complete=False
                parent=db.execute("SELECT body FROM items WHERE id=? AND kind='Series'",(series_id,)).fetchone()
                known=json.loads(parent[0]) if parent else {}
                expected=known.get('RecursiveItemCount')
                if type(expected) is not int:expected=known.get('ChildCount')
                if total==0 and type(expected) is int and expected>0:
                    return dict(Items=[],TotalRecordCount=expected,StartIndex=offset,Pending=True,Cached=True)
            # A cached empty search is meaningful once the catalog is complete.
            available = total or complete
            if not available:
                return None
            order = browse_order or ('season,episode,sort,id' if series_id else 'sort,id')
            if text and search_sort=='relevance' and not series_id:
                # Rank the ENTIRE matching local index before LIMIT/OFFSET.
                # Sorting an alphabetic prefix in Titles hides later matches,
                # especially article-prefixed names in one-character Search.
                # Reuse the exact native-search key, including account interest
                # and ratings; no remote scan or schema migration is needed.
                from functools import lru_cache
                from jellyfin_titles import search_order
                @lru_cache(maxsize=4096)
                def decoded(value):return tuple(json.loads(value))
                def compare(left,right):
                    a,b=decoded(left),decoded(right)
                    return (a>b)-(a<b)
                db.create_function('opente3_search_order',1,
                    lambda body:json.dumps(search_order(json.loads(body),text),separators=(',',':')),
                    deterministic=True)
                db.create_collation('opente3_search',compare)
                order='opente3_search_order(body) COLLATE opente3_search'
            rows = db.execute('SELECT body,'+pick_fields+' FROM items WHERE ' + where + ' ORDER BY ' + order +
                              ' LIMIT ? OFFSET ?', select_values+args+order_values+[limit, offset]).fetchall()
        items=[]
        for body,priority,relevance in rows:
            item=json.loads(body)
            if priority is not None:item['_browse_priority']=priority
            if relevance is not None:item['_browse_affinity']=relevance
            items.append(item)
        return dict(Items=items, TotalRecordCount=total,
                    StartIndex=offset, Pending=not bool(complete), Cached=True)

    def begin(self, scope, force=False):
        with self.connect() as db:
            row = db.execute('SELECT generation,cursor,total,complete,finished FROM scans WHERE scope=?',
                             (scope,)).fetchone()
            if row and not row[3] and row[0]:
                return row[0], row[1]
            if row and row[3] and not force and time.time() - row[4] < 6 * 3600:
                return None
            generation = uuid.uuid4().hex
            db.execute('INSERT OR REPLACE INTO scans VALUES (?,?,?,?,?,?)',
                       (scope, generation, 0, 0, 0, row[4] if row else 0))
            return generation, 0

    def publish(self, scope, generation, offset, page):
        items = page.get('Items') or []
        library_id,kind=scope.rsplit(':',1) if ':' in scope else (None,scope)
        if any(i.get('Type')!=kind for i in items):raise ValueError('Unexpected library item type')
        total = int(page.get('TotalRecordCount') or 0)
        cursor = offset + len(items)
        # An unexpectedly empty intermediate page is a failed refresh, not
        # permission to erase the rest of a formerly populated library.
        if not items and cursor < total:
            # The server's library may have shrunk during a long scan. Keep
            # all old rows and start a new generation on the next retry,
            # rather than getting stuck forever at an impossible offset.
            with self.connect() as db:
                db.execute('UPDATE scans SET generation=?,cursor=0,total=0 WHERE scope=? AND generation=?',
                           ('',scope,generation))
            raise ValueError('Incomplete library page')
        complete = cursor >= total
        with self.connect() as db:
            state = db.execute('SELECT generation,cursor FROM scans WHERE scope=?', (scope,)).fetchone()
            if state != (generation, offset):
                raise ValueError('Library scan was superseded')
            self._put(db, items, generation,library_id)
            db.execute("DELETE FROM meta WHERE name='blocked'")
            if complete:
                if library_id:
                    db.execute('''DELETE FROM memberships WHERE library=? AND seen<>?
                      AND item IN (SELECT id FROM items WHERE kind=?)''',(library_id,generation,kind))
                else:db.execute('DELETE FROM items WHERE kind=? AND seen<>?', (kind, generation))
            db.execute('UPDATE scans SET cursor=?,total=?,complete=?,finished=? WHERE scope=?',
                       (cursor, total, int(complete), time.time() if complete else 0, scope))
        return cursor, complete

    def block(self):
        """Do not expose a snapshot after a definitive account rejection."""
        with self.connect() as db:
            db.execute("INSERT OR REPLACE INTO meta VALUES ('blocked','1')")

    def status(self):
        with self.connect() as db:
            return {row[0]: dict(cached=row[1], expected=row[2], complete=bool(row[3]))
                    for row in db.execute('SELECT scope,cursor,total,complete FROM scans')}

    def batch_size(self, value=None):
        with self.connect() as db:
            if value is not None:
                db.execute("INSERT OR REPLACE INTO meta VALUES ('batch_size',?)",(str(value),))
            row=db.execute("SELECT value FROM meta WHERE name='batch_size'").fetchone()
            return int(row[0]) if row else 200

    @contextmanager
    def writer(self):
        """One indexer per account, including across TiVo bridge reloads."""
        handle = (self.folder / 'refresh.lock').open('a+b')
        share_cache_ownership(self.folder/'refresh.lock')
        locked = False
        try:
            if os.name == 'nt':
                import msvcrt
                handle.seek(0); handle.write(b'0'); handle.flush(); handle.seek(0)
                try: msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1); locked = True
                except OSError: pass
            else:
                import fcntl
                try: fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB); locked = True
                except BlockingIOError: pass
            yield locked
        finally:
            handle.close()


def scan(source, cache, stop, force=False):
    """Interleave Movies and Series so neither waits behind a huge library."""
    with cache.writer() as owned:
        if not owned:
            return
        chooser=getattr(source,'selected_libraries',None)
        selected=chooser() if chooser else None
        if chooser and selected is None:return
        from jellyfin_libraries import relevant
        scopes={((library['Id']+':'+kind) if library else kind):(library,kind)
                for kind in ('Movie','Series') for library in
                (relevant(selected,[kind]) if chooser else [None])}
        jobs = {scope: state for scope in scopes
                if (state := cache.begin(scope, force)) is not None}
        worked=bool(jobs)
        if jobs:
            from jellyfin_connection_stats import record
            key=getattr(getattr(source,'client',None),'connection_stats_key',None)
            if key:record(key,'index-start')
        size=cache.batch_size()
        while jobs and not stop.is_set():
            for scope, (generation, offset) in list(jobs.items()):
                if stop.is_set(): return
                library,kind=scopes[scope]
                known=cache.status().get(scope,{})
                options={'_scan_total':known['expected']} if offset and known.get('expected') else {}
                if library:options['_library_id']=library['Id']
                began=time.monotonic()
                try:
                    page = source.library_page(offset, size, kinds=[kind], _timeout=120, **options)
                except (OSError,ValueError):
                    # A large page can exceed a heavily loaded server's
                    # response deadline. Remember the smaller batch next boot.
                    if size>25:
                        size=cache.batch_size(25)
                        print('OPENTE3_LIBRARY_CACHE_SMALL_BATCH',
                              getattr(source,'provider_section','provider'),flush=True)
                    raise
                cursor, complete = cache.publish(scope, generation, offset, page)
                if key:record(key,'index-heartbeat')
                print('OPENTE3_LIBRARY_CACHE', getattr(source, 'provider_section', 'provider'),
                      scope, 'cached=' + str(cursor),
                      'total=' + str(page.get('TotalRecordCount', 0)),
                      'complete=' + str(complete), flush=True)
                if complete: jobs.pop(scope)
                else: jobs[scope] = generation, cursor
                if time.monotonic()-began<45 and size<200:
                    size=cache.batch_size(min(200,size*2))
                if stop.wait(0.25): return
        return worked and not stop.is_set()


def artwork_path(client, key, item=None):
    """Invalidation follows the account, crop version and image revision."""
    item = item or {}
    revision = {k: item.get(k) for k in ('ImageTags', 'SeriesPrimaryImageTag',
                'ParentPrimaryImageTag', 'DateLastSaved', 'Name', 'SeriesName')}
    digest = hashlib.sha256((key + json.dumps(revision, sort_keys=True)).encode()).hexdigest()
    folder = cache_root() / account_key(client) / 'artwork'
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    share_cache_ownership(folder)
    return folder / (digest + '.jpg')


def save_artwork(path, data):
    if not data or len(data) > 2 * 1024 * 1024:
        return
    pending = path.with_suffix('.' + uuid.uuid4().hex + '.tmp')
    try:
        with pending.open('xb') as output:
            output.write(data)
        pending.chmod(0o600);share_cache_ownership(pending);pending.replace(path)
        # Bound artwork storage per account; never touch other project data.
        if int(path.stem[:4], 16) % 32 == 0:
            files = sorted(path.parent.glob('*.jpg'), key=lambda p: p.stat().st_mtime)
            size = sum(p.stat().st_size for p in files)
            for old in files:
                if size <= 256 * 1024 * 1024: break
                size -= old.stat().st_size; old.unlink(missing_ok=True)
    finally:
        pending.unlink(missing_ok=True)
