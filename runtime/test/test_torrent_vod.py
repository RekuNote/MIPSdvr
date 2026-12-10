import sys
import os
import tempfile
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock,patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from torrent_vod import Integration,preference,enabled,toggle


class TorrentPreferenceTest(unittest.TestCase):
    def setUp(self):
        temporary=tempfile.TemporaryDirectory();self.addCleanup(temporary.cleanup)
        self.path=Path(temporary.name)/'settings.ini'
        environment=patch.dict(os.environ,{'OPENTE3_CONFIG':str(self.path)})
        environment.start();self.addCleanup(environment.stop)

    def test_fresh_and_unset_preferences_default_on_without_writing_settings(self):
        self.assertTrue(preference());self.assertFalse(self.path.exists())
        self.path.write_text('[torrents]\nbutton_name=Downloads\n')
        self.assertTrue(preference())
        self.assertNotIn('include_in_vod_search',self.path.read_text())

    def test_explicit_saved_off_is_preserved_and_toggles_back_on(self):
        self.path.write_text('[torrents]\ninclude_in_vod_search=false\nbutton_name=Downloads\n')
        self.assertFalse(preference())
        with patch('torrents.status',return_value={'enabled':True}):self.assertFalse(enabled())
        self.assertEqual(toggle(),{'enabled':True});self.assertTrue(preference())
        self.assertIn('button_name = Downloads',self.path.read_text())

    def test_first_toggle_saves_off_and_next_toggle_restores_on(self):
        self.assertEqual(toggle(),{'enabled':False});self.assertFalse(preference())
        self.assertEqual(toggle(),{'enabled':True});self.assertTrue(preference())

    def test_on_preference_still_requires_enabled_torrent_service(self):
        with patch('torrents.status',return_value={'enabled':False}):self.assertFalse(enabled())
        with patch('torrents.status',return_value={'enabled':True}):self.assertTrue(enabled())


class TorrentVodTest(unittest.TestCase):
    def setUp(self):
        self.item=dict(Name='Example',Type='Movie',ProductionYear=2025,ProviderIds={'Tmdb':'42'},_metadata_only=True)
        self.catalog=SimpleNamespace(items={5:self.item},search_text=lambda r:r['keyword'])
        self.provider=SimpleNamespace(remember=Mock(return_value=99),versions=Mock(return_value=[100]),
            offer=lambda n:dict(type='offer',offerId='tivo:of.100',transportType='dod'),collection=lambda n,offers=False:dict(title='Example',movieYear=2025,collectionId='tivo:cl.99'))
        self.feature=Integration(self.catalog,lambda:self.provider,active=lambda:True)
        self.feature.lookup=Mock(return_value=dict(key='radarr:42',title='Example',year=2025,versions=[{}]))

    def test_disabled_preference_does_not_contact_indexer(self):
        self.feature.active=lambda:False
        self.assertEqual(self.feature.offers(5),[])
        original=dict(type='unifiedItemList',isBottom=True,unifiedItem=[])
        self.assertIs(self.feature.search(dict(keyword='Example'),original),original)
        self.feature.lookup.assert_not_called()

    def test_no_torrent_offer_added_to_available_jellyfin_film(self):
        self.item['_metadata_only']=False
        self.assertEqual(self.feature.offers(5),[]);self.feature.lookup.assert_not_called()

    def test_metadata_only_movie_offers_retain_native_parent_ids(self):
        offers=self.feature.offers(5)
        self.feature.lookup.assert_called_once_with('releases',key='radarr:42')
        self.assertEqual(offers[0]['collectionId'],'tivo:cl.5')
        self.assertEqual(offers[0]['offerId'],'tivo:of.100')
        result=self.feature.decorate(5,dict(title='Example'))
        self.assertTrue(result['hasBroadbandOffers'])
        self.assertEqual(result['broadbandOfferGroupForCollectionId'][0]['example']['transportType'],'dod')

    def test_failed_lookup_preserves_existing_details(self):
        self.feature.lookup.return_value=None
        original=dict(title='Example',hasBroadbandOffers=False)
        self.assertIs(self.feature.decorate(5,original),original)

    def test_vod_results_do_not_duplicate_same_title_and_year(self):
        self.feature.lookup.return_value=[dict(key='radarr:42',title='Example',year=2025)]
        result=self.feature.search(dict(keyword='Example'),dict(isBottom=True,unifiedItem=[dict(title='Example',movieYear=2025)]))
        self.assertEqual(len(result['unifiedItem']),1);self.provider.remember.assert_not_called()


if __name__=='__main__':unittest.main()
