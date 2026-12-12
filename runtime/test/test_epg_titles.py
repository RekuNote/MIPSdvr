"""Provider annotations reach native titles and the real NEW/repeat flag."""
import os,re,sqlite3,struct,sys,tempfile,unittest,uuid
from datetime import datetime,timedelta,timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

PROJECT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(PROJECT/'tools'))
from epg_titles import programme_title,new_annotation,showing_bits
from guide_bridge import GuideData,usable_programme
import prepare_native_epg as epg
from mips_elf import MipsElf

class Titles(unittest.TestCase):
    def test_exact_annotations_and_legitimate_title_words(self):
        for raw,wanted in [('Live: WSL [NEW]','WSL'),('[LIVE]: PDC World Darts [NEW]','PDC World Darts'),
                (' [new] Live: WSL ','WSL'),('Live EFL','Live EFL'),('New Tricks','New Tricks'),
                ('Live: Die Hard (1988)','Die Hard (1988)'),('Living: A Story','Living: A Story')]:
            with self.subTest(raw=raw):self.assertEqual(programme_title(raw),wanted)
        self.assertTrue(new_annotation('WSL [NEW]'));self.assertFalse(new_annotation('New Tricks'))

    def test_explicit_new_annotation_clears_repeat_and_keeps_hd(self):
        source={'Name':'Live: WSL [NEW]','IsRepeat':True}
        self.assertEqual(showing_bits(source,True),4096)
        self.assertEqual(source,{'Name':'Live: WSL [NEW]','IsRepeat':True})
        self.assertEqual(showing_bits({'Name':'New Tricks','IsRepeat':True},True),4096|512)
        self.assertEqual(showing_bits({'Name':'WSL'}),0)

    def test_original_native_new_check_uses_repeat_bit_512(self):
        firmware=Path(os.environ.get('OPENTE3_TEST_FIRMWARE',PROJECT/'research/extracted/root'))
        elf=MipsElf((firmware/'tvbin/tivoapp').read_bytes())
        # Original IsProgramNew ORs the programme/showing flags, tests0x200,
        # returns0 for repeat and1 otherwise (eligible/no-airdate branch).
        for address,word in {0x23a4054:0x00441025,0x23a405c:0x30630200,
                             0x23a4068:0x5440ffe3,0x23a4074:0x24100001}.items():
            self.assertEqual(struct.unpack('>I',elf.at(address,4))[0],word)

    def test_native_series_identity_stays_stable_while_its_label_is_cleaned(self):
        source={'Name':'Live: WSL [NEW]'}
        key,title,indexed=epg.series_identity(source,'owned-provider')
        expected=uuid.uuid5(uuid.NAMESPACE_URL,'OpenTE3/Jellyfin/Series/owned-provider/title:live: wsl [new]').hex
        self.assertEqual(key,expected);self.assertEqual((title,indexed),('WSL','WSL'))
        self.assertEqual(source,{'Name':'Live: WSL [NEW]'})

    def test_annotation_only_and_placeholder_titles_are_not_coverage(self):
        now=datetime.now(timezone.utc);row={'Name':'Live: [NEW]',
            'StartDate':now.isoformat(),'EndDate':(now+timedelta(hours=1)).isoformat()}
        self.assertFalse(usable_programme(row,now.timestamp(),now.timestamp()+3600))

    def test_actual_guide_overlay_cleans_title_but_preserves_recording_flags(self):
        channel=uuid.UUID(int=1).hex;now=int(datetime.now(timezone.utc).timestamp())
        item={'Id':uuid.UUID(int=10).hex,'ChannelId':channel,'Name':'Live: WSL [NEW]',
            'StartDate':datetime.fromtimestamp(now-60,timezone.utc).isoformat(),
            'EndDate':datetime.fromtimestamp(now+3600,timezone.utc).isoformat()}
        data=object.__new__(GuideData);data.channels={(511,0):channel}
        data.programs=lambda *args:[item]
        row={'channel':{'channelNumber':{'major':511},'channelBits':7},
             'vCell':[{'startSecond':now-60,'bDisplayFlag':123,'nativeRecording':45}]}
        response={'vRow':[row]}
        with patch('guide_bridge.native_dvr',return_value=True),patch.dict(sys.modules,{
                'live_health':SimpleNamespace(read=lambda:{}),'video_quality':SimpleNamespace(read=lambda:{},HD=4096,UHD=8192)}):
            self.assertTrue(data.overlay({'startSecond':now,'endSecond':now+3600},response))
        self.assertIs(response['vRow'][0],row)
        self.assertEqual(row['vCell'][0]['zTitle'],'WSL')
        self.assertEqual(row['vCell'][0]['bDisplayFlag'],123)
        self.assertEqual(row['vCell'][0]['nativeRecording'],45)
        self.assertEqual(item['Name'],'Live: WSL [NEW]')

    def test_actual_import_line_uses_clean_title_and_native_flags_without_changing_ids(self):
        channel=uuid.UUID(int=1).hex;identity=uuid.UUID(int=10).hex;now=datetime.now(timezone.utc)
        item={'Id':identity,'ChannelId':channel,'Name':'Live: WSL [NEW]','IsRepeat':True,'IsHD':True,
              'StartDate':now.isoformat(),'EndDate':(now+timedelta(hours=1)).isoformat()}
        class Source:
            def channels(self,offset=0,limit=200):return {'Items':[{'Id':channel,'Name':'Channel'}],'TotalRecordCount':1}
            def programs(self,*args):return {'Items':[item],'TotalRecordCount':1}
        with tempfile.TemporaryDirectory() as folder,patch.object(epg,'allocate_numbers',return_value=[{'id':channel,'name':'Channel','number':(511,0)}]),patch.dict(sys.modules,{'video_quality':SimpleNamespace(read=lambda:{},HD=4096)}):
            path=Path(folder)/'owned.tcl';report=epg.prepare(Source(),path);script=path.read_text()
        line=next(s for s in script.splitlines() if s.startswith('lappend programmes '))
        self.assertIn(identity,line)
        encoded=re.findall(r'binary format H\* \{([0-9a-f]*)\}',line)
        self.assertEqual(bytes.fromhex(encoded[0]).decode(),'WSL')
        self.assertIn(' 4096 ',line);self.assertEqual(report['programmes'],1)
        self.assertIn('dbobj $showing set Bits $showingBits',epg.PROCEDURES)
        self.assertEqual(item['Name'],'Live: WSL [NEW]')

if __name__=='__main__':unittest.main()
