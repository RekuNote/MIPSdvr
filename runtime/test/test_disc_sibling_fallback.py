"""A disc image that cannot be indexed falls back to the same title's plain version (Release53)."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from jellyfin_media import plain_sibling

ISO={'Id':'s1','VideoType':'Iso','IsoType':'BluRay','Container':'ts','Size':40_000_000_000}
TS={'Id':'s2','VideoType':'VideoFile','Container':'ts','Size':3_500_000_000}
M2TS={'Id':'s3','VideoType':'VideoFile','Container':'m2ts','Size':3_400_000_000}
ITEMS={'a'*32:dict(Id='a'*32,Name='Big Hero 6',Type='Movie',ProductionYear=2014,src=[ISO]),
       'b'*32:dict(Id='b'*32,Name='Big Hero 6',Type='Movie',ProductionYear=2014,src=[TS]),
       'c'*32:dict(Id='c'*32,Name='Big Hero 6',Type='Movie',ProductionYear=2014,src=[M2TS]),
       'd'*32:dict(Id='d'*32,Name='Big Hero 6',Type='Movie',ProductionYear=1999,src=[TS])}


class Client:
    user_id='u'
    def __init__(self,items):self.items=items
    def get(self,path,**params):
        if path=='Items':return {'Items':[{**{k:v for k,v in i.items() if k!='src'},'MediaSources':i['src']} for i in self.items.values()]}
        identity=path.split('/')[1]
        assert not path.endswith('/PlaybackInfo'),'slow servers: siblings must not need PlaybackInfo'
        return {k:v for k,v in self.items[identity].items() if k!='src'}


class PlainSiblingTest(unittest.TestCase):
    def test_largest_plain_version_of_the_same_title_and_year(self):
        self.assertEqual(plain_sibling(Client(ITEMS),'a'*32),('b'*32,[TS]))

    def test_runtime_match_beats_a_larger_unrelated_clip(self):
        items=dict(ITEMS)
        items['a'*32]={**ITEMS['a'*32],'RunTimeTicks':6_120*10**7}
        items['e'*32]=dict(Id='e'*32,Name='Big Hero 6',Type='Movie',ProductionYear=2014,
                           src=[{'Id':'s5','VideoType':'VideoFile','Size':5_000_000_000,'RunTimeTicks':300*10**7}])
        items['b'*32]={**ITEMS['b'*32],'src':[{**TS,'RunTimeTicks':6_100*10**7}]}
        self.assertEqual(plain_sibling(Client(items),'a'*32)[0],'b'*32)

    def test_tiny_clips_are_never_chosen(self):
        only={'a'*32:ITEMS['a'*32],'f'*32:dict(Id='f'*32,Name='Big Hero 6',Type='Movie',ProductionYear=2014,
                                            src=[{'Id':'s6','VideoType':'VideoFile','Size':5_621_760}])}
        self.assertIsNone(plain_sibling(Client(only),'a'*32))

    def test_known_runtime_never_picks_an_unknown_length_segment(self):
        items={'a'*32:{**ITEMS['a'*32],'RunTimeTicks':6_120*10**7},'b'*32:ITEMS['b'*32]}
        self.assertIsNone(plain_sibling(Client(items),'a'*32))

    def test_no_plain_version_gives_none(self):
        only={k:v for k,v in ITEMS.items() if k in ('a'*32,'d'*32)}
        self.assertIsNone(plain_sibling(Client(only),'a'*32))


if __name__ == '__main__':
    unittest.main()
