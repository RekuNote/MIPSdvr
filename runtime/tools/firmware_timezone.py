"""Use the appliance's saved time zone, including its daylight-saving rules.

The installer writes /etc/localtime from the selected IANA zone. A private
copy is bound into the firmware namespace instead of overriding it with a
developer's time zone on every boot. UTC is the safe missing-file fallback.
"""
from pathlib import Path

MAX_ZONE_BYTES=1<<20


def prepare(session,source=Path('/etc/localtime')):
    source=Path(source)
    try:
        with source.open('rb') as stream:data=stream.read(MAX_ZONE_BYTES+1)
    except OSError:return 'UTC0',[]
    if not 44<=len(data)<=MAX_ZONE_BYTES or not data.startswith(b'TZif'):
        return 'UTC0',[]
    session=Path(session)
    target=session/'opente3-host-localtime'
    if target.is_symlink():raise ValueError('Invalid session time-zone target')
    target.write_bytes(data)
    return ':/etc/localtime',[(target,'/etc/localtime')]


def arguments(session,source=Path('/etc/localtime')):
    timezone,binds=prepare(session,source)
    result=['--setenv','TZ',timezone]
    for path,guest in binds:result+=['--ro-bind',str(path),guest]
    return result
