"""Receive original TiVo framebuffer scanlines into a host-local frame file."""
import argparse
import asyncio
import contextlib
import mmap
import json
from pathlib import Path
import struct
import time

WIDTH, HEIGHT = 1280, 720
STRIDE = WIDTH * 4
HEADER = struct.Struct('>4sIIIQ')
PIXEL_OFFSET = 64
SIZE = PIXEL_OFFSET + STRIDE * HEIGHT


async def run(path, port=11403):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('w+b') as output:
        output.truncate(SIZE)
        memory = mmap.mmap(output.fileno(), SIZE, access=mmap.ACCESS_WRITE)
        generation = 0
        connected = False

        async def receive(reader, writer):
            nonlocal generation, connected
            if connected:
                writer.close()
                return
            connected = True
            print('OPENTE3_FRAME_TRANSPORT_CONNECTED', flush=True)
            try:
                while True:
                    started = time.monotonic()
                    writer.write(b'F')
                    await writer.drain()
                    magic, width, height, count, sequence = struct.unpack('>5I', await reader.readexactly(20))
                    header_arrived = time.monotonic()
                    if magic != 0x4f544631 or (width, height) != (WIDTH, HEIGHT) or count > HEIGHT:
                        raise ValueError('Invalid framebuffer packet')
                    rows = []
                    seen = set()
                    for _ in range(count):
                        row = struct.unpack('>I', await reader.readexactly(4))[0]
                        if row >= HEIGHT or row in seen:
                            raise ValueError('Invalid framebuffer scanline')
                        seen.add(row)
                        rows.append((row, await reader.readexactly(STRIDE)))
                    if rows:
                        # Odd generations mark a write in progress. Viewers
                        # only display a stable even generation.
                        generation += 1
                        memory[:HEADER.size] = HEADER.pack(b'OTFB', WIDTH, HEIGHT, generation, time.time_ns())
                        for row, pixels in rows:
                            offset = PIXEL_OFFSET + row * STRIDE
                            memory[offset:offset + STRIDE] = pixels
                        generation += 1
                        memory[:HEADER.size] = HEADER.pack(b'OTFB', WIDTH, HEIGHT, generation, time.time_ns())
                        path.with_suffix('.stats.json').write_text(json.dumps({
                            'generation': generation, 'scanlines': count, 'checkpoint': sequence,
                            'header_ms': round((header_arrived-started)*1000, 2),
                            'receive_ms': round((time.monotonic()-started)*1000, 2)}))
                    await asyncio.sleep(max(0.001, 0.05 - (time.monotonic() - started)))
            except (asyncio.IncompleteReadError, ConnectionError, OSError, ValueError) as exc:
                print(f'OPENTE3_FRAME_TRANSPORT_CLOSED {type(exc).__name__}', flush=True)
            finally:
                connected = False
                writer.close()
                with contextlib.suppress(OSError):
                    await writer.wait_closed()

        server = await asyncio.start_server(receive, '127.0.0.1', port)
        print(f'OPENTE3_FRAME_RECEIVER_READY port={port}', flush=True)
        try:
            async with server:
                await server.serve_forever()
        finally:
            memory.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    parser.add_argument('--port', type=int, default=11403)
    args = parser.parse_args()
    asyncio.run(run(args.output, args.port))


if __name__ == '__main__':
    main()
