import sys,unittest,uuid
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from native_display_text import display_text,channel_name
from jellyfin_guide import allocate_numbers
from prepare_native_epg import series_identity


class DisplayText(unittest.TestCase):
    def test_f1_emoji_and_selector_do_not_enter_native_tcl(self):
        self.assertEqual(display_text('\U0001f3ce\ufe0f [F1] Formula 1'),'[F1] Formula 1')
        self.assertEqual(display_text('Abu Dhabi \U0001f3ce\ufe0f [F1] Grand Prix'),'Abu Dhabi [F1] Grand Prix')
    def test_real_letters_punctuation_and_combining_names_are_preserved(self):
        self.assertEqual(display_text('Cafe\u0301 — £5\n日本語'),'Café — £5\n日本語')
    def test_channel_feed_annotations_are_removed(self):
        for value,expected in [('FREE | UK: BBC Two (720p)','BBC Two'),('Cartoon Network (UK)','Cartoon Network'),
                               ('Sky Sports F1 HD (1080p)','Sky Sports F1 HD'),('BBC One UK','BBC One')]:
            with self.subTest(value=value):self.assertEqual(channel_name(value),expected)
    def test_brands_regional_variants_and_hd_plus_one_survive(self):
        for value in ('UKTV Play','Freeform','FREEFORM','Free Speech TV','BBC One Wales HD','Channel 4 +1','Sky Sports F1 HD'):
            self.assertEqual(channel_name(value),value)
    def test_cleanup_does_not_change_allocation_or_mutate_inventory(self):
        rows=[dict(Id=uuid.UUID(int=n).hex,Name=name,ChannelNumber='50') for n,name in
              ((1,'BBC Two (UK)'),(2,'BBC Two (720p)'))]
        before=[dict(r) for r in rows]
        with patch('jellyfin_guide._numbers_path',return_value=None):result=allocate_numbers(rows)
        self.assertEqual([r['id'] for r in result],[r['Id'] for r in rows])
        self.assertEqual([r['number'] for r in result],[(50,0),(1,0)])
        self.assertEqual([r['name'] for r in result],['BBC Two','BBC Two']);self.assertEqual(rows,before)
    def test_series_identity_keeps_original_key_when_display_text_changes(self):
        raw={'Name':'\U0001f3ce\ufe0f [F1] Formula 1'}
        key,title,index=series_identity(raw,'personal')
        expected=uuid.uuid5(uuid.NAMESPACE_URL,'OpenTE3/Jellyfin/Series/personal/title:'+raw['Name'].casefold()).hex
        self.assertEqual(key,expected);self.assertEqual(title,'[F1] Formula 1')


if __name__=='__main__':unittest.main()
