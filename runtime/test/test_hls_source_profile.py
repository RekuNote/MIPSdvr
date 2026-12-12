"""Payload-free HLS generation diagnostics, with an asset-free FFmpeg fixture."""
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'tools'))
from hls_source_profile import Registry, MAX_EVENTS, MAX_GENERATIONS, segment_identity


class SourceProfiles(unittest.TestCase):
    def test_queries_headers_credentials_and_raw_paths_are_never_retained(self):
        registry = Registry(clock=lambda: 20)
        profile = registry.open('secret-source-id', 123.4, 1); profile.process(321)
        profile.observe("[hls @ 0x123] Opening 'https://user:PASSWORD@host/private/segment001.ts?token=TOPSECRET' for reading")
        profile.observe('Authorization: TOKEN-HEADER-SECRET')
        profile.observe('Duration: N/A, start: 44.250000, bitrate: N/A')
        profile.output('1234567'); profile.close(0)
        snapshot = profile.snapshot(); encoded = json.dumps(snapshot)
        for secret in ('secret-source-id', 'PASSWORD', 'TOPSECRET', 'TOKEN-HEADER-SECRET', 'https://', '/private/', 'segment001.ts'):
            self.assertNotIn(secret, encoded)
        row = snapshot['generations'][0]
        self.assertEqual((row['input_start_seconds'], row['timestamp_offset'], row['last_output_time_seconds']), (44.25, 123.4, 1.234567))
        self.assertEqual((row['process_id'], row['closed_at'], row['exit_code']), (321, 20, 0))
        self.assertEqual(segment_identity('https://other/private/segment001.ts?new-token=DIFFERENT'), snapshot['segment_open_events'][0]['segment_identity'])

    def test_adjacent_generation_overlap_and_parallel_tuners_are_distinct(self):
        registry = Registry(clock=lambda: 1)
        first = registry.open('channel', 0, 1)
        for n in (4, 5, 6):first.observe("Opening 'https://cdn/seg"+str(n)+".ts?token=one' for reading")
        first.close(1)
        second = registry.open('channel', 20, 1)
        second.observe("Opening 'https://cdn/seg6.ts?token=renewed' for reading")
        parallel = registry.open('channel', 0, 2)
        parallel.observe("Opening 'https://cdn/seg6.ts' for reading")
        snapshot = second.snapshot(); events = snapshot['segment_open_events']
        self.assertEqual(len(snapshot['generations']), 2)
        self.assertEqual(events[-1]['segment_identity'], events[-2]['segment_identity'])
        self.assertNotEqual(events[-1]['generation'], events[-2]['generation'])
        self.assertEqual(len(parallel.snapshot()['generations']), 1)

    def test_event_and_generation_limits_and_unknown_lines(self):
        registry = Registry(clock=lambda: 1)
        for generation in range(40):
            profile = registry.open('channel', generation, 0)
            for segment in range(20):profile.observe("Opening 'https://cdn/"+str(generation)+'-'+str(segment)+".m4s' for reading")
            profile.observe("Opening 'https://cdn/master.m3u8?token=secret' for reading")
            profile.observe('x'*20000)
            profile.output('not-a-number'); profile.close()
        self.assertEqual(len(registry.events), MAX_EVENTS)
        self.assertEqual(len(registry.generations), MAX_GENERATIONS)
        snapshot = profile.snapshot()
        self.assertLessEqual(len(snapshot['segment_open_events']), 128)
        self.assertEqual(snapshot['generations'][-1]['segment_opens'], 20)
        self.assertNotIn('secret', json.dumps(snapshot))

    def test_real_livestream_parser_exposes_safe_profile_in_existing_progress(self):
        import jellyfin_media
        registry = Registry(clock=lambda: 50); profile = registry.open('source', 10, 3)
        stream = jellyfin_media.LiveStream.__new__(jellyfin_media.LiveStream)
        stream.source_profile = profile; stream.progress = {}; stream.warning_counts = {}
        stream.process = SimpleNamespace(stderr=io.BytesIO(
            b"[hls @ 0x123] Opening 'https://secret.invalid/seg.ts?token=SECRET' for reading\n"
            b'[info] Stream #0:1: Audio: dts, 48000 Hz\n'
            b'Duration: N/A, start: 45.250000, bitrate: N/A\nout_time_us=2000000\nprogress=continue\n'))
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {'OPENTE3_TRANSPORT_STATUS_DIR': folder}):
            if sys.platform == 'linux':
                stream._progress()
            else:
                # The existing Windows diagnostic destination is fixed; do
                # not write there from this portable parser contract test.
                with patch.object(Path, 'write_text') as written:
                    stream._progress()
                    self.assertNotIn('SECRET', written.call_args.args[0])
        self.assertEqual(stream.progress['source_profile']['generations'][0]['last_output_time_seconds'], 2)
        self.assertEqual(len(stream.progress['source_profile']['segment_open_events']), 1)
        self.assertNotIn('SECRET', json.dumps(stream.progress))
        self.assertEqual(stream.warning_counts, {})


class RealFFmpeg(unittest.TestCase):
    def test_info_is_needed_for_segment_opens_and_keeps_transport_identical(self):
        ffmpeg = os.environ.get('OPENTE3_TEST_FFMPEG') or shutil.which('ffmpeg')
        if not ffmpeg:self.skipTest('ffmpeg is required for the real HLS logging contract')
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder); manifest = root/'fixture.m3u8'
            subprocess.run([ffmpeg, '-hide_banner', '-loglevel', 'error', '-nostdin',
                '-f', 'lavfi', '-i', 'color=c=blue:size=64x64:rate=10', '-t', '3.2',
                '-c:v', 'mpeg2video', '-g', '10', '-f', 'hls', '-hls_time', '1', '-hls_list_size', '0',
                '-hls_segment_filename', str(root/'segment%d.ts'), str(manifest)],
                check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=20)
            outputs = {}; diagnostics = {}
            for level in ('warning', 'info'):
                result = subprocess.run([ffmpeg, '-hide_banner', '-loglevel', 'level+info' if level=='info' else level, '-nostats', '-nostdin',
                    '-i', str(manifest), '-map', '0:v:0', '-c', 'copy', '-f', 'mpegts', 'pipe:1',
                    '-progress', 'pipe:2', '-stats_period', '1'], check=True, capture_output=True, timeout=15)
                outputs[level] = hashlib.sha256(result.stdout).hexdigest()
                diagnostics[level] = result.stderr
            self.assertNotIn(b'Opening ', diagnostics['warning'])
            self.assertIn(b'Opening ', diagnostics['info'])
            self.assertLess(len(diagnostics['info']), 32768)
            self.assertEqual(outputs['warning'], outputs['info'])
            registry = Registry(); profile = registry.open('fixture', 0, 0)
            for line in diagnostics['info'].decode(errors='replace').splitlines():
                profile.observe(line)
                if line.startswith('out_time_us='):profile.output(line.partition('=')[2])
            row = profile.snapshot()['generations'][0]
            self.assertGreaterEqual(row['segment_opens'], 3)
            self.assertIsNotNone(row['input_start_seconds'])
            self.assertGreater(row['last_output_time_seconds'], 2)


if __name__ == '__main__':
    unittest.main()
