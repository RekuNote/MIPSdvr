"""Capture the actual PCM transport silently, separated by channel/format."""
import argparse,array,json,math,socket,struct,time,wave
from pathlib import Path
from firmware_audio import decode,HEADER,PacketSource

def capture(directory,seconds,tcp_port=None):
    directory=Path(directory);directory.mkdir(parents=True,exist_ok=True)
    streams={};until=time.monotonic()+seconds
    with PacketSource(tcp_port) as source:
        while time.monotonic()<until:
            incoming=source.packet()
            if incoming is None:continue
            data,peer=incoming
            try:channel,seq,fmt,pcm=decode(data)
            except ValueError:continue
            key=(channel,*fmt)
            if key not in streams:
                filename='channel-'+('-'.join(map(str,key)))+'.wav'
                output=wave.open(str(directory/filename),'wb')
                output.setparams((fmt[2],fmt[1]//8,fmt[0],0,'NONE','not compressed'))
                streams[key]={'output':output,'file':filename,'packets':0,'bytes':0,
                              'peak':0,'energy':0,'samples':0,'flags':HEADER.unpack_from(data)[5]}
            state=streams[key];state['output'].writeframesraw(pcm)
            state['packets']+=1;state['bytes']+=len(pcm)
            if fmt[1]==16:
                values=array.array('h',pcm)
                state['peak']=max(state['peak'],max(map(abs,values),default=0))
                state['energy']+=sum(x*x for x in values);state['samples']+=len(values)
    report=[]
    for key,state in streams.items():
        state.pop('output').close();n=state.pop('samples');energy=state.pop('energy')
        state['rms']=math.sqrt(energy/n) if n else None;report.append(state)
    (directory/'capture.json').write_text(json.dumps(report,indent=2))
    return report

if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__);cli.add_argument('directory',type=Path)
    cli.add_argument('--seconds',type=float,default=15)
    cli.add_argument('--tcp-port',type=int);args=cli.parse_args()
    print(json.dumps(capture(args.directory,args.seconds,args.tcp_port),indent=2))
