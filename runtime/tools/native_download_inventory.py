"""Merge verified copies and explicit bookmarks into native My Shows queries.

Native recordings, folders and filters remain original Mind objects. Only
completed local copies and user-selected bookmarks are supplied here. No
library inventory or automatic library-to-My-Shows import runs.
"""
from copy import deepcopy
from datetime import datetime,timezone
import math
import re
import threading
import time
import uuid

from native_genres import owned_category_ids,programme_labels

MAX_PREFIX=4096
MAX_LOCAL=512
FILTER_KINDS=frozenset(('category','episodicShows','suggestions','goingAwaySoon','partiallyViewed','videoProviders','otherBodies'))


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
    if kind=='myShowsItemSearch' and isinstance(identity,str) and identity.startswith('tivo:ctl.'):
        return str((12<<32)|number(identity))
    if isinstance(identity,str) and identity.startswith('tivo:rc.'):
        return str((18<<32)|number(identity))
    if kind=='myShowsItemSearch' and isinstance(identity,str) and identity.startswith('tivo:cl.'):
        return str((17<<32)|number(identity))
    return None


def bookmark_projection(n,item,record,body_id,*,collection=None,episode_count=None):
    """A saved series is a collection group; its stored locator stays separate."""
    series=item['Type']=='Series'
    row={'type':'myShowsItem','myShowsItemId':f'tivo:{"cl" if series else "ctl"}.{n}',
         'bodyId':body_id,'collectionId':record['collectionId'],
         'title':item['Name'],'description':item.get('Overview',''),
         'collectionType':'series' if series else 'movie','isFolder':series,
         'count':1,'startTime':record['createDate'],
         **({'movieYear':item['ProductionYear']} if item.get('ProductionYear') else {})}
    # The My Shows info pane reads artwork and text from the item's image
    # list and collectionForCollectionId; a bare movie row showed neither.
    images=(collection or {}).get('image')
    if images:row['image']=images
    if not series:
        # MdoUtil.isMovie looks only for this attribute; without it the info
        # pane has no type for the row and stays empty.
        row['attribute']=['movie']
        if record.get('contentId'):row['contentId']=record['contentId']
        if collection:row.update(levelOfDetail='medium',collectionForCollectionId=collection)
        return row
    if episode_count is None:
        episode_count=next((item[key] for key in ('RecursiveItemCount','ChildCount')
                            if type(item.get(key)) is int and item[key]>=0),0)
    unplayed=(item.get('UserData') or {}).get('UnplayedItemCount')
    row.update(attribute=['tvSeries'],count=max(0,episode_count),
               newItemCount=unplayed if type(unplayed) is int and unplayed>=0 else 0,
               levelOfDetail='medium',collectionForCollectionId=collection or
               dict(type='collection',collectionId=record['collectionId'],collectionType='series',
                    title=item['Name'],description=item.get('Overview','')))
    return row


class NativeDownloads:
    def __init__(self,provider,items=None):
        self.provider=provider
        self.items=items or self._disk_items
        self.lock=threading.RLock()
        self.snapshot=(frozenset(),{},frozenset())
        self.bookmarks={}
        self.filter_snapshot=(0,{})
        self.category_ids=owned_category_ids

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
        self.bookmarks=self._saved_bookmarks()
        return leaves

    def _saved_bookmarks(self):
        """Resolve only IDs the user explicitly saved; never enumerate a library.

        Run in the reply worker, not claims()/the socket reader. A removed or
        unavailable saved title must not discard other bookmarks or recordings.
        """
        catalog=getattr(self.provider,'on_demand',None)
        records=getattr(catalog,'bookmarks',{})
        if not isinstance(records,dict) or not records:return {}
        from jellyfin_myshows_display import bookmark_row
        result={}
        for key,record in list(records.items())[:MAX_LOCAL]:
            n=number(key)
            if n is None or not 0x20000000<=n<0x40000000 or not isinstance(record,dict):continue
            try:
                catalog.ensure_item(n);item=catalog.items[n]
                if item.get('Type') not in ('Movie','Series'):continue
                if item['Type']=='Series':record.pop('contentId',None)
                maker=getattr(catalog,'bookmark_item',None)
                result[n]=bookmark_row(maker(n,'-') if maker else bookmark_projection(n,item,record,'-'))
            except (OSError,ValueError,KeyError,TypeError):continue
        return result

    def bookmark(self,n,body_id):
        return {**self.bookmarks[n],'bodyId':body_id}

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
        text=str(identity)
        if n in self.bookmarks:
            series=self.bookmarks[n].get('collectionType')=='series'
            if field=='objectIdAndType':
                try:return int(text)>>32==(17 if series else 12)
                except ValueError:return False
            return field=='myShowsItemId' and text.startswith('tivo:cl.' if series else 'tivo:ctl.')
        if n not in self.owned:return False
        if field=='objectIdAndType':
            try:kind=int(text)>>32
            except ValueError:return False
            return kind==(17 if n in self.groups else 18)
        if field=='myShowsItemId':
            return text.startswith('tivo:cl.' if n in self.groups else 'tivo:rc.')
        if field in ('recordingId','recordingIdForResolve'):return text.startswith('tivo:rc.') and n in self.leaves
        return text.startswith('tivo:ct.' if field=='contentId' else 'tivo:cl.')

    @staticmethod
    def query_supported(request):
        for key,prefix in (('categoryId','ca'),('recordingFilterId','rfs')):
            if any(not isinstance(v,str) or not re.fullmatch(r'tivo:'+prefix+r'\.[0-9]+',v)
                   for v in values(request.get(key))):return False
        if any(kind not in FILTER_KINDS for kind in values(request.get('filterType'))):return False
        for entry in values(request.get('filter')):
            if isinstance(entry,str):
                if not re.fullmatch(r'tivo:rfs\.[0-9]+',entry):return False
            elif not isinstance(entry,dict) or entry.get('filterType') not in FILTER_KINDS:return False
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
        if parent:
            n=number(parent)
            return (n in self.groups or n in self.bookmarks and self.bookmarks[n].get('collectionType')=='series') and self.owns(parent,'myShowsItemId')
        # The worker verifies disk copies. With none, it forwards this exact
        # original query unchanged, so no native inventory is replaced.
        return callable(getattr(self.provider,'native_reader',None))

    def _native(self,request):
        reader=getattr(self.provider,'native_reader',None)
        if not callable(reader):raise ValueError('Original native inventory is unavailable')
        return reader(deepcopy(request))

    def _filter_specs(self,request):
        """Resolve original filter IDs in the worker, retaining native queries."""
        entries=list(values(request.get('filter')))+list(values(request.get('recordingFilterId')))
        entries.extend({'filterType':kind} for kind in values(request.get('filterType')))
        if request.get('categoryId'):
            entries.append({'filterType':'category','source':{'categoryId':values(request['categoryId'])}})
        if not entries:return []
        references=[entry for entry in entries if isinstance(entry,str)]
        if references:
            stamp,known=self.filter_snapshot
            if time.monotonic()-stamp>30 or any(identity not in known for identity in references):
                query={key:deepcopy(request[key]) for key in ('bodyId','schemaVersion') if key in request}
                reply=self._native({**query,'type':'recordingFilterSearch','offset':0,'count':50})
                if not isinstance(reply,dict) or reply.get('type')!='recordingFilterList':return None
                rows=reply.get('recordingFilter',[])
                if not isinstance(rows,list) or len(rows)>100:return None
                known={row['recordingFilterId']:row for row in rows if isinstance(row,dict) and
                       isinstance(row.get('recordingFilterId'),str)}
                self.filter_snapshot=(time.monotonic(),known)
            entries=[known.get(entry) if isinstance(entry,str) else entry for entry in entries]
        mapping=None;result=[]
        for entry in entries:
            if not isinstance(entry,dict) or entry.get('filterType') not in FILTER_KINDS:return None
            kind=entry['filterType'];labels=set()
            if kind=='category':
                sources=values(entry.get('source'))
                identities=[identity for source in sources if isinstance(source,dict)
                            for identity in values(source.get('categoryId'))]
                if not identities or any(not isinstance(identity,str) or
                    not re.fullmatch(r'tivo:ca\.[0-9]+',identity) for identity in identities):return None
                if mapping is None:mapping=self.category_ids()
                if any(identity not in mapping for identity in identities):return None
                labels={mapping[identity] for identity in identities}
            result.append((kind,labels))
        return result

    def _facts(self,n):
        if n in self.groups:return [self.provider.records[child] for child in self.groups[n]]
        if n in self.bookmarks:
            catalog=getattr(self.provider,'on_demand',None)
            return [getattr(catalog,'items',{}).get(n,{})]
        return [self.provider.records.get(n,{})]

    def _matches_filters(self,n,specs):
        if specs is None:return False
        facts=self._facts(n)
        for kind,labels in specs:
            if kind=='category':matched=any(labels.intersection(programme_labels(item)) for item in facts)
            elif kind=='episodicShows':matched=any(item.get('Type') in ('Series','Episode') for item in facts)
            elif kind=='suggestions':matched=any(item.get('IsSuggestion') is True for item in facts)
            elif kind=='goingAwaySoon':
                matched=False
                for item in facts:
                    try:
                        expiry=datetime.fromisoformat(item['ExpirationDate'].replace('Z','+00:00'))
                        matched|=expiry.tzinfo is not None and expiry>datetime.now(timezone.utc)
                    except (KeyError,ValueError,TypeError,AttributeError):pass
            elif kind=='partiallyViewed':
                matched=False
                for item in facts:
                    user=item.get('UserData') or {};position=user.get('PlaybackPositionTicks')
                    duration=item.get('RunTimeTicks')
                    matched|=(type(position) in (int,float) and math.isfinite(position) and position>0 and not user.get('Played') and
                              (type(duration) not in (int,float) or 0<position<duration))
            else:
                # Provider/device nodes belong to the original discovery flow;
                # a local title is not a fabricated device or provider folder.
                matched=False
            if not matched:return False
        return True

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
        include=not states or bool(states&{'complete','completed'})
        if not include:selected=[]
        specs=self._filter_specs(request)
        rows=[self.provider.item(n,body_id) for n in selected if self._matches_filters(n,specs)]
        if include and not parent and request['type']=='myShowsItemSearch':
            rows.extend(self.bookmark(n,body_id) for n in self.bookmarks if self._matches_filters(n,specs))
        return rows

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
        specs=self._filter_specs(request)
        for value in requested:
            n=number(value)
            if self.owns(value,field):
                if not include_local or not self._matches_filters(n,specs):continue
                if kind=='myShowsItemSearch' and n in self.bookmarks:
                    row=self.bookmark(n,body_id);ordered.append((object_id(row,kind),row));continue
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
                if not isinstance(reply,dict) or reply.get('type')!='idSequence':return reply
                # Original Trio omits an empty repeated field. An absent ID
                # array is empty; explicit null/malformed values stay errors.
                identities=reply.get('objectIdAndType',[])
                if not isinstance(identities,list):return reply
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
        if not self.leaves and not self.bookmarks:return self._native(request)
        field,requested=self.explicit(request)
        if requested is None:return self._native(request)
        if field:return self._explicit_reply(request,body_id,field,requested)
        return self._inventory_reply(request,body_id)
