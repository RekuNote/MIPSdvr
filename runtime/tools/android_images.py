"""Fetch pinned WayDroid-ATV images directly from their author's release.

Images stay on the appliance. The source/MCT never mirrors these Android,
GApps, ARM-translation or Widevine payloads or includes initialized user data.
"""
import hashlib,json,os,shutil,stat,tempfile,urllib.request,zipfile
from pathlib import Path

RELEASE='20260403'
PROJECT='https://github.com/WayDroid-ATV/waydroid-androidtv-builds'
ASSETS={
 'VANILLA':('lineage-23.0-20260403-VANILLA-waydroid_tv_x86_64-system.zip',732856622,
             '87ab9e155d52e528ee361eb62c53a8df7338a97b195217d1c3e7fdb22ce8ec2f','system.img'),
 'GAPPS':('lineage-23.0-20260403-GAPPS-waydroid_tv_x86_64-system.zip',1001886694,
             'ddf5995f9104fe7164ad326def8bbed5cbf6340b55da5012e240b5855c44953b','system.img'),
 'VENDOR':('lineage-23.0-20260403-MAINLINE-waydroid_tv_x86_64-vendor.zip',218939865,
             '8b8b176c7d3b34719889f3c891d86b98af8dbbb2f737a970e89302fa3d0cf077','vendor.img')}

def download(row,cache,opener=urllib.request.urlopen):
    name,size,digest,member=row
    cache=Path(cache)
    if cache.is_symlink():raise ValueError('Invalid Android download cache')
    cache.mkdir(parents=True,mode=0o700,exist_ok=True)
    target=cache/(digest+'.zip')
    if target.is_symlink():raise ValueError('Invalid Android download cache')
    if target.exists():
        with target.open('rb') as stream:
            if target.stat().st_size==size and hashlib.file_digest(stream,'sha256').hexdigest()==digest:return target
        raise ValueError('Cached Android image does not match its release checksum')
    descriptor,pending=tempfile.mkstemp(prefix='.download-',dir=cache);pending=Path(pending)
    try:
        request=urllib.request.Request(PROJECT+'/releases/download/'+RELEASE+'/'+name,
            headers={'User-Agent':'MIPSdvr-AndroidTV/1','Accept':'application/octet-stream'})
        checksum=hashlib.sha256();total=0
        with os.fdopen(descriptor,'wb') as output,opener(request,timeout=60) as source:
            while block:=source.read(1024*1024):
                total+=len(block)
                if total>size:raise ValueError('Android image exceeds its published size')
                checksum.update(block);output.write(block)
        if total!=size or checksum.hexdigest()!=digest:raise ValueError('Android image checksum mismatch')
        pending.replace(target);return target
    finally:pending.unlink(missing_ok=True)

def extract_image(archive,member,destination):
    with zipfile.ZipFile(archive) as package:
        rows=package.infolist()
        if len(rows)!=1 or rows[0].filename!=member or rows[0].is_dir() or \
            stat.S_ISLNK(rows[0].external_attr>>16) or rows[0].file_size>8*1024**3:
            raise ValueError('Unexpected Android image archive layout')
        with package.open(rows[0]) as source,Path(destination).open('xb') as output:
            total=0
            while block:=source.read(1024*1024):
                total+=len(block)
                if total>rows[0].file_size:raise ValueError('Android image exceeds its ZIP metadata')
                output.write(block)
            if total!=rows[0].file_size:raise ValueError('Android image was truncated')

def prepare(variant='VANILLA',cache=Path('/var/cache/opentivo-android'),destination=Path('/etc/waydroid-extra/images')):
    if variant not in ('VANILLA','GAPPS'):raise ValueError('Choose an Android TV image type')
    destination=Path(destination)
    if destination.is_symlink():raise ValueError('Invalid Android image directory')
    if destination.exists() and any(destination.iterdir()):raise RuntimeError('Existing custom Android images were kept; review them before changing the runtime')
    system=download(ASSETS[variant],cache);vendor=download(ASSETS['VENDOR'],cache)
    destination.mkdir(parents=True,mode=0o755,exist_ok=True)
    expanded=0
    for archive,member in ((system,'system.img'),(vendor,'vendor.img')):
        with zipfile.ZipFile(archive) as package:
            info=package.getinfo(member)
            if not 0<info.file_size<=8*1024**3:raise ValueError('Invalid Android image expanded size')
            expanded+=info.file_size
    # Waydroid init may copy both custom images into its image store. Budget
    # that second copy now, rather than fail with a partial image on a small disk.
    if shutil.disk_usage(destination).free<2*expanded+512*1024**2:
        raise RuntimeError('Insufficient space for Android images and initialization')
    with tempfile.TemporaryDirectory(prefix='.opentivo-atv-',dir=destination.parent) as temporary:
        stage=Path(temporary)
        for archive,member in ((system,'system.img'),(vendor,'vendor.img')):
            extract_image(archive,member,stage/member);(stage/member).chmod(0o644)
        for name in ('system.img','vendor.img'):(stage/name).replace(destination/name)
    return {'source_project':PROJECT,'release':RELEASE,'variant':variant,
            'system_sha256':ASSETS[variant][2],'vendor_sha256':ASSETS['VENDOR'][2]}
