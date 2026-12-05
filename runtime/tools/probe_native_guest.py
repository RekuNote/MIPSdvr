"""Run an MIPSdvr loader or MyWorld startup probe in QEMU Malta."""
import argparse
import json
from pathlib import Path
import re
import struct
import subprocess
import sys
import zlib


RESULT = re.compile(rb"^OPENTE3_(LOADER|STARTUP|MFS)_STATUS (\d+)\s*$", re.MULTILINE)
FRAME = re.compile(rb"^OPENTE3_FRAME_BEGIN\r?\n(.*?)^OPENTE3_FRAME_END\r?$", re.MULTILINE | re.DOTALL)
HEX_LINE = re.compile(rb"(?: [0-9a-f]{2}){1,16}")


def save_frame(output, destination):
    match = FRAME.search(output)
    if not match:
        return False
    rows = (row for row in match[1].splitlines() if HEX_LINE.fullmatch(row))
    data = bytes.fromhex(b"".join(rows).decode("ascii"))
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("firmware capture has a missing PNG signature")
    offset = 8
    while offset + 12 <= len(data):
        length = struct.unpack_from(">I", data, offset)[0]
        end = offset + 8 + length
        if end + 4 > len(data) or zlib.crc32(data[offset + 4:end]) != struct.unpack_from(">I", data, end)[0]:
            raise ValueError("firmware capture contains a damaged PNG chunk")
        if data[offset + 4:offset + 8] == b"IEND":
            break
        offset = end + 4
    else:
        raise ValueError("firmware capture is missing its PNG end marker")
    with destination.open("xb") as frame:
        frame.write(data)
    return True


def boot(qemu, kernel, initramfs, log, seconds, memory, firmware_image=None, frame_output=None, console_port=None, capture_disk=None, host_network=False, mind_bridge=False, qmp_port=None, process_info=None):
    mind_port = 1402 if mind_bridge else 1400
    command = [
        str(qemu), "-M", "malta", "-cpu", "MIPS64R2-generic", "-m", f"{memory}M",
        "-accel", "tcg,tb-size=256", "-display", "none", "-monitor", "none",
        "-serial", f"file:{log}", "-nic",
        (f"user,model=pcnet,ipv6=off,hostfwd=tcp:127.0.0.1:11400-:{mind_port},hostfwd=tcp:127.0.0.1:31339-:31339"
         if host_network else "none"), "-no-reboot",
        "-kernel", str(kernel), "-initrd", str(initramfs), "-append",
        "rootfstype=ramfs console=ttyS0 rdinit=/init panic=1 nokaslr",
    ]
    if console_port:
        command += ["-serial", f"tcp:127.0.0.1:{console_port},server=on,wait=off"]
    if qmp_port:
        command += ['-qmp', f'tcp:127.0.0.1:{qmp_port},server=on,wait=off']
    if firmware_image:
        filename = str(firmware_image).replace(",", ",,")
        command += ["-drive", f"file={filename},format=vpc,if=ide,index=0,snapshot=on"]
    if capture_disk:
        with capture_disk.open("xb") as disk:
            disk.truncate(64 * 1024 * 1024)
        filename = str(capture_disk).replace(",", ",,")
        command += ["-drive", f"file={filename},format=raw,if=ide,index=1,snapshot=off"]
    try:
        with subprocess.Popen(command) as process:
            if process_info:
                process_info.write_text(json.dumps({'pid': process.pid, 'qmp_port': qmp_port}))
            try:
                process.wait(timeout=seconds)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
                raise
            result = process
    except subprocess.TimeoutExpired:
        print(f"Guest timed out. Serial log: {log}", file=sys.stderr)
        result = None
    output = log.read_bytes() if log.is_file() else b""
    if frame_output:
        if save_frame(output, frame_output):
            print(f"Saved firmware framebuffer to {frame_output}")
        else:
            print(f"Guest did not export a PNG. Serial log: {log}", file=sys.stderr)
    if result is None:
        return 124
    if result.returncode:
        return result.returncode
    marker = RESULT.search(output)
    if marker is None:
        print(f"Guest shut down before returning a probe result. Serial log: {log}", file=sys.stderr)
        return 1
    print(marker[0].decode("ascii").strip())
    return int(marker[2])


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("qemu", type=Path, help="path to qemu-system-mips64")
    cli.add_argument("kernel", type=Path, help="big-endian Linux Malta kernel")
    cli.add_argument("initramfs", type=Path)
    cli.add_argument("serial_log", type=Path)
    cli.add_argument("--timeout", type=float, default=40)
    cli.add_argument("--memory", type=int, default=256, help="guest memory in MiB")
    cli.add_argument("--firmware-image", type=Path, help="attach a Premiere VHD in QEMU snapshot mode")
    cli.add_argument("--frame-output", type=Path, help="save the firmware's captured PNG from the serial log")
    cli.add_argument("--console-port", type=int, help="localhost port for the optional second-serial guest debug console")
    cli.add_argument("--capture-disk", type=Path, help="new 64 MiB scratch disk for exporting original graphics buffers")
    cli.add_argument("--host-network", action="store_true", help="attach PCnet with local Mind and policy-server port forwarding")
    cli.add_argument("--mind-bridge", action="store_true", help="forward upstream Mind through the guest's localhost relay")
    cli.add_argument('--qmp-port', type=int, help='localhost QMP port for framebuffer memory information')
    cli.add_argument('--process-info', type=Path, help='write this runtime QEMU PID and QMP port for the viewer')
    args = cli.parse_args()
    if args.memory <= 0:
        cli.error("--memory must be positive")
    if args.timeout <= 0:
        cli.error("--timeout must be positive")
    if args.mind_bridge and not args.host_network:
        cli.error('--mind-bridge requires --host-network')
    if args.console_port is not None and not 1024 <= args.console_port <= 65535:
        cli.error("--console-port must be between 1024 and 65535")
    if args.frame_output and args.frame_output.exists():
        cli.error("--frame-output must be a new path")
    if args.capture_disk and (args.capture_disk.exists() or not args.firmware_image):
        cli.error("--capture-disk requires a new path and --firmware-image")
    return boot(args.qemu.resolve(strict=True), args.kernel.resolve(strict=True),
                args.initramfs.resolve(strict=True), args.serial_log.resolve(), args.timeout, args.memory,
                args.firmware_image.resolve(strict=True) if args.firmware_image else None,
                args.frame_output.resolve() if args.frame_output else None, args.console_port,
                args.capture_disk.resolve() if args.capture_disk else None, args.host_network, args.mind_bridge,
                args.qmp_port, args.process_info)


if __name__ == "__main__":
    raise SystemExit(main())

