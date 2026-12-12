"""Scoped native Catch Up views over authorized, available TV library items.

No past linear-TV broadcasts or provider-app offers are invented. Network and
genre folders reflect supplied metadata; episode dates mean PremiereDate.
"""
import math
import time
import zlib
from datetime import datetime,timedelta,timezone

from jellyfin_browse import available,sort_key

PARTNER_ID='tivo:pt.2147483000'
BASE=0x7ffc5700
VIEWS={
    f'tivo:mx.{BASE}':('All','all'),
    f'tivo:mx.{BASE+1}':('Trending','trending'),
    f'tivo:mx.{BASE+2}':('Channels','channels'),
    f'tivo:mx.{BASE+3}':('Last 7 Days','recent'),
    f'tivo:mx.{BASE+4}':('Genres','genres'),
    f'tivo:mx.{BASE+5}':('Continue Watching','continue'),
}
ENTRY_POINTS=dict(zip(('opente3CatchUp','opente3CatchUpTrending','opente3CatchUpChannels',
                      'opente3CatchUpLast7Days','opente3CatchUpGenres','opente3CatchUpContinue'),VIEWS))
GROUP_BASE=0x7ef00000
GROUP_END=GROUP_BASE+0xfffff
MAX_ITEMS=1000


def _mix_number(value):
    try:
        if isinstance(value,str) and value.startswith(('tivo:mx.','tivo:mm.')):
            return int(value.rsplit('.',1)[1])
        number=int(value)
        return number&0xffffffff if number>>32==404 else None
    except (TypeError,ValueError):return None


def owns(value):
    number=_mix_number(value)
    return number is not None and (BASE<=number<BASE+len(VIEWS) or GROUP_BASE<=number<=GROUP_END)


def _values(request,key):
    value=request.get(key) or []
    return [value] if isinstance(value,str) else value


def handles(request):
    if request.get('type')=='mixSearch':
        values=_values(request,'mixId')
        return request.get('entryPoint') in ENTRY_POINTS or bool(values) and all(owns(v) for v in values)
    if request.get('type')=='mixMappingSearch':
        parents=_values(request,'parentMixId')
        values=_values(request,'objectIdAndType') or _values(request,'mixMappingId')
        return bool(parents) and all(owns(v) for v in parents) or not parents and bool(values) and all(owns(v) for v in values)
    return False


def _episode(item):
    return (isinstance(item,dict) and item.get('Type')=='Episode' and
            available({**item,'Type':'Movie','ProviderIds':item.get('ProviderIds') or {'episode':'available'}}))


def _date(value):
    if not isinstance(value,str):return None
    try:
        result=datetime.fromisoformat(value.replace('Z','+00:00'))
        return result.replace(tzinfo=timezone.utc) if result.tzinfo is None else result.astimezone(timezone.utc)
    except ValueError:return None


def _resume(item):
    user=item.get('UserData') or {}
    if not isinstance(user,dict):return False
    position=user.get('PlaybackPositionTicks');duration=item.get('RunTimeTicks')
    return (not user.get('Played') and type(position) in (int,float) and
            math.isfinite(position) and position>=10000 and type(duration) in (int,float) and
            math.isfinite(duration) and position<duration<2**63)


def _labels(item,mode):
    if mode=='genres':values=item.get('Genres') or []
    else:
        values=[]
        for key in ('ChannelName','Network'):
            if item.get(key):values.append(item[key])
        for key in ('Networks','Studios'):
            values.extend(v.get('Name') if isinstance(v,dict) else v for v in item.get(key) or [])
    return list(dict.fromkeys(v.strip()[:120] for v in values if isinstance(v,str) and v.strip()))


class Catalogue:
    def __init__(self,demand):
        self.demand=demand;self.cache={};self.groups={}

    def rows(self,kind,order=None):
        key=kind,order;old=self.cache.get(key)
        if old and time.monotonic()-old[0]<5:return old[1],old[2]
        source=self.demand.source;items=[];pending=False
        for section,owner in getattr(source,'sources',[(getattr(source,'provider_section','jellyfin'),source)]):
            read=getattr(owner,'cached_page',None)
            query={'kinds':[kind]}
            if order:query['curation']=order
            elif kind=='Episode':query['text']=''
            try:
                result=(read(0,MAX_ITEMS,**query) if read else
                        owner.library_page(0,MAX_ITEMS,kinds=[kind]) if not hasattr(owner,'client') else None)
            except (OSError,ValueError):result=None
            if result is None:
                pending|=kind=='Series';continue
            # The general library index does not scan every Episode scope.
            # Missing global completeness is not a pending archive request.
            pending|=kind=='Series' and bool(result.get('Pending'))
            values=[i for i in result.get('Items') or [] if
                    (available(i) and i.get('Type')=='Series' if kind=='Series' else _episode(i))]
            marker=getattr(source,'_mark',None)
            items.extend(marker(section,owner,values) if marker else values)
        items.sort(key=lambda i:sort_key(i,order or 'quality'))
        seen=set();unique=[]
        for item in items:
            key=self.demand.titles.add(item) if kind=='Series' else item['Id']
            if key not in seen:seen.add(key);unique.append(item)
        self.cache[kind,order]=(time.monotonic(),unique,pending)
        return unique,pending

    def group_rows(self,mode):
        rows,pending=self.rows('Series','quality');labels={}
        for item in rows:
            for label in _labels(item,mode):labels.setdefault(label.casefold(),(label,[]))[1].append(item)
        result=[];used=set()
        for key,(label,items) in sorted(labels.items()):
            base=GROUP_BASE+(0x80000 if mode=='genres' else 0)
            number=base+(zlib.crc32(key.encode())&0x7ffff)
            while number in used:number=base+((number-base+1)&0x7ffff)
            used.add(number);mix=f'tivo:mx.{number}'
            self.groups[mix]=(label,items);result.append(mix)
        return result,pending

    def mix(self,identity):
        if identity in VIEWS:title,mode=VIEWS[identity];description='Available TV from your media servers.'
        else:
            if identity not in self.groups:
                self.group_rows('channels');self.group_rows('genres')
            title=self.groups.get(identity,('Unavailable',[]))[0];mode='group'
            description='Available shows tagged '+title+' by your media server.'
        return dict(type='mix',mixId=identity,title=title,description=description,leaf=False,root=False,
                    mixType='browse',partnerId=PARTNER_ID,screenType='posterBrowseMixed',gridItemType='category',
                    hasContentLeafChildren=mode not in ('channels','genres'),filterUnavailableChildren=True)

    def children(self,identity):
        if identity not in VIEWS:
            self.mix(identity)
            return self.groups.get(identity,('',[]))[1],False,False
        mode=VIEWS[identity][1]
        if mode in ('channels','genres'):
            groups,pending=self.group_rows(mode);return groups,pending,True
        if mode in ('recent','continue'):
            rows,pending=self.rows('Episode')
            if mode=='recent':
                now=datetime.now(timezone.utc);minimum=now-timedelta(days=7)
                rows=[i for i in rows if (date:=_date(i.get('PremiereDate'))) is not None and minimum<=date<=now]
                rows.sort(key=lambda i:_date(i['PremiereDate']),reverse=True)
            else:
                rows=[i for i in rows if _resume(i)]
                rows.sort(key=lambda i:str((i.get('UserData') or {}).get('LastPlayedDate') or ''),reverse=True)
            return rows,pending,False
        rows,pending=self.rows('Series','featured' if mode=='trending' else 'quality')
        return rows,pending,False

    def mapping(self,value,rank,parent=None):
        number=_mix_number(value)
        if owns(value):
            identity=f'tivo:mx.{number}'
            return dict(type='mixMapping',mixMappingId=f'tivo:mm.{number}',childMixId=identity,
                        childMix=self.mix(identity),displayRank=rank)
        self.demand.ensure_item(number)
        return dict(type='mixMapping',mixMappingId=f'tivo:mm.{number}',parentMixId=parent,
                    childMixId=f'tivo:mx.{number}',childMix=self.demand.mix(number,details=False),
                    collectionForCollectionId=self.demand.collection(number,offers=False),
                    childMixOfferSummaryForMixId=self.demand.availability(number),displayRank=rank)

    def reply(self,request):
        if request['type']=='mixSearch':
            values=[ENTRY_POINTS[request['entryPoint']]] if request.get('entryPoint') in ENTRY_POINTS else _values(request,'mixId')
            return {'type':'mixList','mix':[self.mix(value) if owns(value) else
                    self.demand.mix(int(value.rsplit('.',1)[1])) for value in values]}
        offset=max(0,int(request.get('offset',0)));count=min(200,max(1,int(request.get('count',50))))
        explicit=_values(request,'objectIdAndType') or _values(request,'mixMappingId');pending=False
        parents=_values(request,'parentMixId');parent=parents[0] if parents else None
        if explicit:values=explicit;total=len(values);values=values[offset:offset+count]
        else:
            rows,pending,groups=self.children(parent);total=len(rows)
            values=rows[offset:offset+count] if groups else [f'tivo:mx.{self.demand.remember(item)}' for item in rows[offset:offset+count]]
        bounds={'isTop':offset==0,'isBottom':offset+len(values)>=total and not pending}
        if request.get('format')=='idSequence':
            return dict(type='idSequence',objectIdAndType=[str((404<<32)|_mix_number(v)) for v in values],**bounds)
        return dict(type='mixMappingList',mixMapping=[self.mapping(v,offset+i,parent) for i,v in enumerate(values)],**bounds)


def reply(demand,request):
    with demand.lock:
        catalogue=getattr(demand,'_catchup_catalog',None)
        if catalogue is None:demand._catchup_catalog=catalogue=Catalogue(demand)
        return catalogue.reply(request)
