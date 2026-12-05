"""Launch or attach to MIPSdvr's original-binary runtime and native viewer."""
import argparse
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import threading
from firmware_viewer import Viewer
from guest_console import execute

ROOT = Path(__file__).resolve().parents[1]
BOOT = ROOT / 'research/brf/boot'
ACTIVE = BOOT / 'active-session.json'


def available(port):
    try:
        with socket.create_connection(('127.0.0.1', port), timeout=0.5):
            return True
    except OSError:
        return False


class Runtime:
    def __init__(self, fresh=False, jellyfin_mode=None):
        self.fresh = fresh
        self.children = []
        self.owned = False
        self.jellyfin_mode = jellyfin_mode
        self.cancelled = threading.Event()
        self.stopping = threading.Event()
        self.child_lock = threading.Lock()

    def spawn(self, arguments, **kwargs):
        with self.child_lock:
            if self.cancelled.is_set():
                raise RuntimeError('Startup cancelled')
            child = subprocess.Popen([str(a) for a in arguments], cwd=ROOT, **kwargs)
            self.children.append(child)
            return child

    def start(self, report):
        if not available(11409):
            decoder_log=(BOOT/'nexus-decoder.log').open('a')
            self.spawn([sys.executable,'-u',ROOT/'tools/nexus_decoder.py'],
                       stdout=decoder_log,stderr=subprocess.STDOUT)
        if ACTIVE.is_file() and not self.fresh:
            session = json.loads(ACTIVE.read_text())
            if available(session['console_port']):
                report('Attached to the running TiVo firmware')
                return session
        if available(11401) or available(31339):
            raise RuntimeError('An MIPSdvr runtime is already using its local ports')
        self.owned = True
        directory = BOOT / time.strftime('interactive-%Y%m%d-%H%M%S')
        directory.mkdir()
        firmware = ROOT / 'research/extracted/root'
        zig = BOOT / 'zig-x86_64-windows-0.14.1/zig.exe'

        def command(*arguments):
            result = self.spawn(arguments).wait()
            if result:
                raise subprocess.CalledProcessError(result, arguments)
            if self.cancelled.is_set():
                raise RuntimeError('Startup cancelled')

        def python(script, *arguments):
            command(sys.executable, ROOT / 'tools' / script, *arguments)

        report('Building the firmware adapters…')
        shim = directory / 'libopente3_guest.so'
        nexus = directory / 'libopente3_nexus.so'
        switcher = directory / 'tvbus-switcher'
        pod_socket = directory / 'pod-socket'
        direct_frames = sys.platform == 'win32'
        frame_tool = directory / ('frame-map' if direct_frames else 'frame-pump')
        python('build_guest_shim.py', zig, shim)
        present_args = ('--native-present', '--host-present') if sys.platform == 'win32' else ()
        python('build_guest_shim.py', zig, nexus, '--nexus', *present_args)
        command(zig, 'cc', '-target', 'mips-linux-musleabihf', '-march=mips32', '-Os', '-static',
                '-o', switcher, ROOT / 'native/tvbus_switcher.c')
        command(zig, 'cc', '-target', 'mips-linux-musleabihf', '-march=mips32', '-Os', '-s', '-static',
                '-o', pod_socket, ROOT / 'native/offline_pod_socket.c')
        command(zig, 'cc', '-target', 'mips-linux-musleabihf', '-march=mips32', '-O2', '-s', '-static',
                '-o', frame_tool, ROOT / 'native' / ('frame_map.c' if direct_frames else 'frame_pump.c'))
        archive = directory / 'firmware.cpio.gz'
        report('Preparing the original TiVo firmware…')
        from jellyfin_catalog import load_local_config
        load_local_config()
        guide_arguments=[]
        if os.environ.get('OPENTE3_JELLYFIN_URL') and os.environ.get('OPENTE3_JELLYFIN_TOKEN'):
            from jellyfin_source import configured_source
            from jellyfin_guide import prepare_channels, channel_map
            from jellyfin_guide_policy import prepare_policy
            report('Reading Jellyfin Live TV channel metadata…')
            channels=directory/'jellyfin-channels.tcl'
            try:
                source=configured_source(self.jellyfin_mode)
                entries=prepare_channels(source,channels)
                report(f'Prepared {len(entries)} Jellyfin channels for the original NPK service')
                guide_arguments=['--guide-channels',channels]
                media_map=directory/'jellyfin-channel-map.tsv'
                media_map.write_bytes(channel_map(entries))
                guide_arguments+=['--guide-channel-map',media_map]
                policy_path=directory/'jellyfin-guide-policy.bin'
                prepare_policy(source,policy_path)
                guide_arguments+=['--guide-policy',policy_path]
            except (OSError,ValueError,KeyError) as error:
                report(f'Jellyfin channel import unavailable ({type(error).__name__})')
        python('build_loader_initramfs.py', firmware, BOOT / 'bin/busybox', archive,
            '--startup', '--runtime-shim', shim, '--mfs', BOOT / 'debian-modules.initrd', BOOT / 'tivo-apm',
            '--compositor', '--nexus-shim', nexus, '--atlas', '--haxe-host', '--ui-mode', '1',
            '--offline-hdui-opt-in', '--complete-offline-setup', '--netfilter-modules', BOOT,
            '--tvbus-switcher', switcher, '--offline-pod-socket', pod_socket,
            '--startup-seconds', '86400', '--debug-console', '--host-network', '--mind-bridge',
            '--frame-map' if direct_frames else '--frame-pump', frame_tool,
            '--image-base-url', 'file:///tvbin/haxeapps/tivo_tcdui/images/',*guide_arguments)
        bridge_log = (directory / 'bridge-process.log').open('w')
        bridge_args = [sys.executable, '-u', ROOT / 'tools/mind_bridge.py', '--trace', directory / 'mind-trace.jsonl', '--reload-provider']
        if os.environ.get('OPENTE3_JELLYFIN_URL') and os.environ.get('OPENTE3_JELLYFIN_TOKEN'):
            bridge_args.append('--jellyfin')
            if self.jellyfin_mode:
                bridge_args.extend(('--jellyfin-mode', self.jellyfin_mode))
        self.spawn(bridge_args, stdout=bridge_log, stderr=subprocess.STDOUT)
        if '--jellyfin' in bridge_args:
            guide_log=(directory/'guide-bridge.log').open('w')
            guide_command=[sys.executable,'-u',ROOT/'tools/guide_bridge.py']
            if self.jellyfin_mode:guide_command.extend(('--jellyfin-mode',self.jellyfin_mode))
            self.spawn(guide_command,stdout=guide_log,stderr=subprocess.STDOUT)
            media_log=(directory/'media-transport.log').open('w')
            media_command=[sys.executable,'-u',ROOT/'tools/jellyfin_media.py']
            if self.jellyfin_mode:media_command.extend(('--jellyfin-mode',self.jellyfin_mode))
            self.spawn(media_command,stdout=media_log,stderr=subprocess.STDOUT)
        console = 4628
        session = {'console_port': console, 'remote_port': 31339,
                   'scratch_disk': str(directory / 'capture.raw'), 'serial_log': str(directory / 'firmware.log'),
                   'frame_file': str(directory / 'framebuffer.live'), 'direct_framebuffer': direct_frames,
                   'process_info': str(directory / 'qemu-process.json')}
        if not direct_frames:
            frame_log = (directory / 'frame-process.log').open('w')
            self.spawn([sys.executable, '-u', ROOT / 'tools/frame_receiver.py', session['frame_file']],
                       stdout=frame_log, stderr=subprocess.STDOUT)
        probe_log = (directory / 'probe-process.log').open('w')
        probe = self.spawn([sys.executable, str(ROOT / 'tools/probe_native_guest.py'),
            str(BOOT / 'qemu/qemu-system-mips64.exe'), str(BOOT / 'vmlinux'), str(archive), session['serial_log'],
            '--firmware-image', str(ROOT / 'downloads/TCD746320-20.7.4d.RC15.vhd'), '--timeout', '90000',
            '--memory', '512', '--console-port', str(console), '--capture-disk', session['scratch_disk'],
            '--host-network', '--mind-bridge', '--qmp-port', '4630',
            '--process-info', session['process_info']], stdout=probe_log, stderr=subprocess.STDOUT)
        if direct_frames:
            session['completed_frame_file'] = str(directory / 'completed-frames.live')
        pending = ACTIVE.with_suffix('.pending')
        pending.write_text(json.dumps(session, indent=2))
        pending.replace(ACTIVE)
        if direct_frames:
            present_log = (directory / 'presentation-process.log').open('w')
            self.spawn([sys.executable, '-u', ROOT / 'tools/present_server.py', session['completed_frame_file']],
                       stdout=present_log, stderr=subprocess.STDOUT)
        report('TiVo is starting. Its first boot takes several minutes…')
        for _ in range(90):
            if available(console):
                return session
            if probe.poll() is not None:
                raise RuntimeError(f'Firmware stopped; see {session["serial_log"]}')
            time.sleep(1)
        raise TimeoutError('Firmware console did not start')

    def stop(self, session):
        self.cancelled.set()
        if not self.owned or self.stopping.is_set():
            return
        self.stopping.set()
        if session:
            try:
                execute(session['console_port'], '/bin/busybox poweroff -f', 5)
            except (OSError, ConnectionError, TimeoutError):
                pass
        with self.child_lock:
            children = self.children[:]
        for child in reversed(children):
            try:
                child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                if sys.platform == 'win32':
                    subprocess.run(['taskkill', '/PID', str(child.pid), '/T', '/F'], capture_output=True)
                else:
                    child.terminate()
        if ACTIVE.is_file() and json.loads(ACTIVE.read_text()) == session:
            ACTIVE.unlink()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--fresh', action='store_true', help='start a new runtime instead of attaching')
    parser.add_argument('--jellyfin-mode', choices=('api', 'local-db'), help='metadata source for a new firmware runtime')
    parser.add_argument('--viewer', choices=('sdl', 'tk'), default='sdl' if sys.platform == 'win32' else 'tk')
    parser.add_argument('--fps', type=int, default=140, help='maximum framebuffer polling rate; does not invent firmware frames')
    parser.add_argument('--mute',action='store_true',help='disable host audio output')
    args = parser.parse_args()
    if not 30 <= args.fps <= 240:
        parser.error('--fps must be between 30 and 240')
    runtime = Runtime(args.fresh, args.jellyfin_mode)
    if args.viewer == 'sdl':
        from firmware_sdl import Viewer as SdlViewer
        SdlViewer(runtime.start, runtime.stop, args.fps,audio=not args.mute).run()
    else:
        Viewer(runtime.start, runtime.stop).run()


if __name__ == '__main__':
    main()
