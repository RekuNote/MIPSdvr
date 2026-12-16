"""Private presentation receipts for original native discovery card views."""
import hashlib,json,os,re,tempfile,time,uuid
from pathlib import Path

def capable():
    from jellyfin_discovery import session
    root=session()
    return root is not None and (root/'opente3-discovery-card-capability').is_file()

def scope(source,item):
    """Only an already authenticated catalog owner may select a card mode."""
    from jellyfin_library_cache import account_key
    providers=[(section,provider) for section,provider in
        getattr(source,'sources',[(getattr(source,'provider_section','jellyfin'),source)]) if hasattr(provider,'client')]
    owner=getattr(source,'owner',{}).get(uuid.UUID(item['Id']).hex)
    owner=owner or dict(providers).get(item.get('_server'))
    if owner is None and not hasattr(source,'sources') and len(providers)==1:owner=providers[0][1]
    if owner is None or not any(owner is provider for _,provider in providers):return None
    try:
        account_key(owner.client)
        keys=sorted((section,account_key(provider.client)) for section,provider in providers)
    except (AttributeError,ValueError,TypeError):return None
    return hashlib.sha256(json.dumps(keys,separators=(',',':')).encode()).hexdigest()

def publish(number,url,mode,source,item,directory=None):
    if type(number) is not int or not 0<number<0x80000000 or mode not in ('P','W'):return False
    match=re.fullmatch(r'http://10\.0\.2\.2:11405/art/([0-9a-f]{32})\.jpg',url)
    if not match:return False
    try:account=scope(source,item)
    except (ValueError,KeyError,TypeError):return False
    if account is None:return False
    if directory is None:
        from setup_linux_translation import data_root
        directory=data_root()/'jellyfin/native-myshows-previews'
    directory=Path(directory)
    def write(name,text):
        target=directory/name
        if target.is_symlink():raise ValueError('Presentation receipt is a link')
        with tempfile.NamedTemporaryFile(mode='w',prefix='.discovery-',dir=directory,delete=False) as output:
            pending=Path(output.name);output.write(text)
        try:pending.chmod(0o600);os.replace(pending,target)
        finally:pending.unlink(missing_ok=True)
    try:
        directory.mkdir(parents=True,exist_ok=True,mode=0o700)
        write('discovery.scope',account+'\n')
        write(f'{number}.discovery',f'1 {mode} {match[1]} {account} {int(time.time())+1200}\n')
        return True
    except (OSError,ValueError):return False

def image(data,title=None):
    """Keep existing wide crops; retain a portrait when no safe crop exists."""
    import io
    from PIL import Image,ImageOps
    from art_crop import crop_4x3,text_boxes,framing,enabled
    # Inspect orientation before decoding: wide artwork used to be fully
    # decoded here and then decoded again by crop_4x3.
    with Image.open(io.BytesIO(data)) as header:
        width,height=header.size
        if header.getexif().get(274) in (5,6,7,8):width,height=height,width
    if width>=height:return crop_4x3(data,title)
    from artwork_pixels import rgb
    cropping=enabled();opened=rgb(data,size=(960,1440),draft=not cropping)
    box=framing(opened.size,text_boxes(opened,title,content=data)) if cropping else None
    if box:result=opened.crop(box).resize((480,360),Image.Resampling.LANCZOS)
    else:result=ImageOps.contain(opened,(480,720),Image.Resampling.LANCZOS)
    output=io.BytesIO();result.save(output,'JPEG',quality=90);return output.getvalue()
