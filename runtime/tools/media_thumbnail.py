"""Decode fallback artwork outside the catalog and its request threads."""
import io
import json
from pathlib import Path
import subprocess
import sys

MAX_IMAGE = 2 * 1024 * 1024


def worker_command():
    from media_process import owned_command
    return owned_command([sys.executable, str(Path(__file__).resolve())])


def thumbnail(request):
    # Connection credentials travel over a private pipe, never command-line
    # arguments or diagnostic output. A native decoder fault stays in the child.
    try:
        result = subprocess.run(worker_command(), input=json.dumps(request).encode(),
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                timeout=20, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except (OSError, subprocess.TimeoutExpired):
        raise ValueError('Recording thumbnail unavailable') from None
    data = result.stdout
    if result.returncode or not 4 <= len(data) <= MAX_IMAGE or not data.startswith(b'\xff\xd8') or not data.endswith(b'\xff\xd9'):
        raise ValueError('Recording thumbnail unavailable')
    return data


def extract(request):
    from media_av import av
    options = {'rw_timeout': '6000000', 'probesize': '1000000', 'analyzeduration': '1000000'}
    if request.get('authorization'):
        options['headers'] = 'Authorization: ' + request['authorization'] + '\r\n'
    with av.open(request['source'], options=options, timeout=(8, 6)) as media:
        try:
            media.seek(8_000_000, backward=True)
        except (OSError, ValueError):
            pass
        for index, frame in enumerate(media.decode(video=0)):
            image = frame.to_image()
            image.thumbnail((960, 720))
            if index < 12 and image.convert('L').getextrema()[1] < 25:
                continue
            output = io.BytesIO()
            image.save(output, 'JPEG', quality=90)
            return output.getvalue()
    raise ValueError('No decoded thumbnail')


def main():
    try:
        payload = sys.stdin.buffer.read(65537)
        if len(payload) > 65536:
            return 2
        data = extract(json.loads(payload))
        if len(data) > MAX_IMAGE:
            return 2
        sys.stdout.buffer.write(data)
        return 0
    except Exception:
        # FFmpeg exceptions can include authenticated URLs.
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
