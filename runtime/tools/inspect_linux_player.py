"""Read bounded player/session state from this translation session only.

No guest memory is changed. Reports scalar IDs and presence of native metadata;
media URLs, payload strings and connection secrets are never read or exported.
"""
import argparse,json,struct,sys
from pathlib import Path

DATA=Path('/mnt/d/OpenTE3-Translation')


def elf_symbols(path):
    data=path.read_bytes()
    if data[:6]!=b'\x7fELF\x01\x02':raise ValueError('Expected original MIPS o32 ELF')
    h=struct.unpack_from('>HHIIIIIHHHHHH',data,16)
    sections=[struct.unpack_from('>10I',data,h[5]+i*h[10]) for i in range(h[11])]
    result={}
    for section in sections:
        if section[1] not in (2,11):continue
        strings=sections[section[6]]
        for at in range(section[4],section[4]+section[5],section[9]):
            name,value,size,info,other,index=struct.unpack_from('>IIIBBH',data,at)
            if not name or not index:continue
            start=strings[4]+name
            result[data[start:data.index(b'\0',start)].decode('ascii',errors='replace')]=value
    return result


def inspect():
    session=json.loads((DATA/'viewer-session.json').read_text())
    if not session.get('running') or session.get('engine')!='qemu-linux-user':
        raise RuntimeError('No active original-binary translation session')
    folder=DATA/'linuxfs/sessions'/session['session_id']
    pid=json.loads((folder/'namespace.json').read_text())['child_pid']
    namespace=(Path('/proc')/str(pid)/'ns/mnt').readlink()
    adapter=elf_symbols(DATA/'adapters/libopente3-linux-user.so')
    clients=elf_symbols(DATA/'linuxfs/firmware/lib/libmediabusclients.so')
    result={'session_id':session['session_id'],'controllers':[],'players':[],'listeners':[]}
    for proc in Path('/proc').iterdir():
        if not proc.name.isdigit():continue
        try:
            if (proc/'ns/mnt').readlink()!=namespace:continue
            args=(proc/'cmdline').read_bytes().split(b'\0')
            if args[0]!=b'/.opente3/qemu-mips':continue
            role=next((v for v in ('myworld','SiHost') if ('/tvbin/'+v).encode() in args),None)
            if role is None:continue
            maps=[]
            for line in (proc/'maps').read_text().splitlines():
                fields=line.split(maxsplit=5)
                low,high=(int(v,16) for v in fields[0].split('-'))
                maps.append((low,high,fields[1],fields[5] if len(fields)>5 else ''))
            def base(path):return next(low for low,high,flags,name in maps if name==path)
            with (proc/'mem').open('rb',buffering=0) as memory:
                def word(at):
                    memory.seek(at);return struct.unpack('>I',memory.read(4))[0]
                clock=base('/.opente3/clock.so')
                if role=='myworld':
                    result['adapter']={name:bool(word(clock+adapter[name])) for name in
                        ('live_channel','original_player_event','original_ip_vod_active') if name in adapter}
                player=word(clock+adapter['live_controller'])
                if player:
                    op=word(player+160);channel=word(player+660)
                    result['controllers'].append({'role':role,'host_pid':int(proc.name),
                        'id':word(player+216),'state':hex(word(player+16)),
                        'operation':word(op+12) if op else None,
                        'control_owner_present':bool(word(player+664)),
                        'channel_present':bool(channel)})
                if role!='SiHost':continue
                library=base('/lib/libmediabusclients.so')
                pointers={struct.pack('>I',library+clients['_ZTV19TvVideoPlayerClient']+8):'players',
                    struct.pack('>I',library+clients['_ZTV27TvVideoOutputListenerClient']+8):'listeners'}
                for low,high,flags,path in maps:
                    if not (flags.startswith('rw') and '/SYSV' in path and
                            0x2d200000<=low<high<=0x32000000):continue
                    memory.seek(low);data=memory.read(high-low)
                    for pattern,kind in pointers.items():
                        at=0
                        while True:
                            at=data.find(pattern,at)
                            if at<0:break
                            obj=low+at;at+=4
                            if obj%4:continue
                            if kind=='players':
                                result[kind].append({'id':(word(obj+40)<<32)|word(obj+44)})
                            else:
                                state=word(obj+72);now=word(obj+76)
                                channel=word(now+16) if now else 0
                                number=word(channel+60) if channel else 0
                                result[kind].append({'raw_player_type':word(state+16) if state else None,
                                    'channel_number':number&65535 if channel else None,
                                    'showing_present':bool(word(now+28)) if now else False})
        except (OSError,StopIteration,struct.error):continue
    return result


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--output',type=Path)
    args=cli.parse_args()
    if sys.platform!='linux':cli.error('Run as root inside Debian')
    result=inspect()
    if args.output:args.output.write_text(json.dumps(result,indent=2))
    print(json.dumps(result,indent=2))
