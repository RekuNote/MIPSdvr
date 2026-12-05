"""Exercise the actual startup helper with real private temporary files.

The production launcher is not imported or executed. Its filesystem-only
helper is extracted from its AST; UI/auth call-site placement is audited.
"""
import argparse
import ast
import itertools
from pathlib import Path
import tempfile


def file_snapshot(folder, excluded):
    return {p.relative_to(folder).as_posix(): p.read_bytes()
            for p in folder.rglob('*') if p.is_file() and p != excluded}


def audit_callsite(tree):
    build = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'build_command')
    calls = [n for n in ast.walk(build) if isinstance(n, ast.Call) and
             isinstance(n.func, ast.Name) and n.func.id == 'prepare_native_live_buffer']
    assert len(calls) == 1, 'Expected exactly one startup selection call'
    call = calls[0]
    parents = {child: parent for parent in ast.walk(build) for child in ast.iter_child_nodes(parent)}
    statement = parents[call]
    assert isinstance(statement, ast.Expr)
    ui = parents[statement]
    assert isinstance(ui, ast.If) and isinstance(ui.test, ast.Name) and ui.test.id == 'ui_session'
    assert statement in ui.body, 'Selection must execute only in the true UI branch'
    at = ui.body.index(statement)
    auth = ui.body[at - 1]
    assert isinstance(auth, ast.If), 'Authorization gate must precede selection'
    assert "os.environ.get('OPENTE3_JELLYFIN_LIVE_TV_VERIFIED') == '1'" == ast.unparse(auth.test)
    touches = [n for n in ast.walk(auth) if isinstance(n, ast.Call) and
               isinstance(n.func, ast.Attribute) and n.func.attr == 'touch' and
               'opente3-jellyfin-live-tv-authorized' in ast.unparse(n.func.value)]
    assert len(touches) == 1 and touches[0].lineno < call.lineno
    assert [ast.unparse(a) for a in call.args] == ['session', 'data_root()']
    print('PASS startup call is UI-only, immediately after verified authorization; unauthorized paths still clear stale markers')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('source', type=Path)
    args = parser.parse_args()
    tree = ast.parse(args.source.read_text())
    node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'prepare_native_live_buffer')
    namespace = {}
    exec(compile(ast.fix_missing_locations(ast.Module(body=[node], type_ignores=[])),
                 str(args.source), 'exec'), namespace)
    prepare = namespace['prepare_native_live_buffer']
    audit_callsite(tree)
    with tempfile.TemporaryDirectory(prefix='opente3-native-live-startup-') as name:
        root = Path(name)
        count = 0
        for native, authorized, fallback, stale in itertools.product((False, True), repeat=4):
            case = root / str(count)
            data, session = case / 'data', case / 'session'
            (session / 'run/opente3-channel-visibility').mkdir(parents=True)
            (data / 'linuxfs/runtime/db').mkdir(parents=True)
            (data / 'jellyfin').mkdir()
            marker = session / 'run/opente3-native-live-experiment'
            (session / 'run/opente3-channel-visibility/50').write_bytes(b'0\n')
            (data / 'linuxfs/runtime/db/UclDb.sqlite').write_bytes(b'private native channel choices\0')
            (data / 'jellyfin/live-current-inventory.json').write_bytes(b'{"personal":true}\n')
            if native: (data / 'native-tuners').write_bytes(b'DVR remains on\n')
            if authorized: (session / 'run/opente3-jellyfin-live-tv-authorized').touch()
            if fallback: (data / 'native-live-ip-fallback').write_bytes(b'user fallback selection\n')
            if stale: marker.write_bytes(b'stale marker\n')
            before = file_snapshot(case, marker)
            expected = native and authorized and not fallback
            assert prepare(session, data) is expected
            assert marker.is_file() is expected
            assert file_snapshot(case, marker) == before, 'Selection modified unrelated preferences or flags'
            assert prepare(session, data) is expected, 'Repeated preparation must be idempotent'
            assert file_snapshot(case, marker) == before
            count += 1
        assert count == 16
        print('PASS all 16 native/auth/fallback/stale combinations and idempotence with real files; personal channel bytes unchanged')

        case = root / 'transitions'
        data, first, second = case / 'data', case / 'first', case / 'second'
        data.mkdir(parents=True)
        for session in (first, second): (session / 'run').mkdir(parents=True)
        (data / 'native-tuners').touch()
        (first / 'run/opente3-jellyfin-live-tv-authorized').touch()
        first_marker = first / 'run/opente3-native-live-experiment'
        second_marker = second / 'run/opente3-native-live-experiment'
        assert prepare(first, data) and first_marker.is_file()
        (data / 'native-live-ip-fallback').touch()
        assert not prepare(first, data) and not first_marker.exists()
        (data / 'native-live-ip-fallback').unlink()
        assert prepare(first, data) and first_marker.is_file()
        second_marker.touch()
        assert not prepare(second, data) and not second_marker.exists() and first_marker.is_file()
        (second / 'run/opente3-jellyfin-live-tv-authorized').touch()
        assert prepare(second, data) and second_marker.is_file() and first_marker.is_file()
        (data / 'native-tuners').unlink()
        assert not prepare(second, data) and not second_marker.exists()
        assert first_marker.is_file(), 'Preparation must never mutate another session'
        print('PASS fallback enable/disable, stale new-session clearing, reauthorization, DVR-off and session isolation')

        # Directory names are not authorization or selection flag files.
        (data / 'native-tuners').mkdir()
        assert not prepare(second, data) and not second_marker.exists()
        (data / 'native-tuners').rmdir()
        (data / 'native-tuners').touch()
        (second / 'run/opente3-jellyfin-live-tv-authorized').unlink()
        (second / 'run/opente3-jellyfin-live-tv-authorized').mkdir()
        assert not prepare(second, data) and not second_marker.exists()
        print('PASS only actual native/auth flag files authorize the live buffer')


if __name__ == '__main__':
    main()
