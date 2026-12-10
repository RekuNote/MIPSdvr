"""Custom presentation numbers never enter original identity/tuning outputs."""
from copy import deepcopy
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
import uuid
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import channel_numbers as numbers
from jellyfin_guide import channel_map, channel_script, allocate_numbers
from native_rf import tuning


def identity(n):
    return uuid.UUID(int=n).hex


def lineup():
    return [dict(id=identity(1), name='BBC News', number=(33, 0), idChannel=0x200000000021ffff, idStation=1001),
            dict(id=identity(2), name='BBC One', number=(42, 0), idChannel=0x20000000002affff, idStation=1002),
            dict(id=identity(3), name='BBC Two', number=(17, 0), idChannel=0x200000000011ffff, idStation=1003)]


def custom():
    return dict(version=1, mode='custom', overrides={identity(1): [601, 0], identity(2): [101, 0], identity(3): [102, 0]})


class Numbers(unittest.TestCase):
    def test_default_is_identical_even_with_saved_custom_overrides(self):
        value = custom();value['mode'] = 'default'
        crosswalk = numbers.Crosswalk(lineup(), value)
        self.assertEqual([row.native_number for row in crosswalk.ordered()], [(17, 0), (33, 0), (42, 0)])
        self.assertTrue(all(row.native_number == row.display_number for row in crosswalk.by_id.values()))
        self.assertEqual(crosswalk.wire(), b'OPENTE3_CHANNEL_NUMBERS\t1\tdefault\n')

    def test_display_and_tune_are_inverses_without_old_number_aliases(self):
        crosswalk = numbers.Crosswalk(lineup(), custom())
        for row in crosswalk.by_id.values():
            self.assertEqual(crosswalk.tune(crosswalk.display(row.native_number)), row.native_number)
        with self.assertRaises(KeyError):crosswalk.tune((33, 0))

    def test_sorting_happens_before_pagination_and_channel_up_down(self):
        crosswalk = numbers.Crosswalk(lineup(), custom())
        ids = [identity(1), identity(2), identity(3)]
        self.assertEqual([row.id for row in crosswalk.page(ids, 0, 2)], [identity(2), identity(3)])
        self.assertEqual(crosswalk.neighbour(identity(2), 1, ids).id, identity(3))
        self.assertEqual(crosswalk.neighbour(identity(2), -1, ids).id, identity(1))
        self.assertIsNone(crosswalk.neighbour(identity(2), -1, ids, False))
        self.assertEqual([row.id for row in crosswalk.page([identity(1), identity(3)], 0, 1)], [identity(3)])

    def test_inventory_order_cannot_change_mapping_or_identity_digest(self):
        a = numbers.Crosswalk(lineup(), custom());b = numbers.Crosswalk(reversed(lineup()), custom())
        self.assertEqual(a.wire(), b.wire());self.assertEqual(a.identity_digest, b.identity_digest)

    def test_presentation_mapping_preserves_every_canonical_adapter_output(self):
        entries = lineup();before = deepcopy(entries)
        baseline = channel_map(entries), channel_script(entries, native_rf=True), tuning(entries)
        crosswalk = numbers.Crosswalk(entries, custom())
        self.assertEqual(entries, before)
        self.assertEqual((channel_map(entries), channel_script(entries, native_rf=True), tuning(entries)), baseline)
        for entry in entries:
            row = crosswalk.by_id[entry['id']]
            self.assertEqual(crosswalk.tune(row.display_number), tuple(entry['number']))
            self.assertEqual(row.id, entry['id'])
        self.assertEqual({entry['id']: (entry['idChannel'], entry['idStation']) for entry in entries},
                         {entry['id']: (entry['idChannel'], entry['idStation']) for entry in before})

    def test_custom_number_swaps_are_valid_but_collisions_are_rejected(self):
        value = dict(version=1, mode='custom', overrides={identity(1): [42, 0], identity(2): [33, 0]})
        self.assertEqual(numbers.Crosswalk(lineup(), value).tune((42, 0)), (33, 0))
        value['overrides'].pop(identity(2))
        with self.assertRaisesRegex(ValueError, 'already in use'):numbers.Crosswalk(lineup(), value)

    def test_bad_numbers_and_duplicate_identities_fail_closed(self):
        for bad in [(True, 0), (0, 0), (65536, 0), (1, 32768), (1.2, 0), '0', '01', '1; exit', [1]]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):numbers.number(bad)
        for bad in [lineup() + [lineup()[0]], [*lineup()[:2], dict(id=identity(4), number=(33, 0))]]:
            with self.assertRaises(ValueError):numbers.Crosswalk(bad)

    def test_persistence_touches_only_custom_settings_and_view_artifact(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder);defaults = root / 'jellyfin/channel-number-assignments.json'
            defaults.parent.mkdir();defaults.write_text(json.dumps({identity(1): [33, 0]}));before = defaults.read_bytes()
            with patch.dict(os.environ, {'OPENTE3_TRANSLATION_DATA': folder}):
                numbers.save(root, custom(), lineup())
                numbers.prepare(root, lineup(), root / 'custom.tsv')
            self.assertEqual(numbers.read(root), numbers.preferences(custom()))
            self.assertEqual(defaults.read_bytes(), before)
            self.assertEqual(sorted(path.name for path in defaults.parent.iterdir()),
                             ['channel-number-assignments.json', 'channel-number-preferences.json'])
            self.assertIn(b'33\t0\t601\t0\t' + identity(1).encode(), (root / 'custom.tsv').read_bytes())

    def test_returning_provider_cannot_silently_rebind_a_custom_number(self):
        value = custom();value['overrides'][identity(4)] = [601, 0]
        numbers.Crosswalk(lineup(), value)
        with self.assertRaises(ValueError):numbers.Crosswalk(lineup() + [dict(id=identity(4), number=(999, 0))], value)

    def test_missing_preferences_default_but_corrupt_preferences_are_not_ignored(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(numbers.read(folder)['mode'], 'default')
            path = numbers.settings_path(folder);path.parent.mkdir();path.write_text('{')
            with self.assertRaises(ValueError):numbers.read(folder)

    def test_reviewed_proposal_must_match_the_original_inventory(self):
        changes = [dict(id=row['id'], old_number=row['number'], new_number=custom()['overrides'][row['id']]) for row in lineup()]
        self.assertEqual(numbers.proposed(lineup(), changes), numbers.preferences(custom()))
        changes[0]['old_number'] = [123, 0]
        with self.assertRaises(ValueError):numbers.proposed(lineup(), changes)

    def test_default_allocator_never_reads_custom_preferences(self):
        channels = [dict(Id=row['id'], Name=row['name'], ChannelNumber=str(row['number'][0])) for row in lineup()]
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {'OPENTE3_TRANSLATION_DATA': folder}):
            numbers.save(folder, custom(), lineup())
            result = allocate_numbers(channels)
        self.assertEqual({row['id']: row['number'] for row in result}, {row['id']: row['number'] for row in lineup()})


if __name__ == '__main__':unittest.main()
