"""Native payload boundaries; no indexers, downloads or device are contacted."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from jellyfin_torrents import Torrents, ROOT, SEARCH, PROGRESS, FINISHED, PARTNER_ID


MOVIE = dict(key='radarr:42', type='Movie', title='Example Film', year=2025,
             overview='A real metadata synopsis.', genres=['Drama'], minutes=95, rating='PG')
VERSIONS = [dict(id=0, name='Example Film 2025 1080p', size=100, indexer='Personal', quality='1080p'),
            dict(id=1, name='Example Film 2025 720p', size=60, indexer='Personal', quality='720p')]


class NativeTorrentsTest(unittest.TestCase):
    def test_keyboard_scope_is_closed_by_central_before_normal_search(self):
        p = Torrents(SimpleNamespace(identity_path=None), lambda *a, **k: [])
        request = dict(type='unifiedItemSearch', keyword='"BI*"')
        self.assertFalse(p.handles(request))
        p.observe(dict(type='mixSearch', entryPoint='torrentsRoot'))
        p.observe(dict(type='candyBarGet', screenIdentifier=dict(screenName='searchScreen')))
        self.assertTrue(p.handles(request))
        p.observe(dict(type='candyBarGet', screenIdentifier=dict(screenName='tivoCentralScreen')))
        p.observe(dict(type='candyBarGet', screenIdentifier=dict(screenName='searchScreen')))
        self.assertFalse(p.handles(request))

    def setUp(self):
        self.calls = []
        self.versions = [dict(v) for v in VERSIONS]
        self.progress = [dict(MOVIE, id='hash', percent=42, state='downloading', message='',
                              rate=1572864, eta=121, peers=8, size=1 << 30)]
        self.finished = [dict(MOVIE)]
        self.od = SimpleNamespace(artwork=None, identity_path=None,
            search_text=lambda request: request.get('keyword', '').strip('"*'),
            remember=lambda item: 0x20000042,
            collection=lambda n,offers=False,**kw:dict(type='collection',collectionId=f'tivo:cl.{n}',title=MOVIE['title']),
            availability=lambda n:dict(type='mixOfferSummary',available=True),
            mix=lambda n, details=False,**kw: dict(type='mix', mixId=f'tivo:mx.{n}',
                collectionId=f'tivo:cl.{n}', title=MOVIE['title'], leaf=True))
        self.provider = Torrents(self.od, self.call, finished_resolver=lambda row: dict(Id='local'))

    def call(self, action, **args):
        self.calls.append((action, args))
        if action == 'search':return [MOVIE]
        if action == 'releases':return dict(MOVIE, versions=self.versions)
        if action == 'progress':return self.progress
        if action == 'finished':return self.finished
        if action == 'download':return dict(ok=True)
        raise AssertionError(action)

    def test_entry_and_tabs_are_native_mixes(self):
        request = dict(type='mixMappingSearch', parentEntryPoint='torrentsRoot')
        self.assertTrue(self.provider.handles(request))
        rows = self.provider.reply(request)['mixMapping']
        self.assertEqual([r['childMix']['title'] for r in rows], ['Search', 'In progress', 'Finished'])
        self.assertEqual(self.provider.reply(dict(type='mixSearch', entryPoint='torrentsRoot'))['mix'][0]['screenType'], 'leftNavigation')
        self.assertEqual([row['childMix']['screenType'] for row in rows],
                         ['textList', 'threeColumnTextList', 'threeColumnTextList'])
        self.assertEqual(self.calls, [])

    def test_ordinary_search_and_dvr_are_never_claimed(self):
        for request in [dict(type='unifiedItemSearch', keyword='Example'),
                        dict(type='collectionSearch', collectionId=['tivo:cl.536870912']),
                        dict(type='myShowsItemSearch')]:
            self.assertFalse(self.provider.handles(request))
        self.assertTrue(self.provider.handles(dict(type='unifiedItemSearch', partnerId=[PARTNER_ID])))

    def test_search_returns_title_metadata_without_playback(self):
        result = self.provider.reply(dict(type='unifiedItemSearch', partnerId=[PARTNER_ID], keyword='Example'))
        row = result['unifiedItem'][0]
        self.assertEqual((row['title'], row['description'], row['movieYear']), (MOVIE['title'], MOVIE['overview'], 2025))
        self.assertFalse(row['hasBroadbandOffers'])
        self.assertNotIn('broadbandOfferGroupForCollectionId', row)

    def test_releases_are_download_only_and_explicitly_selected(self):
        n = self.provider.remember('title:' + MOVIE['key'], MOVIE)
        result = self.provider.reply(dict(type='offerSearch', collectionId=[f'tivo:cl.{n}']))
        self.assertEqual(len(result['offer']), 2)
        for row in result['offer']:
            self.assertEqual(row['transportType'], 'dod')
            self.assertEqual(row['sourceName'], 'Download Torrent')
            self.assertNotIn('uri', row['assetForAssetId'])
        self.assertFalse(any(action == 'download' for action, args in self.calls))
        offer = result['offer'][1]
        reply = self.provider.reply(dict(type='subscribe', idSetSource=dict(type='singleOfferSource', offerId=offer['offerId'])))
        self.assertEqual(reply['type'], 'subscribeResult')
        self.assertIn(('download', dict(key=MOVIE['key'], id=1)), self.calls)

    def test_jobs_cannot_be_opened_as_playback(self):
        request = dict(type='mixMappingSearch', parentMixId=[f'tivo:mx.{PROGRESS}'])
        row = self.provider.reply(request)['mixMapping'][0]['childMix']
        self.assertFalse(row['leaf'])
        self.assertIn('42%', row['description'])
        self.assertFalse(row['collectionForCollectionId']['hasBroadbandOffers'])
        self.assertEqual(row['childMixOfferSummaryForMixId']['encodingType'], [])
        self.assertNotIn('offerId', row)
        fetched = self.provider.reply(dict(type='mixSearch', mixId=[row['mixId']]))['mix'][0]
        self.assertFalse(fetched['leaf'])
        n = row['mixId'].rsplit('.', 1)[1]
        self.assertEqual(self.provider.reply(dict(type='offerSearch', collectionId=[f'tivo:cl.{n}']))['type'], 'error')
        self.assertEqual(self.provider.reply(dict(type='contentSearch', contentId=[f'tivo:ct.{n}']))['type'], 'error')
        self.assertEqual(self.provider.reply(dict(type='assetSearch', assetId=[f'tivo:as.{n}']))['type'], 'error')

    def test_progress_preview_has_title_status_and_measured_transfer_values(self):
        mapping = self.provider.reply(dict(type='mixMappingSearch', parentMixId=[f'tivo:mx.{PROGRESS}']))['mixMapping'][0]
        mix = mapping['childMix']
        preview = mapping['collectionForCollectionId']
        self.assertEqual(preview, mix['collectionForCollectionId'])
        self.assertEqual(preview['title'], MOVIE['title'])
        self.assertEqual(mix['title'], MOVIE['title'])
        self.assertEqual(mix['shortDescription'], '42% - Downloading')
        self.assertIn('42% - Downloading | 1.5 MiB/s | 3m remaining | 8 peers | Size: 1.0 GiB', preview['description'])
        self.assertNotIn('\n', preview['description'])
        self.assertIn(MOVIE['overview'], preview['description'])
        self.assertEqual(mix['description'], preview['description'])
        self.assertIn('Length: 1h 35m', preview['description'])
        self.assertEqual(preview['movieYear'], MOVIE['year'])
        self.assertFalse(preview['hasBroadbandOffers'])
        self.assertNotIn('broadbandOfferGroupForCollectionId', preview)
        fetched = self.provider.reply(dict(type='collectionSearch', collectionId=[mix['collectionId']]))['collection'][0]
        self.assertEqual(fetched, preview)

    def test_progress_reloads_live_values_and_removes_completed_rows(self):
        request = dict(type='mixMappingSearch', parentMixId=[f'tivo:mx.{PROGRESS}'], format='idSequence')
        first = self.provider.reply(request)
        resolve = dict(type='mixMappingSearch', objectIdAndType=first['objectIdAndType'])
        self.progress[0].update(percent=73, rate=1 << 20, eta=60)
        latest = self.provider.reply(resolve)['mixMapping'][0]
        self.assertEqual(latest['mixMappingId'], first['resolvedObject'][0]['mixMappingId'])
        self.assertIn('73% - Downloading | 1.0 MiB/s | 1m remaining', latest['collectionForCollectionId']['description'])
        self.progress.clear()
        self.assertEqual(self.provider.reply(resolve)['mixMapping'], [])
        old_mix = first['resolvedObject'][0]['childMix']
        self.assertEqual(self.provider.reply(dict(type='mixSearch', mixId=[old_mix['mixId']]))['type'], 'error')

    def test_progress_preview_reuses_the_job_poster_without_playback_notes(self):
        from unittest.mock import Mock
        self.progress[0]['poster'] = 'https://example.test/poster.jpg'
        self.od.artwork = SimpleNamespace(register_url=Mock(return_value='http://10.0.2.2:11403/art/job.jpg'))
        mapping = self.provider.mappings(PROGRESS, {})[0]
        mix = mapping['childMix']
        preview = mapping['collectionForCollectionId']
        self.assertEqual(mix['imageUrl'], preview['imageUrl'])
        self.assertEqual(mix['image'], preview['image'])
        self.assertEqual(preview, mix['collectionForCollectionId'])
        self.assertEqual({image['imageType'] for image in preview['image']},
                         {'moviePoster', 'tvShowSeriesLogo', 'showcaseBanner'})
        self.od.artwork.register_url.assert_called_with(self.progress[0]['poster'], crop=False,
                                                        title=MOVIE['title'])
        self.assertFalse(mix['leaf'])
        for field in ('contentForContentId', 'offerForOfferId', 'assetForAssetId'):
            self.assertNotIn(field, preview)

    def test_importing_and_problem_states_do_not_show_stale_transfer_estimates(self):
        for state, label in [('filing', 'Importing'), ('problem', 'Needs attention')]:
            with self.subTest(state=state):
                row = dict(self.progress[0], percent=100, state=state, message='Waiting for import.')
                status, description = self.provider.job_status(row)
                self.assertEqual(status, '100% - ' + label)
                self.assertNotIn('/s', description)
                self.assertNotIn('remaining', description)
                self.assertIn('Waiting for import.', description)
        status, description = self.provider.job_status(dict(percent=-5, state='starting', eta=-1))
        self.assertEqual(status, '0% - Starting')
        self.assertNotIn('remaining', description)

    def test_version_counts_are_in_details_and_art_is_on_offer_and_asset(self):
        from unittest.mock import Mock
        self.od.artwork=SimpleNamespace(register_url=Mock(return_value='http://127.0.0.1:11403/art/test.jpg'))
        self.versions[0].update(seeders=8,leechers=2)
        n=self.provider.remember('title:'+MOVIE['key'],dict(MOVIE,poster='https://example.test/poster.jpg'))
        offer=self.provider.reply(dict(type='offerSearch',collectionId=[f'tivo:cl.{n}']))['offer'][0]
        self.assertEqual(offer['subtitle'],'Version: 1080p 0MiB')
        self.assertIn('Seeders: 8\nLeechers: 2',offer['description'])
        self.assertIn(VERSIONS[0]['name'],offer['description'])
        self.assertEqual(offer['imageUrl'],offer['assetForAssetId']['imageUrl'])
        self.assertTrue(offer['image'])

    def test_native_preview_pointer_is_private_and_not_in_visible_description(self):
        from unittest.mock import Mock,patch
        with tempfile.TemporaryDirectory() as folder:
            # Transient identities must not disable artwork in a configured runtime.
            self.od.source=object()
            self.od.artwork=SimpleNamespace(register_url=Mock(return_value='http://10.0.2.2:11403/art/test.jpg'))
            n=self.provider.remember('title:'+MOVIE['key'],dict(MOVIE,poster='https://example.test/poster.jpg'))
            with patch('setup_linux_translation.data_root',return_value=Path(folder)):
                offer=self.provider.reply(dict(type='offerSearch',collectionId=[f'tivo:cl.{n}']))['offer'][0]
            path=Path(folder)/'system-info/torrent-preview'/(offer['offerId'][8:]+'.tsv')
            self.assertEqual(path.read_text(),offer['imageUrl']+'\n')
            self.assertNotIn(offer['imageUrl'],offer['description'])

    def test_download_availability_exposes_every_provider_version_with_window(self):
        from datetime import datetime, timezone
        n = self.provider.remember('title:' + MOVIE['key'], MOVIE)
        row = self.provider.collection(n, offers=True)
        groups = row['broadbandOfferGroupForCollectionId']
        # The native quick Download menu acts on each group's example directly;
        # count>1 does not open a chooser. Each version needs its own row/group.
        self.assertEqual(len(groups), len(VERSIONS))
        self.assertTrue(all(g['count']==1 for g in groups))
        offers = self.provider.reply(dict(type='offerSearch', collectionId=[f'tivo:cl.{n}']))['offer']
        inventory={p['partnerId'] for p in self.provider.partners()}
        self.assertTrue(all(o['partnerId'] in inventory for o in offers))
        self.assertEqual(len({o['partnerId'] for o in offers}), len(VERSIONS))
        self.assertEqual(len([p for p in self.provider.partners() if 'videoProvider' in p['partnerType']]),1)
        self.assertEqual(len({o['offerId'] for o in offers}), len(VERSIONS))
        self.assertEqual(len({o['subtitle'] for o in offers}), len(VERSIONS))
        now = datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')
        for group in groups:
            offer = group['example']
            self.assertLess(offer['availableStartTime'], now)
            self.assertGreater(offer['availableEndTime'], now)
            self.assertEqual(offer['duration'], 95*60)

    def test_finished_returns_usual_on_demand_ids(self):
        request = dict(type='mixMappingSearch', parentMixId=[f'tivo:mx.{FINISHED}'], format='idSequence')
        result = self.provider.reply(request)
        self.assertGreaterEqual(int(result['objectIdAndType'][0]) & 0xffffffff, ROOT)
        resolve = dict(type='mixMappingSearch', objectIdAndType=result['objectIdAndType'])
        self.assertTrue(self.provider.handles(resolve))
        self.assertEqual(self.provider.reply(resolve)['mixMapping'][0]['childMix']['collectionId'], 'tivo:cl.536870978')
        self.assertEqual(self.provider.reply(resolve)['mixMapping'][0]['collectionForCollectionId']['title'],MOVIE['title'])

    def test_finished_keeps_library_identity_metadata_and_existing_bookmark(self):
        from unittest.mock import patch
        from jellyfin_ondemand import OnDemand
        item = dict(Id='00000000000000000000000000000042', Name=MOVIE['title'], Type='Movie',
                    Overview=MOVIE['overview'], ProductionYear=2025,
                    UserData=dict(PlaybackPositionTicks=123000000))
        with patch('jellyfin_ondemand.shared_artwork', return_value=None):
            catalog = OnDemand(SimpleNamespace())
        self.addCleanup(catalog.titles.workers.shutdown)
        original = catalog.remember(item)
        bookmark = catalog.bookmark_reply(dict(type='contentLocatorStore', collectionId=f'tivo:cl.{original}'))
        provider = Torrents(catalog, self.call, finished_resolver=lambda row: dict(item))
        request = dict(type='mixMappingSearch', parentMixId=[f'tivo:mx.{FINISHED}'])
        first = provider.reply(request)['mixMapping'][0]
        second = provider.reply(request)['mixMapping'][0]
        self.assertEqual(first['childMixId'], f'tivo:mx.{original}')
        self.assertEqual(first['childMixId'], second['childMixId'])
        self.assertIn('Length: 1h 35m', first['collectionForCollectionId']['description'])
        self.assertTrue(first['collectionForCollectionId']['description'].endswith(MOVIE['overview']))
        self.assertEqual(catalog.collection(original, offers=False)['description'], MOVIE['overview'])
        self.assertEqual(catalog.items[original]['UserData']['PlaybackPositionTicks'], 123000000)
        self.assertEqual(catalog.bookmark_reply(dict(type='contentLocatorSearch'))['contentLocator'], [bookmark])

    def test_finished_preview_has_measured_size_runtime_and_library_art(self):
        artwork = dict(imageUrl='http://10.0.2.2:11403/art/local.jpg',
                       image=[dict(type='image', imageUrl='http://10.0.2.2:11403/art/local.jpg',
                                   imageType='moviePoster', width=480, height=360)])
        library = dict(type='collection', collectionId='tivo:cl.536870978', title=MOVIE['title'],
                       description=MOVIE['overview'], **artwork)
        self.od.collection = lambda n, offers=False,**kw: library
        self.provider.finished_resolver = lambda row: dict(Id='local', RunTimeTicks=6125000000,
                                                          MediaSources=[dict(Size=2 << 30)])
        mapping = self.provider.mappings(FINISHED, {})[0]
        preview = mapping['collectionForCollectionId']
        self.assertEqual(preview['description'], 'Length: 11m | Size: 2.0 GiB. ' + MOVIE['overview'])
        self.assertEqual(preview['imageUrl'], artwork['imageUrl'])
        self.assertEqual(preview, mapping['childMix']['collectionForCollectionId'])
        self.assertEqual(mapping['childMix']['description'], preview['description'])
        self.assertEqual(library['description'], MOVIE['overview'])
        self.finished[0]['size'] = 1 << 30
        preview = self.provider.mappings(FINISHED, {})[0]['collectionForCollectionId']
        self.assertIn('Size: 1.0 GiB', preview['description'])

    def test_preview_omits_unknown_length_and_file_size(self):
        self.assertEqual(self.provider.preview_length(None), '')
        self.assertEqual(self.provider.preview_length(-1), '')
        preview = self.provider.finished_preview(0x20000042, {}, {})
        self.assertEqual(preview['description'], '')

    def test_finished_omits_items_not_yet_visible_to_local_user(self):
        self.provider.finished_resolver = lambda row: None
        self.assertEqual(self.provider.reply(dict(type='mixMappingSearch', parentMixId=[f'tivo:mx.{FINISHED}']))['mixMapping'], [])

    def test_finished_browse_never_prepares_episode_or_movie_playback(self):
        from unittest.mock import patch
        from jellyfin_ondemand import OnDemand
        with patch('jellyfin_ondemand.shared_artwork',return_value=None):catalog=OnDemand(SimpleNamespace())
        self.addCleanup(catalog.titles.workers.shutdown)
        catalog.source=SimpleNamespace(client=object())
        def unexpected(*args,**kw):raise AssertionError('Browse must not prepare playback or fetch episodes')
        catalog.offer=catalog.offer_groups=catalog.episode_page=catalog.title_variants=unexpected
        for kind in ('Movie','Series'):
            item=dict(Id='0'*30+'42',Name='A finished title',Type=kind,RecursiveItemCount=100)
            provider=Torrents(catalog,self.call,finished_resolver=lambda row:dict(item))
            reply=provider.reply(dict(type='mixMappingSearch',parentMixId=[f'tivo:mx.{FINISHED}'],format='idSequence'))
            self.assertEqual(len(reply['objectIdAndType']),1)

    def test_progress_mapping_resolves_without_parent_after_id_sequence(self):
        reply=self.provider.reply(dict(type='mixMappingSearch',parentMixId=[f'tivo:mx.{PROGRESS}'],format='idSequence'))
        request=dict(type='mixMappingSearch',objectIdAndType=reply['objectIdAndType'])
        self.assertTrue(self.provider.handles(request))
        self.assertEqual(self.provider.reply(request)['mixMapping'][0]['childMix']['title'],MOVIE['title'])

    def test_finished_queries_local_server_after_new_library_created(self):
        from unittest.mock import Mock
        local=SimpleNamespace(client=SimpleNamespace(user_id='user',get=Mock(return_value={'Items':[
            dict(Id='local',Name=MOVIE['title'],Type='Movie',ProviderIds={'Tmdb':'42'},PlayAccess='Full')]})),search_page=Mock(return_value={'Items':[]}))
        self.od.source=SimpleNamespace(sources=[('jellyfin.local',local)],_mark=lambda section,owner,items:items)
        self.assertEqual(self.provider.local_item(MOVIE)['Id'],'local')
        self.assertEqual(local.client.get.call_args.kwargs['anyProviderIdEquals'],'tmdb.42')
        local.search_page.assert_not_called()

    def test_cached_offer_revalidates_exact_release_after_reordering(self):
        n = self.provider.remember('title:' + MOVIE['key'], MOVIE)
        first = self.provider.reply(dict(type='offerSearch', collectionId=[f'tivo:cl.{n}']))['offer'][0]
        self.versions = [dict(VERSIONS[1], id=0), dict(VERSIONS[0], id=1)]
        self.provider.reply(dict(type='subscribe', idSetSource=dict(type='singleOfferSource', offerId=first['offerId'])))
        self.assertEqual(self.calls[-1], ('download', dict(key=MOVIE['key'], id=1)))
        self.versions = [dict(VERSIONS[1], id=0)]
        result = self.provider.reply(dict(type='subscribe', idSetSource=dict(type='singleOfferSource', offerId=first['offerId'])))
        self.assertEqual(result['type'], 'error')


if __name__ == '__main__':
    unittest.main()
