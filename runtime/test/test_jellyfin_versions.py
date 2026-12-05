"""Version labels must describe actual media without changing offer ownership."""
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import sys,unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from jellyfin_versions import version_info


class VersionTests(unittest.TestCase):
    def item(self, **media):
        return {'Id':'00000000000000000000000000000001','Name':'A Movie 4K ENG',
                'MediaSources':[media]}

    def test_actual_transport_version(self):
        item=self.item(Container='ts',Size=3541782528,MediaStreams=[
            {'Type':'Video','Height':1080,'Width':1920,'IsInterlaced':False},
            {'Type':'Audio','Codec':'dts','Channels':2}])
        self.assertEqual(version_info(item),{'subtitle':'Version: 1080p / TS / 3.5 GB / DTS 2 ch','hdtv':True})

    def test_disc_does_not_pretend_to_be_transport_file(self):
        item=self.item(Container='ts',VideoType='Iso',IsoType='BluRay',Size=40495218688,
            MediaStreams=[{'Type':'Video','Height':1080,'DisplayTitle':'1080p H264 SDR'},
                          {'Type':'Audio','Codec':'dts','Channels':8}])
        self.assertEqual(version_info(item)['subtitle'],'Version: 1080p / Blu-ray ISO / 40.5 GB / DTS 8 ch')

    def test_unknown_resolution_remains_unknown(self):
        label=version_info(self.item(Name='1080p English',Container='m2ts',Size=3541782528))
        self.assertEqual(label,{'subtitle':'Version: M2TS / 3.5 GB'})

    def test_runtime_distinguishes_disc_extras_from_full_film_without_guessing(self):
        self.assertEqual(version_info(self.item(Container='ts',RunTimeTicks=14484469890))['subtitle'],
                         'Version: TS / 24 min')
        self.assertEqual(version_info(self.item(Container='mkv',RunTimeTicks=61200000000))['subtitle'],
                         'Version: MKV / 102 min')

    def test_interlaced_and_sd(self):
        self.assertEqual(version_info(self.item(MediaStreams=[{'Type':'Video','Height':480,'IsInterlaced':True}])),
                         {'subtitle':'Version: 480i','hdtv':False})

    def test_missing_scan_type_is_not_invented(self):
        self.assertEqual(version_info(self.item(MediaStreams=[{'Type':'Video','Height':1080}]))['subtitle'],
                         'Version: 1080')

    def test_default_audio_and_available_languages(self):
        label=version_info(self.item(DefaultAudioStreamIndex=2,MediaStreams=[
            {'Index':1,'Type':'Audio','Codec':'aac','Channels':2,'Language':'fra'},
            {'Index':2,'Type':'Audio','Codec':'eac3','Channels':6,'Language':'eng'}]))['subtitle']
        self.assertEqual(label,'Version: EAC3 6 ch multi audio')

    def test_only_selected_source_is_described(self):
        item=self.item(Container='mkv',Size=10**9)
        item['MediaSources'].append({'Container':'mp4','Size':2*10**9})
        self.assertEqual(version_info(item)['subtitle'],'Version: MKV / 1.0 GB')

    def test_no_paths_urls_ids_or_release_filenames(self):
        item=self.item(Name='private-film-4k-english-release',Path='/private/secret.mkv',
                       DirectStreamUrl='http://example.invalid/?token=SECRET',Container='mkv')
        item['Path']='C:\\private\\secret.mkv';item['EditionName']='C:\\private\\secret.mkv'
        self.assertEqual(version_info(item),{'subtitle':'Version: MKV'})

    def test_legitimate_edition(self):
        item=self.item(Container='mkv');item['EditionName']="Director's Cut"
        self.assertEqual(version_info(item)['subtitle'],'Version: Directors Cut / MKV')

    def test_unknown_and_invalid_numbers(self):
        self.assertEqual(version_info(self.item(Size=True)),{'subtitle':'Version: Details unavailable'})
        self.assertEqual(version_info(self.item(Size=-1)),{'subtitle':'Version: Details unavailable'})
        self.assertEqual(version_info(self.item(Size=2**80)),{'subtitle':'Version: Details unavailable'})
        self.assertEqual(version_info(self.item(Size=49152))['subtitle'],'Version: 49.2 KB')

    def test_metadata_is_not_mutated(self):
        item=self.item(Container='ts',MediaStreams=[{'Type':'Audio','Codec':'dts','Channels':8}])
        before=deepcopy(item);version_info(item);self.assertEqual(item,before)

    def test_catalog_requests_media_metadata(self):
        from jellyfin_source import LIBRARY_FIELDS
        self.assertTrue({'MediaSources','MediaStreams'}<=set(LIBRARY_FIELDS.split(',')))

    def test_offer_identity_and_native_download_sentinel(self):
        # Artwork transport is unrelated to offer metadata and requires Pillow.
        with patch.dict(sys.modules,{'jellyfin_artwork':SimpleNamespace(shared_artwork=None)}):
            from jellyfin_ondemand import OnDemand
        item=self.item(Container='mkv',Size=10**9);item['_server']='jellyfin.2'
        demand=OnDemand.__new__(OnDemand);number=0x20000001;key=0x70000001
        demand.items={number:item};demand.source=SimpleNamespace(provider_name='Jellyfin (US)')
        demand.content=lambda n,offers=False:{'type':'content','title':'A Movie'}
        demand.asset=lambda n:{'type':'asset','assetId':f'tivo:as.{n}'}
        demand.download_number=lambda n:key;demand.download_offers={key:{'number':number,'section':'jellyfin.2','identity':item['Id']}}
        streamed=demand.offer(number)
        self.assertEqual(streamed['offerId'],f'tivo:of.{number}')
        self.assertEqual(streamed['partnerId'],'tivo:pt.2147483001')
        self.assertEqual(streamed['subtitle'],'Version: MKV / 1.0 GB')
        with patch('jellyfin_downloads.Downloads',return_value=SimpleNamespace(read=lambda identity:None)):
            downloaded=demand.download_offer(number)
        self.assertEqual(downloaded['offerId'],f'tivo:of.{key}')
        self.assertEqual(downloaded['sourceName'],'Download to My Shows')
        self.assertEqual(downloaded['partnerId'],'tivo:pt.1610612738')
        self.assertEqual(downloaded['subtitle'],streamed['subtitle'])
        self.assertEqual(downloaded['assetForAssetId'],streamed['assetForAssetId'])


if __name__=='__main__':unittest.main()
