"""Generated Settings button labels are literal TVML text, exactly once."""
import html
import os
from pathlib import Path
import sys
import unittest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'tools'))
import opente3_menu
from parse_brf import MAGIC,Reader,parse
from settings_autoboot import natural,record,string


def original_fixture():
    # Exact builder contract from the original 48-record Recording carrier;
    # unknown records remain opaque and retain their reference positions.
    chunks=[record(194,b'') for _ in range(48)]
    for event,label in opente3_menu.ITEMS:
        chunks[event]=record(248,b'\x01\x00\x40'+string('original:event'))
        chunks[label]=record(198,b'\x07\x05\x80\x80\x80\x80\x00\x00\x60'+string('Original')+natural(event))
    chunks[opente3_menu.INSERT_AT]=record(194,b'')
    chunks[opente3_menu.TITLE]=record(4,b'Original Title',12)
    for index,positions in opente3_menu.SHIFTED.items():
        payload=bytearray(24)
        if index==opente3_menu.LIST:payload=bytearray(10)+bytearray([6,13,16,19,22,25,28])
        for position in positions:payload[position]=30
        chunks[index]=record(17 if index==opente3_menu.LIST else 194,bytes(payload))
    return MAGIC+natural(len(chunks))+b''.join(chunks)


def labels(blob,count):
    result={};rows=parse(blob)['records']
    for index,row in enumerate(rows):
        if row['type_id']!=198:continue
        reader=Reader(blob[row['offset']:row['offset']+row['size']]);tag=reader.integer()
        if tag==2:reader.integer()
        reader.integer();payload=Reader(reader.block().data)
        payload.take(9);result[index]=payload.string()
    row=rows[opente3_menu.LIST+3*max(0,count-len(opente3_menu.ITEMS))]
    reader=Reader(blob[row['offset']:row['offset']+row['size']]);reader.integer();reader.integer()
    payload=bytes(reader.block().data)
    assert payload[-count-1]==count
    return [result[index] for index in payload[-count:]]


class SettingsLabels(unittest.TestCase):
    def test_reused_and_inserted_button_slots_escape_literal_ampersands_and_markup(self):
        raw=['Restart & Refresh Channels','<Local> & Remote','A &amp; B','"Music" & Movies > TV']
        original=original_fixture()
        built=opente3_menu.build(original,[('custom:event'+str(n),label) for n,label in enumerate(raw)],'Title & Devices <plain>')
        encoded=labels(built,4)
        self.assertEqual(encoded,['Restart &amp; Refresh Channels','&lt;Local&gt; &amp; Remote','A &amp;amp; B','"Music" &amp; Movies &gt; TV'])
        self.assertEqual([html.unescape(value) for value in encoded],raw)
        # Titles are not the menu-button TVML boundary.
        self.assertIn(b'Title & Devices <plain>',built)
        self.assertNotIn(b'Title &amp; Devices',built)
        for n in range(4):self.assertIn(('custom:event'+str(n)).encode(),built)
        self.assertEqual(original,original_fixture())

    def test_unrelated_plain_labels_are_unchanged(self):
        built=opente3_menu.build(original_fixture(),[('event','Appearance')])
        self.assertEqual(labels(built,1),['Appearance'])

    @unittest.skipUnless(os.environ.get('OPENTE3_TEST_FIRMWARE'),'Set OPENTE3_TEST_FIRMWARE to the read-only original firmware root.')
    def test_original_firmware_carrier_builds_with_literal_labels(self):
        original=(Path(os.environ['OPENTE3_TEST_FIRMWARE'])/opente3_menu.MENU).read_bytes()
        built=opente3_menu.build(original,[('event:a','Restart & Refresh Channels'),('event:b','<Local> & Remote'),
                                          ('event:c','A &amp; B'),('event:d','Extra & Devices')],'Settings & Devices')
        self.assertEqual(labels(built,4),['Restart &amp; Refresh Channels','&lt;Local&gt; &amp; Remote','A &amp;amp; B','Extra &amp; Devices'])


if __name__=='__main__':unittest.main()
