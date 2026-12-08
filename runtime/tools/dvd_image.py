"""Find the film inside a DVD image without downloading or mounting the disc.

A DVD's main title is a run of VTS_nn_1.VOB, VTS_nn_2.VOB ... files stored one
after another. Their MPEG-2 picture and sound need no conversion, so the bytes
can be read straight from the image when its server cannot convert the disc.
Copy-protected discs are left to the server.
"""
import re
import struct
from concurrent.futures import ThreadPoolExecutor

SECTOR=2048
MAX_DIRECTORY=1<<20
MIN_TITLE=64<<20


class DvdImageError(ValueError):
    pass


def _record(data,offset=0):
    length=data[offset]
    if length<34 or offset+length>len(data):raise DvdImageError('Damaged disc directory')
    sector,=struct.unpack_from('<I',data,offset+2);size,=struct.unpack_from('<I',data,offset+10)
    name=data[offset+33:offset+33+data[offset+32]].decode('ascii','replace').split(';')[0].upper()
    return length,sector,size,bool(data[offset+25]&2),name


def _directory(read,sector,size):
    if not 0<size<=MAX_DIRECTORY:raise DvdImageError('Unexpected disc directory size')
    data=read(sector*SECTOR,size);offset=0
    while offset<len(data):
        if not data[offset]:
            # Records never cross a sector; the rest of this one is padding.
            offset=(offset//SECTOR+1)*SECTOR;continue
        length,*row=_record(data,offset);offset+=length
        yield row


def scrambled(sector):
    """A protected sector keeps its pack header but hides the packet after it."""
    if sector[:4]!=b'\0\0\1\xba':raise DvdImageError('Not a DVD programme stream')
    at=14+(sector[13]&7)
    if sector[at:at+4]==b'\0\0\1\xbb':at+=6+struct.unpack_from('>H',sector,at+4)[0]
    stream=sector[at+3] if sector[at:at+3]==b'\0\0\1' and at+7<len(sector) else 0
    return (stream==0xbd or 0xc0<=stream<=0xef) and bool(sector[at+6]&0x30)


AUDIO={0:('ac3',0x80),2:('mp2',0x1c0),3:('mp2',0x1c0),4:('pcm_dvd',0xa0),6:('dts',0x88)}


def _bcd(value):
    return (value>>4)*10+(value&15)


def _index(data,sectors):
    """Length, sound tracks and time map from a title's VTS_nn_0.IFO."""
    if data[:12]!=b'DVDVIDEO-VTS':raise DvdImageError('Damaged DVD title index')
    word=lambda at:struct.unpack_from('>H',data,at)[0];long=lambda at:struct.unpack_from('>I',data,at)[0]
    table=long(0xcc)*SECTOR;best=None;chains={}
    for number in range(word(table)):
        chain=table+long(table+8+8*number+4)
        hours,minutes,seconds=(_bcd(value) for value in data[chain+4:chain+7]);length=hours*3600+minutes*60+seconds
        if best is None or length>best[0]:best=length,number,chain
        if length and word(chain+0xe8):chains.setdefault(long(chain+word(chain+0xe8)+8),length)
    if not best or not best[0]:raise DvdImageError('No DVD programme')
    length,number,chain=best;cells=chain+word(chain+0xe8);count=data[chain+3]
    rows=[(long(cells+24*n+8),long(cells+24*n+20)+1) for n in range(count)] if word(chain+0xe8) else []
    first,last=(rows[0][0],rows[-1][1]) if rows and all(a<b for a,b in rows) and all(
        one[1]<=two[0] for one,two in zip(rows,rows[1:])) and rows[-1][1]<=sectors else (0,sectors)
    audio=[]
    for n in range(min(8,word(0x202))):
        at=0x204+8*n;control=word(chain+0xc+2*n);kind=AUDIO.get(data[at]>>5)
        if not kind or not control&0x8000:continue
        language=data[at+2:at+4].decode('ascii','replace') if data[at]>>2&3==1 else ''
        audio.append({'Type':'Audio','Index':n+1,'Codec':kind[0],'Channels':(data[at+1]&7)+1,
            **({'Language':language} if re.fullmatch('[a-z]{2}',language) else {}),'_stream':kind[1]+(control>>8&7)})
    times=[]
    if long(0xd4):
        table=long(0xd4)*SECTOR
        if number<word(table):
            at=table+long(table+8+4*number);unit=data[at]
            if unit:times=[(0,first)]+[((n+1)*unit*1000,long(at+4+4*n)&0x7fffffff) for n in range(word(at+2))]
    if last-first<sectors//2 and len(chains)>1:
        # Several episodes: play the whole title instead of only its longest.
        first,last,times=0,sectors,[];length=sum(chains.values())
    return {'duration_ms':length*1000,'first':first,'last':last,'audio':audio,'times':times}


def main_title(read):
    """Where the longest title's film is, and what its own index says about it.

    read(offset,size) returns exactly those bytes of the image.
    """
    # A distant server can need seconds for each read: the file system and its
    # folders sit in the first megabyte.
    head=read(0,1<<20)
    near=lambda offset,size:head[offset:offset+size] if offset+size<=len(head) else read(offset,size)
    volume=near(16*SECTOR,SECTOR)
    if volume[:6]!=b'\1CD001':raise DvdImageError('No DVD file system')
    _,sector,size,folder,_=_record(volume[156:190])
    entry=next((row for row in _directory(near,sector,size) if row[2] and row[3]=='VIDEO_TS'),None)
    if not folder or entry is None:raise DvdImageError('No DVD video folder')
    titles,indexes={},{}
    for sector,size,folder,name in _directory(near,entry[0],entry[1]):
        match=re.fullmatch(r'VTS_(\d\d)_(\d)\.(VOB|IFO)',name)
        if not match or folder or not size:continue
        if match[3]=='IFO':indexes[match[1]]=sector,size
        elif match[2]!='0':titles.setdefault(match[1],[]).append((int(match[2]),sector,size))
    best=None
    for title,parts in titles.items():
        parts.sort();start=end=parts[0][1]
        for number,(part,sector,size) in enumerate(parts,1):
            if part!=number or sector!=end:break
            end+=(size+SECTOR-1)//SECTOR
        else:
            if title in indexes and (best is None or end-start>best[1]-best[0]):best=start,end,title
    if best is None or (best[1]-best[0])*SECTOR<MIN_TITLE:raise DvdImageError('No playable DVD title')
    start,end,title=best;sector,size=indexes[title]
    if size>MAX_DIRECTORY*2:raise DvdImageError('Unexpected DVD title index size')
    def protected(part):
        # The opening is often unprotected, so look further in.
        data=read((start+(end-start)*part//3)*SECTOR,32*SECTOR)
        return any(scrambled(data[n:n+SECTOR]) for n in range(0,len(data),SECTOR))
    with ThreadPoolExecutor(3) as pool:
        index=pool.submit(near,sector*SECTOR,size);checks=[pool.submit(protected,part) for part in (1,2)]
        if any(check.result() for check in checks):raise DvdImageError('The disc is copy protected')
        try:found=_index(index.result(),end-start)
        except (IndexError,struct.error):raise DvdImageError('Damaged DVD title index') from None
    if not found['audio']:raise DvdImageError('No supported DVD sound')
    return {**found,'start':start}


def byte_range(title,start_ms):
    """First byte and end of the film from this time on."""
    first,last=title['first'],title['last'];at=first
    if start_ms>0:
        known=[sector for when,sector in title['times'] if when<=start_ms]
        if title['times'] and start_ms<=title['times'][-1][0]+60000:at=known[-1]
        else:at=first+int((last-first)*min(start_ms/title['duration_ms'],.999))
        if not first<=at<last:at=first
    return (title['start']+at)*SECTOR,(title['start']+last)*SECTOR


def playable_source(source,title):
    """The server's listing with what is really on the disc."""
    others=[row for row in source.get('MediaStreams') or [] if isinstance(row,dict) and (
        row.get('Type')=='Subtitle' and row.get('IsExternal'))]
    video={'Type':'Video','Index':0,'Codec':'mpeg2video'}
    return {**source,'MediaStreams':[video,*title['audio'],*others],'DefaultAudioStreamIndex':title['audio'][0]['Index'],
            'RunTimeTicks':title['duration_ms']*10_000,'_dvd':title}
