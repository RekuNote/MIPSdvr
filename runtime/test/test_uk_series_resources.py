"""UK terminology changes original display resources, never recording IDs."""
from pathlib import Path
import os
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from central_menu_resources import Value,load,dump
from uk_series_resources import display_text,rewrite,prepare,rewrite_sd_country,SD_COUNTRY_DIRECTORY,SD_COUNTRY_FILES,SD_LABELS
from parse_brf import parse
from uk_series_resources import rewrite_sd_embedded,SD_EMBEDDED,SD_EMBEDDED_ROOT


class UkSeriesResources(unittest.TestCase):
    def fixture(self):
        return dump({'ONEPASS_MANAGER':Value(9,'OnePass Manager'),
            'MANAGE_ONE_PASS_MENU_TITLE':Value(9,'Manage Recordings & OnePass'),
            'LEGACY_LABEL':Value(9,'Cancel this Season Pass'),
            'PLURAL':Value(9,'OnePasses and Season Passes'),
            'TEMPLATE':Value(9,'Manage %(ResOnePass.ONEPASS_NAME) OnePass'),
            'URI':Value(9,'x-tivo:flash:tivo_hdui?screenName=onepass'),
            'IMAGE_ASSET':Value(4,'com/tivo/OnePass.png'),
            'RESOURCE_REFERENCE':Value(6,'OnePass'),
            'OTHER':Value(9,'Keep my recordings')})
    def test_display_values_change_and_identifiers_references_and_routes_stay(self):
        original=self.fixture();before=load(original);after=load(rewrite(original))
        self.assertEqual(set(before),set(after))
        self.assertEqual(after['ONEPASS_MANAGER'].value,'Series Link+ Manager')
        self.assertEqual(after['MANAGE_ONE_PASS_MENU_TITLE'].value,'Manage Recordings & Series Link+')
        self.assertEqual(after['LEGACY_LABEL'].value,'Cancel this Series Link')
        self.assertEqual(after['PLURAL'].value,'Series Links+ and Series Links')
        self.assertEqual(after['TEMPLATE'].value,'Manage %(ResOnePass.ONEPASS_NAME) Series Link+')
        for key in ('URI','IMAGE_ASSET','RESOURCE_REFERENCE','OTHER'):
            self.assertEqual(after[key].value,before[key].value)
        self.assertEqual(rewrite(rewrite(original)),rewrite(original))
    def test_markup_attributes_and_partial_identifiers_are_preserved(self):
        self.assertEqual(display_text('<a href="OnePass">OnePass</a> /ui/SeasonPass OnePassManager'),
                         '<a href="OnePass">Series Link+</a> /ui/SeasonPass OnePassManager')
        self.assertEqual(display_text('Change %ONEPASS% OnePass'),'Change %ONEPASS% Series Link+')
    def test_only_uk_session_copies_change_and_prior_menu_overlay_is_composed(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);firmware=root/'firmware';session=root/'session';session.mkdir()
            country=root/'country';country.write_text('United Kingdom\n')
            relative='tvlib/locale/en_us_720p_domestic/com.tivo.encore.central.ResCentral.val'
            source=firmware/relative;source.parent.mkdir(parents=True);source.write_bytes(self.fixture())
            prior=session/'central.val';values=load(self.fixture());values['OTHER'].value='My custom title';prior.write_bytes(dump(values))
            bindings=prepare(session,firmware,[(prior,'/'+relative)],country)
            self.assertEqual(len(bindings),1);target,guest=bindings[0]
            self.assertEqual(guest,'/'+relative);self.assertEqual(target.parent,session)
            self.assertEqual(source.read_bytes(),self.fixture())
            self.assertEqual(load(target.read_bytes())['OTHER'].value,'My custom title')
            self.assertEqual(load(target.read_bytes())['ONEPASS_MANAGER'].value,'Series Link+ Manager')
            country.write_text('United States')
            self.assertEqual(prepare(session,firmware,country_path=country),[])
            country.unlink()
            self.assertEqual(prepare(session,firmware,country_path=country),[])

    def test_unsupported_resource_does_not_cancel_supported_session_labels(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);firmware=root/'firmware';session=root/'session';session.mkdir()
            country=root/'country';country.write_text('United Kingdom')
            directory=firmware/'tvlib/locale/en_us_720p_domestic';directory.mkdir(parents=True)
            (directory/'a-unsupported.val').write_bytes(b'unsupported OnePass')
            (directory/'b-supported.val').write_bytes(self.fixture())
            bindings=prepare(session,firmware,country_path=country)
            self.assertEqual(len(bindings),1)
            self.assertTrue(bindings[0][1].endswith('/b-supported.val'))

    def sd_fixture(self):
        def natural(value):
            if value<64:return bytes([value])
            return bytes([0x80|(value>>7),value&127])
        def block(data):return natural(len(data))+data
        entries=[b'\x01\x04'+block(b'Unrelated Season Pass state')]
        for contract,(key,old,new) in SD_LABELS.items():
            payload=b'\x60'+block(key.encode())+block(old.encode())
            entries.append(b'\x02'+natural(contract)+natural(119)+block(payload))
        return bytes.fromhex('0abf0001')+natural(len(entries))+b''.join(entries)

    def test_sd_only_exact_display_contracts_change(self):
        original=self.sd_fixture();updated=rewrite_sd_country(original)
        before=parse(original)['records'];after=parse(updated)['records']
        self.assertEqual(after[0]['value'],before[0]['value'])
        for record in after[1:]:
            key,old,new=SD_LABELS[record['contract_index']]
            payload=bytes.fromhex(record['value']['payload_hex'])
            self.assertEqual(payload,b'\x60'+bytes([len(key)])+key.encode()+bytes([len(new)])+new.encode())
        self.assertEqual(rewrite_sd_country(updated),updated)
        with self.assertRaises(ValueError):rewrite_sd_country(original.replace(b'ONE_PASS',b'BAD_PASS',1))

    def test_sd_uk_session_overlays_leave_original_and_other_regions_unchanged(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);firmware=root/'firmware';session=root/'session';session.mkdir()
            country=root/'country';country.write_text('United Kingdom')
            source=firmware/SD_COUNTRY_DIRECTORY/SD_COUNTRY_FILES[0];source.parent.mkdir(parents=True)
            original=self.sd_fixture();source.write_bytes(original)
            bindings=prepare(session,firmware,country_path=country)
            self.assertEqual(len(bindings),1)
            self.assertEqual(bindings[0][1],'/'+(SD_COUNTRY_DIRECTORY/SD_COUNTRY_FILES[0]).as_posix())
            self.assertEqual(bindings[0][0].read_bytes(),rewrite_sd_country(original))
            self.assertEqual(source.read_bytes(),original)
            country.write_text('United States');self.assertEqual(prepare(session,firmware,country_path=country),[])

    def test_actual_sd_embedded_display_labels(self):
        firmware=Path(os.environ.get('OPENTE3_TEST_FIRMWARE',Path(__file__).resolve().parents[1]/'research/extracted/root'))
        for name,spec in SD_EMBEDDED.items():
            with self.subTest(name=name):
                source=firmware/SD_EMBEDDED_ROOT/name
                if not source.is_file():self.skipTest('Original SD embedded resources are not present')
                original=source.read_bytes();updated=rewrite_sd_embedded(original,spec)
                self.assertNotEqual(updated,original)
                self.assertEqual(rewrite_sd_embedded(updated,spec),updated)
                _,index,contract,kind,element,old,new=spec
                before=parse(original)['records'][index]['value'];after=parse(updated)['records'][index]['value']
                if kind==0:
                    expected=list(before['items']);expected[element]=new
                    self.assertEqual(after['items'],expected)
                else:self.assertEqual(after,new)
                bad=list(spec);bad[0]='0'*64
                with self.assertRaises(ValueError):rewrite_sd_embedded(original,bad)
                self.assertEqual(source.read_bytes(),original)

    def test_actual_sd_runtime_country_files(self):
        firmware=Path(os.environ.get('OPENTE3_TEST_FIRMWARE',Path(__file__).resolve().parents[1]/'research/extracted/root'))
        for name in SD_COUNTRY_FILES:
            source=firmware/SD_COUNTRY_DIRECTORY/name
            if not source.is_file():self.skipTest('Original SD country resources are not present')
            original=source.read_bytes();updated=rewrite_sd_country(original)
            self.assertNotEqual(updated,original)
            self.assertEqual(rewrite_sd_country(updated),updated)
            self.assertEqual(len(parse(updated)['records']),len(parse(original)['records']))
            self.assertEqual(source.read_bytes(),original)

    def test_original_firmware_uses_display_type9_and_preserves_asset_paths(self):
        firmware=Path(os.environ.get('OPENTE3_TEST_FIRMWARE',Path(__file__).resolve().parents[1]/'research/extracted/root'))
        directory=firmware/'tvlib/locale/en_us_720p_domestic'
        source=directory/'com.tivo.applib.actions.ResLibActions.val'
        if not source.is_file():self.skipTest('Original firmware resources are not present')
        original=source.read_bytes();before=load(original);after=load(rewrite(original))
        self.assertEqual(before['GET_ONE_PASS'].kind,9)
        self.assertEqual(after['GET_ONE_PASS'].value,'Create a Series Link+')
        self.assertEqual(set(after),set(before))
        source=directory/'com.tivo.applib.ResAppLibImages.val'
        original=source.read_bytes()
        self.assertEqual(rewrite(original),original)


if __name__=='__main__':unittest.main(verbosity=2)
