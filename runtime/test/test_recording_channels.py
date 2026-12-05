"""Guide attribution of a Jellyfin recording's channel (Release52)."""
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from recording_channels import RecordingChannels, guide_channel_name, logo_major, RETRY_SECONDS


class Client:
    user_id='u'
    def __init__(self,rows):self.rows=rows;self.calls=0
    def get(self,path,**params):
        self.calls+=1
        assert path=='Items' and params['includeItemTypes']=='LiveTvProgram'
        return {'Items':self.rows}


GIGOLOS={'Id':'c'*32,'Type':'Episode','Name':'Episode 1','SeriesName':'Gigolos'}


class GuideChannelNameTest(unittest.TestCase):
    def test_a_title_on_one_channel_is_attributed(self):
        client=Client([{'Name':'Gigolos','ChannelName':'Pluto TV Reality'}]*3+[{'Name':'Gigolos Uncut','ChannelName':'Other'}])
        self.assertEqual(guide_channel_name(client,'Gigolos'),'Pluto TV Reality')

    def test_a_title_on_several_channels_is_not_guessed(self):
        client=Client([{'Name':'Gigolos','ChannelName':'A'},{'Name':'Gigolos','ChannelName':'B'}])
        self.assertIsNone(guide_channel_name(client,'Gigolos'))

    def test_no_listing_gives_none(self):
        self.assertIsNone(guide_channel_name(Client([]),'Black Friday Deals'))


class LogoMajorTest(unittest.TestCase):
    ROWS=[{'name':'AMC Reality','number':[1222,0],'provider':'jellyfin.local'},
          {'name':'AMC Reality','number':[432,0],'provider':'jellyfin.local'},
          {'name':'Pluto TV Reality','number':[1007,0],'provider':'jellyfin.local'},
          {'name':'Pluto TV Reality','number':[65,0],'provider':'jellyfin'}]

    def test_same_provider_is_preferred(self):
        self.assertEqual(logo_major('pluto tv reality','jellyfin',self.ROWS,lambda m:True),65)

    def test_lowest_number_with_a_logo_otherwise(self):
        self.assertEqual(logo_major('AMC Reality','jellyfin',self.ROWS,lambda m:True),432)
        self.assertEqual(logo_major('AMC Reality','jellyfin',self.ROWS,lambda m:m==1222),1222)

    def test_unknown_or_logo_less_channel_gives_none(self):
        self.assertIsNone(logo_major('Nope','jellyfin',self.ROWS,lambda m:True))
        self.assertIsNone(logo_major('AMC Reality','jellyfin',self.ROWS,lambda m:False))


class RecordingChannelsTest(unittest.TestCase):
    def make(self,folder,rows,clock=lambda:1000.0):
        client=Client(rows);jobs=[]
        source=SimpleNamespace(sources=[('jellyfin',SimpleNamespace(client=client))])
        channels=RecordingChannels(source,Path(folder)/'recording-channels.json',clock=clock,
                                   submit=lambda fn,*args:jobs.append((fn,args)))
        return channels,client,jobs

    def test_a_miss_is_looked_up_off_thread_then_cached_on_disk(self):
        with tempfile.TemporaryDirectory() as folder:
            channels,client,jobs=self.make(folder,[{'Name':'Gigolos','ChannelName':'Pluto TV Reality'}])
            self.assertIsNone(channels.name(GIGOLOS))
            self.assertIsNone(channels.name(GIGOLOS),'one pending lookup per recording')
            self.assertEqual(len(jobs),1);self.assertEqual(client.calls,0)
            fn,args=jobs.pop();fn(*args)
            self.assertEqual(channels.name(GIGOLOS),'Pluto TV Reality')
            again,_,_=self.make(folder,[])
            self.assertEqual(again.name(GIGOLOS),'Pluto TV Reality')

    def test_an_unattributed_recording_retries_only_after_the_interval(self):
        with tempfile.TemporaryDirectory() as folder:
            now=[1000.0]
            channels,client,jobs=self.make(folder,[],clock=lambda:now[0])
            channels.name(GIGOLOS);fn,args=jobs.pop();fn(*args)
            self.assertIsNone(channels.name(GIGOLOS));self.assertEqual(jobs,[])
            now[0]+=RETRY_SECONDS
            channels.name(GIGOLOS);self.assertEqual(len(jobs),1)

    def test_a_jellyfin_channel_name_needs_no_lookup(self):
        with tempfile.TemporaryDirectory() as folder:
            channels,_,jobs=self.make(folder,[])
            self.assertEqual(channels.name({**GIGOLOS,'ChannelName':'KTVU'}),'KTVU');self.assertEqual(jobs,[])


if __name__ == '__main__':
    unittest.main()
