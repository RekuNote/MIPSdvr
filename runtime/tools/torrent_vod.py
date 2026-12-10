"""Optional indexer results and download offers in the original VOD catalog."""
from concurrent.futures import ThreadPoolExecutor,TimeoutError
import threading
import time


def preference():
    from debian_config import read_settings
    return read_settings().getboolean('torrents','include_in_vod_search',fallback=True)


def enabled():
    from torrents import status
    return preference() and bool(status().get('enabled'))


def toggle():
    from debian_config import read_settings,save_settings
    config=read_settings()
    if not config.has_section('torrents'):config.add_section('torrents')
    value=not config.getboolean('torrents','include_in_vod_search',fallback=True)
    config.set('torrents','include_in_vod_search','true' if value else 'false');save_settings(config)
    return dict(enabled=value)


class Integration:
    def __init__(self,catalog,provider,active=enabled,wait=8):
        self.catalog,self.provider,self.active,self.wait=catalog,provider,active,wait
        self.lock=threading.RLock();self.pending={};self.pool=None

    def lookup(self,action,**args):
        key=action,tuple(sorted(args.items()));now=time.monotonic()
        with self.lock:
            self.pending={k:v for k,v in self.pending.items() if v[0]>now or not v[1].done()}
            if key not in self.pending:
                if sum(not v[1].done() for v in self.pending.values())>=2:return None
                if self.pool is None:self.pool=ThreadPoolExecutor(max_workers=2,thread_name_prefix='Optional torrent search')
                self.pending[key]=(now+120,self.pool.submit(self.provider().call,action,**args))
            future=self.pending[key][1]
        try:return future.result(timeout=self.wait)
        except (OSError,ValueError,RuntimeError,TimeoutError):return None

    def search(self,request,result):
        if not self.active() or not result.get('isBottom') or request.get('offset',0):return result
        query=self.catalog.search_text(request)
        if len(query)<3:return result
        rows=self.lookup('search',query=query)
        if not rows:return result
        provider=self.provider();existing=list(result.get('unifiedItem') or [])
        names={(r.get('title','').casefold(),r.get('movieYear')) for r in existing}
        for row in rows:
            key=row['title'].casefold(),row.get('year')
            if key in names:continue
            names.add(key);n=provider.remember('title:'+row['key'],row)
            existing.append(provider.collection(n,offers=False))
        return dict(result,unifiedItem=existing[:max(1,min(200,int(request.get('count',50))))])

    def offers(self,number):
        if not self.active():return []
        item=self.catalog.items.get(number) or {}
        if not item.get('_metadata_only') or item.get('Type') not in ('Movie','Series'):return []
        ids={k.lower():str(v) for k,v in (item.get('ProviderIds') or {}).items()}
        app,field=('radarr','tmdb') if item['Type']=='Movie' else ('sonarr','tvdb')
        key=app+':'+ids[field] if ids.get(field,'').isdigit() else None
        if key:
            row=self.lookup('releases',key=key)
        else:
            rows=self.lookup('search',query=item.get('Name','')) or []
            row=next((r for r in rows if r['type']==item['Type'] and r['title'].casefold()==item.get('Name','').casefold()
                      and (not item.get('ProductionYear') or r.get('year')==item['ProductionYear'])),None)
        if not row:return []
        provider=self.provider();n=provider.remember('title:'+row['key'],row)
        try:versions=provider.versions(n)
        except (OSError,ValueError,KeyError):return []
        return [dict(provider.offer(v),collectionId=f'tivo:cl.{number}',contentId=f'tivo:ct.{number}') for v in versions]

    def decorate(self,number,result,content=False):
        offers=self.offers(number)
        if not offers:return result
        field='broadbandOfferGroupForContentId' if content else 'broadbandOfferGroupForCollectionId'
        return dict(result,hasBroadbandOffers=True,**{field:[dict(type='offerGroup',count=1,example=offer) for offer in offers]})

    def partners(self):
        from torrents import status
        if not status().get('enabled'):return []
        provider=self.provider()
        return provider.partners()
