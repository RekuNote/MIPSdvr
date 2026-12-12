"""US/UK original resource IDs and display-only Home label overlays."""
import os,sys,tempfile,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import central_menu_resources as menu

def original():
    changes={**menu.CHANGES,**menu.UK_CHANGES}
    mapping={key:menu.Value('String',old[0] if isinstance(old,tuple) else old) for key,(old,new) in changes.items()}
    mapping['CUSTOM_CENTRAL_BRANDING_LOGO']=menu.Value('String','preserved-original-tivo-logo')
    return menu.dump(mapping)

class CentralMenus(unittest.TestCase):
    def test_original_showcases_flag_is_hidden_in_both_locales_and_layouts(self):
        firmware=Path(os.environ.get('OPENTE3_TEST_FIRMWARE',Path(__file__).resolve().parents[1]/'research/extracted/root'))
        for locale in menu.LOCALES:
            source=firmware/menu.RELATIVE.format(locale);raw=source.read_bytes()
            original=menu.load(raw);flag=original['DISPLAY_SHOWCASES_LAUNCH_POINT']
            self.assertEqual((flag.kind,flag.value),(0,'true' if locale.startswith('en_us_') else 'false'))
            for layout in ('tivo_central','home_live'):
                result=menu.load(menu.rewrite(raw,layout))
                self.assertEqual((result['DISPLAY_SHOWCASES_LAUNCH_POINT'].kind,
                                  result['DISPLAY_SHOWCASES_LAUNCH_POINT'].value),(0,'false'))
                # The original local HME Add-an-App screen remains functional.
                for key in ('SHOWCASES_ADD_AN_APP_OVERLAY_TITLE','SHOWCASES_ADD_AN_APP_OVERLAY_TEXT'):
                    self.assertEqual((result[key].kind,result[key].value),(original[key].kind,original[key].value))
            self.assertEqual(source.read_bytes(),raw)
    def test_original_uk_left_ids_guide_pairs_and_direct_myshows_in_management(self):
        result=menu.load(menu.rewrite(original(),'home_live'))
        self.assertEqual(result['TIVO_LEFT_MENU'].value,'100;104;101;2;3;5;6')
        self.assertEqual(result['CENTRAL_TITLE'].value,'Home')
        pairs=result['TV_GUIDE_TITLES_GENRES_MAP'].value.split(';')
        self.assertEqual(tuple((int(pairs[i]),pairs[i+1]) for i in range(0,len(pairs),2)),menu.UK_GUIDE_CATEGORIES)
        self.assertEqual(result['TIVO_MANAGE_MENU'].value.split(';')[0],'0')
        self.assertEqual(result['CUSTOM_CENTRAL_BRANDING_LOGO'].value,'preserved-original-tivo-logo')
    def test_us_menu_is_independent_of_uk_layout_titles_and_categories(self):
        result=menu.load(menu.rewrite(original(),'tivo_central'))
        self.assertEqual(result['CENTRAL_TITLE'].value,'TiVo Central')
        self.assertEqual(result['TIVO_LEFT_MENU'].value,'0;2;3;4;5;6')
        self.assertEqual(result['TV_GUIDE_TITLES_GENRES_MAP'].value,'')
    def test_common_home_title_changes_only_display_copy_and_us_preserves_original(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);firmware=root/'firmware';session=root/'session';session.mkdir()
            central=firmware/menu.RELATIVE.format(menu.LOCALES[0]);central.parent.mkdir(parents=True);central.write_bytes(original())
            common=firmware/menu.COMMON_RELATIVE.format(menu.LOCALES[0]);common.write_bytes(menu.dump({
                'TIVO_CENTRAL_TITLE':menu.Value('String','TiVo Central'),
                'INTERNAL_ROUTE':menu.Value('String','TivoCentralScreen')}))
            before=central.read_bytes(),common.read_bytes()
            binds=menu.prepare(session,firmware,'home_live');self.assertEqual(len(binds),2)
            changed=menu.load(binds[1][0].read_bytes())
            self.assertEqual(changed['TIVO_CENTRAL_TITLE'].value,'Home')
            self.assertEqual(changed['INTERNAL_ROUTE'].value,'TivoCentralScreen')
            self.assertEqual((central.read_bytes(),common.read_bytes()),before)
            self.assertEqual(len(menu.prepare(session,firmware,'tivo_central')),1)

if __name__=='__main__':unittest.main()
