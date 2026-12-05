"""Merge verified local copies into original native My Shows queries.

Native recordings, folders and filters remain original Mind objects. Only
completed local copies are supplied by this module; no remote inventory runs.
"""
from copy import deepcopy
import threading
import uuid

MAX_PREFIX=4096
MAX_LOCAL=512


def values(value):
    return value if isinstance(value,list) else [] if value is None else [value]


def number(value):
    try:
        text=str(value)
        value=int(text.rsplit('.',1)[-1])
        return value & 0xffffffff if 0<=value<2**64 else None
    except (ValueError,TypeError):return None


def row_id(row,kind):
    if kind=='recordingSearch':return row.get('recordingId')
    return row.get('myShowsItemId')


def object_id(row,kind):
    identity=row_id(row,kind)
    if isinstance(identity,str) and identity.startswith('tivo:rc.'):
        return str((18<<32)|number(identity))
    if kind=='myShowsItemSearch' and isinstance(identity,str) and identity.startswith('tivo:cl.'):
        return str((313<<32)|number(identity))
    return None


class NativeDownloads:
    def __init__(self,provider,items=None):
        self.provider=provider
        self.items=items or self._disk_items
        self.lock=threading.RLock()
        self.snapshot=(frozenset(),{},frozenset())

    @property
    def leaves(self):return self.snapshot[0]
    @property
    def groups(self):return self.snapshot[1]
    @property
    def owned(self):return self.snapshot[2]

    @staticmethod
    def _disk_items():
        from jellyfin_downloads import Downloads
        return Downloads().items()

    def refresh(self):
        # This method runs only inside adapter.reply's worker thread. Never
        # hold this lock while asking original Mind for an upstream response.
        with self.lock:return self._refresh()

    def _refresh(self):
        rows=[item for item in self.items()[:MAX_LOCAL] if item.get('_local_download') and
              item.get('Type') in ('Movie','Episode','Video','Recording')]
        leaves=[];groups={}
        for item in rows:
            n=self.provider.remember(item);leaves.append(n)
            if item.get('Type')=='Episode' and item.get('SeriesName'):
                identity=item.get('SeriesId') or uuid.uuid5(uuid.NAMESPACE_URL,
                    'opentivo:dvr-series:'+str(item.get('_server',''))+':'+item['SeriesName'].strip().casefold()).hex
                try:identity=uuid.UUID(identity).hex
                except (ValueError,TypeError):continue
                groups.setdefault(identity,[]).append(n)
        folders={}
        for identity,children in groups.items():
            if len(children)<2:continue
            latest=max((self.provider.records[n] for n in children),
                       key=lambda r:r.get('DateCreated') or r.get('StartDate') or '')
            folder=self.provider.remember({**latest,'Id':identity,'Name':latest['SeriesName'],'Type':'Series',
                'RecursiveItemCount':len(children),'ChildCount':len(children),'_children':children,
                'UserData':{'UnplayedItemCount':sum(not self.provider.records[n].get('UserData',{}).get('Played',False)
                                                  for n in children)}})
            folders[folder]=children
        self.snapshot=(frozenset(leaves),{n:tuple(children) for n,children in folders.items()},
                       frozenset(leaves)|frozenset(folders))
        return leaves

    def explicit(self,request):
        kind=request.get('type')
        fields=('objectIdAndType','myShowsItemId') if kind=='myShowsItemSearch' else (
            'recordingId','recordingIdForResolve','contentId','collectionId','objectIdAndType')
        present=[field for field in fields if request.get(field) not in (None,'',[])]
        if len(present)>1:return None,None
        if not present:return None,[]
        field=present[0];requested=values(request[field])
        if len(requested)>MAX_LOCAL:return None,None
        return field,requested

    def owns(self,identity,field):
        n=number(identity)
        if n not in self.owned:return False
        text=str(identity)
        if field=='objectIdAndType':
            try:kind=int(text)>>32
            except ValueError:return False
            return kind==(313 if n in self.groups else 18)
        if field=='myShowsItemId':
            return text.startswith('tivo:cl.' if n in self.groups else 'tivo:rc.')
        if field in ('recordingId','recordingIdForResolve'):return text.startswith('tivo:rc.') and n in self.leaves
        return text.startswith('tivo:ct.' if field=='contentId' else 'tivo:cl.')

    @staticmethod
    def query_supported(request):
        if request.get('categoryId') or request.get('recordingFilterId'):return False
        if request.get('filter') or request.get('filterType'):return False
        if any(request.get(key) for key in ('collectionType','recordingType','source','minStartTime','maxStartTime')):return False
        order=values(request.get('orderBy'))
        if order not in ([],['title'],['startTime']):return False
        if request.get('format') not in (None,'record','idSequence'):return False
        states={str(value).casefold().replace('_','') for value in values(request.get('state'))}
        if states-{'complete','completed','inprogress','scheduled','cancelled','canceled','error','deleted'}:return False
        try:
            offset=int(request.get('offset',0));count=int(request.get('count',100))
        except (ValueError,TypeError):return False
        return 0<=offset and 1<=count<=1000 and offset+count<=MAX_PREFIX

    def claims(self,kind,request):
        if kind not in ('myShowsItemSearch','recordingSearch') or not isinstance(request,dict):return False
        # handles() calls this on the asyncio reader. It must never lock, read
        # files, publish IDLs, or wait for a worker that awaits native_reader.
        if not self.query_supported(request):return False
        field,requested=self.explicit(request)
        if requested is None:return False
        if field:
            local=any(self.owns(identity,field) for identity in requested)
            mixed=any(not self.owns(identity,field) for identity in requested)
            return local and (not mixed or callable(getattr(self.provider,'native_reader',None)))
        if kind=='recordingSearch':return False
        parent=request.get('parentMyShowsItemId')
        if parent:return number(parent) in self.groups and self.owns(parent,'myShowsItemId')
        # The worker verifies disk copies. With none, it forwards this exact
        # original query unchanged, so no native inventory is replaced.
        return callable(getattr(self.provider,'native_reader',None))

    def _native(self,request):
        reader=getattr(self.provider,'native_reader',None)
        if not callable(reader):raise ValueError('Original native inventory is unavailable')
        return reader(deepcopy(request))

    def local_rows(self,request,body_id):
        parent=request.get('parentMyShowsItemId')
        if parent:
            selected=list(self.groups.get(number(parent),[]))
        elif request.get('flatten'):
            selected=sorted(self.leaves)
        else:
            folder_for={n:folder for folder,children in self.groups.items() for n in children}
            selected=list(dict.fromkeys(folder_for.get(n,n) for n in sorted(self.leaves)))
        states={str(v).casefold().replace('_','') for v in values(request.get('state'))}
        if states and not states&{'complete','completed'}:selected=[]
        return [self.provider.item(n,body_id) for n in selected]

    def _explicit_reply(self,request,body_id,field,requested):
        kind=request['type'];key='myShowsItem' if kind=='myShowsItemSearch' else 'recording'
        reply_type='myShowsItemList' if kind=='myShowsItemSearch' else 'recordingList'
        remote=[v for v in requested if not self.owns(v,field)]
        base={};by_identity={};native_wire={}
        if remote:
            for at in range(0,len(remote),50):
                chunk=remote[at:at+50]
                query={**request,field:chunk,'offset':0,'count':len(chunk)}
                query.pop('format',None)
                base=self._native(query)
                if not isinstance(base,dict) or base.get('type')!=reply_type or not isinstance(base.get(key),list):return base
                if len(base[key])!=len(chunk):return self._native(request)
                by_identity.update((str(identity),row) for identity,row in zip(chunk,base[key]))
                if request.get('format')=='idSequence':
                    if field=='objectIdAndType':wire=chunk
                    else:
                        sequence=self._native({**query,'format':'idSequence'})
                        if not isinstance(sequence,dict) or sequence.get('type')!='idSequence':return sequence
                        wire=sequence.get('objectIdAndType',[])
                        if len(wire)!=len(chunk):return self._native(request)
                    native_wire.update((str(identity),str(w)) for identity,w in zip(chunk,wire))
        ordered=[]
        states={str(v).casefold().replace('_','') for v in values(request.get('state'))}
        include_local=not states or bool(states&{'complete','completed'})
        for value in requested:
            n=number(value)
            if self.owns(value,field):
                if not include_local:continue
                children=self.groups.get(n,[n]) if kind=='recordingSearch' else [n]
                for child in children:
                    row=self.provider.recording(child,body_id) if kind=='recordingSearch' else self.provider.item(child,body_id)
                    ordered.append((object_id(row,kind),row))
            elif str(value) in by_identity:ordered.append((native_wire.get(str(value)),by_identity[str(value)]))
        offset=max(0,int(request.get('offset',0)));count=min(1000,max(1,int(request.get('count',100))))
        page=ordered[offset:offset+count]
        return self._format(request,{**base,'type':reply_type,key:[row for _,row in page],
            'isTop':offset==0,'isBottom':offset+len(page)>=len(ordered)},kind,page)

    @staticmethod
    def _sort_key(row,title):
        if title:return str(row.get('title') or '').casefold()
        return str(row.get('startTime') or '')

    def _inventory_reply(self,request,body_id):
        offset=int(request.get('offset',0));count=int(request.get('count',100))
        needed=offset+count;native=[];base={};bottom=True
        if not request.get('parentMyShowsItemId'):
            for at in range(0,needed,50):
                size=min(50,needed-at)
                query={**request,'offset':at,'count':size,'format':'idSequence'}
                query.pop('responseTemplate',None)
                reply=self._native(query)
                if not isinstance(reply,dict) or reply.get('type')!='idSequence' or not isinstance(reply.get('objectIdAndType'),list):return reply
                identities=reply['objectIdAndType']
                if len(identities)>size or any(number(identity) is None for identity in identities):return self._native(request)
                if identities:
                    resolve={**request,'objectIdAndType':identities}
                    for key in ('offset','count','format'):resolve.pop(key,None)
                    base=self._native(resolve)
                    if not isinstance(base,dict) or base.get('type')!='myShowsItemList' or not isinstance(base.get('myShowsItem'),list):return base
                    rows=base['myShowsItem']
                    if len(rows)!=len(identities) or any(not isinstance(row,dict) for row in rows):return self._native(request)
                    native.extend((str(identity),row) for identity,row in zip(identities,rows))
                bottom=bool(reply.get('isBottom')) or len(identities)<size
                if bottom:break
        local=self.local_rows(request,body_id)
        native_ids={row_id(r,'myShowsItemSearch') for _,r in native}
        local=[r for r in local if row_id(r,'myShowsItemSearch') not in native_ids]
        title=values(request.get('orderBy'))==['title']
        local.sort(key=lambda r:self._sort_key(r,title),reverse=not title)
        # Insert local copies without reordering original native rows/folders.
        merged=list(native)
        for row in local:
            wanted=self._sort_key(row,title);place=len(merged)
            for at,(_,current) in enumerate(merged):
                actual=self._sort_key(current,title)
                if (wanted<actual if title else wanted>actual):place=at;break
            merged.insert(place,(object_id(row,'myShowsItemSearch'),row))
        page=merged[offset:offset+count]
        return self._format(request,{**base,'type':'myShowsItemList','myShowsItem':[row for _,row in page],
            'isTop':offset==0,'isBottom':bottom and offset+len(page)>=len(merged)},'myShowsItemSearch',page)

    @staticmethod
    def _format(request,reply,kind,pairs=None):
        if request.get('format')!='idSequence':return reply
        key='myShowsItem' if kind=='myShowsItemSearch' else 'recording'
        ids=[identity for identity,_ in pairs] if pairs is not None else [object_id(row,kind) for row in reply[key]]
        if any(identity is None for identity in ids):raise ValueError('Unsupported native item identity')
        return {'type':'idSequence','objectIdAndType':ids,'isTop':reply.get('isTop',True),
                'isBottom':reply.get('isBottom',True)}

    def reply(self,request,body_id):
        self.refresh()
        if not self.leaves:return self._native(request)
        field,requested=self.explicit(request)
        if requested is None:return self._native(request)
        if field:return self._explicit_reply(request,body_id,field,requested)
        return self._inventory_reply(request,body_id)
