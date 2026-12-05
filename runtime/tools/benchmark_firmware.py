"""Measure completed firmware presents separately from changing pixel bytes."""
import argparse
import json
from pathlib import Path
import statistics
import struct
import threading
import time
import zlib
from tivo_remote import send
from vm_framebuffer import VmFramebuffer


def run(session, duration, buttons, output):
    captures, changed, costs, counts = [], [], [], []
    stop = threading.Event()
    start = time.perf_counter()

    def keys():
        for key in buttons:
            if stop.wait(.8):
                break
            send([key], session.get('remote_port', 31339))

    worker = threading.Thread(target=keys, daemon=True)
    worker.start()
    if session.get('completed_frame_file'):
        from present_server import CompletedFramebuffer
        source = CompletedFramebuffer(session['completed_frame_file'])
    else:
        source = VmFramebuffer(session)
    crc = None
    last = None
    try:
        while time.perf_counter() - start < duration:
            before = time.perf_counter()
            frame = source.capture_pixels()
            now = time.perf_counter()
            costs.append((now-before)*1000)
            count = source.completed_frames
            if count is not None and count != last:
                counts.append((now-start, count))
                last = count
            if frame:
                raw, pitch = frame
                captures.append(now-start)
                new_crc = zlib.crc32(raw)
                if new_crc != crc:
                    changed.append(now-start)
                    crc = new_crc
                if output and len(captures) == 1:
                    from PIL import Image
                    Image.frombytes('RGBA',(getattr(source,'width',1280),getattr(source,'height',720)),
                                    raw,'raw','ARGB',pitch,1).save(output.with_suffix('.png'))
            time.sleep(max(0, 1/240 - (time.perf_counter()-before)))
    finally:
        stop.set()
        worker.join()
        source.close()
    result = {
        'duration_seconds': time.perf_counter()-start, 'capture_count': len(captures),
        'unique_pixel_states': len(changed), 'completed_frame_counter_available': bool(counts),
        'capture_ms_median': statistics.median(costs),
        'capture_ms_p95': sorted(costs)[int(len(costs)*.95)],
        'completed_frame_samples': counts, 'changed_pixel_times': changed,
    }
    if len(counts)>1:
        result['completed_presents_per_second'] = (counts[-1][1]-counts[0][1])/(counts[-1][0]-counts[0][0])
    if output:
        output.write_text(json.dumps(result,indent=2))
    print(json.dumps({k:v for k,v in result.items() if not isinstance(v,list)},indent=2))


if __name__ == '__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--seconds',type=float,default=10)
    cli.add_argument('--keys',nargs='*',default=[])
    cli.add_argument('--output',type=Path)
    args=cli.parse_args()
    session=json.loads(Path('research/brf/boot/active-session.json').read_text())
    run(session,args.seconds,args.keys,args.output)
