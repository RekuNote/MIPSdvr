"""Execute a development command through QEMU's localhost second-serial shell."""
import argparse
import gzip
from pathlib import Path
import re
import secrets
import shlex
import socket
import sys
import time
from contextlib import contextmanager


@contextmanager
def console_lock(port, deadline):
    """Serialize the single virtual UART across viewers and developer tools."""
    path = Path(__file__).resolve().parents[1] / 'research/brf/boot' / f'console-{port}.lock'
    with path.open('a+b') as lock:
        if path.stat().st_size == 0:
            lock.write(b'0')
            lock.flush()
        while True:
            try:
                lock.seek(0)
                if sys.platform == 'win32':
                    import msvcrt
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except (OSError, BlockingIOError):
                if time.monotonic() >= deadline:
                    raise TimeoutError('The firmware console is busy')
                time.sleep(0.05)
        try:
            yield
        finally:
            lock.seek(0)
            if sys.platform == 'win32':
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


def execute(port, command, timeout=30):
    deadline = time.monotonic() + timeout
    with console_lock(port, deadline):
        return execute_locked(port, command, max(0.1, deadline - time.monotonic()))


def execute_locked(port, command, timeout):
    # A split marker avoids mistaking the shell's echoed input for completion.
    token = secrets.token_hex(12)
    marker = f"OPENTE3_DONE_{token}".encode()
    script = f"{command}\nprintf '\\nOPENTE3_DONE_%s\\n' '{token}'\n"
    output = bytearray()
    deadline = time.monotonic() + timeout
    with socket.create_connection(("127.0.0.1", port), timeout=5) as connection:
        connection.sendall(script.encode())
        while marker not in output:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(f"guest console exceeded {timeout}s after {len(output)} bytes; tail: "
                                   + output[-400:].decode(errors="replace"))
            connection.settimeout(remaining)
            try:
                part = connection.recv(65536)
            except TimeoutError as exc:
                raise TimeoutError(f"guest console exceeded {timeout}s after {len(output)} bytes; tail: "
                                   + output[-400:].decode(errors="replace")) from exc
            if not part:
                raise ConnectionError(output.decode(errors="replace"))
            output.extend(part)
    return output.decode(errors="replace")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("port", type=int)
    parser.add_argument("command")
    parser.add_argument("--timeout", type=float, default=30)
    parser.add_argument("--download", type=Path, help="treat command as a guest file path and download it through gzip/hex")
    args = parser.parse_args()
    if args.download:
        script = ("printf '\\nOPENTE3_FILE_%s\\n' BEGIN; "
                  f"/bin/busybox gzip -c {shlex.quote(args.command)} | /bin/busybox od -An -v -tx1; "
                  "printf '\\nOPENTE3_FILE_%s\\n' END")
        output = execute(args.port, script, args.timeout)
        match = re.search(r"\nOPENTE3_FILE_BEGIN\r*\n([0-9a-f\s]+)\nOPENTE3_FILE_END", output)
        if not match:
            raise ValueError(f"guest did not return an encoded file: {output[:1000]}")
        data = gzip.decompress(bytes.fromhex(match[1]))
        with args.download.open("xb") as target:
            target.write(data)
        print(f"Downloaded {len(data)} bytes to {args.download}")
    else:
        sys.stdout.write(execute(args.port, args.command, args.timeout))


if __name__ == "__main__":
    main()
