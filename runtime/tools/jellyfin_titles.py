"""Group catalog editions without losing the provider's playable identity.

Online metadata comes through Jellyfin's configured metadata providers. It is
kept separate from media IDs, so a search result can never invent a stream.
"""
import concurrent.futures
import json
import re
import time
import unicodedata
import uuid


def query_text(value):
    return unicodedata.normalize('NFKC',value).casefold().strip()


def title_key(item):
    text=unicodedata.normalize('NFKC',item.get('Name') or '').casefold()
    return item.get('Type'),re.sub(r'\s+',' ',text).strip(),item.get('ProductionYear')


def provider_ids(item):
    return {k.casefold():str(v).casefold() for k,v in (item.get('ProviderIds') or {}).items()
            if k.casefold() in ('tmdb','imdb','tvdb') and v}


def same_title(a,b):
    if a.get('Type')!=b.get('Type'):return False
    left,right=provider_ids(a),provider_ids(b)
    common=left.keys() & right.keys()
    if common:return all(left[k]==right[k] for k in common)
    # An absent year is not enough to merge unrelated remakes by title.
    return bool(a.get('ProductionYear')) and title_key(a)==title_key(b)


class Titles:
    def __init__(self,source,path=None):
        self.source,self.path=source,path
        self.items={};self.groups={};self.parents={};self.pages={};self.lookup={}
        self.remote={}
        if path:
            try:
                self.remote=json.loads(path.read_text())
            except (OSError,ValueError):pass
        self.workers=concurrent.futures.ThreadPoolExecutor(max_workers=2,thread_name_prefix='Metadata search')

    def add(self,item):
        identity=uuid.UUID(item['Id']).hex
        self.items[identity]={**item,'Id':identity}
        if identity in self.parents:return self.parents[identity]
        keys=[(item.get('Type'),k,v) for k,v in provider_ids(item).items()]
        keys.append(('name',title_key(item)))
        candidates={parent for key in keys for parent in self.lookup.get(key,())}
        parent=next((key for key in candidates if same_title(self.items[self.groups[key][0]],item)),identity)
        self.groups.setdefault(parent,[]).append(identity);self.parents[identity]=parent
        for key in keys:self.lookup.setdefault(key,set()).add(parent)
        return parent

    def representative(self,parent):
        identities=self.groups[parent]
        return self.items[next((i for i in identities if not self.items[i].get('_metadata_only')),identities[0])]

    def variants(self,item):
        parent=self.add(item)
        return [self.items[i] for i in self.groups[parent] if not self.items[i].get('_metadata_only')]

    def _remote_search(self,kind,text):
        client=getattr(self.source,'client',None)
        if client is None:return []
        try:
            rows=client.post('Items/RemoteSearch/'+kind,
                             {'SearchInfo':{'Name':text},'IncludeDisabledProviders':False})
        except (OSError,ValueError):return []
        result=[]
        for row in rows[:100]:
            if not row.get('Name') or not provider_ids(row):continue
            if not re.search(r'(?<!\w)'+re.escape(query_text(text)),query_text(row['Name'])):continue
            keys=json.dumps(provider_ids(row),sort_keys=True)
            identity=uuid.uuid5(uuid.NAMESPACE_URL,'opentivo:metadata:'+kind+':'+keys).hex
            result.append({**{k:row[k] for k in ('Name','ProductionYear','ProviderIds','Overview','PremiereDate','ImageUrl') if row.get(k)},
                           'Id':identity,'Type':kind,'_metadata_only':True,
                           '_metadata_provider':row.get('SearchProviderName') or 'Jellyfin metadata'})
        return result

    def _save_remote(self,items):
        changed=False
        for item in items:
            if self.remote.get(item['Id'])!=item:self.remote[item['Id']]=item;changed=True
        if changed and self.path:
            self.path.parent.mkdir(parents=True,exist_ok=True)
            pending=self.path.with_suffix('.tmp');pending.write_text(json.dumps(self.remote),encoding='utf-8')
            pending.chmod(0o600);pending.replace(self.path)

    def page(self,kind,offset,count,query=None,kinds=None):
        key=kind,query,tuple(kinds or ())
        state=self.pages.get(key);now=time.monotonic()
        deadline=now+3.2
        if state is None or now-state['created']>300:
            pending=([self.workers.submit(self._remote_search,k,query) for k in ('Movie','Series')]
                     if kind=='search' and len(query or '')>=2 else [])
            state=dict(created=now,raw=0,total=None,parents=set(),exhausted=False,pending=pending,library_pending=False,stable_order=None,cached=False)
            self.pages[key]=state
            while len(self.pages)>32:self.pages.pop(next(iter(self.pages)))
        # Lists stay bounded and lazy. Read enough of the sorted prefix to
        # finish the requested title, including editions crossing a page edge.
        while not state['exhausted'] and (len(state['parents'])<offset+count or state['library_pending']):
            size=min(200,max(25,2*(offset+count-len(state['parents']))))
            page=(self.source.search_page(query,state['raw'],size) if kind=='search' else
                  self.source.library_page(state['raw'],size,kinds=kinds))
            rows=page.get('Items') or []
            partial=bool(page.get('Pending'))
            state['cached']=bool(page.get('Cached'))
            state['library_pending']=partial
            if not partial or state['cached']:state['raw']+=len(rows)
            state['total']=int(page.get('TotalRecordCount') or state['raw'])
            if partial and state['cached'] and state['raw']>=state['total']:
                # Revisit the local snapshot as an initial index fills, while
                # stable_order keeps already displayed titles from shifting.
                state['raw']=0
            state['parents'].update(self.add(i) for i in rows)
            state['exhausted']=not partial and (not rows or state['raw']>=state['total'])
            if partial or time.monotonic()>=deadline:break
            if len(state['parents'])>offset+count:break
        # Metadata requests run while the library is loading, and get a small
        # remaining budget; a slow provider cannot freeze the firmware search.
        pending=[]
        for future in state['pending']:
            # Known library matches are already on disk. Online searches for
            # titles outside the library continue without delaying those rows.
            wait=0 if state['cached'] and state['parents'] else max(0,deadline-time.monotonic())
            try:rows=future.result(timeout=wait)
            except concurrent.futures.TimeoutError:pending.append(future);continue
            self._save_remote(rows);state['parents'].update(self.add(i) for i in rows)
        state['pending']=pending
        parents=list(state['parents'])
        def order(item):
            name=(item.get('SortName') or item.get('Name') or '').casefold()
            relevance=((query_text(item.get('Name') or '')!=query_text(query),
                        not query_text(item.get('Name') or '').startswith(query_text(query))) if kind=='search' else ())
            return relevance+(name,item.get('ProductionYear') or 0,item['Id'])
        parents.sort(key=lambda i:order(self.representative(i)))
        # A delayed provider can insert titles before an already displayed
        # offset. Keep this query's emitted order stable and append arrivals;
        # otherwise later pages repeat old rows and skip newly arrived ones.
        if state['library_pending'] and state['stable_order'] is None:
            state['stable_order']=list(parents)
        if state['stable_order'] is not None:
            known=set(state['stable_order'])
            state['stable_order'].extend(i for i in parents if i not in known)
            parents=state['stable_order']
        values=[self.representative(i) for i in parents]
        total=len(values)+(0 if state['exhausted'] else max(1,state['total']-state['raw']))
        return {'Items':values[offset:offset+count],'TotalRecordCount':total,
                'Pending':bool(state['library_pending'] or state['pending'])}

    def resolve(self,item):
        """Find other editions only when opening details, never per list tile."""
        parent=self.add(item)
        stamp=self.__dict__.setdefault('resolved',{})
        if time.monotonic()-stamp.get(parent,-1000)<300:return self.variants(item)
        try:
            page=self.source.search_page(item['Name'],0,200)
            for candidate in page.get('Items') or []:
                if same_title(item,candidate):self.add(candidate)
            if not page.get('Pending'):stamp[parent]=time.monotonic()
        except (OSError,ValueError):pass
        return self.variants(item)
