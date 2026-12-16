"""Copy completed original DirectFB draws while their producer waits for ACK.

Only QEMU's verified Nexus heap is read. No guest pixels are generated here.
The viewer reads the immutable host snapshot, never a buffer being drawn into.
"""
import argparse
import json
import mmap
import os
from pathlib import Path
import socket
import struct
import time
import zlib
import re
from frame_receiver import HEADER, PIXEL_OFFSET, SIZE, WIDTH, HEIGHT, STRIDE

PACKET = struct.Struct('>7I')
COMMIT_PACKET = struct.Struct('>8I')
HEAP_SIZES = (48 * 1024 * 1024, 128 * 1024 * 1024)

class LinuxHeap:
    """Read only the selected translation session's Nexus shared-memory file."""
    def __init__(self,path):
        self.file=Path(path).open('rb')
        if self.file.seek(0,2) not in HEAP_SIZES:
            self.file.close()
            raise ValueError('Unexpected Linux Nexus heap size')
        self.memory=mmap.mmap(self.file.fileno(),0,access=mmap.ACCESS_READ)
    def read_heap(self,offset,length):
        if not 0<=offset<=offset+length<=len(self.memory):raise ValueError('Read outside Linux Nexus heap')
        return self.memory[offset:offset+length]
    def close(self):self.memory.close();self.file.close()


class NativeDrawOwners:
    """Prefer the original producer's finished draw over hardware work blits.

    Original init logs identify the process, so no PID is baked into the
    presenter. This is event-source selection, not black-frame filtering:
    a legitimate black compositor or Encore frame is still presented.
    """
    def __init__(self):
        self.silicon=set();self.hd=set();self.completed_silicon=set();self.path=None;self.offset=0;self.tail=''
        self.presented_size=None

    def update(self,path):
        path=Path(path)
        if path!=self.path:
            self.path=path;self.offset=0;self.tail='';self.silicon.clear();self.hd.clear();self.completed_silicon.clear()
        try:
            with path.open('r',encoding='utf-8',errors='replace') as log:
                if path.stat().st_size<self.offset:
                    self.offset=0;self.tail='';self.silicon.clear();self.hd.clear();self.completed_silicon.clear()
                log.seek(self.offset);chunk=log.read();self.offset=log.tell()
            lines=(self.tail+chunk).split('\n');self.tail=lines.pop()
            for line in lines:
                match=re.search(r'TmkInit\[(\d+)\].*TOTAL for SiHost\b',line)
                if match:self.silicon.add(int(match[1]))
                match=re.search(r'(?:TmkInit|FlashApp)\[(\d+)\].*\btcdui\b',line)
                if match:self.hd.add(int(match[1]))
        except OSError:
            pass

    def cache_maintenance(self,owner,mode,boundary=0,size=None):
        # Suspend releases Encore's mode before the next UI has completed its
        # draw. The mode=0 Checkpoint fallback and primary work copies can then
        # expose a 720x480 scratch/scanout surface over the last HD frame. Only
        # an original SiHost Update or classic Display completion may perform
        # that downgrade. Genuine SD commits switch immediately, including
        # black frames; initial SD output does not require a previous HD draw.
        if boundary==0 and size==(720,480) and self.presented_size==(1280,720):
            return True
        if boundary==2:
            # Original classic MwOsdScreen::Display has its own completed
            # surface boundary; it is not Silicon Update or cache work.
            # A resumed Encore owner supersedes a late classic packet.
            return mode&255!=2
        if mode&255!=2:return False
        if boundary==1:
            self.completed_silicon.add(owner)
            return False
        # Once the original Update boundary is available, the compositor's
        # individual clear/copy operations are intermediate work too. Keeping
        # them exposed makes Guide flash between its clear and completed draw.
        return owner in self.silicon or bool(self.completed_silicon)


def read_held_pixels(source, sequence, offset, pitch, width, height, owner):
    guard = source.read_heap(86356, 32)
    if struct.unpack('>8I', guard) != (0x4f545048, sequence, offset, pitch, width, height, owner, 1):
        raise ValueError('The producer is no longer holding this draw')
    pixels = source.read_heap(offset, pitch * height)
    if source.read_heap(86356, 32) != guard:
        raise ValueError('The producer resumed before capture completed')
    return pixels


def pack_rows(pixels,pitch,width,height):
    stride=width*4
    if pitch==stride:return pixels
    return b''.join(pixels[y*pitch:y*pitch+stride] for y in range(height))


def run(session_path, output, port=11404, trace=None,tcp_port=None,events=None,cache_captures=None):
    output.parent.mkdir(parents=True, exist_ok=True)
    source = None
    stamp = None
    roles = None
    generation = 0
    owners=NativeDrawOwners()
    startup=None
    event_log=events.open('a',buffering=1) if events else None
    network=None
    cache_crc={};cache_sequence=0
    if tcp_port:
        from linux_frames import FrameServer
        network=FrameServer(tcp_port)
    # Windows cannot truncate a file while an attached viewer maps it. Keep
    # the fixed-size exchange file across presentation-server restarts.
    with output.open('r+b' if output.exists() else 'w+b') as file, socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
        if not file.seek(0,2):file.truncate(SIZE)
        elif file.tell()!=SIZE:raise ValueError('Unexpected completed-frame exchange file size')
        memory = mmap.mmap(file.fileno(), SIZE, access=mmap.ACCESS_WRITE)
        previous=HEADER.unpack(memory[:HEADER.size])
        if previous[0]==b'OTFB':generation=previous[3]&~1
        udp.bind(('127.0.0.1', port))
        udp.settimeout(.1)
        print(f'OPENTE3_COMPLETED_FRAME_SERVER_READY port={port}', flush=True)
        try:
            while True:
                held_candidate=None;peer=None
                try:packet,peer=udp.recvfrom(64)
                except socket.timeout:
                    if startup is None or not startup.pending:continue
                    try:
                        session=json.loads(session_path.read_text())
                        linux_heap=session.get('linux_user_heap')
                        info='' if linux_heap else Path(session['process_info']).read_text()
                        # A restarted runtime cannot inherit an old held draw.
                        if (linux_heap or session['scratch_disk'],info)!=stamp:continue
                        owners.update(session['serial_log'])
                        held_candidate=startup.retry(owners)
                    except (OSError,ValueError,KeyError):continue
                    if held_candidate is None:continue
                if held_candidate is None:
                    if len(packet) not in (PACKET.size,COMMIT_PACKET.size):continue
                    boundary=0
                    if len(packet)==COMMIT_PACKET.size:
                        magic,sequence,offset,pitch,width,height,owner,boundary=COMMIT_PACKET.unpack(packet)
                    else:magic,sequence,offset,pitch,width,height,owner=PACKET.unpack(packet)
                    if (magic != 0x4f544650 or (width, height) not in
                            ((WIDTH, HEIGHT), (720, 480)) or not width*4 <= pitch <= 8192 or pitch%4
                            or offset < 86400 or offset + pitch * height > max(HEAP_SIZES)):continue
                else:
                    pixels,(width,height),owner,boundary,context=held_candidate
                    sequence,offset,pitch=context
                started = time.perf_counter()
                try:
                    if held_candidate is None:
                        session = json.loads(session_path.read_text())
                        linux_heap=session.get('linux_user_heap')
                        info = '' if linux_heap else Path(session['process_info']).read_text()
                        current = (linux_heap or session['scratch_disk'], info)
                        if current != stamp:
                            if source: source.close()
                            if linux_heap:source=LinuxHeap(linux_heap)
                            else:
                                from vm_framebuffer import VmFramebuffer
                                source = VmFramebuffer(session)
                            stamp = current
                        if current != roles:
                            # Keep these after a missed draw in the same session:
                            # re-reading a long boot log took longer than the
                            # producer holds a frame, so every later draw was
                            # missed too and the screen stayed black.
                            roles = current
                            owners=NativeDrawOwners()
                            from startup_frames import StartupFrames
                            startup=StartupFrames(session.get('first_run',False)) if session.get('hold_boot_frame') else None
                        owners.update(session['serial_log'])
                        mode=struct.unpack('>I',source.read_heap(86388,4))[0]
                    if held_candidate is None and owners.cache_maintenance(owner,mode,boundary,(width,height)):
                        # Diagnostic only: examine original cache pixels without
                        # publishing a partial surface as a completed frame.
                        cached=read_held_pixels(source,sequence,offset,pitch,width,height,owner) if cache_captures else None
                        udp.sendto(struct.pack('>2I',0x4f54414b,sequence),peer)
                        if cached is not None:
                            cached=pack_rows(cached,pitch,width,height);crc=zlib.crc32(cached)
                            if cache_crc.get(owner)!=crc:
                                cache_crc[owner]=crc;cache_sequence+=1
                                cache_captures.mkdir(parents=True,exist_ok=True)
                                name=f'cache-{cache_sequence%8:02d}'
                                # Keep capture independent of image libraries on
                                # the Linux host. Convert these original ARGB
                                # bytes to PNG with the Windows inspection tool.
                                (cache_captures/(name+'.argb')).write_bytes(cached)
                                (cache_captures/(name+'.json')).write_text(json.dumps({
                                    'time_ns':time.time_ns(),'owner':owner,'sequence':sequence,
                                    'mode':mode,'offset':offset,'width':width,'height':height,'crc32':crc,'format':'ARGB',
                                    'note':'Unpresented original cache surface; not a completed firmware frame.'},indent=2))
                        if trace:
                            with trace.open('a',encoding='utf-8') as log:
                                log.write(json.dumps({'time_ns':time.time_ns(),'owner':owner,
                                    'sequence':sequence,'skipped':'intermediate graphics work'})+'\n')
                        continue
                    if held_candidate is None:
                        pixels = read_held_pixels(source, sequence, offset, pitch, width, height, owner)
                        pixels = pack_rows(pixels,pitch,width,height)
                        if startup and not startup.accept(pixels,(width,height),owner,owners,boundary,(sequence,offset,pitch)):
                            udp.sendto(struct.pack('>2I',0x4f54414b,sequence),peer)
                            continue
                    if startup and startup.released:
                        print('OPENTE3_BOOT_FRAME_RELEASE held=%d'%startup.held,flush=True)
                        startup=None
                    if network:
                        generation+=2
                        network.publish(pixels,width,height,generation)
                        owners.presented_size=(width,height)
                        if peer is not None:udp.sendto(struct.pack('>2I',0x4f54414b,sequence),peer)
                        if event_log:event_log.write(json.dumps({'monotonic_ns':time.monotonic_ns(),'time_ns':time.time_ns(),
                            'generation':generation,'owner':owner,'boundary':boundary,'width':width,'height':height,'crc32':zlib.crc32(pixels),
                            'copy_ms':round((time.perf_counter()-started)*1000,3)})+'\n')
                        if generation%40==0:
                            output.with_suffix('.stats.json').write_text(json.dumps({'completed_draws':generation//2,
                                'owner':owner,'width':width,'height':height,
                                'copy_and_publish_ms':round((time.perf_counter()-started)*1000,3),'transport':'tcp-memory'}))
                        continue
                    generation += 1
                    memory[:HEADER.size] = HEADER.pack(b'OTFB', width, height, generation, time.time_ns())
                    memory[PIXEL_OFFSET:PIXEL_OFFSET + len(pixels)] = pixels
                    if linux_heap:memory.flush()
                    generation += 1
                    memory[:HEADER.size] = HEADER.pack(b'OTFB', width, height, generation, time.time_ns())
                    if linux_heap:memory.flush(0,PIXEL_OFFSET)
                    owners.presented_size=(width,height)
                    if peer is not None:udp.sendto(struct.pack('>2I', 0x4f54414b, sequence), peer)
                    if trace:
                        from PIL import Image, ImageStat
                        sample=Image.frombytes('RGBA',(width,height),pixels,'raw','ARGB').reduce(32)
                        stats=ImageStat.Stat(sample)
                        with trace.open('a',encoding='utf-8') as log:
                            log.write(json.dumps({'time_ns':time.time_ns(),'generation':generation,
                                'owner':owner,'offset':offset,'sequence':sequence,'width':width,'height':height,
                                'mean_rgba':stats.mean,'extrema_rgba':stats.extrema,
                                'crc':zlib.crc32(pixels)})+'\n')
                    if generation % 40 == 0:
                        output.with_suffix('.stats.json').write_text(json.dumps({
                            'completed_draws': generation // 2, 'owner': owner, 'width': width, 'height': height,
                            'copy_and_publish_ms': round((time.perf_counter() - started) * 1000, 3)}))
                except (OSError, ValueError, KeyError):
                    if source: source.close()
                    source, stamp = None, None
                    if peer is not None:udp.sendto(struct.pack('>2I', 0x4f544552, sequence), peer)
        finally:
            if source: source.close()
            if network:network.close()
            if event_log:event_log.close()
            memory.close()


class CompletedFramebuffer:
    def __init__(self, path):
        self.file = Path(path).open('rb')
        self.memory = mmap.mmap(self.file.fileno(), SIZE, access=mmap.ACCESS_READ)
        self.previous = None
        self.completed_frames = None
        self.width, self.height = WIDTH, HEIGHT

    def capture_pixels(self):
        before = self.memory[:HEADER.size]
        magic, width, height, generation, timestamp = HEADER.unpack(before)
        if magic != b'OTFB' or (width, height) not in ((WIDTH, HEIGHT), (720,480)) or generation & 1:
            return None
        self.completed_frames = generation // 2
        if generation == self.previous:
            return None
        pixels = self.memory[PIXEL_OFFSET:PIXEL_OFFSET + width * height * 4]
        if self.memory[:HEADER.size] != before:
            return None
        self.previous = generation
        self.width, self.height = width, height
        return pixels, width * 4

    def close(self):
        self.memory.close()
        self.file.close()

    def capture(self):
        frame = self.capture_pixels()
        if frame:
            from PIL import Image
            raw, pitch = frame
            return Image.frombytes('RGBA', (self.width, self.height), raw, 'raw', 'ARGB', pitch, 1)


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('output', type=Path)
    cli.add_argument('--session', type=Path, default=Path('research/brf/boot/active-session.json'))
    cli.add_argument('--port', type=int, default=11404)
    cli.add_argument('--trace',type=Path,help='diagnostic frame origins and pixel statistics')
    cli.add_argument('--tcp-port',type=int,help='serve Linux completed frames directly from memory')
    cli.add_argument('--events',type=Path,help='record completed firmware frame timestamps and checksums')
    cli.add_argument('--cache-captures',type=Path,
        default=Path(os.environ['OPENTE3_NATIVE_CACHE_CAPTURES']) if os.environ.get('OPENTE3_NATIVE_CACHE_CAPTURES') else None,
        help='diagnostic ring of eight unpresented SiHost cache surfaces; never shown in the viewer')
    args = cli.parse_args()
    run(args.session, args.output, args.port,args.trace,args.tcp_port,args.events,args.cache_captures)
