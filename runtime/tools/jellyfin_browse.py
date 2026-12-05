"""Available library picks for the firmware's original Browse categories.

Read the selected accounts' local indexes. Metadata-only search suggestions,
missing files and empty series never become recommendations.
"""
import math
import zlib

CATEGORIES={
    'tivo:mx.2147482996':('Featured',None,'featured'),
    'tivo:mx.2147482995':('Recently Added',None,'recent'),
    'tivo:mx.2147482994':('Top Rated',None,'rated'),
    'tivo:mx.2147482998':('Movies','Movie','quality'),
    'tivo:mx.2147482997':('TV Shows','Series','quality'),
}

def score(item):
    """Use the provider's community score, or critic percent on the same scale."""
    for name,scale in (('CommunityRating',10),('CriticRating',100)):
        value=item.get(name)
        if type(value) in (int,float) and math.isfinite(value) and 0<=value<=scale:
            return float(value)*10/scale
    return None

COMMUNITY_VALID="json_type(body,'$.CommunityRating') IN ('integer','real') AND json_extract(body,'$.CommunityRating') BETWEEN 0 AND 10"
CRITIC_VALID="json_type(body,'$.CriticRating') IN ('integer','real') AND json_extract(body,'$.CriticRating') BETWEEN 0 AND 100"
RATING_SQL=("CASE WHEN "+COMMUNITY_VALID+" THEN json_extract(body,'$.CommunityRating') "
            "WHEN "+CRITIC_VALID+" THEN json_extract(body,'$.CriticRating')/10.0 ELSE NULL END")
CRITIC_SQL="CASE WHEN "+CRITIC_VALID+" THEN json_extract(body,'$.CriticRating')/10.0 ELSE -1 END"

def available(item):
    if not isinstance(item,dict) or item.get('_metadata_only') or not item.get('Name'):return False
    if not item.get('ProviderIds') or any(item.get(k) is True for k in ('IsPlaceHolder','IsVirtualItem','IsMissing')):return False
    if item.get('CanPlay') is False or item.get('PlayAccess') in ('None','Denied'):return False
    if item.get('Type')=='Series':
        episodes=item.get('RecursiveItemCount')
        if type(episodes) is not int:episodes=item.get('ChildCount')
        return type(episodes) is int and episodes>0
    if item.get('Type')!='Movie':return False
    for media in item.get('MediaSources') or []:
        kind=str(media.get('VideoType') or '').lower()
        if kind in ('dvd','bluray'):continue
        if kind=='iso' and str(media.get('IsoType') or '').lower()!='bluray':continue
        if media.get('SupportsDirectPlay') is False and media.get('SupportsTranscoding') is False:continue
        streams=media.get('MediaStreams') or item.get('MediaStreams') or []
        if any(s.get('Type')=='Video' and not s.get('IsAttachedPic') for s in streams):return True
    return False

def sql_query(mode):
    """Static SQL fragments only; callers never interpolate a UI value."""
    if mode not in ('featured','recent','rated','quality'):raise ValueError('Unknown Browse category order')
    where="""COALESCE(json_extract(body,'$.IsPlaceHolder'),0)=0
      AND COALESCE(json_extract(body,'$.IsVirtualItem'),0)=0
      AND COALESCE(json_extract(body,'$.IsMissing'),0)=0
      AND COALESCE(json_extract(body,'$.CanPlay'),1)<>0
      AND COALESCE(json_extract(body,'$.PlayAccess'),'Full') NOT IN ('None','Denied')
      AND ((kind='Series' AND (CASE WHEN json_type(body,'$.RecursiveItemCount')='integer'
          THEN json_extract(body,'$.RecursiveItemCount') ELSE COALESCE(json_extract(body,'$.ChildCount'),0) END)>0)
       OR (kind='Movie' AND EXISTS (SELECT 1 FROM json_each(body,'$.MediaSources') AS media
           WHERE lower(COALESCE(json_extract(media.value,'$.VideoType'),'')) NOT IN ('dvd','bluray')
             AND (lower(COALESCE(json_extract(media.value,'$.VideoType'),''))<>'iso'
                  OR lower(COALESCE(json_extract(media.value,'$.IsoType'),''))='bluray')
             AND (COALESCE(json_extract(media.value,'$.SupportsDirectPlay'),1)<>0
                  OR COALESCE(json_extract(media.value,'$.SupportsTranscoding'),1)<>0)
             AND EXISTS (SELECT 1 FROM json_each(CASE WHEN json_array_length(json_extract(media.value,'$.MediaStreams'))>0
                          THEN json_extract(media.value,'$.MediaStreams')
                          ELSE COALESCE(json_extract(body,'$.MediaStreams'),'[]') END) AS stream
                         WHERE json_extract(stream.value,'$.Type')='Video'
                           AND COALESCE(json_extract(stream.value,'$.IsAttachedPic'),0)=0))))"""
    if mode=='recent':order="COALESCE(json_extract(body,'$.DateCreated'),json_extract(body,'$.PremiereDate'),'') DESC"
    else:
        if mode=='rated':where+=' AND ('+RATING_SQL+')>=7'
        order='('+RATING_SQL+') IS NULL,('+RATING_SQL+') DESC,('+CRITIC_SQL+') DESC'
    if mode=='featured':
        where+=" AND COALESCE(json_extract(body,'$.UserData.Played'),0)=0 AND (kind<>'Movie' OR COALESCE(json_extract(body,'$.UserData.PlayCount'),0)=0)"
    return where,order+(',sort,id' if mode=='recent' else ',id,sort')

def sort_key(item,mode):
    name=str(item.get('SortName') or item.get('Name') or '').casefold()
    end=(str(item.get('_server') or ''),item['Id'],name)
    if mode=='recent':
        # ISO dates have the same chronological lexical order. A negative
        # character tuple permits descending dates with ascending title ties.
        return (tuple(-ord(c) for c in str(item.get('DateCreated') or item.get('PremiereDate') or '')),)+end
    rating=score(item)
    from jellyfin_recommendations import critic
    if mode=='featured':
        priority=item.get('_browse_priority')
        if type(priority) not in (int,float) or not math.isfinite(priority):priority=rating if rating is not None else -100
        return (-priority,-critic(item))+end
    relevance=item.get('_browse_affinity',0) if mode=='rated' else 0
    return (rating is None,-rating if rating is not None else 0,-critic(item),-relevance)+end

def page(source,titles,category,offset,count):
    _,kind,mode=CATEGORIES[category]
    values=[];pending=False
    for section,owner in getattr(source,'sources',[(getattr(source,'provider_section','jellyfin'),source)]):
        read=getattr(owner,'cached_page',None)
        if read:
            result=read(0,200,kinds=[kind] if kind else None,curation=mode)
        elif not hasattr(owner,'client'):
            result=owner.library_page(0,200,kinds=[kind] if kind else None)
        else:result=None
        if result is None:pending=True;continue
        pending|=bool(result.get('Pending'))
        rows=[i for i in result.get('Items') or [] if available(i) and (not kind or i.get('Type')==kind)
              and (mode!='rated' or score(i) is not None and score(i)>=7)]
        marker=getattr(source,'_mark',None)
        values.extend(marker(section,owner,rows) if marker else rows)
    values.sort(key=lambda i:sort_key(i,mode))
    selected=[];seen=set()
    for item in values:
        work=titles.add(item)
        if work in seen:continue
        seen.add(work);selected.append(item)
        if len(selected)>=200:break
    return {'Items':selected[offset:offset+count],'TotalRecordCount':len(selected),
            'Pending':pending,'Cached':True}

def details(item):
    """Optional schema-backed facts for the original Browse preview pane."""
    from myshows_metadata import TV,MPAA
    result={};rating=str(item.get('OfficialRating') or '').upper().strip()
    if rating in TV:result['tvRating']=TV[rating]
    elif rating in MPAA:result['mpaaRating']=MPAA[rating]
    genres=list(dict.fromkeys(g.strip() for g in item.get('Genres') or []
                if isinstance(g,str) and g.strip()))[:12]
    if genres:
        result['category']=[{'type':'category','categoryId':'tivo:ca.'+str(0x1e000000|
            (zlib.crc32(g.casefold().encode())&0xffffff)),'label':g} for g in genres]
    roles={'Actor':'actor','Director':'director','Writer':'writer','Producer':'producer'}
    credits=[]
    for person in item.get('People') or []:
        name=person.get('Name');role=roles.get(person.get('Type'))
        if not isinstance(name,str) or not name.strip() or not role:continue
        # Keep the supplied full name intact. The original formatter joins
        # its optional first/middle/last components; splitting is unnecessary.
        credit={'type':'credit','first':name.strip(),'role':role}
        if person.get('Role'):credit['characterName']=str(person['Role'])[:160]
        credits.append(credit)
        if len(credits)>=12:break
    if credits:result['credit']=credits
    return result
