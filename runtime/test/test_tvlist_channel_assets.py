"""Portable logo ownership, bounded decoding and crash-safe asset plans."""
import base64
import io
import json
import os
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import channel_numbers as numbers
import tvlist_channel_assets as assets
from PIL import Image, PngImagePlugin

A, B, C = ('0' * 31 + digit for digit in '123')


def png(color='red', metadata=False):
    output = io.BytesIO(); info = PngImagePlugin.PngInfo()
    if metadata: info.add_text('Source', 'private-cache-metadata')
    Image.new('RGBA', (20, 10), color).save(output, 'PNG', pnginfo=info)
    return output.getvalue()


def bundle(*rows, overrides=None):
    value = {'version': 1, 'logos': [{'id': identity, 'png': base64.b64encode(raw).decode('ascii')}
                                      for identity, raw in rows]}
    if overrides is not None:
        value['numbers'] = {'version': 1, 'mode': 'custom', 'overrides': overrides}
    return value


class ChannelAssets(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory(); self.addCleanup(self.folder.cleanup)
        self.data = Path(self.folder.name)
        self.entries = [{'id': A, 'name': 'Same display name', 'number': [1, 0]},
                        {'id': B, 'name': 'Same display name', 'number': [2, 0]}]
        self.write('jellyfin/import-channels.json', json.dumps(self.entries).encode())

    def write(self, path, raw):
        target = self.data / path; target.parent.mkdir(parents=True, exist_ok=True); target.write_bytes(raw)

    def snapshot(self):
        return {path.relative_to(self.data).as_posix(): path.read_bytes() for path in self.data.rglob('*') if path.is_file()}

    def own(self, identity, major, raw=None):
        raw = raw or png(); name = str(major)
        self.write(f'jellyfin/logos/original/{name}.png', raw)
        self.write(f'jellyfin/logos/original/{name}.identity', identity.encode())
        self.write(f'jellyfin/logos/{name}.png', raw)
        path = self.data / assets.OWNERS
        owners = json.loads(path.read_text()) if path.exists() else {}
        owners[name] = identity; self.write(assets.OWNERS, json.dumps(owners).encode())

    def test_export_all_owned_including_absent_and_strip_image_metadata_only(self):
        self.own(A, 1, png(metadata=True)); self.own(C, 9, png('blue'))
        before = self.snapshot(); value = assets.export_assets(self.data)
        self.assertEqual({row['id'] for row in value['logos']}, {A, C})
        self.assertNotIn('numbers', value)
        self.assertNotIn(b'private-cache-metadata', base64.b64decode(value['logos'][0]['png']))
        self.assertEqual(self.snapshot(), before)
        self.write(assets.PREFERENCES, json.dumps({'version': 1, 'mode': 'custom', 'overrides': {A: [101, 0], C: [909, 0]}}).encode())
        self.assertEqual(assets.export_assets(self.data)['numbers']['overrides'], {A: [101, 0], C: [909, 0]})

    def test_identical_export_is_noop_including_absent_owned_logo(self):
        self.own(A, 1, png(metadata=True)); self.own(C, 9, png('blue'))
        self.write(assets.PREFERENCES, json.dumps({'version': 1, 'mode': 'custom', 'overrides': {A: [101, 0], C: [909, 0]}}).encode())
        before = self.snapshot(); plan = assets.prepare_assets(self.data, assets.export_assets(self.data))
        self.assertEqual(plan, {'version': 1, 'before': {}, 'after': {}})
        assets.apply_assets(self.data, plan); self.assertEqual(self.snapshot(), before)

    def test_owned_legacy_gif_original_exports_prepared_png_and_roundtrip_is_noop(self):
        gif = io.BytesIO(); Image.new('RGB', (275, 170), 'red').save(gif, 'GIF')
        self.own(A, 1); self.write('jellyfin/logos/original/1.png', gif.getvalue())
        before = self.snapshot(); value = assets.export_assets(self.data)
        self.assertEqual(len(value['logos']), 1)
        self.assertTrue(base64.b64decode(value['logos'][0]['png']).startswith(b'\x89PNG'))
        self.assertEqual(assets.prepare_assets(self.data, value), {'version': 1, 'before': {}, 'after': {}})
        self.assertEqual(self.snapshot(), before)
        with self.assertRaises(ValueError): assets.validate_assets(bundle((A, gif.getvalue())))
        plan = assets.prepare_assets(self.data, bundle((A, png('blue'))))
        assets.apply_assets(self.data, plan)
        self.assertTrue((self.data / 'jellyfin/logos/original/1.png').read_bytes().startswith(b'\x89PNG'))
        assets.recover_assets(self.data, plan); self.assertEqual(self.snapshot(), before)

    def test_legacy_gif_never_uses_a_different_uuid_prepared_logo(self):
        gif = io.BytesIO(); Image.new('RGB', (3, 3), 'red').save(gif, 'GIF')
        self.own(A, 1, png('blue')); self.write('jellyfin/logos/original/1.png', gif.getvalue())
        self.write('jellyfin/logos/original/1.identity', C.encode())
        value = assets.export_assets(self.data)
        self.assertEqual({row['id'] for row in value['logos']}, {A, C})
        for row in value['logos']:
            with Image.open(io.BytesIO(base64.b64decode(row['png']))) as image:
                self.assertEqual(image.getpixel((0, 0)), (0, 0, 255, 255) if row['id'] == A else (255, 0, 0, 255))

    def test_orphan_stamped_gif_uses_own_first_frame_and_reimport_is_noop(self):
        gif = io.BytesIO(); Image.new('RGB', (275, 170), 'red').save(
            gif, 'GIF', save_all=True, append_images=[Image.new('RGB', (275, 170), 'blue')])
        self.write('jellyfin/logos/original/648.png', gif.getvalue())
        self.write('jellyfin/logos/original/648.identity', C.encode())
        before = self.snapshot(); value = assets.export_assets(self.data)
        self.assertEqual([row['id'] for row in value['logos']], [C])
        with Image.open(io.BytesIO(base64.b64decode(value['logos'][0]['png']))) as image:
            self.assertEqual(image.size, (275, 170)); self.assertEqual(image.getpixel((0, 0)), (255, 0, 0, 255))
        self.assertEqual(assets.prepare_assets(self.data, value), {'version': 1, 'before': {}, 'after': {}})
        self.assertEqual(self.snapshot(), before)

    def test_commit_owned_logos_and_numbers_without_other_identity_changes(self):
        self.write('recordings/keep', b'recording'); self.write('links/keep', b'link')
        self.write('jellyfin/channel-number-assignments.json', b'{"reserved":"unchanged"}')
        before = self.snapshot(); plan = assets.prepare_assets(self.data, bundle((A, png()), overrides={A: [101, 2]}))
        self.assertEqual(self.snapshot(), before)
        assets.apply_assets(self.data, plan)
        self.assertEqual((self.data / 'jellyfin/logos/original/1.identity').read_text(), A)
        self.assertEqual(json.loads((self.data / assets.OWNERS).read_text()), {'1': A})
        self.assertEqual(numbers.read(self.data)['overrides'], {A: (101, 2)})
        self.assertEqual((self.data / 'jellyfin/import-channels.json').read_bytes(), before['jellyfin/import-channels.json'])
        for path in ('recordings/keep', 'links/keep', 'jellyfin/channel-number-assignments.json'):
            self.assertEqual((self.data / path).read_bytes(), before[path])
        assets.recover_assets(self.data, plan); self.assertEqual(self.snapshot(), before)

    def test_missing_numbers_preserves_mode_and_existing_number_overrides(self):
        self.write(assets.PREFERENCES, json.dumps({'version': 1, 'mode': 'default', 'overrides': {B: [202, 0]}}).encode())
        before = (self.data / assets.PREFERENCES).read_bytes()
        assets.apply_assets(self.data, assets.prepare_assets(self.data, bundle((A, png()))))
        self.assertEqual((self.data / assets.PREFERENCES).read_bytes(), before)

    def test_custom_map_merges_unmentioned_numbers_and_rejects_collisions(self):
        self.write(assets.PREFERENCES, json.dumps({'version': 1, 'mode': 'custom', 'overrides': {B: [202, 0]}}).encode())
        plan = assets.prepare_assets(self.data, bundle(overrides={A: [101, 0]})); assets.apply_assets(self.data, plan)
        self.assertEqual(numbers.read(self.data)['overrides'], {A: (101, 0), B: (202, 0)})
        before = self.snapshot()
        with self.assertRaises(ValueError): assets.prepare_assets(self.data, bundle(overrides={A: [202, 0]}))
        self.assertEqual(self.snapshot(), before)

    def test_unknown_uuid_is_held_not_matched_by_name_then_promoted(self):
        plan = assets.prepare_assets(self.data, bundle((C, png()), overrides={C: [303, 0]}))
        assets.apply_assets(self.data, plan)
        self.assertFalse((self.data / assets.OWNERS).exists())
        self.assertEqual(numbers.read(self.data)['mode'], 'default')
        self.assertEqual(assets.validate_assets(json.loads((self.data / assets.PENDING).read_text()))['logos'][0]['id'], C)
        fresh = self.entries + [{'id': C, 'name': 'Same display name', 'number': [3, 0]}]
        self.assertTrue(assets.promote_pending(self.data, fresh))
        self.assertEqual(json.loads((self.data / assets.OWNERS).read_text()), {'3': C})
        self.assertEqual(numbers.read(self.data)['overrides'], {C: (303, 0)})
        self.assertFalse((self.data / assets.PENDING).exists())
        self.assertFalse(assets.promote_pending(self.data, fresh))

    def test_ambiguous_major_does_not_assign_logo_to_another_minor(self):
        entries = [{'id': A, 'number': [1, 1]}, {'id': B, 'number': [1, 2]}]
        assets.apply_assets(self.data, assets.prepare_assets(self.data, bundle((A, png())), entries))
        self.assertFalse((self.data / assets.OWNERS).exists())
        self.assertTrue((self.data / assets.PENDING).is_file())

    def test_reject_invalid_base64_png_frames_paths_and_repeated_uuid(self):
        cases = [bundle((A, b'not an image')), bundle((A, png() + b'ignored')), bundle((A, png()), (A.upper(), png()))]
        broken = bundle((A, png())); broken['logos'][0]['png'] = '!'; cases.append(broken)
        extra = bundle((A, png())); extra['logos'][0]['path'] = '../../outside'; cases.append(extra)
        animated = io.BytesIO(); Image.new('RGBA', (2, 2), 'red').save(animated, 'PNG', save_all=True, append_images=[Image.new('RGBA', (2, 2), 'blue')])
        cases.append(bundle((A, animated.getvalue())))
        huge = bytearray(png()); huge[16:20] = struct.pack('>I', 9000); cases.append(bundle((A, bytes(huge))))
        for value in cases:
            with self.subTest(value=list(value)), self.assertRaises(ValueError): assets.validate_assets(value)

    def test_total_bounds_and_default_number_map_are_rejected(self):
        with patch.object(assets, 'MAX_TOTAL_BYTES', 10), self.assertRaises(ValueError): assets.validate_assets(bundle((A, png())))
        with patch.object(assets, 'MAX_TOTAL_PIXELS', 10), self.assertRaises(ValueError): assets.validate_assets(bundle((A, png())))
        value = bundle(overrides={}); value['numbers']['mode'] = 'default'
        with self.assertRaises(ValueError): assets.validate_assets(value)

    def test_plan_cannot_write_lineup_arbitrary_paths_or_promotion_journal(self):
        for relative in ('../outside', 'jellyfin/import-channels.json', assets.PROMOTION):
            plan = {'version': 1, 'before': {relative: None}, 'after': {relative: None}}
            with self.subTest(path=relative), self.assertRaises(ValueError): assets.apply_assets(self.data, plan)

    def test_apply_failure_rolls_back_all_partial_owned_writes(self):
        self.own(A, 1, png('blue')); before = self.snapshot()
        plan = assets.prepare_assets(self.data, bundle((A, png('red')), overrides={A: [101, 0]}))
        original = assets._write; calls = 0
        def fail_once(*args):
            nonlocal calls
            calls += 1
            if calls == 2: raise OSError('fixture write failure')
            return original(*args)
        with patch.object(assets, '_write', side_effect=fail_once), self.assertRaises(OSError): assets.apply_assets(self.data, plan)
        self.assertEqual(self.snapshot(), before)

    def test_concurrent_changes_are_never_overwritten(self):
        self.own(A, 1); plan = assets.prepare_assets(self.data, bundle((A, png('blue'))))
        path = 'jellyfin/logos/original/1.png'; self.write(path, png('green'))
        before = self.snapshot()
        with self.assertRaises(ValueError): assets.apply_assets(self.data, plan)
        with self.assertRaises(ValueError): assets.recover_assets(self.data, plan)
        self.assertEqual(self.snapshot(), before)

    def test_interrupted_pending_promotion_recovers_then_reapplies(self):
        assets.apply_assets(self.data, assets.prepare_assets(self.data, bundle((C, png()))))
        fresh = self.entries + [{'id': C, 'number': [3, 0]}]
        plan = assets.prepare_assets(self.data, bundle(), fresh)
        self.write(assets.PROMOTION, assets._wire(plan))
        relative = next(iter(plan['after'])); assets._write(self.data, relative, base64.b64decode(plan['after'][relative]))
        self.assertTrue(assets.promote_pending(self.data, fresh))
        self.assertFalse((self.data / assets.PROMOTION).exists())
        self.assertEqual(json.loads((self.data / assets.OWNERS).read_text()), {'3': C})

    def test_empty_assets_do_not_import_artwork_libraries(self):
        original = __import__; calls = []
        def tracked(name, *args, **kwargs):
            if name in ('PIL', 'channel_logos'): calls.append(name)
            return original(name, *args, **kwargs)
        with patch('builtins.__import__', side_effect=tracked): assets.prepare_assets(self.data, bundle())
        self.assertEqual(calls, [])

    def test_symlink_parent_is_rejected_before_any_asset_write(self):
        outside = self.data / 'outside'; outside.mkdir()
        logos = self.data / 'jellyfin/logos'
        try: logos.symlink_to(outside, target_is_directory=True)
        except OSError as error:
            self.skipTest('Host does not permit fixture symlinks: ' + str(error))
        with self.assertRaises(ValueError): assets.prepare_assets(self.data, bundle((A, png())))
        self.assertEqual(list(outside.iterdir()), [])


if __name__ == '__main__': unittest.main()
