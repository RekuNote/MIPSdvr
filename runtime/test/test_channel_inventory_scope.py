"""Actual MultiSource collection + channel preparation during account outages."""
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

HERE=Path(__file__).resolve().parent
TOOLS=HERE.parent/'tools'
sys.path.insert(0,str(TOOLS))
from jellyfin_guide import prepare_channels
from jellyfin_source import MultiSource


def identity(number):return f'{number:032x}'


class InventoryScope(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder=Path(self.tmp.name)/'jellyfin'
        self.folder.mkdir()
        self.output=self.folder/'import-channels.tcl'
        self.environment=patch.dict(os.environ,OPENTE3_TRANSLATION_DATA=self.tmp.name)
        self.environment.start();self.addCleanup(self.environment.stop)

    def source(self, current, offline=('jellyfin.2',), token='fixture'):
        providers=[]
        for section in ('jellyfin','jellyfin.2'):
            client=SimpleNamespace(url='https://fixture.invalid/'+section,user_id='fixture-user',authorization=f'Token="{token}"')
            def channels(offset,limit,section=section):
                if section in offline:raise OSError('Synthetic unavailable provider')
                rows=[dict(Id=identity(n),Name=f'Channel {n}',ChannelNumber=str(number),Type='TvChannel') for n,number in current.get(section,[])]
                return dict(Items=rows[offset:offset+limit],TotalRecordCount=len(rows))
            providers.append((section,SimpleNamespace(client=client,channels=channels)))
        source=object.__new__(MultiSource)
        source.sources=providers;source.live_tv={s for s,_ in providers};source.owner={}
        return source

    def previous(self, rows, token='fixture'):
        result=[]
        for section,n,number in rows:
            account=hashlib.sha256('\n'.join((section,'https://fixture.invalid/'+section,'fixture-user',token)).encode()).hexdigest()
            result.append(dict(id=identity(n),name=f'Old {n}',number=[number,0],provider=section,provider_account=account))
        self.output.with_suffix('.json').write_text(json.dumps(result))

    def test_offline_second_provider_cannot_restore_removed_primary(self):
        self.previous([('jellyfin',1,55),('jellyfin.2',2,80)])
        rows=prepare_channels(self.source({'jellyfin':[(3,56)]}),self.output)
        self.assertEqual({r['id'] for r in rows},{identity(2),identity(3)})
        self.assertNotIn(identity(1),self.output.with_suffix('.json').read_text())

    def test_offline_provider_retains_stable_numbers_and_new_collision_moves(self):
        self.previous([('jellyfin.2',2,80)])
        rows=prepare_channels(self.source({'jellyfin':[(3,80)]}),self.output)
        numbers={r['id']:tuple(r['number']) for r in rows}
        self.assertEqual(numbers[identity(2)],(80,0))
        self.assertNotEqual(numbers[identity(3)],(80,0))

    def test_changed_account_cannot_inherit_previous_channels(self):
        self.previous([('jellyfin.2',2,80)],token='old-fixture-account')
        rows=prepare_channels(self.source({'jellyfin':[(3,56)]}),self.output)
        self.assertEqual([r['id'] for r in rows],[identity(3)])

    def test_all_offline_keeps_only_scoped_previous_channels(self):
        self.previous([('jellyfin',1,55),('jellyfin.2',2,80)])
        rows=prepare_channels(self.source({},offline=('jellyfin','jellyfin.2')),self.output)
        self.assertEqual({r['id'] for r in rows},{identity(1),identity(2)})

    def test_complete_empty_primary_is_authoritative_despite_second_outage(self):
        self.previous([('jellyfin',1,55),('jellyfin.2',2,80)])
        rows=prepare_channels(self.source({'jellyfin':[]}),self.output)
        self.assertEqual([r['id'] for r in rows],[identity(2)])

    def test_healthy_recovery_removes_old_offline_rows(self):
        self.previous([('jellyfin',1,55),('jellyfin.2',2,80)])
        rows=prepare_channels(self.source({'jellyfin':[(3,56)],'jellyfin.2':[(4,81)]},offline=()),self.output)
        self.assertEqual({r['id'] for r in rows},{identity(3),identity(4)})


if __name__=='__main__':unittest.main()
