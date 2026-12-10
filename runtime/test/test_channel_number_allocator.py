"""Provider refreshes cannot rebind persisted original native identities."""
from copy import deepcopy
import itertools
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import jellyfin_guide as guide


def identity(n):return uuid.UUID(int=n).hex
def channel(n, number, name=None):
    return dict(Id=identity(n), ChannelNumber=number, Name=name or 'Channel '+str(n))


class NativeAssignments(unittest.TestCase):
    def saved(self, root, value):
        path=Path(root)/'channel-number-assignments.json'
        path.write_text(json.dumps(value,sort_keys=True));return path

    def allocated(self, rows):return {row['id']:row['number'] for row in guide.allocate_numbers(rows)}

    def test_provider_number_change_keeps_original_native_number(self):
        with tempfile.TemporaryDirectory() as root:
            path=self.saved(root,{identity(1):[645,0]});before=path.read_bytes()
            with patch.object(guide,'_numbers_path',return_value=path):
                self.assertEqual(self.allocated([channel(1,'1252','BBC UHD 4')]),{identity(1):(645,0)})
            self.assertEqual(path.read_bytes(),before)

    def test_new_channel_cannot_claim_an_existing_or_offline_native_number(self):
        with tempfile.TemporaryDirectory() as root:
            path=self.saved(root,{identity(1):[645,0],identity(2):[1,0]})
            with patch.object(guide,'_numbers_path',return_value=path):
                result=self.allocated([channel(3,'645'),channel(1,'1252'),channel(4,'1')])
            self.assertEqual(result,{identity(1):(645,0),identity(3):(2,0),identity(4):(3,0)})
            self.assertEqual(json.loads(path.read_text())[identity(2)],[1,0])

    def test_inventory_order_cannot_move_any_remembered_identity(self):
        rows=[channel(1,'1252'),channel(2,'645'),channel(3,'42')]
        for permutation in itertools.permutations(rows):
            with self.subTest(order=[row['Id'] for row in permutation]), tempfile.TemporaryDirectory() as root:
                path=self.saved(root,{identity(1):[645,0],identity(2):[42,0]})
                with patch.object(guide,'_numbers_path',return_value=path):result=self.allocated(permutation)
                self.assertEqual(result[identity(1)],(645,0));self.assertEqual(result[identity(2)],(42,0))
                self.assertEqual(result[identity(3)],(1,0))

    def test_raw_provider_number_and_name_collision_never_drops_saved_uuid(self):
        with tempfile.TemporaryDirectory() as root:
            path=self.saved(root,{identity(1):[141,0],identity(2):[142,0]})
            rows=[channel(3,'50','Same Name'),channel(1,'50','Same Name'),channel(2,'50','Same Name')]
            with patch.object(guide,'_numbers_path',return_value=path):result=self.allocated(rows)
            self.assertEqual(result,{identity(1):(141,0),identity(2):(142,0)})

    def test_truly_new_raw_duplicates_keep_the_existing_deduplication_contract(self):
        rows=[channel(1,'50','Same Name'),channel(2,'50',' same NAME '),channel(3,'50','Other Name')]
        before=deepcopy(rows)
        with patch.object(guide,'_numbers_path',return_value=None):result=self.allocated(rows)
        self.assertEqual(result,{identity(1):(50,0),identity(3):(1,0)});self.assertEqual(rows,before)

    def test_refresh_persists_identity_mapping_and_keeps_subchannels(self):
        with tempfile.TemporaryDirectory() as root:
            path=self.saved(root,{identity(1):[645,2]})
            with patch.object(guide,'_numbers_path',return_value=path):
                first=self.allocated([channel(1,'99'),channel(2,'645.2')]);saved=path.read_bytes()
                second=self.allocated([channel(2,'98'),channel(1,'97')])
            self.assertEqual(first,second);self.assertEqual(first[identity(1)],(645,2))
            self.assertEqual(path.read_bytes(),saved)

    def test_conflicting_or_corrupt_saved_assignments_fail_before_reallocation(self):
        cases=[{identity(1):[645,0],identity(2):[645,0]}, {identity(1):[True,0]},
               {identity(1):[65536,0]}, {identity(1):[1,32768]}, [], '{']
        for value in cases:
            with self.subTest(value=value), tempfile.TemporaryDirectory() as root:
                path=self.saved(root,value) if value!='{' else Path(root)/'channel-number-assignments.json'
                if value=='{':path.write_text(value)
                before=path.read_bytes()
                with patch.object(guide,'_numbers_path',return_value=path),self.assertRaises(ValueError):
                    guide.allocate_numbers([channel(1,'1252'),channel(2,'1253')])
                self.assertEqual(path.read_bytes(),before)

    def test_historical_duplicate_slot_retains_one_active_identity_and_all_history(self):
        with tempfile.TemporaryDirectory() as root:
            saved={identity(1):[645,0],identity(2):[645,0],identity(3):[1,0],identity(4):[1,0]}
            path=self.saved(root,saved)
            with patch.object(guide,'_numbers_path',return_value=path):
                result=self.allocated([channel(5,'1'),channel(1,'1252')])
            self.assertEqual(result,{identity(5):(2,0),identity(1):(645,0)})
            persisted=json.loads(path.read_text())
            for key,number in saved.items():self.assertEqual(persisted[key],number)

    def test_returning_historical_duplicate_fails_before_any_assignment_write(self):
        with tempfile.TemporaryDirectory() as root:
            path=self.saved(root,{identity(1):[645,0],identity(2):[645,0]})
            before=path.read_bytes()
            with patch.object(guide,'_numbers_path',return_value=path):
                self.assertEqual(self.allocated([channel(1,'1252')]),{identity(1):(645,0)})
                self.assertEqual(path.read_bytes(),before)
                with self.assertRaises(ValueError):self.allocated([channel(2,'1253'),channel(1,'1252')])
            self.assertEqual(path.read_bytes(),before)

    def test_prepare_channels_exports_the_saved_canonical_mapping_after_refresh(self):
        class Source:
            def channels(self,offset,count):return dict(Items=[channel(2,'645'),channel(1,'1252')],TotalRecordCount=2)
        with tempfile.TemporaryDirectory() as root:
            path=self.saved(root,{identity(1):[645,0]});output=Path(root)/'import-channels.tcl'
            with patch.object(guide,'_numbers_path',return_value=path):entries=guide.prepare_channels(Source(),output)
            mapping={row['id']:row['number'] for row in entries}
            self.assertEqual(mapping,{identity(1):(645,0),identity(2):(1,0)})
            self.assertEqual(guide.channel_map(entries),('1\t0\t'+identity(2)+'\n645\t0\t'+identity(1)+'\n').encode())
            self.assertNotIn('major 1252',output.read_text())


if __name__=='__main__':unittest.main()
