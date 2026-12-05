"""PC folder libraries in the original firmware's Music & Photos contracts."""
import uuid, zlib
from desktop_libraries import Bridge, identity, native_id



AUDIO_TYPES={'mp3':'audio/mpeg','m4a':'audio/mp4','mp4':'audio/mp4','aac':'audio/aac'}

class MusicPhotos:
    def __init__(self,pc,bridge=None):
        self.pc=pc;self.bridge=bridge or Bridge()
        self.uuid=uuid.uuid5(uuid.NAMESPACE_URL,'opentivo:pc-dlna:'+identity(pc['id']))
    def root(self,kind):return f'uuid:{self.uuid}::pc-{kind}'
    def owns(self,key):return isinstance(key,str) and any(key==self.root(k) or key.startswith(self.root(k)+'::') for k in ('music','photos'))
    def hosts(self):
        rows=[]
        for kind,label,rank in [('music','Music on ',1),('photos','Photos on ',2)]:
            if kind not in self.pc['capabilities']:continue
            key=0x80000000|((zlib.crc32(self.uuid.bytes)&0x07ffffff)<<3)|rank
            rows.append(dict(type='knownHostItem',friendlyName=label+self.pc['name'],networkAddress='10.0.2.2',
                uniqueName=self.root(kind),platformName='OpenTiVo Desktop',softwareVersion='1',
                objectIdAndType=str((1462<<32)|key),service=[dict(type='knownHostService',name='_tivo-DLNA._tcp',
                    port=11440,protocol='http',property=[dict(type='keyValue',key='path',
                    value='/native/pc-libraries/'+self.pc['id']+'/description.xml')])]))
        return rows
    def parse(self,mix):
        if not self.owns(mix):raise KeyError('Unknown PC media root')
        kind='music' if mix.startswith(self.root('music')) else 'photos'
        key=mix[len(self.root(kind)):].removeprefix('::')
        if not key:return kind,'',''
        parts=key.split(':')
        if len(parts)!=3 or parts[0]!='library':raise KeyError('Unknown PC media folder')
        return kind,identity(parts[1]),identity(parts[2]) if parts[2] else ''
    def container(self,kind,library,parent,title,count=None):
        note=dict(type='dlnaObject',objectClass='container')
        if count is not None:note['childCount']=count
        return dict(type='mix',mixType='dlna',mixId=self.root(kind)+'::library:'+library+':'+parent,title=title,
                    leaf=False,root=False,screenType='twoColumnList',noteContainer=dict(type='mixNoteContainer',dlnaObjectForMix=note))
    def leaf(self,kind,item):
        key=item['native_id'];photo=kind=='photos'
        action='native-photo.jpg' if photo else 'native-music.mp3'
        mime='image/jpeg' if photo else 'audio/mpeg'
        url=self.bridge.media_url(key,'stream',guest=True).rsplit('/',1)[0]+'/'+action
        if not photo:
            # The original audio player plays only MP3/MP4/AAC and needs the
            # asset size (DlnaResourceUtil.hasAudioAssetSizeInfo /
            # MAX_AUDIO_SIZE_TO_PLAY), or it shows "Can't Play" without
            # fetching. Supported files are served as-is with their real
            # size; others are converted to 192 kb/s MP3 (estimated size).
            native=AUDIO_TYPES.get(str(item.get('container','')).lower().lstrip('.'))
            ext=str(item.get('container','')).lower().lstrip('.')
            if native:mime,url=native,self.bridge.media_url(key,'stream',guest=True)+'.'+ext
            size=int(item.get('size_bytes') or 0) if native else int((item.get('duration_seconds') or 0)*24000) or int(item.get('size_bytes') or 0)
        resource=dict(type='dlnaResource',accessURI=url,mimeType=mime,protocolInfo='http-get:*:'+mime+':*')
        if photo:resource.update(width=min(1280,item.get('width') or 1280),height=min(720,item.get('height') or 720))
        else:
            if size:resource['size']=size
            if item.get('duration_seconds'):resource['duration']=item['duration_seconds']
        note=dict(type='dlnaObject',objectClass='image' if photo else 'audio',resource=[resource])
        if photo:note['previewImageUrl']=url;note['thumbnailImageUrl']=url
        else:
            note['creator']=item.get('artist','');note['description']=item.get('album','')
            if item.get('has_art'):note['thumbnailImageUrl']=self.bridge.media_url(key,'art',guest=True)
        return dict(type='mix',mixType='dlna',mixId=self.root(kind)+'::library:'+item['library_id']+':'+item['id'],title=item['title'],
                    leaf=True,root=False,leafObjectType='dlnaObject',noteContainer=dict(type='mixNoteContainer',dlnaObjectForMix=note))
    def children(self,mix,offset,count):
        kind,library,parent=self.parse(mix)
        if not library:
            roots=[row for row in self.bridge.libraries(self.pc['id']) if row['kind']==kind]
            return [self.container(kind,row['id'],'',row['name'],row['item_count']) for row in roots[offset:offset+count]],len(roots)
        page=self.bridge.items(self.pc['id'],library,parent,offset,count)
        values=[]
        for item in page['items']:
            if item['type'] in ('Folder','MusicAlbum','MusicArtist'):
                values.append(self.container(kind,library,item['id'],item['title']))
            elif item['type']==('Photo' if kind=='photos' else 'Audio'):values.append(self.leaf(kind,item))
            else:raise ValueError('The PC returned an item outside the selected library kind')
        return values,page['total']
    def mapping_reply(self,mix,offset,count):
        children,total=self.children(mix,offset,count)
        return dict(type='mixMappingList',mixMapping=[dict(type='mixMapping',mixMappingId=row['mixId']+'::map',
            parentMixId=mix,childMixId=row['mixId'],childMix=row,displayRank=offset+i) for i,row in enumerate(children)],
            isTop=offset==0,isBottom=offset+len(children)>=total)
    def describe(self,mix):
        kind,library,parent=self.parse(mix)
        if not library:return dict(type='mix',mixType='dlna',mixId=mix,title=('Music on ' if kind=='music' else 'Photos on ')+self.pc['name'],
                                  leaf=False,root=True,noteContainer=dict(type='mixNoteContainer',dlnaObjectForMix=dict(type='dlnaObject',objectClass='container')))
        if not parent:
            row=next(row for row in self.bridge.libraries(self.pc['id']) if row['id']==library and row['kind']==kind)
            return self.container(kind,library,'',row['name'],row['item_count'])
        reply=self.bridge.resolve(native_id(self.pc['id'],parent));item=reply['item']
        if reply['device_id']!=self.pc['id'] or item['library_id']!=library:raise PermissionError('The selected library changed')
        return self.container(kind,library,parent,item['title']) if item['type'] in ('Folder','MusicAlbum','MusicArtist') else self.leaf(kind,item)
