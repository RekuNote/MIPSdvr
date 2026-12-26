"""Bind channel-number activation to completed original-firmware validation.

No receipt is created automatically. The validation owner records the exact
built adapter, canonical lineup, original ID index and completed live checks.
Missing/stale/incomplete proof means Default. Publication is atomic, but an
existing process retains its coherent old table until a normal restart.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import channel_numbers as numbers

REQUIRED_CHECKS = ('original_pixels', 'numeric_tuning', 'guide_order', 'channel_list_order',
                   'channel_up_down', 'channel_station_ids', 'onepass_serieslink',
                   'scheduled_recordings', 'existing_recordings', 'bookmarks', 'canonical_rf')
FEATURE_SIGNATURE = b'OPENTE3_CHANNEL_NUMBERS_STAGED'
GUEST_TABLE = '/etc/opente3-channel-numbers.tsv'
# Release-tested boundary implementation. User-specific receipts remain
# supported for development builds, but ordinary installations of this exact
# adapter use its own fresh-session UUID/native-ID cross-checks.
SUPPORTED_ADAPTERS = frozenset((
    'b462901a2f959aceef6e8636a6cc0b465d35546bbc0abe54a9d06923d4c71374',
    '4e3714b6e3ac5beb792d059a2223062612fce75a565be3f75ea5fbb8435ab0a2',
    # Full release-61 adapter, including Android/YouTube and playback repairs.
    'da345e14d3318bcfa0bcbd10f19d75a61b23dd9ff185c8e85473cea0a30b9247',
    # Same channel-number boundary; literal SD text setter and saved-series fixes.
    '4329a8829b3c5b04449a78ea4dc7feacc01a377cf9aaf834d1ea7f41acf56718',
    # Build 62 adapter with the Finished/My Shows refresh fix.
    'b108dad28094dc3ebc3c44bac2fb021e2cce0d14eb190bb5dd19be6c044174f2',
))


def receipt_path(data):
    return Path(data) / 'jellyfin/channel-number-adapter-ready.json'


def adapter_path(data):
    return Path(data) / 'adapters/libopente3-linux-user.so'


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as source:
        for block in iter(lambda: source.read(1024 * 1024), b''):digest.update(block)
    return digest.hexdigest()


def current_index(data):
    view = json.loads((Path(data) / 'viewer-session.json').read_text(encoding='utf-8'))
    if not isinstance(view, dict):raise ValueError('Invalid current native session.')
    session = view.get('session_id')
    if not isinstance(session, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,120}', session):
        raise ValueError('Invalid current native session.')
    return Path(data) / 'linuxfs/sessions' / session / 'run/opente3-channel-index.tsv'


def native_identity_digest(entries, index):
    """Use only original exported IDs; never infer them from packed numbers."""
    crosswalk = numbers.Crosswalk(entries)
    path = Path(index)
    if path.stat().st_size > 2 * 1024 * 1024:raise ValueError('Native channel index is too large.')
    identities = {};used = set()
    for line in path.read_text(encoding='ascii').splitlines():
        fields = line.split()
        if len(fields) != 4 or any(not re.fullmatch(r'[0-9]+', field) for field in fields):
            raise ValueError('Invalid original native channel index.')
        identity, major, minor, bits = map(int, fields)
        native = numbers.number((major, minor))
        if not 0 < identity < 2 ** 64 or not 0 <= bits < 2 ** 32 or native in identities or identity in used:
            raise ValueError('Ambiguous original native channel index.')
        if native not in crosswalk.by_native:raise ValueError('Original native index and lineup differ.')
        identities[native] = identity;used.add(identity)
    if set(identities) != set(crosswalk.by_native):raise ValueError('Original native index is incomplete.')
    rows = [(row.id, row.native_number, identities[row.native_number]) for row in sorted(crosswalk.by_id.values(), key=lambda row: row.id)]
    return hashlib.sha256(json.dumps(rows, separators=(',', ':')).encode('ascii')).hexdigest()


def readiness(data, entries, *, adapter=None, index=None):
    """Read-only status; returns no source URLs, native IDs or credentials."""
    binary = Path(adapter or adapter_path(data))
    try:
        digest = sha256(binary)
        if digest in SUPPORTED_ADAPTERS:
            crosswalk = numbers.Crosswalk(entries)
            if not crosswalk.by_id:return dict(ready=False)
            # Never use the previous session's native ID index to authorize
            # a new lineup. The guest validates the complete new snapshot
            # against its own freshly exported IDs before applying it.
            return dict(ready=True,identity_digest=crosswalk.identity_digest,adapter_sha256=digest)
    except (OSError,ValueError,KeyError,TypeError):return dict(ready=False)
    try:
        path = receipt_path(data)
        if path.is_symlink() or path.stat().st_size > 16384:raise ValueError('Invalid validation receipt.')
        receipt = json.loads(path.read_text(encoding='utf-8'))
        if not isinstance(receipt, dict):raise ValueError('Invalid validation receipt.')
        if receipt.get('version') != 1 or type(receipt.get('version')) is not int:raise ValueError('Invalid validation version.')
        checks = receipt.get('checks')
        if not isinstance(checks, dict) or any(checks.get(check) is not True for check in REQUIRED_CHECKS):
            raise ValueError('Native validation is incomplete.')
        for key in ('adapter_sha256', 'identity_digest', 'native_identity_digest',
                    'identity_snapshot_before_sha256', 'identity_snapshot_after_sha256'):
            if not re.fullmatch(r'[0-9a-f]{64}', str(receipt.get(key, ''))):raise ValueError('Invalid validation fingerprint.')
        if receipt['identity_snapshot_before_sha256'] != receipt['identity_snapshot_after_sha256']:
            raise ValueError('Original identity snapshots differ.')
        crosswalk = numbers.Crosswalk(entries)
        if crosswalk.identity_digest != receipt['identity_digest']:raise ValueError('Original lineup changed.')
        binary = Path(adapter or adapter_path(data))
        if sha256(binary) != receipt['adapter_sha256']:raise ValueError('Validated adapter changed.')
        # A core build excluding channel_numbers.c must never satisfy a stale
        # receipt merely because the marker file was copied along with it.
        with binary.open('rb') as source:
            found = False;tail = b''
            for block in iter(lambda: source.read(1024 * 1024), b''):
                if FEATURE_SIGNATURE in tail + block:found = True;break
                tail = block[-len(FEATURE_SIGNATURE):]
        if not found:raise ValueError('The adapter has no channel-number boundary hooks.')
        if native_identity_digest(entries, index or current_index(data)) != receipt['native_identity_digest']:
            raise ValueError('Original native identities changed.')
        return dict(ready=True, identity_digest=crosswalk.identity_digest, adapter_sha256=receipt['adapter_sha256'])
    except (OSError, ValueError, KeyError, TypeError):
        return dict(ready=False)


def ready(data, entries, **kwargs):
    return readiness(data, entries, **kwargs)['ready']


def publish(data, entries, value=None, *, adapter=None, index=None):
    """Publish a candidate for the next process start, never change NPK/RF."""
    value = numbers.preferences(numbers.read(data) if value is None else value)
    if value['mode'] == 'custom' and not ready(data, entries, adapter=adapter, index=index):
        raise RuntimeError('Custom channel numbers have not passed native validation.')
    crosswalk = numbers.Crosswalk(entries, value)
    path = Path(data) / 'jellyfin/custom-channel-numbers.tsv'
    wire = crosswalk.wire();numbers._atomic(path, wire)
    metadata = dict(version=1, mode=value['mode'], identity_digest=crosswalk.identity_digest,
                    table_sha256=hashlib.sha256(wire).hexdigest(), applies_on_next_start=True)
    numbers._atomic(path.with_suffix('.json'), (json.dumps(metadata, sort_keys=True) + '\n').encode('ascii'))
    return path


def session_configuration(session, data, entries, *, adapter=None, index=None):
    """Return the minimal guest environment/bind after validation.

    Use the latest original index for the host check; the guest independently
    checks its fresh original export before SiHost. This snapshots the table
    into this session, so no menu edit can mix a new
    display list with an old numeric-input table in an existing process.
    """
    value = numbers.read(data)
    if value['mode'] != 'custom' or not ready(data, entries, adapter=adapter, index=index):
        return dict(enabled=False, environment={}, binds=[], requires_restart=True)
    crosswalk = numbers.Crosswalk(entries, value)
    target = Path(session) / 'etc/opente3-channel-numbers.tsv'
    numbers._atomic(target, crosswalk.wire());target.chmod(0o644)
    return dict(enabled=True, environment={'OPENTE3_CHANNEL_NUMBER_ADAPTER': '1'},
                binds=[(target, GUEST_TABLE)], requires_restart=True)


def validation_session_configuration(session, data, entries, value, *, request, adapter=None, index=None):
    """Stage one explicit validation session without approving normal use.

    The validation owner supplies an existing request with exact hashes after
    host tests and a before snapshot. This function creates no ready receipt,
    changes no saved preferences and cannot stage into the running session.
    Ordinary startup/menu code must use session_configuration instead.
    """
    session, data = Path(session), Path(data)
    if session.parent.resolve() != (data / 'linuxfs/sessions').resolve():
        raise ValueError('Validation must use an owned prepared session.')
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,120}', session.name):raise ValueError('Invalid validation session.')
    path = Path(request)
    if path.is_symlink() or path.stat().st_size > 16384:raise ValueError('Invalid validation request.')
    approval = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(approval, dict) or type(approval.get('version')) is not int or approval.get('version') != 1 or approval.get('session_id') != session.name or approval.get('host_tests_passed') is not True:
        raise ValueError('Validation request does not match this prepared session.')
    snapshot = approval.get('identity_snapshot_before_sha256')
    if not re.fullmatch(r'[0-9a-f]{64}', str(snapshot or '')):raise ValueError('An original identity snapshot is required.')
    try:view = json.loads((data / 'viewer-session.json').read_text(encoding='utf-8'))
    except FileNotFoundError:view = {}
    if not isinstance(view, dict):raise ValueError('Invalid current session status.')
    if view.get('running') and view.get('session_id') == session.name:
        raise ValueError('Cannot restage a running validation session.')
    value = numbers.preferences(value)
    if value['mode'] != 'custom':raise ValueError('Validation needs an explicit custom candidate.')
    crosswalk = numbers.Crosswalk(entries, value);wire = crosswalk.wire()
    binary = Path(adapter or adapter_path(data))
    with binary.open('rb') as source:
        if FEATURE_SIGNATURE not in source.read(128 * 1024 * 1024):raise ValueError('Channel-number hooks are not in the adapter.')
    expected = dict(adapter_sha256=sha256(binary), identity_digest=crosswalk.identity_digest,
                    native_identity_digest=native_identity_digest(entries, index or current_index(data)),
                    table_sha256=hashlib.sha256(wire).hexdigest())
    if any(approval.get(key) != value for key, value in expected.items()):
        raise ValueError('Validation request fingerprints changed.')
    target = session / 'etc/opente3-channel-numbers.tsv'
    numbers._atomic(target, wire);target.chmod(0o644)
    status = dict(version=1, validation_only=True, session_id=session.name, **expected,
                  identity_snapshot_before_sha256=snapshot, approval_written=False)
    numbers._atomic(session / 'run/opente3-channel-number-validation.json',
                    (json.dumps(status, sort_keys=True) + '\n').encode('ascii'))
    return dict(enabled=True, validation_only=True, environment={'OPENTE3_CHANNEL_NUMBER_ADAPTER': '1'},
                binds=[(target, GUEST_TABLE)], requires_restart=True)


def _private_validation_evidence(path, raw, owner):
    """Atomic session copy; retain the claimed private file's owner/mode."""
    descriptor, name = tempfile.mkstemp(prefix=path.name + '.', suffix='.tmp', dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(descriptor, 'wb') as output:
            if hasattr(os, 'fchown'):
                current = os.fstat(output.fileno())
                if (current.st_uid, current.st_gid) != (owner.st_uid, owner.st_gid):
                    os.fchown(output.fileno(), owner.st_uid, owner.st_gid)
            os.chmod(temporary, stat.S_IMODE(owner.st_mode))
            output.write(raw);output.flush();os.fsync(output.fileno())
        os.replace(temporary, path)
    finally:temporary.unlink(missing_ok=True)


def consume_validation_request(session, data, entries, *, adapter=None):
    """Consume one private intent for the next owned prepared session.

    The pending file contains ``value`` (custom preferences), ``index_path``
    (the current completed original export), and the exact fingerprint/check
    fields required by validation_session_configuration. A same-directory
    rename claims it before reading or validating its content. Session files
    may live on another filesystem, so evidence is copied there atomically.
    Even a rejected intent stays claimed and cannot activate a later restart.

    None means no intent exists; ordinary startup may then use its normal
    readiness path. Errors must fail closed at the caller, without retrying
    or replacing the consumed intent. No receipt or preferences are saved.
    """
    session, data = Path(session), Path(data)
    if session.is_symlink() or session.resolve().parent != (data / 'linuxfs/sessions').resolve() or not session.is_dir():
        raise ValueError('Validation must use an owned prepared session.')
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,120}', session.name):raise ValueError('Invalid validation session.')
    pending = data / 'jellyfin/channel-number-validation-pending.json'
    if not pending.exists() and not pending.is_symlink():return None
    run = session / 'run'
    consumed = run / 'opente3-channel-number-validation-consumed.json'
    claim = pending.with_name('channel-number-validation-consumed-' + session.name + '.json')
    if any(path.exists() or path.is_symlink() for path in (claim, consumed)):
        raise ValueError('This validation session already consumed an intent.')
    try:pending.rename(claim)
    except FileNotFoundError:return None  # Another prepared session claimed it.
    owner = claim.lstat()
    if not stat.S_ISREG(owner.st_mode) or owner.st_size > 2 * 1024 * 1024:
        raise ValueError('Invalid validation intent.')
    with claim.open('rb') as source:raw = source.read(2 * 1024 * 1024 + 1)
    if len(raw) > 2 * 1024 * 1024:raise ValueError('Invalid validation intent.')
    run.mkdir(mode=0o700, exist_ok=True)
    _private_validation_evidence(consumed, raw, owner)
    intent = json.loads(raw)
    if not isinstance(intent, dict):raise ValueError('Invalid validation intent.')
    index_path = intent.get('index_path')
    if not isinstance(index_path, str) or not Path(index_path).is_absolute() or Path(index_path).resolve() != current_index(data).resolve():
        raise ValueError('Validation needs the current completed original index.')
    request = {key: intent.get(key) for key in ('version', 'host_tests_passed',
        'adapter_sha256', 'identity_digest', 'native_identity_digest',
        'table_sha256', 'identity_snapshot_before_sha256')}
    request['session_id'] = session.name
    exact = run / 'opente3-channel-number-validation-request.json'
    numbers._atomic(exact, (json.dumps(request, sort_keys=True) + '\n').encode('ascii'))
    result = validation_session_configuration(session, data, entries, intent.get('value'),
        request=exact, adapter=adapter, index=Path(index_path))
    return dict(result, consumed=True)
