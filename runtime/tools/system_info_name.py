"""Settings > Account & System Info > System Information: DVR Name.

tivoapp's TvSettingsSystemInformation::ConfigureDvrName (0x12563f0) shows the
name TiVo's service published for this box; without the service it shows the
resource string "<Name this ${SHORT_REFERENCE_TO_TIVO_BOX} on ${BASE...}>".
MIPSdvr has no TiVo account, so the session copy of the screen's resource
carries the name chosen in MIPSdvr setup in that string instead. The original
resource is unchanged; the copy is bind-mounted for this session only.
"""
from pathlib import Path

from parse_brf import MAGIC, Reader, parse
from settings_autoboot import natural, record

RESOURCE = Path('tvres/cablecardatsc2_TiVo/enUS/atlas_settings/ui/SystemInformation/'
                'TvSettingsSystemInformation.brf')
PLACEHOLDER_PREFIX = b'<Name this ${SHORT_REFERENCE_TO_TIVO_BOX} on '
SESSION_COPY = 'system-information.brf'


def build(original, name):
    text = name.encode('utf-8')
    if not text or len(text) > 0x3f:
        raise ValueError('Unsupported device name length')
    parsed = parse(original)
    chunks = [original[r['offset']:r['offset'] + r['size']] for r in parsed['records']]
    hits = [i for i, chunk in enumerate(chunks) if PLACEHOLDER_PREFIX in chunk]
    if len(hits) != 1:
        raise ValueError('Unrecognized System Information resource')
    index = hits[0]
    reader = Reader(chunks[index])
    tag = reader.integer()
    contract = reader.integer() if tag == 2 else None
    type_id = reader.integer()
    payload = reader.block().data
    # The placeholder is a whole string resource (type 4): its payload is the
    # text itself, "<Name this ${SHORT_REFERENCE_TO_TIVO_BOX} on ${BASE_WEBSITE}>".
    if type_id != 4 or not payload.startswith(PLACEHOLDER_PREFIX) or not payload.endswith(b'}>'):
        raise ValueError('Unrecognized DVR name placeholder')
    chunks[index] = record(type_id, text, contract)
    result = MAGIC + natural(len(chunks)) + b''.join(chunks)
    check = parse(result)['records']
    if [(r['type_id'], r['contract_index']) for r in check] != \
       [(r['type_id'], r['contract_index']) for r in parsed['records']]:
        raise ValueError('Rewritten System Information resource failed validation')
    return result


def prepare(session, firmware, name):
    """Return (session file, guest path), or None when there is no name."""
    if not name:
        return None
    target = Path(session) / SESSION_COPY
    target.write_bytes(build((Path(firmware) / RESOURCE).read_bytes(), name))
    return target, '/' + str(RESOURCE).replace('\\', '/')
