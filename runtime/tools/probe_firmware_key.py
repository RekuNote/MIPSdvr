"""Capture an original firmware key transition, including its decoded plane."""
import argparse,json,threading,time,zlib
from pathlib import Path
from PIL import Image
from linux_frames import LinuxFramebuffer
from linux_video import LinuxVideoPlane
from tivo_remote import RemoteControl
from video_plane import composite


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('key')
    cli.add_argument('--seconds',type=float,default=8)
    cli.add_argument('--output',type=Path,required=True)
    args=cli.parse_args();args.output.mkdir(parents=True,exist_ok=True)
    stop=threading.Event();latest=[None]
    def video_reader():
        plane=LinuxVideoPlane()
        try:
            while not stop.is_set():
                value=plane.capture()
                if value is not None:latest[0]=value
        finally:plane.close()
    worker=threading.Thread(target=video_reader,daemon=True);worker.start()
    frame=LinuxFramebuffer();remote=RemoteControl(31340);rows=[]
    try:
        baseline=frame.capture_pixels()
        if baseline is None:raise RuntimeError('No completed firmware frame received')
        pixels,pitch=baseline;time.sleep(.25)
        composite(pixels,(frame.width,frame.height),pitch,latest[0]).save(args.output/'before.png')
        start=time.monotonic();remote.press(args.key);remote.close()
        previous=None;next_capture=0;count=0
        while time.monotonic()-start<args.seconds:
            update=frame.capture_pixels();elapsed=time.monotonic()-start
            if update is not None:pixels,pitch=update
            crc=zlib.crc32(pixels);video=latest[0]
            if crc==previous and elapsed<next_capture:continue
            previous=crc;next_capture=elapsed+1;count+=1
            name=f'{count:03d}.png'
            composite(pixels,(frame.width,frame.height),pitch,video).save(args.output/name)
            Image.frombytes('RGBA',(frame.width,frame.height),pixels,'raw','ARGB',pitch,1).save(args.output/f'{count:03d}-osd.png')
            rows.append({'seconds':round(elapsed,3),'image':name,'completed_frame':frame.completed_frames,
                         'video':{key:video[key] for key in ('visible','frames','pts90k','rect')} if video else None})
        (args.output/'trace.json').write_text(json.dumps({'key':args.key,'captures':rows},indent=2))
        print(json.dumps({'key':args.key,'captures':len(rows),'last':rows[-1] if rows else None}))
    finally:
        stop.set();worker.join(timeout=2);frame.close();remote.close()


if __name__=='__main__':main()
