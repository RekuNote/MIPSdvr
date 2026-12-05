"""Measure decoded firmware video and PCM silently; save actual composite."""
import argparse,array,json,threading,time,zlib
from pathlib import Path
from firmware_audio import PacketSource,decode
from linux_frames import LinuxFramebuffer
from linux_video import LinuxVideoPlane
from video_plane import composite

def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--seconds',type=float,default=5);cli.add_argument('--output',type=Path,required=True)
    args=cli.parse_args();stop=threading.Event();audio={}
    def capture_audio():
        try:
            with PacketSource(11415) as source:
                while not stop.is_set():
                    packet=source.packet()
                    if packet is None:continue
                    channel,sequence,fmt,pcm=decode(packet[0])
                    row=audio.setdefault(str(channel),dict(packets=0,bytes=0,format=fmt,peak=0,sequence_gaps=0))
                    if row.get('last_sequence') is not None and sequence!=(row['last_sequence']+1)&0xffffffff:row['sequence_gaps']+=1
                    row['last_sequence']=sequence;row['packets']+=1;row['bytes']+=len(pcm)
                    if fmt[1]==16:row['peak']=max(row['peak'],max(map(abs,array.array('h',pcm)),default=0))
        except (OSError,ValueError) as error:audio['error']=type(error).__name__
    thread=threading.Thread(target=capture_audio,daemon=True);thread.start()
    video=LinuxVideoPlane();samples=[];previous=None;latest=None;start=time.perf_counter()
    try:
        while time.perf_counter()-start<args.seconds:
            frame=video.capture()
            if frame is None:continue
            latest=frame
            if not frame['visible']:continue
            crc=zlib.crc32(frame['pixels'])
            samples.append({'seconds':round(time.perf_counter()-start,4),'source_frame':frame['frames'],
                'pts90k':frame['pts90k'],'crc32':crc,'changed':previous!=crc})
            previous=crc
        elapsed=time.perf_counter()-start
        report={'elapsed_seconds':round(elapsed,3),'video_samples':len(samples),'changed_video_samples':sum(s['changed'] for s in samples),
            'decoded_frame_count':samples[-1]['source_frame'] if samples else 0,'audio':audio,'samples':samples,
            'note':'Decoded video FPS is separate from firmware UI animation FPS; audio capture is silent.'}
        if len(samples)>1:
            span=samples[-1]['seconds']-samples[0]['seconds']
            report['source_video_fps']=round((samples[-1]['source_frame']-samples[0]['source_frame'])/span,2)
            report['received_video_fps']=round((len(samples)-1)/span,2)
        osd=LinuxFramebuffer()
        try:
            pixels,pitch=osd.capture_pixels()
            composite(pixels,(osd.width,osd.height),pitch,latest).save(args.output.with_suffix('.png'))
        finally:osd.close()
        args.output.write_text(json.dumps(report,indent=2))
        print(json.dumps({k:v for k,v in report.items() if k!='samples'},indent=2))
    finally:stop.set();thread.join(timeout=2);video.close()

if __name__=='__main__':main()
