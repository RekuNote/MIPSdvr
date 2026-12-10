"""Read-only ABI/route proof against the exact original Premiere firmware.

These are offline contract checks, not evidence of a rendered or tuned UI.
Set OPENTE3_TEST_MYWORLD and OPENTE3_TEST_FIRMWARE to original read-only files.
"""
import os
from pathlib import Path
import struct
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from mips_elf import MipsElf
from parse_brf import parse


class Firmware(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = os.environ.get('OPENTE3_TEST_MYWORLD')
        if not path:raise unittest.SkipTest('Set OPENTE3_TEST_MYWORLD to the original firmware ELF.')
        cls.elf = MipsElf(Path(path).read_bytes())
        raw = cls.elf.data;header = struct.unpack_from('>16sHHIIIIIHHHHHH', raw)
        sections = [struct.unpack_from('>10I', raw, header[6] + n * header[11]) for n in range(header[12])]
        names = sections[header[13]];strings = raw[names[4]:names[4] + names[5]]
        cls.symbols = {};cls.got = []
        for section in sections:
            name = strings[section[0]:strings.find(b'\0', section[0])]
            if name == b'.got':
                cls.got = struct.unpack('>' + str(section[5] // 4) + 'I', raw[section[4]:section[4] + section[5]])
                cls.got_bounds = section[3], section[5]
            if section[1] not in (2, 11):continue
            table = sections[section[6]];symbol_strings = raw[table[4]:table[4] + table[5]]
            for offset in range(section[4], section[4] + section[5], section[9]):
                index, address, size, _, _, _ = struct.unpack_from('>IIIBBH', raw, offset)
                name = symbol_strings[index:symbol_strings.find(b'\0', index)].decode('ascii')
                cls.symbols[name] = address, size

    def test_native_presentation_and_number_input_have_the_pinned_original_boundaries(self):
        targets = {
            '_ZN21TvHdGridGuideGutsBase28TvGuideHdNumCallSignListItem18SetCompoundChanNumERK15TvChannelNumber': 0x15c969c,
            '_ZN15TvGridGuideGuts28TvGuideSdNumCallSignListItem18SetCompoundChanNumERK15TvChannelNumber': 0x10aea78,
            '_ZNK18TvPresentationUtil21ChannelNumberToStringERK15TvChannelNumber': 0x2397e04,
            '_ZN19TvProgramFormatUtil21ChannelNumberToStringERK15TvChannelNumber': 0x23d08c4,
            '_ZN20TvChannelTextControl12CommitNumberER15TvChannelNumber': 0x157d218,
            '_ZN20TvChannelTextControl15PrimeChannelNumE15TvChannelNumber': 0x157d29c,
        }
        self.assertEqual(self.got_bounds, (0x2e21000, 0x110f94))
        for name, address in targets.items():
            with self.subTest(name=name):
                self.assertEqual(self.symbols[name][0], address)
                self.assertGreaterEqual(self.got.count(address), 1)
        # Reference formatting arguments are read by pointer; CommitNumber
        # alone writes its output. Wrappers can pass a local four-byte copy.
        self.assertEqual(self.elf.at(0x15c96bc, 4).hex(), '8ca70000')
        self.assertEqual(self.elf.at(0x157d264, 4).hex(), 'ae220000')

    def test_prime_by_value_class_uses_original_o32_invisible_reference(self):
        # PrimeChannelNum's symbol says value, not RK15TvChannelNumber. Its
        # actual instructions nevertheless dereference a1, save that pointer
        # in s1 and dereference it again. This is a nontrivial-class argument,
        # not a packed integer in a1. Keep the C boundary pointer-shaped.
        self.assertEqual(self.elf.at(0x157d2bc, 4).hex(), '8ca30000')
        self.assertEqual(self.elf.at(0x157d2c4, 4).hex(), '00a08821')
        self.assertEqual(self.elf.at(0x157d2dc, 4).hex(), '8e220000')

    def test_original_guide_rows_dispatch_compound_number_through_virtual_slots(self):
        # The original Guide constructors install these derived vptrs. A GOT
        # hook alone cannot catch SetCompoundChanNum's virtual dispatch.
        for name, table, target in (
            ('_ZTVN21TvHdGridGuideGutsBase28TvGuideHdNumCallSignListItemE', 0x2daa458, 0x15c969c),
            ('_ZTVN15TvGridGuideGuts28TvGuideSdNumCallSignListItemE', 0x2d7b2c8, 0x10aea78),
        ):
            with self.subTest(name=name):
                self.assertEqual(self.symbols[name], (table, 56))
                self.assertEqual(struct.unpack('>I', self.elf.at(table + 9 * 4, 4))[0], target)
        # Derived HD constructor stores table+8 as the original object vptr.
        self.assertEqual(self.elf.at(0x15c97c8, 4).hex(), '24420008')
        self.assertEqual(self.elf.at(0x15c97d4, 4).hex(), 'ae020000')

    def test_simple_guide_numbers_format_directly_into_the_private_row_label(self):
        name = '_ZN19TvGridGuideBaseGuts21TvNumCallSignListItem12UpdateLayoutEv'
        self.assertEqual(self.symbols[name][0], 0x15df720)
        self.assertGreaterEqual(self.got.count(0x15df720), 1)
        # Original UpdateLayout dereferences row+0x1c, then definition+0x3c.
        # Non-compound numbers branch to direct %d formatting and store the
        # resulting TmkString at row+0x44, bypassing SetCompoundChanNum.
        for address, word in ((0x15df74c, '8c82001c'), (0x15df750, '8c47003c'),
                              (0x15df754, '04e1001f'), (0x15df7f4, '30e7ffff'),
                              (0x15df810, '26240044')):
            self.assertEqual(self.elf.at(address, 4).hex(), word)
        for table in (0x2dab1b0, 0x2daa458, 0x2d7b2c8):
            self.assertEqual(struct.unpack('>I', self.elf.at(table + 13 * 4, 4))[0], 0x15df720)
        # Paint constructs its original TvTextControl from that private text,
        # then calls virtual EnsureNumTextInBounds. Post-layout replacement
        # therefore retains original measurement/fit instead of stale bounds.
        for address, word in ((0x15e13c4, '26260044'), (0x15e1408, '8c590028'),
                              (0x15e140c, '0320f809'), (0x15e1410, '02002821')):
            self.assertEqual(self.elf.at(address, 4).hex(), word)

    def test_original_string_label_is_one_word_before_the_next_geometry_field(self):
        # The row constructor builds TmkString at+0x44 and starts the next
        # Point at+0x48; fixtures must not permit an eight-byte label write.
        self.assertEqual(self.elf.at(0x15e5b3c, 4).hex(), '26640044')
        self.assertEqual(self.elf.at(0x15e5b6c, 4).hex(), '26640048')
        root = os.environ.get('OPENTE3_TEST_FIRMWARE')
        if not root:self.skipTest('Set OPENTE3_TEST_FIRMWARE to the original firmware root.')
        tmk = MipsElf((Path(root) / 'lib/libtmk.so').read_bytes())
        # Stock operator=(TmkString const&) and destructor use the exact
        # single reference-counted string slot; no host string object is used.
        self.assertEqual(tmk.at(0x3f3e0, 4).hex(), '8c840000')
        self.assertEqual(tmk.at(0x3f3f0, 4).hex(), '8e260000')
        self.assertEqual(tmk.at(0x3e9f0, 4).hex(), '8c840000')

    def test_stock_all_channel_settings_excludes_hidden_but_not_unreceived(self):
        self.assertEqual(self.symbols['_ZN21TvSettingsChannelList15GetQueryDetailsEv'][0], 0x10845ac)
        # Optional source/includeAll/includeAny/excludeAll flags are absent.
        for address, word in ((0x1084660, 'a0600010'), (0x1084634, 'a0600018'),
                              (0x108463c, 'a0400020'), (0x1084648, 'a0600028')):
            self.assertEqual(self.elf.at(address, 4).hex(), word)
        # excludeAny=1 (HIDDEN) is present; eDefinitionFlags=-1 (ALL).
        for address, word in ((0x1084650, '24030001'), (0x1084654, 'aca30034'),
                              (0x1084658, 'a0a40030'), (0x1084620, '2402ffff'),
                              (0x1084628, 'ac820038')):
            self.assertEqual(self.elf.at(address, 4).hex(), word)

    def test_iterator_id_vector_and_surfer_lookup_ordinals_match_the_original_abi(self):
        # The iterator's private vector is read with count+0x82, stride+0x84,
        # storage flag+0x87; both current and start use identity lookup.
        self.assertEqual(self.elf.at(0x2629724, 4).hex(), '948b0082')
        self.assertEqual(self.elf.at(0x2629730, 4).hex(), '808a0087')
        self.assertEqual(self.elf.at(0x2629734, 4).hex(), '84890084')
        self.assertEqual(self.elf.at(0x262a238, 4).hex(), '26430078')
        for symbol, address in {
            '_ZN18DbSqlChannelSurfer19ObtainChannelIdListEv': 0x209b8b4,
            '_ZN23DbSqlGenreChannelSurfer19ObtainChannelIdListEv': 0x209cd48,
            '_ZN26DbVirginGenreChannelSurfer19ObtainChannelIdListEv': 0x209c114,
        }.items():
            self.assertEqual(self.symbols[symbol][0], address)
            self.assertGreaterEqual(self.got.count(address), 1)
        self.assertEqual(struct.unpack('>I', self.elf.at(0x2dd7ff0 + 8 * 4, 4))[0], 0x209cd48)
        self.assertEqual(struct.unpack('>I', self.elf.at(0x2dd7fc8 + 8 * 4, 4))[0], 0x209c114)
        self.assertEqual(self.elf.at(0x209a010, 4).hex(), '8c640018')

    def test_original_manager_normalizes_all_list_hidden_mask_before_iterator(self):
        # The original manager adds HIDDEN and bit0x80000 when not explicitly
        # requested by either include mask. C1 therefore sees excludeAny
        # 0x80001 for the stock Settings All Channel List query.
        for address, word in ((0x2626294, '3c050008'),
                              (0x262629c, '36020001'),
                              (0x26262a0, '0043800a'),
                              (0x26262ac, '02051825'),
                              (0x2626324, 'afb00014')):
            self.assertEqual(self.elf.at(address, 4).hex(), word)


class OriginalChannelsRoute(unittest.TestCase):
    def test_original_libc_exports_the_exact_numbering_sort_and_stream_checks(self):
        root = os.environ.get('OPENTE3_TEST_FIRMWARE')
        if not root:self.skipTest('Set OPENTE3_TEST_FIRMWARE to the original firmware root.')
        raw = (Path(root) / 'lib/libc.so.6').read_bytes()
        header = struct.unpack_from('>16sHHIIIIIHHHHHH', raw)
        sections = [struct.unpack_from('>10I', raw, header[6] + n * header[11]) for n in range(header[12])]
        symbols = {}
        for section in sections:
            if section[1] != 11:continue  # Actual dynamic exports, not debug symbols.
            table = sections[section[6]];strings = raw[table[4]:table[4] + table[5]]
            for offset in range(section[4], section[4] + section[5], section[9]):
                name, address, size, info, _, index = struct.unpack_from('>IIIBBH', raw, offset)
                name = strings[name:strings.find(b'\0', name)]
                if name in (b'qsort', b'ferror'):symbols[name] = address, size, info, index
        self.assertEqual(symbols, {b'qsort': (0x30820, 620, 0x12, 10), b'ferror': (0x67330, 316, 0x22, 10)})

    def test_original_channels_fsm_already_owns_the_entry_and_back_transition(self):
        root = os.environ.get('OPENTE3_TEST_FIRMWARE')
        if not root:self.skipTest('Set OPENTE3_TEST_FIRMWARE to the original firmware root.')
        path = Path(root) / 'tvres/cablecardatsc2_TiVo/enUS/atlas_settings/ui/Channels/TvSettingsChannelFsm.brf'
        rows = parse(path.read_bytes())['records']
        payload = lambda index: bytes.fromhex(rows[index]['value']['payload_hex'])
        self.assertIn(b'TvSettingsChannelMenu:channels', payload(16))
        self.assertIn(b'TvSettingsChannelList', payload(10))
        self.assertIn(b'global:back', payload(12))
        self.assertIn(b'Channel Settings', payload(12))

    def test_tuner_channel_settings_has_its_own_original_channel_list_transition(self):
        root = os.environ.get('OPENTE3_TEST_FIRMWARE')
        if not root:self.skipTest('Set OPENTE3_TEST_FIRMWARE to the original firmware root.')
        path = Path(root) / 'tvres/cablecardatsc2_TiVo/enUS/atlas_setup/ui/ChannelSettings/TvSetupChannelSettingsFsm.brf'
        original = path.read_bytes()
        self.assertIn(b'TvSetupChannelSettings:channels', original)
        self.assertIn(b'TvSetupChannelList', original)
        self.assertIn(b'global:back', original)
        source = (Path(__file__).resolve().parents[1] / 'native/settings_autoboot.c').read_text()
        self.assertIn('{"TvSetupChannelSettings:OpenTE3ChannelNumbers", "/control/host/channel-numbers", "TvSetupChannelSettings:channels"}', source)


if __name__ == '__main__':unittest.main()
