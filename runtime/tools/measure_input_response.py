"""Measure remote send to first changed completed frame, not polling FPS.

Run on a stable menu with alternating UP/DOWN. Other UI activity can also
change pixels, so these observations are not a full animation benchmark.
"""
import argparse
import json
from pathlib import Path
import statistics
import time
import zlib
from present_server import CompletedFramebuffer
from tivo_remote import RemoteControl


def measure(session,keys,timeout=3):
    frames=CompletedFramebuffer(session['completed_frame_file'])
    remote=RemoteControl(session.get('remote_port',31339))
    rows=[]
    try:
        first=frames.capture_pixels()
        if not first:raise ValueError('No completed firmware frame available')
        checksum=zlib.crc32(first[0])
        for key in keys:
            # Drain finished draws before sending the next measured key.
            pending=frames.capture_pixels()
            if pending:checksum=zlib.crc32(pending[0])
            before=time.perf_counter();remote.press(key)
            response=None
            while time.perf_counter()-before<timeout:
                frame=frames.capture_pixels()
                if frame:
                    value=zlib.crc32(frame[0])
                    if value!=checksum:
                        checksum=value;response=(time.perf_counter()-before)*1000;break
                time.sleep(.001)
            rows.append({'key':key,'first_changed_completed_frame_ms':response})
            time.sleep(.35)
    finally:
        remote.close();frames.close()
    values=[row['first_changed_completed_frame_ms'] for row in rows
            if row['first_changed_completed_frame_ms'] is not None]
    return {'measurement':'remote send to first changed completed frame',
            'timeouts':len(rows)-len(values),'median_ms':statistics.median(values) if values else None,
            'max_ms':max(values) if values else None,'samples':rows}


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('keys',nargs='+');cli.add_argument('--output',type=Path,required=True)
    cli.add_argument('--timeout',type=float,default=3)
    args=cli.parse_args()
    if not 0<args.timeout<=10:cli.error('timeout must be 0–10 seconds')
    session=json.loads(Path('research/brf/boot/active-session.json').read_text())
    result=measure(session,args.keys,args.timeout)
    args.output.write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps({k:v for k,v in result.items() if k!='samples'},indent=2))
