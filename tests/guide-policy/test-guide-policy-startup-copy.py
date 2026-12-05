"""Exercise the actual startup copy loop with aged, isolated cached policies."""
import ast
import copy
import os
from pathlib import Path
import shutil
import tempfile
import time
import unittest
from unittest.mock import patch

SOURCE=Path(__file__).resolve().parents[2]/'runtime/tools/linux_translation.py'

def policy_loop(tree):
    values=[n for n in ast.walk(tree) if isinstance(n,ast.For) and any(
        isinstance(value,ast.Constant) and value.value=='local-guide-policy.bin' for value in ast.walk(n.iter))]
    if len(values)!=1:raise AssertionError('Expected one actual startup policy-copy loop')
    return values[0]

class StartupCopyTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.session=self.root/'session';(self.session/'etc').mkdir(parents=True)
        (self.root/'jellyfin').mkdir()
        self.names=('import-channels.tcl','jellyfin-channel-map.tsv','local-guide-policy.bin',
                    'virtual-channel-setup.tcl','reconcile-channels.tcl')
        self.now=time.time()
        for name in self.names:
            path=self.root/'jellyfin'/name;path.write_bytes(('fixture '+name).encode())
            old=self.now-1800;os.utime(path,(old,old))
    def tearDown(self):self.temp.cleanup()
    def execute_loop(self,first_run=False):
        tree=ast.parse(SOURCE.read_text());node=policy_loop(tree)
        module=ast.fix_missing_locations(ast.Module(body=[node],type_ignores=[]))
        with patch.dict(os.environ,{'OPENTE3_FIRST_RUN_NATIVE':'1' if first_run else '0'}):
            exec(compile(module,str(SOURCE),'exec'),{'os':os,'shutil':shutil,
                'data_root':lambda:self.root,'session':self.session})
    def test_stale_policy_retains_real_age_and_cannot_gain_twenty_minutes(self):
        self.execute_loop()
        source=self.root/'jellyfin/local-guide-policy.bin'
        target=self.session/'etc/opente3-local-guide-policy.bin'
        self.assertEqual(source.read_bytes(),target.read_bytes())
        self.assertAlmostEqual(source.stat().st_mtime,target.stat().st_mtime,places=5)
        self.assertGreater(time.time()-target.stat().st_mtime,1200)
    def test_fresh_checked_policy_remains_fresh_with_same_timestamp(self):
        source=self.root/'jellyfin/local-guide-policy.bin';os.utime(source,(self.now,self.now))
        self.execute_loop();target=self.session/'etc/opente3-local-guide-policy.bin'
        self.assertAlmostEqual(source.stat().st_mtime,target.stat().st_mtime,places=5)
        self.assertLess(time.time()-target.stat().st_mtime,1200)
    def test_other_startup_files_keep_existing_copyfile_behavior(self):
        self.execute_loop()
        for name in self.names:
            target=self.session/('etc/opente3-'+name)
            self.assertEqual(target.read_bytes(),(self.root/'jellyfin'/name).read_bytes())
            if name!='local-guide-policy.bin':self.assertLess(time.time()-target.stat().st_mtime,10)
    def test_native_first_run_still_skips_installed_lineup_copy(self):
        self.execute_loop(first_run=True)
        self.assertEqual(list((self.session/'etc').iterdir()),[])

if __name__=='__main__':unittest.main()
