"""Session-only headings for the stock Wi-Fi widget used by media previews."""
import hashlib
import json
import os
from pathlib import Path

from parse_brf import MAGIC, Reader, parse
from settings_autoboot import natural, record, write_in_place

RESOURCE = Path('tvres/cablecardatsc2_TiVo/enUS/atlas_setup/ui/WirelessSetup/TvSetupVisibleWirelessNetworks.brf')
SESSION_COPY = 'library-preview-list.brf'
ORIGINAL_SHA256 = '9f1ac42aec14a9be56909634b09ce49fe97218d5562add9214dad7794588adba'
HEADER = '<tvml> <table> <tr> <td width="4%"> </td> <td width="96%">Title</td> </tr> </table> </tvml>'


def build(original, header=HEADER):
    if hashlib.sha256(original).hexdigest() != ORIGINAL_SHA256:
        raise ValueError('Unrecognized original Wi-Fi list resource')
    records = parse(original)['records']
    old_header = next(item['value'].encode() for item in records
                      if item['type_id'] == 4 and item['contract_index'] == 13)
    old_inline = natural(len(old_header)) + old_header
    new_header = header.encode()
    new_inline = natural(len(new_header)) + new_header
    chunks = []
    replaced = 0
    for item in records:
        if item['type_id'] == 4 and item['contract_index'] == 13:
            chunks.append(record(4, new_header, 13))
            replaced += 1
        elif item['type_id'] == 91 and old_inline in bytes.fromhex(item['value']['payload_hex']):
            # The original TVML-area widget also embeds the header literally;
            # its optional document string alone does not update the widget.
            payload = bytes.fromhex(item['value']['payload_hex'])
            reader = Reader(payload)
            base = reader.block().data
            if base.count(old_inline) != 1:
                raise ValueError('Unrecognized Wi-Fi header widget')
            base = base.replace(old_inline, new_inline)
            payload = natural(len(base)) + base + payload[reader.pos:]
            chunks.append(record(91, payload, item['contract_index']))
            replaced += 1
        else:
            chunks.append(original[item['offset']:item['offset'] + item['size']])
    if replaced != 2:
        raise ValueError('Unrecognized Wi-Fi list header')
    result = MAGIC + natural(len(chunks)) + b''.join(chunks)
    parse(result)
    return result


def prepare(session, firmware):
    original = (Path(firmware) / RESOURCE).read_bytes()
    build(original)  # Validate before binding; real Wi-Fi starts unchanged.
    copy = Path(session) / SESSION_COPY
    wizard=os.environ.get('OPENTIVO_LIVE_INSTALLER')=='1' or os.environ.get('OPENTE3_FIRST_RUN_NATIVE')=='1'
    copy.write_bytes(build(original, HEADER.replace('Title','Options')) if wizard else original)
    copy.chmod(0o644)
    return copy


def preview_heading(data, firmware, enabled, label='Title'):
    """Change the bound copy only while the media preview owns this screen."""
    try:
        session = json.loads((Path(data) / 'viewer-session.json').read_text())['session_id']
        copy = Path(data) / 'linuxfs/sessions' / session / SESSION_COPY
        if not copy.exists():
            return
        original = (Path(firmware) / RESOURCE).read_bytes()
        wanted = build(original,HEADER.replace('Title',label)) if enabled else original
        if copy.read_bytes() != wanted:
            write_in_place(copy, wanted)
    except (OSError, ValueError, KeyError):
        # An older running session has no overlay until the next restart.
        return
