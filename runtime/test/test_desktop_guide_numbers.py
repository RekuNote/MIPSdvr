import json,sys,tempfile,unittest,uuid
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import channel_numbers as numbers
from desktop_media import Media

class GuideTests(unittest.TestCase):
    def test_all_visible_rows_past_300_use_active_numbers_and_keep_ids(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);entries=[{'id':uuid.UUID(int=n).hex,'number':(n,0),'name':str(n)} for n in range(1,502)]
            class Source:
                def channels(self,offset,limit):return {'Items':[{'Id':e['id'],'Name':e['name']} for e in entries[:-1][offset:offset+limit]],'TotalRecordCount':500}
                def programs(self,*args):return {'Items':[]}
            source=Source();media=Media(root/'metadata.json')
            table=root/'linuxfs/sessions/active/etc/opente3-channel-numbers.tsv';table.parent.mkdir(parents=True)
            table.write_bytes(numbers.Crosswalk(entries,{'version':1,'mode':'custom','overrides':{entries[-1]['id']:(901,0)}}).wire())
            (root/'viewer-session.json').write_text(json.dumps({'running':True,'session_id':'active'}))
            (root/'jellyfin').mkdir();(root/'jellyfin/import-channels.json').write_text(json.dumps(entries))
            native=[(n,0,uuid.UUID(int=n).hex) for n in range(1,502)]
            def remember(item,*args,**kwargs):return {'id':'l:'+item['Id'],'art_url':''}
            def resolve(identity):return {'Id':identity.split(':')[1]},None,'live'
            with patch('desktop_media.DATA',root),patch('live_selection.snapshot',return_value=(native,{(n,0) for n in range(1,301)},set())),patch.object(media,'source',return_value=source),patch.object(media,'remember',side_effect=remember),patch.object(media,'resolve',side_effect=resolve):
                rows=media.guide()['channels']
            self.assertEqual(len(rows),201)
            self.assertEqual(rows[-1]['number'],'901')
            self.assertEqual(rows[-1]['id'],'l:'+entries[-1]['id'])
            self.assertEqual(entries[-1]['number'],(501,0))
    def test_pending_numbers_do_not_change_running_desktop_view(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);entries=[{'id':'a'*32,'number':(7,0)}]
            numbers.save(root,{'version':1,'mode':'custom','overrides':{'a'*32:(999,0)}},entries)
            active=numbers.active_crosswalk(root,entries)
            self.assertEqual(active.by_id['a'*32].display_number,(7,0))

if __name__=='__main__':unittest.main()
