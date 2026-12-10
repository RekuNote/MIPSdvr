"""Helper adoption after a committed USB update; no host services are run."""
import ast
import contextlib
import io
from pathlib import Path
import subprocess
import tempfile
import unittest

SOURCE=Path(__file__).resolve().parents[1]/'tools/usb_updates.py'


class CompanionRefreshTests(unittest.TestCase):
    def setUp(self):
        self.tree=ast.parse(SOURCE.read_text())
        function=next(row for row in self.tree.body if isinstance(row,ast.FunctionDef) and row.name=='refresh_companions')
        scope={'UNIT_ROOT':Path('/not-used'),'Path':Path,'subprocess':subprocess}
        exec(compile(ast.Module(body=[function],type_ignores=[]),str(SOURCE),'exec'),scope)
        self.refresh=scope['refresh_companions']
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.names=('opentivo-desktop.service','opentivo-local-channels-setup.service','opentivo-torrents-setup.service')

    def units(self,*names):
        for name in names:(self.root/name).write_text('[Service]\n')

    def test_refreshes_all_three_helpers_with_bounded_commands(self):
        self.units(*self.names);calls=[]
        self.refresh(self.root,lambda command,**options:calls.append((command,options)))
        self.assertEqual([command for command,_ in calls],
            [['systemctl',verb,name] for name in self.names for verb in ('enable','restart')])
        self.assertEqual([options for _,options in calls],
            [dict(check=True,timeout=timeout) for _ in self.names for timeout in (15,30)])
        self.assertFalse(any('opentivo-torrents.target' in command for command,_ in calls))

    def test_old_release_missing_units_is_supported(self):
        self.units(self.names[0]);calls=[]
        self.refresh(self.root,lambda command,**_:calls.append(command))
        self.assertEqual(calls,[['systemctl','enable',self.names[0]],['systemctl','restart',self.names[0]]])

    def test_one_helper_failure_does_not_block_the_next(self):
        self.units(*self.names);calls=[]
        def run(command,**_):
            calls.append(command)
            if command==['systemctl','restart',self.names[0]]:
                raise subprocess.CalledProcessError(1,command)
        with contextlib.redirect_stdout(io.StringIO()) as output:self.refresh(self.root,run)
        self.assertIn(['systemctl','restart',self.names[2]],calls)
        self.assertIn('OPENTIVO_COMPANION_START_DEFERRED unit='+self.names[0],output.getvalue())

    def test_helper_adoption_is_in_installer_after_healthy_commit(self):
        installer=next(row for row in self.tree.body if isinstance(row,ast.ClassDef) and row.name=='Installer')
        calls=[row for row in ast.walk(installer) if isinstance(row,ast.Call)]
        refresh=next(row for row in calls if isinstance(row.func,ast.Name) and row.func.id=='refresh_companions')
        healthy=next(row for row in calls if isinstance(row.func,ast.Name) and row.func.id=='wait_healthy')
        complete=next(row for row in calls if isinstance(row.func,ast.Attribute) and row.func.attr=='report'
                      and row.args and isinstance(row.args[0],ast.Constant) and row.args[0].value=='complete')
        self.assertGreater(refresh.lineno,healthy.lineno)
        self.assertGreater(complete.lineno,refresh.lineno)


if __name__=='__main__':unittest.main()
