"""Measure actual received pixels and completed firmware-draw counts.

Use only during a specified animation; idle screen refresh is not animation
FPS. Dropped TCP observations are visible through source draw-counter gaps.
"""
import argparse,json,time,zlib,threading,statistics
from pathlib import Path
from linux_frames import LinuxFramebuffer
from tivo_remote import RemoteControl

def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--key',action='append',default=[])
    cli.add_argument('--seconds',type=float,default=3)
    cli.add_argument('--output',type=Path,required=True)
    cli.add_argument('--interval',type=float,default=0,help='spacing between specified keys; capture continues concurrently')
    args=cli.parse_args();frame=LinuxFramebuffer();remote=RemoteControl(31340)
    rows=[]
    try:
        pixels=frame.capture_pixels();baseline=frame.completed_frames
        previous=zlib.crc32(pixels[0]) if pixels else None
        start=time.perf_counter()
        def inputs():
            for i,key in enumerate(args.key):
                if i and args.interval:time.sleep(args.interval)
                remote.press(key)
        sender=threading.Thread(target=inputs);sender.start()
        deadline=start+args.seconds
        while time.perf_counter()<deadline:
            pixels=frame.capture_pixels()
            if pixels:
                now=time.perf_counter();checksum=zlib.crc32(pixels[0])
                rows.append({'seconds':round(now-start,6),'completed_draw':frame.completed_frames,
                    'changed_pixels':checksum!=previous,'crc32':checksum})
                previous=checksum
        elapsed=time.perf_counter()-start
        sender.join()
        changed=[r['seconds'] for r in rows if r['changed_pixels']]
        gaps=[b-a for a,b in zip(changed,changed[1:])]
        report={'keys':args.key,'requested_seconds':args.seconds,'elapsed_seconds':round(elapsed,3),
                'completed_draws':frame.completed_frames-baseline,'received_frames':len(rows),
                'changed_frames':sum(row['changed_pixels'] for row in rows),'frames':rows,
                'changed_frame_span_fps':round((len(changed)-1)/(changed[-1]-changed[0]),2) if len(changed)>1 else None,
                'median_changed_frame_ms':round(statistics.median(gaps)*1000,2) if gaps else None,
                'worst_changed_frame_ms':round(max(gaps)*1000,2) if gaps else None,
                'note':'Window includes idle time unless the selected action animates throughout.'}
        args.output.write_text(json.dumps(report,indent=2));print(json.dumps({k:v for k,v in report.items() if k!='frames'},indent=2))
    finally:frame.close();remote.close()

if __name__=='__main__':main()
