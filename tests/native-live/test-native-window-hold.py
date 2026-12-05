"""Actual host Plane/Stop/Close/protocol and extracted original window API tests.

Run under Debian; only decoded-frame and AV-library boundaries are stubbed.
All TCP traffic stays on loopback and no runtime/UI is contacted.
"""
import argparse
from fractions import Fraction
import importlib
import mmap
from pathlib import Path
import socket
import struct
import subprocess
import sys
import tempfile
import time
import types


def function(source, signature):
    start = source.index(signature + '\n{')
    end = source.index('{', start) + 1
    depth = 1
    while depth:
        depth += (source[end] == '{') - (source[end] == '}')
        end += 1
    return source[start:end]


def load_host(tools, run):
    sys.path.insert(0, str(tools))
    sys.modules['media_av'] = types.SimpleNamespace(av=types.SimpleNamespace(__version__='fixture'))
    sys.modules['uhd'] = types.SimpleNamespace(video_limit=lambda: (1920, 1080))
    sys.modules['jellyfin_tracks'] = types.SimpleNamespace(run_directory=lambda: run)
    return importlib.import_module('nexus_decoder')


class Pixels:
    line_size = 16

    def __init__(self, value):
        self.value = value

    def __bytes__(self):
        return bytes([self.value]) * 32


class Frame:
    width = 4
    height = 2
    time_base = Fraction(1, 90000)

    def __init__(self, pts, value):
        self.pts = pts
        self.value = value

    def reformat(self, **settings):
        assert settings == {'width': 4, 'height': 2, 'format': 'bgra'}
        return types.SimpleNamespace(planes=[Pixels(self.value)])


def publish(host, plane, token, value):
    pump = host.Pump(token, plane)
    pump.video_enabled = True
    pump.presented_frames = 1
    plane.begin(pump)
    plane.publish(pump, Frame(token * 90000, value), (25, 1), (1, 1))
    return pump


def plane_checks(host, run):
    plane = host.Plane(run / 'plane', audio_port=0)
    pumps = []
    try:
        first = publish(host, plane, 1, 11)
        pumps.append(first)
        assert plane.attached_mask is None and plane.visible
        first.stop_video()
        assert not plane.visible and plane.owner is None
        marker = run / 'opente3-vod-trick'
        marker.touch()
        legacy_vod = publish(host, plane, 2, 22)
        pumps.append(legacy_vod)
        legacy_vod.stop_video()
        assert plane.visible and plane.owner is None
        marker.unlink()
        plane.window_inputs(struct.pack('>I', 1))
        unknown_mode = publish(host, plane, 20, 20)
        pumps.append(unknown_mode)
        unknown_mode.stop_video()
        assert not plane.visible and plane.channel_change_mode is None
        print('PASS legacy adapter STOP behavior and existing VOD trick hold')

        plane.window_inputs(struct.pack('>I', 3))
        plane.channel_change(struct.pack('>I', 3))
        native = publish(host, plane, 3, 33)
        pumps.append(native)
        pixels = plane.network_pixels
        sequence, frames = plane.sequence, plane.frames
        native.stop_video()
        assert plane.visible and plane.owner is None and not native.video_enabled
        assert plane.network_pixels == pixels and plane.frames == frames and plane.sequence == sequence + 2
        assert host.STATUS.unpack(plane.status())[2] == 0
        native.close()
        assert native.stopped and plane.visible and plane.network_pixels == pixels
        assert native.udp.fileno() == -1
        print('PASS native STOP/CLOSE retain copied frame without active decoder ownership/status')

        for mode in range(4):
            plane.channel_change(struct.pack('>I', mode))
            retune = publish(host, plane, 30 + mode, 60 + mode)
            pumps.append(retune)
            retune.stop_video()
            assert plane.visible == (mode in (1, 3))
            retune.close()
            assert plane.visible == (mode in (1, 3))
        plane.channel_change(struct.pack('>I', 0))
        marker.touch()
        vod = publish(host, plane, 40, 40)
        pumps.append(vod)
        vod.stop_video()
        assert plane.visible  # Existing VOD trick marker still has its hold.
        plane.window_inputs(struct.pack('>I', 0))
        assert not plane.visible  # Explicit detach wins even over VOD hold.
        marker.unlink()
        plane.window_inputs(struct.pack('>I', 3))
        plane.channel_change(struct.pack('>I', 3))
        held = publish(host, plane, 41, 41)
        pumps.append(held)
        held.stop_video()
        pixels = plane.network_pixels
        print('PASS all four original stop-mode policies, retune blanking and explicit detach precedence')

        plane.window_inputs(struct.pack('>I', 2))
        assert plane.visible  # Other original display window remains attached.
        plane.window_inputs(struct.pack('>I', 0))
        assert not plane.visible and plane.network_pixels == pixels
        detached = publish(host, plane, 4, 44)
        pumps.append(detached)
        assert not plane.visible
        detached.stop_video()
        assert not plane.visible
        plane.window_inputs(struct.pack('>I', 1))
        assert not plane.visible  # Reattach does not resurrect detached pixels.
        current = publish(host, plane, 5, 55)
        pumps.append(current)
        assert plane.visible and plane.network_pixels != pixels
        sequence, visible, owner = plane.sequence, plane.visible, plane.owner
        native.close()  # Late old CLOSE must not hide replacement owner.
        assert (plane.sequence, plane.visible, plane.owner) == (sequence, visible, owner)
        print('PASS last-window detach, detached publishes, reattach and late old-owner close')

        expected = (plane.attached_mask, plane.visible, plane.sequence)
        for malformed in (b'', b'xx', struct.pack('>I', 4), struct.pack('>I', 0xffffffff)):
            try:
                plane.window_inputs(malformed)
            except ValueError:
                pass
            else:
                raise AssertionError('Malformed window state was accepted')
            assert (plane.attached_mask, plane.visible, plane.sequence) == expected
            mode = plane.channel_change_mode
            try:
                plane.channel_change(malformed)
            except ValueError:
                pass
            else:
                raise AssertionError('Malformed channel-change mode was accepted')
            assert plane.channel_change_mode == mode
        print('PASS malformed attachment messages leave presentation unchanged')
    finally:
        for pump in pumps:
            pump.close()
            pump.audio_thread.join(.5)
            assert not pump.audio_thread.is_alive()
        plane.close()


C_PREFIX = r'''
#include <assert.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
enum { invalid_parameter=2, video_window_handle=0x310, video_connector=0x301 };
static uintptr_t window_inputs[2];
static pthread_mutex_t window_inputs_lock=PTHREAD_MUTEX_INITIALIZER;
static unsigned messages[1000], count;
static void decoder_window_inputs(unsigned mask) {
    assert(mask<=3 && count<1000);messages[count++]=mask;
}
'''
C_MAIN = r'''
static void *cycle(void *argument) {
    uintptr_t window=(uintptr_t)argument;
    for(unsigned i=0;i<200;i++) {
        assert(!NEXUS_VideoWindow_AddInput(window,video_connector));
        NEXUS_VideoWindow_RemoveAllInputs(window);
    }
    return NULL;
}
int main(void) {
    assert(NEXUS_VideoWindow_AddInput(0,video_connector)==2);
    assert(NEXUS_VideoWindow_AddInput(video_window_handle,0)==2);
    NEXUS_VideoWindow_RemoveAllInputs(0);assert(!count);
    assert(!NEXUS_VideoWindow_AddInput(0x310,video_connector));assert(messages[0]==1);
    assert(!NEXUS_VideoWindow_AddInput(0x310,video_connector));assert(count==1);
    assert(!NEXUS_VideoWindow_AddInput(0x311,video_connector));assert(messages[1]==3);
    NEXUS_VideoWindow_RemoveAllInputs(0x310);assert(messages[2]==2);
    NEXUS_VideoWindow_RemoveAllInputs(0x311);assert(messages[3]==0);
    NEXUS_VideoWindow_RemoveAllInputs(0x311);assert(count==4);
    pthread_t a,b;
    assert(!pthread_create(&a,NULL,cycle,(void*)0x310));
    assert(!pthread_create(&b,NULL,cycle,(void*)0x311));
    pthread_join(a,NULL);pthread_join(b,NULL);
    assert(!window_inputs[0] && !window_inputs[1] && !messages[count-1]);
    puts("PASS actual MIPS window functions: precise masks, validation, duplicate suppression and concurrent updates");
    return 0;
}
'''


def c_checks(project, run, cc, qemu):
    source = (project / 'native/nexus_media.c').read_text()
    code = C_PREFIX + '\n'.join(function(source, signature) for signature in (
        'int NEXUS_VideoWindow_AddInput(uintptr_t window, uintptr_t input)',
        'void NEXUS_VideoWindow_RemoveAllInputs(uintptr_t window)',
    )) + C_MAIN
    fixture = run / 'fixture.c'
    binary = run / 'fixture'
    fixture.write_text(code)
    subprocess.run([cc, '-mips32', '-mabi=32', '-mfp32', '-O2', '-static', '-Wall', '-Wextra',
                    '-Werror', '-pthread', str(fixture), '-o', str(binary)], check=True)
    subprocess.run([qemu, str(binary)], check=True, timeout=10)


def free_port(kind=socket.SOCK_STREAM):
    with socket.socket(socket.AF_INET, kind) as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


def protocol_checks(project, run):
    port, status_port = free_port(), free_port(socket.SOCK_DGRAM)
    child = subprocess.Popen([sys.executable, __file__, '--project', str(project),
                              '--serve-child', str(run), str(port), str(status_port)],
                             stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    try:
        for _ in range(200):
            try:
                channel = socket.create_connection(('127.0.0.1', port), .1)
                break
            except OSError:
                time.sleep(.01)
        else:
            raise AssertionError('Fixture host server did not start')
        def send(operation, data, token=0):
            channel.sendall(struct.pack('>4I', 0x4f544e44, operation, token, len(data)) + data)
        def acknowledged(operation, data):
            send(operation, data, 77)
            assert channel.recv(4, socket.MSG_WAITALL) == bytes(4)
        def start():
            acknowledged(3, struct.pack('>II', 101, 2))
        def stop():
            acknowledged(13, struct.pack('>II', 4, 1))
        with channel, (run / 'protocol-plane').open('rb') as stream:
            memory = mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ)
            try:
                def wait(predicate):
                    for _ in range(200):
                        row = struct.unpack('>4s15I2Q', memory[:80])
                        if not row[2] & 1 and predicate(row):
                            return row
                        time.sleep(.005)
                    raise AssertionError('Protocol did not publish expected plane state')
                acknowledged(1, struct.pack('>II', 65536, 1))
                start()
                wait(lambda row: row[6] == 1)
                send(18, struct.pack('>I', 1))
                send(19, struct.pack('>I', 3))
                stop()
                assert wait(lambda row: row[6] == 1)
                start()
                wait(lambda row: row[6] == 1)
                send(19, struct.pack('>I', 0))
                stop()
                wait(lambda row: row[6] == 0)
                start()
                wait(lambda row: row[6] == 1)
                send(18, struct.pack('>I', 0))
                wait(lambda row: row[6] == 0)
                send(18, b'xx')
                send(18, struct.pack('>I', 4))
                send(19, b'xx')
                send(19, struct.pack('>I', 4))
                send(19, struct.pack('>I', 3))
                rect = struct.pack('>hhHH', 7, 8, 640, 360) + bytes(100)
                send(6, rect)
                wait(lambda row: row[7:11] == (7, 8, 640, 360))
                send(18, struct.pack('>I', 1))
                stop()  # Barrier: process all preceding malformed/state messages.
                wait(lambda row: row[6] == 0)
            finally:
                memory.close()
        print('PASS actual socket handler: op18/19, invalid-message survival, legacy WINDOW and non-resurrecting attach')
    finally:
        child.terminate()
        _, errors = child.communicate(timeout=5)
        assert not errors, errors.decode()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--project', type=Path, required=True)
    parser.add_argument('--cc', default='mips-linux-gnu-gcc')
    parser.add_argument('--qemu', default='/mnt/d/OpenTE3-Translation/toolchain/x86_64/qemu-mips')
    parser.add_argument('--serve-child', nargs=3)
    args = parser.parse_args()
    if args.serve_child:
        run, port, status_port = args.serve_child
        run = Path(run)
        host = load_host(args.project / 'tools', run)
        plane = host.Plane(run / 'protocol-plane', audio_port=0)
        # Stub only decoded-frame production; use actual OPEN/START/STOP,
        # attached-window/mode dispatch and Pump/Plane presentation methods.
        def decoded_frames(pump):
            while not pump.stopped:
                if pump.video_enabled and pump.plane.owner is not pump:
                    pump.plane.begin(pump)
                    pump.plane.publish(pump, Frame(90000, 77), (25, 1), (1, 1))
                    pump.presented_frames += 1
                time.sleep(.002)
        host.Pump.decode = decoded_frames
        host.serve(plane, int(port), int(status_port))
        return
    with tempfile.TemporaryDirectory(prefix='opente3-window-hold-') as temporary:
        run = Path(temporary)
        host = load_host(args.project / 'tools', run)
        plane_checks(host, run)
        c_checks(args.project, run, args.cc, args.qemu)
        protocol_checks(args.project, run)


if __name__ == '__main__':
    main()
