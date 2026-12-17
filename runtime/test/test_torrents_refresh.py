"""Fresh lifecycle/metrics/managed-completion records; no engines contacted."""
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
# The backend is Linux-only. These read-only payload tests call no account APIs.
if sys.platform == 'win32':
    for name in ('pwd', 'grp'):
        sys.modules.setdefault(name, ModuleType(name))
from jellyfin_torrents import Torrents, PROGRESS, FINISHED
from torrents_catalog import Catalog

TITLE = dict(key='radarr:42', type='Movie', title='Example', minutes=95)


class RefreshTest(unittest.TestCase):
    def test_missing_rpc_row_is_unknown_and_never_a_measured_zero(self):
        with tempfile.TemporaryDirectory() as folder:
            api = Mock()
            api.rpc.return_value = {'torrents': []}
            catalog = Catalog(SimpleNamespace(state=Path(folder), service=lambda name: api), start=False)
            catalog.jobs = {'hash': dict(done=False, detail=TITLE, name='Example.2025.1080p',
                indexer='Personal', size=100, added=1)}
            row = catalog.progress()[0]
            self.assertEqual(row['state'], 'unknown')
            self.assertTrue(all(row[field] is None for field in ('percent', 'rate', 'eta', 'peers')))
            status, description = Torrents.job_status(row)
            self.assertEqual(status, 'Status unavailable')
            self.assertNotIn('0%', description)
            self.assertNotIn('/s', description)
            self.assertNotIn('peer', description)
            api.rpc.return_value = {'torrents': [dict(hashString='hash', percentDone=0,
                rateDownload=0, peersConnected=0, eta=-1, status=4)]}
            row = catalog.progress()[0]
            self.assertEqual(row['percent'], 0)
            self.assertEqual(Torrents.job_status(row)[0], '0% - Starting')
            self.assertIsNone(row['eta'])
            self.assertFalse(catalog.jobs['hash']['done'])

    def test_partial_and_paused_metrics_do_not_invent_values(self):
        self.assertEqual(Torrents.job_status({'state': 'downloading'})[0], 'Downloading')
        description = Torrents.job_status({'state': 'downloading', 'percent': 27,
                                          'rate': None, 'eta': None, 'peers': None})[1]
        self.assertEqual(description, '27% - Downloading')
        self.assertEqual(Torrents.job_status({'state': 'paused', 'percent': 27})[0], '27% - Paused')
        self.assertEqual(Torrents.job_status({'state': 'downloading', 'percent': float('nan')})[0], 'Downloading')

    def test_long_lived_provider_observes_transfer_completion_and_import(self):
        progress = [dict(TITLE, id='hash', state='downloading', percent=2, rate=1024, eta=3600, peers=1)]
        finished = []
        visible = False
        item = dict(Id=uuid.UUID(int=42).hex, Type='Movie', Name='Example',
                    Path='/var/lib/opentivo-torrents/media/movies/Example/video.mkv')
        od = SimpleNamespace(identity_path=None, artwork=None, source=SimpleNamespace(),
            remember=lambda row: 0x20000042,
            collection=lambda n, offers=False,**kw: dict(type='collection', title='Example'),
            mix=lambda n, details=False,**kw: dict(type='mix', mixId=f'tivo:mx.{n}', leaf=True),
            availability=lambda n: dict(type='mixOfferSummary', available=True))
        provider = Torrents(od, lambda action, **kw: progress if action == 'progress' else finished,
                            finished_resolver=lambda row: dict(item) if visible else None)
        request = dict(type='mixMappingSearch', parentMixId=[f'tivo:mx.{PROGRESS}'], format='idSequence')
        first = provider.reply(request)
        old_id = first['objectIdAndType'][0]
        progress[0].update(percent=82, rate=2 << 20, eta=120, peers=9)
        latest = provider.reply(dict(type='mixMappingSearch', objectIdAndType=[old_id]))['mixMapping'][0]
        self.assertIn('82% - Downloading | 2.0 MiB/s | 2m remaining | 9 peers', latest['childMix']['description'])
        progress.clear()
        self.assertEqual(provider.reply(request)['objectIdAndType'], [])
        finished.append(dict(TITLE))
        request = dict(type='mixMappingSearch', parentMixId=[f'tivo:mx.{FINISHED}'])
        self.assertEqual(provider.reply(request)['mixMapping'], [])
        visible = True
        self.assertEqual(provider.reply(request)['mixMapping'][0]['childMixId'], 'tivo:mx.536870978')

    def test_finished_items_selects_managed_edition_and_retries_after_local_outage(self):
        ordinary = dict(Id=uuid.UUID(int=1).hex, Type='Movie', ProviderIds={'Tmdb': '42'},
                        Path='/ordinary/example.mkv')
        managed = dict(ordinary, Id=uuid.UUID(int=2).hex,
                       Path='/var/lib/opentivo-torrents/media/movies/Example/video.mkv',
                       UserData={'PlaybackPositionTicks': 120000000})
        api = SimpleNamespace(user_id='user', get=Mock(return_value={'Items': [ordinary, managed]}))
        owner = SimpleNamespace(client=api)
        source = SimpleNamespace(sources=[('jellyfin.local', owner)],
                                 _mark=lambda section, owner, rows: rows)
        provider = Torrents(SimpleNamespace(source=source, identity_path=None),
                            lambda action, **kw: [TITLE])
        first = provider.finished_items()
        self.assertEqual([row['Id'] for row in first], [managed['Id']])
        self.assertEqual(first[0]['UserData'], managed['UserData'])
        api.get.side_effect = [OSError('fixture outage'), {'Items': [ordinary, managed]}]
        self.assertEqual(provider.finished_items(), [])
        self.assertEqual(provider.finished_items()[0]['Id'], managed['Id'])
        self.assertEqual(api.get.call_count, 3)

    def test_finished_series_episodes_are_fresh_bounded_and_owned(self):
        managed = lambda i: dict(Id=uuid.UUID(int=i).hex, Type='Episode',
            Path='/var/lib/opentivo-torrents/media/shows/Series/'+str(i)+'.mkv')
        api = SimpleNamespace(user_id='user', get=Mock(side_effect=lambda path, **kw:
            {'Items': [managed(kw['startIndex'] + i + 1) for i in range(kw['limit'])]}))
        owner = SimpleNamespace(client=api)
        source = SimpleNamespace(sources=[('jellyfin.local', owner)])
        provider = Torrents(SimpleNamespace(source=source, identity_path=None),
                            lambda action, **kw: [dict(TITLE, type='Series')],
                            finished_resolver=lambda row: dict(Id=uuid.UUID(int=999).hex, Type='Series'))
        rows = provider.finished_items()
        self.assertEqual(len(rows), 512)
        self.assertEqual(api.get.call_count, 6)
        self.assertEqual(api.get.call_args.kwargs['limit'], 12)
        self.assertTrue(all(row['_torrent_download'] and row['_server'] == 'jellyfin.local' for row in rows))
        self.assertTrue(all(call.kwargs['includeItemTypes'] == 'Episode' for call in api.get.call_args_list))


if __name__ == '__main__':
    unittest.main()
