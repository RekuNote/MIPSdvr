"""Check the public installer's password guard without any device or disk I/O."""
import ast
from pathlib import Path
from types import SimpleNamespace


class BoundaryReached(Exception):
    pass


source = Path(__file__).resolve().parents[1] / 'media-creation-tool/installer/live/install_system.py'
tree = ast.parse(source.read_text())
install = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == 'install')
for value in ('', 'a\nb', 'a\rb', 'a:b', 'valid-test-value'):
    events = []

    def boundary():
        events.append('root-check')
        raise BoundaryReached()

    namespace = {'os': SimpleNamespace(environ={'MIPSDVR_INSTALL_PASSWORD': value}, geteuid=boundary),
                 'DEFAULT_INSTALL_PASSWORD': 'alpine'}
    exec(compile(ast.Module(body=[install], type_ignores=[]), str(source), 'exec'), namespace)
    try:
        namespace['install'](None, None, '', '', '', lambda *args: events.append('progress'))
    except BoundaryReached:
        assert value in ('', 'valid-test-value')
        assert events == ['root-check']
    except RuntimeError as error:
        assert value != 'valid-test-value'
        assert 'MIPSDVR_INSTALL_PASSWORD' in str(error)
        assert events == [], 'Invalid password reached an installation operation'
    else:
        raise AssertionError('Unexpected installer return')

print('PASS public installer uses the documented default account password and rejects invalid overrides before disk operations')
