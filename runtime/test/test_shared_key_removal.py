"""Updates remove the SSH key that releases up to 53 authorized everywhere (Release54)."""
import hashlib
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('deploy54',ROOT/'packaging/debian/deploy.py')
deploy=importlib.util.module_from_spec(spec);spec.loader.exec_module(deploy)


class SharedKeyTest(unittest.TestCase):
    def run_case(self,text,keep=False):
        with tempfile.TemporaryDirectory() as folder:
            home=Path(folder);(home/'.ssh').mkdir();path=home/'.ssh/authorized_keys';path.write_text(text)
            marker=home/'keep';keep and marker.touch()
            with patch.object(deploy,'SHARED_KEY_SHA256',hashlib.sha256(b'AAAAshared').hexdigest()),patch.object(deploy,'KEEP_SHARED_KEY',marker):
                return deploy.remove_shared_key(home),path.read_text()

    def test_only_the_shared_key_is_removed(self):
        own='ssh-ed25519 AAAAowner me@pc\n';shared='ssh-ed25519 AAAAshared project\n'
        self.assertEqual(self.run_case(own+shared+'# note\n'),(True,own+'# note\n'))
        self.assertEqual(self.run_case('from="10.0.0.1" '+shared+own),(True,own))
        self.assertEqual(self.run_case(own),(False,own))
        self.assertEqual(self.run_case(own+shared,keep=True),(False,own+shared))

    def test_missing_file_and_no_new_key(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertFalse(deploy.remove_shared_key(Path(folder)));self.assertFalse((Path(folder)/'.ssh').exists())
        self.assertNotIn('opente3-client',(ROOT/'packaging/debian/deploy.py').read_text())


if __name__=='__main__':unittest.main()
