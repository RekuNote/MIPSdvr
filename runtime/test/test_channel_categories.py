"""Native UK service themes derive from channel metadata and keep identity."""
import json,os,sys,tempfile,unittest,uuid
import shutil,struct,subprocess
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import channel_categories as categories
from mips_elf import MipsElf
from jellyfin_guide import allocate_numbers,channel_map,channel_script

class ChannelCategories(unittest.TestCase):
    def test_remove_import_is_pinned_to_original_dynamic_symbol_not_global_lookup(self):
        project=Path(__file__).resolve().parents[1]
        firmware=Path(os.environ.get('OPENTE3_TEST_FIRMWARE',project/'research/extracted/root'))
        elf=MipsElf((firmware/'tvbin/tivoapp').read_bytes())
        dynamic=next(header for header in elf.headers if header[0]==2)
        tags={}
        for tag,value in struct.iter_unpack('>II',elf.from_file(dynamic[1],dynamic[4]-dynamic[4]%8)):
            if not tag:break
            tags[tag]=value
        strings=elf.at(tags[5],tags[10]);found=[]
        for index in range(tags[0x70000013],tags[0x70000011]):
            symbol=struct.unpack('>IIIBBH',elf.at(tags[6]+index*tags[11],16))
            name=strings[symbol[0]:strings.index(b'\0',symbol[0])]
            if name==b'_ZN15TmkGenericArray6RemoveEii':
                found.append(tags[3]+4*(tags[0x7000000a]+index-tags[0x70000013]))
        self.assertEqual(found,[0x2e234c4])
        source=(project/'native/channel_categories.c').read_text()
        self.assertIn('uintptr_t remove_import=*(uintptr_t*)0x2e234c4u;',source)
        self.assertNotIn('category_remove=dlsym',source)
    def test_original_filter_capability_getter_and_guide_caller_got(self):
        project=Path(__file__).resolve().parents[1]
        firmware=Path(os.environ.get('OPENTE3_TEST_FIRMWARE',project/'research/extracted/root'))
        path=firmware/'tvbin/tivoapp'
        self.assertTrue(path.is_file(),'Set OPENTE3_TEST_FIRMWARE to the extracted original firmware')
        elf=MipsElf(path.read_bytes())
        self.assertEqual(elf.at(0x23c73fc,16).hex(),'3c1c00b0279c34b80399e02127bdffe0')
        self.assertEqual(elf.at(0x15d4920,16).hex(),'3c1c0193279c58480399e02127bdffc0')
        for slot in (0x2daa9f0,0x2d7c370,0x2d7ccc8):
            self.assertEqual(struct.unpack('>I',elf.at(slot,4))[0],0x15d4920)
        # Derive the caller's actual MIPS gp and resolve its lw t9 GOT loads.
        # The exact capability target must be inside the retargeted GOT range.
        code=struct.unpack('>93I',elf.at(0x15d4920,0x174))
        signed=lambda value:value-0x10000 if value&0x8000 else value
        gp=(0x15d4920+((code[0]&0xffff)<<16)+signed(code[1]&0xffff))&0xffffffff
        slots=[gp+signed(word&0xffff) for word in code if word&0xffff0000==0x8f990000]
        matching=[slot for slot in slots if struct.unpack('>I',elf.at(slot,4))[0]==0x23c73fc]
        self.assertTrue(matching)
        self.assertTrue(all(0x2e21000<=slot<0x2e21000+0x110f94 for slot in matching))
        self.assertEqual(struct.unpack('>I',elf.at(0x2f0aaac,4))[0],0x162c1fc)
        # Independently resolve the exact DownRef import used by the original
        # GetDesiredGenreFilter, including its secondary-GOT relocation.
        dynamic=next(header for header in elf.headers if header[0]==2);tags={}
        for tag,value in struct.iter_unpack('>II',elf.from_file(dynamic[1],dynamic[4]-dynamic[4]%8)):
            if not tag:break
            tags[tag]=value
        strings=elf.at(tags[5],tags[10]);expected={
            b'_ZN11TvGuideData12GetGroupDataEv':0x162c1fc,
            b'_ZN11TvGuideData19UpdateChannelFilterEl':0x1630058}
        found={};downref=None
        for index in range(tags[0x70000011]):
            symbol=struct.unpack('>IIIBBH',elf.at(tags[6]+index*tags[11],16))
            name=strings[symbol[0]:strings.index(b'\0',symbol[0])]
            if name in expected:found[name]=symbol[1]
            if name==b'_ZN7TmkCore7DownRefEv':downref=index
        self.assertEqual(found,expected);self.assertIsNotNone(downref)
        fields=struct.unpack_from('>HHIIIIIHHHHHH',elf.data,16)
        sections=[struct.unpack_from('>10I',elf.data,fields[5]+i*fields[10]) for i in range(fields[11])]
        aliases=[info>>8 for section in sections if section[1]==9
                 for address,info in struct.iter_unpack('>II',elf.from_file(section[4],section[5])) if address==0x2f0f15c]
        self.assertEqual(aliases,[downref])
    def test_native_capability_scope_and_existing_category_fixture(self):
        project=Path(__file__).resolve().parents[1]
        compiler=os.environ.get('CC') or shutil.which('cc') or shutil.which('gcc')
        if not compiler and Path('C:/msys64/ucrt64/bin/gcc.exe').exists():compiler='C:/msys64/ucrt64/bin/gcc.exe'
        self.assertIsNotNone(compiler,'A C compiler is required')
        env=dict(os.environ,PATH=str(Path(compiler).parent)+os.pathsep+os.environ.get('PATH',''))
        with tempfile.TemporaryDirectory(prefix='guide-cap-') as folder:
            target=Path(folder)/('cap.exe' if os.name=='nt' else 'cap')
            subprocess.run([compiler,'-std=c11','-Wall','-Wextra','-Werror','-Wno-unused-function',
                            str(project/'test/test_channel_categories.c'),'-o',str(target)],env=env,check=True,capture_output=True,text=True)
            result=subprocess.run([str(target)],env=env,check=True,capture_output=True,text=True)
            self.assertIn('Home Guide capability scope, original getter, ABI guards and exact GOT targets passed',result.stdout)
    def test_channel_metadata_overrides_name_but_current_programme_does_not(self):
        self.assertEqual(categories.category_genre({'Name':'Sky News','Genres':['Documentaries']}),18)
        self.assertEqual(categories.category_genre({'Name':'BBC One','CurrentProgram':{'Genres':['Sport']}}),0)
        self.assertEqual(categories.category_genre({'Name':'BBC One','Tags':['Kids']}),5)
        self.assertEqual(categories.category_genre({'Name':'BBC One'}),0)
    def test_conservative_known_channel_names_cover_original_native_genres(self):
        for name,genre in [('Sky Cinema Premiere',7),('BBC News HD',9),('Sky Sports Main Event',10),
                           ('CBeebies',5),('MTV',8),('Food Network',6),('National Geographic',18)]:
            with self.subTest(name=name):self.assertEqual(categories.category_genre({'Name':name}),genre)
    def test_provider_tag_shared_by_mixed_channels_is_not_a_genre(self):
        channels = [
            ('Sky Cinema Premiere HD', 'mixed', 7),
            ('Pluto TV Family Movie Club', 'mixed', 7),
            ('Pluto TV Comedy Movies', 'mixed', 7),
            ('Curzon', 'mixed', 7),
            ('QVC UK Style', 'mixed', 6),
            ('beIN SPORTS XTRA', 'mixed', 10),
            ('Cartoon Network', 'mixed', 5),
            ('BBC One Scotland', 'mixed', 0),
            ('Community TV', 'children', 5),
        ]
        rows = [
            {'Id':uuid.UUID(int=i).hex,'Name':name,'_server':provider,'Tags':['Kids']}
            for i,(name,provider,_) in enumerate(channels,1)
        ]
        entries = [{'id':row['Id'],'number':(i,0)} for i,row in enumerate(rows,1)]
        self.assertEqual(
            [entry['category_genre'] for entry in categories.attach(entries,rows)],
            [genre for _,_,genre in channels],
        )
    def test_derived_metadata_cannot_change_native_definitions_numbers_or_transport(self):
        channels=[{'Id':uuid.UUID(int=n).hex,'Name':name,'ChannelNumber':str(n)}
                  for n,name in [(1,'Sky News'),(2,'BBC One'),(3,'CBeebies')]]
        with patch.dict(os.environ,{'OPENTE3_TRANSLATION_DATA':''}):entries=allocate_numbers(channels)
        before=deepcopy(entries);transport=channel_map(entries),channel_script(entries,native_rf=True)
        derived=categories.attach(entries,channels)
        self.assertEqual(entries,before)
        self.assertEqual((channel_map(derived),channel_script(derived,native_rf=True)),transport)
        self.assertEqual([entry['category_genre'] for entry in derived],[9,0,5])
        self.assertIn('1\t0\t9\t'+uuid.UUID(int=1).hex,categories.serialize(derived))
    def test_atomic_sidecar_and_current_session_path_are_scoped(self):
        entries=[{'id':uuid.UUID(int=1).hex,'number':(101,2),'category_genre':7}]
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);session=root/'linuxfs/sessions/fixture';session.mkdir(parents=True)
            (root/'viewer-session.json').write_text(json.dumps({'session_id':'fixture'}))
            with patch.dict(os.environ,{'OPENTE3_TRANSLATION_DATA':folder}):
                target=categories.publish_current(entries)
                self.assertEqual(target,session/categories.RELATIVE)
                self.assertEqual(target.read_text(),categories.serialize(entries))
                self.assertFalse(list(target.parent.glob('*.tmp')))
                (root/'viewer-session.json').write_text(json.dumps({'session_id':'../escape'}))
                self.assertIsNone(categories.publish_current(entries))
    def test_unknown_genres_or_repeated_original_identity_rejected(self):
        row={'id':uuid.UUID(int=1).hex,'number':(1,0),'category_genre':7}
        for entries in [[row,row],[{**row,'category_genre':253}],[{**row,'number':(0,0)}]]:
            with self.assertRaises(ValueError):categories.serialize(entries)

if __name__=='__main__':unittest.main()
