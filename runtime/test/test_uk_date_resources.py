"""Country-scoped original date contracts, with lossless resource composition."""
from pathlib import Path
import hashlib
import json
import os
import re
import struct
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from central_menu_resources import Value,load,dump,LOCALES
from parse_brf import parse
from settings_autoboot import natural,string
from mips_elf import MipsElf
from uk_date_resources import (HD_RELATIVE,HD_FORMATS,PAD_KEY,SD_ROOT,SD_FORMATS,
                               NATIVE_RELATIVE,NATIVE_FORMATS,NATIVE_GUARDS,
                               rewrite_hd,rewrite_sd,rewrite_native,prepare)


class UkDateResources(unittest.TestCase):
    def hd_fixture(self):
        values={key:Value(9,old) for key,(old,new) in HD_FORMATS.items()}
        values.update({PAD_KEY:Value(0,'false'),
                       'DATE_FORMAT_LONG':Value(9,'%MONTH_NAME% %DAY%, %YEAR%'),
                       'MONTH_NAMES_LONG':Value(10,'January;February'),
                       'COLOUR':Value(1,'0x123456'),
                       'UNRELATED':Value(9,'2026-12-09T20:15:00Z')})
        return dump(values)

    def sd_fixture(self,formats):
        entries=[b'\x02'+natural(contract)+b'\x04'+string(old)
                 for contract,(old,new) in formats.items()]
        entries.append(b'\x01\x04'+string('%1$d.%2$02d; 2026-12-09T20:15:00Z'))
        return bytes.fromhex('0abf0001')+natural(len(entries))+b''.join(entries)

    def native_fixture(self):
        # Small file-backed ELF fixtures retain the real virtual boundaries;
        # they do not execute instructions, load libraries or touch a device.
        groups=({address:value for address,value in NATIVE_GUARDS.items() if address<0x2000000},
                {address:old.encode()+b'\0' for address,(old,new) in NATIVE_FORMATS.items()},
                {address:value for address,value in NATIVE_GUARDS.items() if address>=0x2000000})
        result=bytearray(256);headers=[]
        for group in groups:
            base=min(group);body=bytearray(max(a+len(v) for a,v in group.items())-base)
            for address,value in group.items():body[address-base:address-base+len(value)]=value
            offset=len(result);result.extend(body)
            headers.append(struct.pack('>8I',1,offset,base,base,len(body),len(body),5,4))
        ident=b'\x7fELF\x01\x02\x01'+bytes(9)
        result[:52]=ident+struct.pack('>HHIIIIIHHHHHH',2,8,1,min(NATIVE_GUARDS),52,0,0,52,32,len(headers),40,0,0)
        result[52:52+32*len(headers)]=b''.join(headers)
        return bytes(result)

    def assert_native_slots_only(self,original,updated):
        self.assertEqual(len(updated),len(original));elf=MipsElf(original);rest=bytearray(updated)
        for address,(old,new) in NATIVE_FORMATS.items():
            size=len(old)+1;self.assertEqual(MipsElf(updated).at(address,size),new.encode()+bytes(size-len(new)))
            for kind,offset,base,_,length,_,_,_ in elf.headers:
                if kind==1 and base<=address<address+size<=base+length:
                    begin=offset+address-base;rest[begin:begin+size]=original[begin:begin+size];break
        self.assertEqual(bytes(rest),original)

    def test_hd_shared_format_contracts_pad_swap_separator_and_retain_year(self):
        original=self.hd_fixture();before=load(original);updated=rewrite_hd(original);after=load(updated)
        self.assertEqual(set(before),set(after))
        self.assertEqual(after[PAD_KEY].value,'true')
        for key in HD_FORMATS:
            self.assertTrue(after[key].value.startswith('%DAY%.%MONTH%'))
            self.assertEqual(after[key].value.count('%YEAR%'),before[key].value.count('%YEAR%'))
        for key in ('DATE_FORMAT_LONG','MONTH_NAMES_LONG','COLOUR','UNRELATED'):
            self.assertEqual((before[key].kind,before[key].value),(after[key].kind,after[key].value))
        self.assertEqual(rewrite_hd(updated),updated)
        with self.assertRaises(ValueError):rewrite_hd(original.replace(b'DATE_FORMAT_MMDD',b'DATE_FORMAT_BADX',1))
        # Interpolate the original firmware's named contracts, including its
        # TWO_DIGIT_MONTH_AND_DAY choice, for each single-digit boundary.
        for month,day,want in ((12,9,'09.12'),(9,12,'12.09'),(1,2,'02.01'),(12,11,'11.12')):
            values={'DAY':f'{day:02d}','MONTH':f'{month:02d}','YEAR':'2026'}
            actual=re.sub(r'%([A-Z]+)%',lambda match:values[match[1]],after['DATE_FORMAT_MMDD'].value)
            self.assertEqual(actual,want)

    def test_sd_only_known_native_date_contracts_change_with_two_digit_fields(self):
        for name,formats in SD_FORMATS.items():
            with self.subTest(name=name):
                original=self.sd_fixture(formats);updated=rewrite_sd(original,formats)
                before=parse(original)['records'];after=parse(updated)['records']
                self.assertEqual(before[-1]['value'],after[-1]['value'])
                for row in after[:-1]:
                    template=row['value'];self.assertIn('02d.',template)
                    args=(2026,12,9) if row['contract_index']==207 else (12,9,2026)
                    actual=re.sub(r'%(\d+)\$(02)?d',lambda match:
                                  format(args[int(match[1])-1],'02d' if match[2] else 'd'),template)
                    self.assertEqual(actual,'09.12.2026' if row['contract_index'] in (19,207) else '09.12')
                self.assertEqual(rewrite_sd(updated,formats),updated)
                with self.assertRaises(ValueError):rewrite_sd(original.replace(b'/%',b'!%',1),formats)

    def test_native_guide_shared_dates_change_only_fixed_display_slots(self):
        original=self.native_fixture();updated=rewrite_native(original)
        self.assert_native_slots_only(original,updated)
        self.assertEqual(rewrite_native(updated),updated)
        for address in NATIVE_GUARDS:
            elf=MipsElf(original)
            for kind,offset,base,_,length,_,_,_ in elf.headers:
                if kind==1 and base<=address<base+length:
                    bad=bytearray(original);bad[offset+address-base]^=1
                    with self.assertRaises(ValueError):rewrite_native(bytes(bad))
        with self.assertRaises(ValueError):rewrite_native(original.replace(b'%-m/%-d\0',b'%-m!%-d\0',1))
        # Original native strftime fields: the month/day padding changes,
        # while a weekday, time and existing year remain in the same slots.
        for month,day,want in ((12,9,'09.12'),(9,12,'12.09'),(1,2,'02.01'),(12,11,'11.12')):
            values={'%d':f'{day:02d}','%m':f'{month:02d}','%y':'26','%Y':'2026',
                    '%a':'Fri','%-l':'7','%M':'05','%p':'PM'}
            for address,(old,new) in NATIVE_FORMATS.items():
                actual=re.sub(r'%(?:-[a-zA-Z]|[a-zA-Z])',lambda match:values[match[0]],new)
                expected=('Fri ' if '%a' in old else '')+want
                if '%y' in old:expected+='.26'
                if '%Y' in old:expected+='.2026'
                if '%M' in old:expected+=' 7:05 PM'
                self.assertEqual(actual,expected)

    def test_native_session_binding_is_country_scoped_and_keeps_original_executable(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);session=root/'session';session.mkdir();firmware=root/'firmware'
            country=root/'country';country.write_text('United Kingdom')
            source=firmware/NATIVE_RELATIVE;source.parent.mkdir(parents=True)
            original=self.native_fixture();source.write_bytes(original);before=source.stat()
            bindings=prepare(session,firmware,country_path=country)
            self.assertEqual(len(bindings),1);target,guest=bindings[0]
            self.assertEqual(guest,'/tvbin/tivoapp')
            self.assert_native_slots_only(original,target.read_bytes())
            self.assertEqual(source.read_bytes(),original)
            self.assertEqual(source.stat().st_ino,before.st_ino)
            self.assertEqual(source.stat().st_mtime_ns,before.st_mtime_ns)
            receipt=json.loads((session/'uk-dates/native-date-contracts.json').read_text())
            self.assertTrue(receipt['read_only_binding'])
            self.assertTrue(receipt['firmware_source_stat_unchanged'])
            self.assertTrue(receipt['firmware_source_sha256_unchanged'])
            self.assertEqual(receipt['firmware_source_sha256'],hashlib.sha256(original).hexdigest())
            self.assertEqual(receipt['derived_sha256'],hashlib.sha256(target.read_bytes()).hexdigest())
            self.assertNotEqual(receipt['derived_sha256'],receipt['firmware_source_sha256'])
            if os.name!='nt':self.assertEqual(target.stat().st_mode&0o777,0o755)
            for region in ('United States','Canada','Australia','en-GB',''):
                country.write_text(region);self.assertEqual(prepare(session,firmware,country_path=country),[])

    def test_country_scope_and_prior_overlays_preserve_sources_independently_of_theme(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);firmware=root/'firmware';session=root/'session';session.mkdir()
            country=root/'country';country.write_text(' United Kingdom\n')
            relative=Path(HD_RELATIVE.format(LOCALES[0]));source=firmware/relative
            source.parent.mkdir(parents=True);source.write_bytes(self.hd_fixture())
            previous=session/'previous.val';mapping=load(source.read_bytes())
            mapping['COLOUR'].value='0xff0000';previous.write_bytes(dump(mapping))
            bindings=prepare(session,firmware,[(previous,'/'+relative.as_posix())],country)
            self.assertEqual(len(bindings),1);target,guest=bindings[0]
            self.assertEqual(guest,'/'+relative.as_posix())
            self.assertEqual(load(target.read_bytes())['COLOUR'].value,'0xff0000')
            self.assertEqual(source.read_bytes(),self.hd_fixture())
            for region in ('United States','Canada','Australia','en-GB',''):
                country.write_text(region);self.assertEqual(prepare(session,firmware,country_path=country),[])
            country.unlink();self.assertEqual(prepare(session,firmware,country_path=country),[])

    def test_unknown_resource_is_ignored_without_cancelling_supported_sd_dates(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);session=root/'session';session.mkdir();country=root/'country'
            country.write_text('United Kingdom');firmware=root/'firmware'
            bad=firmware/HD_RELATIVE.format(LOCALES[0]);bad.parent.mkdir(parents=True)
            bad.write_bytes(b'unsupported')
            name,formats=next(iter(SD_FORMATS.items()));good=firmware/SD_ROOT/name
            good.parent.mkdir(parents=True);good.write_bytes(self.sd_fixture(formats))
            bindings=prepare(session,firmware,country_path=country)
            self.assertEqual([guest for path,guest in bindings],['/'+(SD_ROOT/name).as_posix()])

    def test_actual_original_hd_and_sd_contracts_and_unrelated_records(self):
        firmware=Path(os.environ.get('OPENTE3_TEST_FIRMWARE',Path(__file__).resolve().parents[1]/'research/extracted/root'))
        sources=[(Path(HD_RELATIVE.format(locale)),rewrite_hd) for locale in LOCALES]
        sources.extend((SD_ROOT/name,lambda data,formats=formats:rewrite_sd(data,formats))
                       for name,formats in SD_FORMATS.items())
        sources.append((NATIVE_RELATIVE,rewrite_native))
        for relative,rewrite in sources:
            with self.subTest(path=str(relative)):
                source=firmware/relative
                if not source.is_file():self.skipTest('Original date resources are not present')
                original=source.read_bytes();updated=rewrite(original)
                self.assertNotEqual(updated,original);self.assertEqual(rewrite(updated),updated)
                self.assertEqual(source.read_bytes(),original)
                if relative==NATIVE_RELATIVE:self.assert_native_slots_only(original,updated)


if __name__=='__main__':unittest.main(verbosity=2)
