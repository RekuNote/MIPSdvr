"""Conservative PC-file metadata through the device's configured providers.

Search results never grant playback or create a recording. Ambiguous titles
remain unmatched, and series metadata is never presented as episode metadata.
"""
import re, unicodedata, uuid
from desktop_libraries import identity, text, number


def title_key(value):return re.sub(r'[^\w]+',' ',unicodedata.normalize('NFKC',value).casefold()).strip()


class Metadata:
    def __init__(self,media):self.media=media
    @staticmethod
    def request(value):
        if not isinstance(value,dict) or set(value)!={'kind','items'} or value.get('kind') not in ('Movie','Series','Episode'):
            raise ValueError('Choose a movie or television metadata request')
        items=value['items']
        if not isinstance(items,list) or not 1<=len(items)<=10:raise ValueError('Choose up to ten titles')
        result=[];seen=set()
        for item in items:
            if not isinstance(item,dict) or set(item)-{'id','title','year','season','episode','file_name','series_title','provider_ids'}:
                raise ValueError('Invalid metadata fields')
            key=identity(item['id']);name=text(item['title'])
            if key in seen or not name:raise ValueError('Choose distinct named titles')
            seen.add(key);row=dict(id=key,title=name)
            for field,maximum in [('year',2999),('season',10000),('episode',10000)]:
                if item.get(field) is not None:row[field]=number(item[field],maximum)
            if 'year' in row and row['year']<1000:raise ValueError('Invalid title year')
            for field in ('file_name','series_title'):
                if item.get(field):row[field]=text(item[field],255 if field=='file_name' else 300)
            if any(c in row.get('file_name','') for c in ('/','\\')):raise ValueError('File paths are not metadata')
            if item.get('provider_ids'):
                ids=item['provider_ids']
                if not isinstance(ids,dict) or len(ids)>3:raise ValueError('Invalid provider identities')
                clean={}
                for provider,keyvalue in ids.items():
                    if provider not in ('imdb','tmdb','tvdb') or not isinstance(keyvalue,str) or not re.fullmatch(r'tt[0-9]{4,12}' if provider=='imdb' else r'[1-9][0-9]{0,11}',keyvalue):
                        raise ValueError('Invalid provider identity')
                    clean[provider]=keyvalue
                row['provider_ids']=clean
            result.append(row)
        return dict(kind=value['kind'],items=result)
    @staticmethod
    def ids(item):return {str(k).casefold():str(v).casefold() for k,v in (item.get('ProviderIds') or {}).items() if str(k).casefold() in ('imdb','tmdb','tvdb')}
    @classmethod
    def agrees(cls,left,right):
        a,b=cls.ids(left),cls.ids(right);common=a.keys()&b.keys()
        return bool(common) and all(a[key]==b[key] for key in common) and not (left.get('ProductionYear') and right.get('ProductionYear') and left['ProductionYear']!=right['ProductionYear'])
    def episode(self,parent,row):
        entry,series=parent
        if series.get('_metadata_only') or row.get('season') is None or row.get('episode') is None:return None,False
        try:series_id=uuid.UUID(series['Id']).hex
        except (ValueError,KeyError,TypeError):return None,False
        matches=[];pending=False;complete=False
        # Use the existing selected-provider series/episode endpoint. An
        # unrelated title search is never proof of an episode relationship.
        for offset in range(0,2000,200):
            page=self.media.catalog(offset,200,'Movie','',entry['id'])
            pending|=bool(page.get('pending'))
            for candidate in page.get('items') or []:
                episode,_,_=self.media.resolve(candidate['id'])
                try:parent_id=uuid.UUID(episode.get('SeriesId','')).hex
                except (ValueError,TypeError):continue
                if (episode.get('Type')=='Episode' and parent_id==series_id and
                    episode.get('ParentIndexNumber')==row['season'] and episode.get('IndexNumber')==row['episode']):
                    matches.append((candidate,episode))
            if offset+len(page.get('items') or [])>=int(page.get('total') or 0):
                complete=not pending;break
            if pending:break
        return (matches[0] if complete and len(matches)==1 else None),pending
    def match(self,request):
        request=self.request(request);kind=request['kind'];result=[];pending=False
        for row in request['items']:
            reply=dict(id=row['id'],metadata_status='unmatched')
            # The API accepts a batch for transport efficiency; provider work
            # stays in the existing asynchronous bounded query workers.
            query=row.get('series_title') if kind=='Episode' else row['title']
            if not query:result.append(reply);continue
            page=self.media.catalog(0,50,'Series' if kind=='Episode' else kind,query)
            pending|=bool(page.get('pending'));candidates=[]
            for entry in page.get('items') or []:
                item,_,_=self.media.resolve(entry['id'])
                if item.get('Type')!=('Series' if kind=='Episode' else kind) or title_key(item.get('Name',''))!=title_key(query):continue
                if row.get('year') and item.get('ProductionYear')!=row['year']:continue
                if row.get('provider_ids') and not self.agrees({'ProviderIds':row['provider_ids']},item):continue
                candidates.append((entry,item))
            if len(candidates)>1 and not all(self.agrees(candidates[0][1],item) for _,item in candidates[1:]):
                reply['metadata_status']='ambiguous';result.append(reply);continue
            matched=candidates[0] if candidates else None
            if matched and kind=='Episode':
                matched,waiting=self.episode(matched,row);pending|=waiting
            if matched:
                entry,item=matched
                reply.update(metadata_status='matched',title=item['Name'])
                for field,target in [('Overview','description'),('ProductionYear','year'),('Genres','genres'),('OfficialRating','rating'),
                                     ('ParentIndexNumber','season'),('IndexNumber','episode')]:
                    if item.get(field):reply[target]=item[field]
                if re.fullmatch(r'/v1/media/[0-9a-f]{32}/art',entry.get('art_url','')):reply['art_url']=entry['art_url']
            result.append(reply)
        return dict(items=result,pending=pending)
