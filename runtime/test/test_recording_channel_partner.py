"""Discovery tiles for DVR recordings carry their channel's logo, not the provider's (Release52)."""
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import jellyfin_mind
from jellyfin_mind import JellyfinMind, channel_partner_ids, CHANNEL_PARTNER_BASE
from jellyfin_artwork import Artwork


JELLYFIN={'type':'partnerInfo','partnerId':'tivo:pt.2147483000','name':'Jellyfin'}
LOGO={'type':'image','imageType':'partnerSourceLogo','width':32,'height':32,
      'imageUrl':'http://10.0.2.2:11405/provider-logo/'+'c'*32+'.png'}


def mind(logo=LOGO,channel=None):
    value=object.__new__(JellyfinMind)
    value.source=None
    value.on_demand=SimpleNamespace(partner=lambda:JELLYFIN,
                                    artwork=SimpleNamespace(channel_partner_logo=lambda major:logo))
    value._recording_channels=SimpleNamespace(name=lambda item:None)
    patcher=patch.multiple(jellyfin_mind,native_dvr=lambda:False,recording_item=lambda item,source:item,
                           preview_metadata=lambda item,source:{'channel':channel} if channel else {})
    return value,patcher


class ChannelPartnerIdsTest(unittest.TestCase):
    def test_only_channel_range_ids_are_claimed(self):
        self.assertEqual(channel_partner_ids(f'tivo:pt.{CHANNEL_PARTNER_BASE+7}'),[7])
        self.assertEqual(channel_partner_ids([f'tivo:pt.{CHANNEL_PARTNER_BASE+7}','tivo:pt.2147483000']),[])
        self.assertEqual(channel_partner_ids(['tivo:pt.2147483000']),[])
        self.assertEqual(channel_partner_ids([]),[])
        self.assertEqual(channel_partner_ids(None),[])


class RecordingPartnerTest(unittest.TestCase):
    def test_recording_with_a_channel_logo_uses_the_channel_partner(self):
        value,patcher=mind(channel={'type':'channel','callSign':'KTVU','logoIndex':7})
        with patcher:partner=value.recording_partner({'Name':'Gigolos'})
        self.assertEqual(partner['partnerId'],f'tivo:pt.{CHANNEL_PARTNER_BASE+7}')
        self.assertEqual(partner['displayName'],'KTVU')
        self.assertEqual(partner['image'],[LOGO])

    def test_recording_without_a_channel_keeps_the_provider_partner(self):
        value,patcher=mind()
        with patcher:self.assertIs(value.recording_partner({'Name':'A file'}),JELLYFIN)

    def test_missing_logo_file_keeps_the_provider_partner(self):
        value,patcher=mind(logo=None,channel={'type':'channel','callSign':'KTVU','logoIndex':7})
        with patcher:self.assertIs(value.recording_partner({'Name':'Gigolos'}),JELLYFIN)

    def test_recording_without_jellyfin_channel_uses_the_guide_attribution(self):
        value,patcher=mind()
        value._recording_channels=SimpleNamespace(name=lambda item:'Pluto TV Reality')
        value.channel_major=lambda name,section:1007 if (name,section)==('Pluto TV Reality','jellyfin') else None
        with patcher:partner=value.recording_partner({'Name':'Episode 1','Type':'Episode','SeriesName':'Gigolos'})
        self.assertEqual(partner['partnerId'],f'tivo:pt.{CHANNEL_PARTNER_BASE+1007}')
        self.assertEqual(partner['displayName'],'Pluto TV Reality')

    def test_discovery_recordings_prewarm_channel_lookups(self):
        value,patcher=mind();seen=[]
        value._recording_channels=SimpleNamespace(name=lambda item:seen.append(item['Name']))
        value.records={1:{'Name':'Gigolos'},2:{'Name':'Live'}}
        value.inventory=lambda:[1,2]
        value._recording_state=lambda item:'complete' if item['Name']=='Gigolos' else 'inProgress'
        self.assertEqual(value.discovery_recordings(),[(1,{'Name':'Gigolos'})])
        self.assertEqual(seen,['Gigolos'])

    def test_explicit_partner_lookup_returns_the_named_channel(self):
        value,patcher=mind(channel={'type':'channel','callSign':'KTVU','logoIndex':7})
        with patcher:
            value.recording_partner({'Name':'Gigolos'})
            request={'type':'partnerInfoSearch','partnerId':[f'tivo:pt.{CHANNEL_PARTNER_BASE+7}']}
            self.assertTrue(value.handles('partnerInfoSearch',request))
            reply=value.reply(request,'tsn:*UNSET*')
        self.assertEqual(reply['type'],'partnerInfoList')
        self.assertEqual([p['displayName'] for p in reply['partnerInfo']],['KTVU'])


class ChannelPartnerLogoTest(unittest.TestCase):
    def test_channel_logo_is_letterboxed_to_32_square(self):
        from PIL import Image
        with tempfile.TemporaryDirectory() as folder:
            Image.new('RGBA',(60,30),(255,0,0,255)).save(Path(folder)/'7.png')
            artwork=object.__new__(Artwork)
            artwork.local_logo_root=Path(folder);artwork.port=11405
            import threading;artwork.lock=threading.Lock()
            image=artwork.channel_partner_logo(7)
            self.assertRegex(image['imageUrl'],r'^http://10\.0\.2\.2:11405/provider-logo/[0-9a-f]{32}\.png$')
            key=image['imageUrl'].rsplit('/',1)[1][:-4]
            self.assertEqual(artwork.provider_logos[key]['data'],artwork.channel_partner_png(7))
            import io
            with Image.open(io.BytesIO(artwork.channel_partner_png(7))) as icon:
                self.assertEqual(icon.size,(32,32))
            self.assertIsNone(artwork.channel_partner_logo(8))


if __name__ == '__main__':
    unittest.main()
