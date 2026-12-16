"""Jellyfin channel logos for the original guide (see native/channel_logos.c).

Before NPK starts: download each Jellyfin channel's logo as
<data>/jellyfin/logos/<major>.png (served to the firmware as
/.opente3/logos/<major>.png) and set NpkDb.CsChannel.logoIndex to <major> for
MIPSdvr-owned channels that have one. Channels without a Jellyfin logo keep a
NULL logoIndex, so the guide shows the name as before.
"""
import json
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.error import HTTPError
from urllib.request import Request, urlopen

MAX_AGE = 7 * 24 * 3600
# Guide channel column (TvDbSize 11): about 35 px rows at 1280x720.
GUIDE_BOX = (120, 30)


def fit_image(original,box=GUIDE_BOX):
    """Trim only blank outer padding, then fit the complete channel mark."""
    from PIL import Image,ImageChops,ImageOps
    if (not 0<original.width<=4096 or not 0<original.height<=4096 or
            original.width*original.height>4194304):raise ValueError('Channel logo exceeds image bounds')
    image=original.convert('RGBA');alpha=image.getchannel('A')
    bounds=alpha.getbbox()
    if bounds:image=image.crop(bounds)
    # Some providers put a small mark in an opaque white/black canvas.
    # Trim that matte only when the entire border agrees on one colour.
    if image.getchannel('A').getextrema()==(255,255):
        width,height=image.size;rgb=image.convert('RGB');background=rgb.getpixel((0,0))
        edges=([rgb.getpixel((x,0)) for x in range(width)]+
               [rgb.getpixel((x,height-1)) for x in range(width)]+
               [rgb.getpixel((0,y)) for y in range(height)]+
               [rgb.getpixel((width-1,y)) for y in range(height)])
        if all(max(abs(a-b) for a,b in zip(pixel,background))<=6 for pixel in edges):
            difference=ImageChops.difference(rgb,Image.new('RGB',image.size,background))
            channels=difference.split()
            mask=ImageChops.lighter(ImageChops.lighter(channels[0],channels[1]),channels[2])
            bounds=mask.point(lambda value:255 if value>12 else 0).getbbox()
            if bounds:
                # Keep a source pixel around low-contrast antialiasing.
                left,top,right,bottom=bounds
                image=image.crop((max(0,left-1),max(0,top-1),min(width,right+1),min(height,bottom+1)))
    return ImageOps.contain(image,box,Image.Resampling.LANCZOS)


def fit(original, target):
    """Scale a logo to fit GUIDE_BOX, keeping its shape and transparency."""
    from PIL import Image
    with Image.open(original) as source:image=fit_image(source)
    temporary = target.with_suffix('.tmp')
    image.save(temporary, 'PNG', compress_level=1)
    temporary.replace(target)


def _fetch(client, item_id, path):
    # A number can acquire a different channel when migrating an old lineup.
    # The old cache was keyed only by number, so it could show another logo.
    identity = path.with_suffix('.identity')
    try:
        same_channel = identity.read_text() == item_id
    except OSError:
        same_channel = False
    if same_channel and path.is_file() and time.time() - path.stat().st_mtime < MAX_AGE:
        return True
    from media_server_http import request_url
    request = Request(request_url(client,f'Items/{item_id}/Images/Primary',maxHeight=96,format='Png'))
    request.add_unredirected_header('Authorization', client.authorization)
    try:
        with urlopen(request, timeout=8) as response:
            data = response.read(1024 * 1024 + 1)
            if not response.headers.get_content_type().startswith('image/') or len(data) > 1024 * 1024:
                return same_channel and path.is_file()
    except HTTPError:
        return False          # no logo in Jellyfin
    except OSError:
        return same_channel and path.is_file() # retain only this channel's logo
    temporary = path.with_suffix('.tmp')
    temporary.write_bytes(data)
    temporary.replace(path)
    pending_identity = identity.with_suffix('.identity.tmp')
    pending_identity.write_text(item_id)
    pending_identity.replace(identity)
    return True


def prepare(data, source, entries):
    folder = data / 'jellyfin/logos'
    folder.mkdir(parents=True, exist_ok=True)
    client = getattr(source, 'client', None)
    if client is None or not entries:
        return 0
    jobs = {}
    for entry in entries:
        major = entry['number'][0] if entry.get('number') else None
        if major and entry.get('id'):
            jobs[major] = entry['id']
    # Which channel each <major>.png was prepared for; a kept logo must still
    # belong to the same channel after a lineup renumbering.
    try:
        owners = json.loads((folder / 'owners.json').read_text())
        if not isinstance(owners, dict):
            owners = {}
    except (OSError, ValueError):
        owners = {}
    originals = folder / 'original'
    originals.mkdir(exist_ok=True)
    with ThreadPoolExecutor(8) as pool:
        found = dict(zip(jobs, pool.map(lambda m: _fetch(client, jobs[m], originals / f'{m}.png'), jobs)))
    for major, ok in found.items():
        target = folder / f'{major}.png'
        if ok:
            try:
                fit(originals / f'{major}.png', target)
            except (OSError, ValueError):
                found[major] = False
        # A failed fetch (Jellyfin rate-limits image requests) must not delete
        # the logo already prepared for this channel number, or the guide shows
        # names instead until a later boot fetches it again (Release54).
        if (not found[major] and target.is_file() and not target.is_symlink()
                and owners.get(str(major)) == jobs[major]):
            found[major] = True
        if found[major]:
            owners[str(major)] = jobs[major]
        else:
            target.unlink(missing_ok=True)
            owners.pop(str(major), None)
    try:
        pending = folder / 'owners.json.tmp'
        pending.write_text(json.dumps(owners, sort_keys=True))
        pending.replace(folder / 'owners.json')
    except OSError:
        pass
    database = data / 'linuxfs/runtime/db/NpkDb.sqlite'
    if not database.is_file():
        return 0
    with sqlite3.connect(database) as db:
        db.execute('UPDATE CsChannel SET logoIndex=NULL WHERE channelSourceId=1 AND (channelBits&256)!=0')
        db.executemany('UPDATE CsChannel SET logoIndex=? WHERE channelSourceId=1 AND (channelBits&256)!=0 '
                       'AND majorNumber=?', [(m, m) for m, ok in found.items() if ok])
    count = sum(found.values())
    print(f'OPENTE3_CHANNEL_LOGOS {count}/{len(found)}', flush=True)
    return count
