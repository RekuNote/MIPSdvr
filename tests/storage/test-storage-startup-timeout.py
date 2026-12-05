"""Test production waits with virtual delayed mounts and a tiny owned COW.

No firmware DB, real VHD, mount, recording overlay or live process is touched.
"""
import ast
import contextlib
import errno
import hashlib
import io
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import time
from types import SimpleNamespace
import unittest

TOOLS=Path(__file__).resolve().parents[2]/'runtime/tools'

class Clock:
    now=0
    def monotonic(self):return self.now
    def sleep(self,seconds):self.now+=seconds

def production_wait(ready_after=None,exit_after=None):
    tree=ast.parse((TOOLS/'run_linux_translation_host.py').read_text())
    nodes=[node for node in tree.body if
        isinstance(node,ast.FunctionDef) and node.name=='wait_storage_mount' or
        isinstance(node,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='STORAGE_STARTUP_TIMEOUT' for t in node.targets)]
    clock=Clock();polls=[]
    def poll():polls.append(clock.now);return 9 if exit_after is not None and clock.now>=exit_after else None
    namespace={'time':clock,'os':SimpleNamespace(path=SimpleNamespace(
        ismount=lambda unused:ready_after is not None and clock.now>=ready_after))}
    exec(compile(ast.Module(body=nodes,type_ignores=[]),'production-wait','exec'),namespace)
    return namespace['wait_storage_mount'],clock,SimpleNamespace(poll=poll),polls

class StorageTests(unittest.TestCase):
    def test_ready_after_old_eight_second_deadline_is_accepted(self):
        wait,clock,child,polls=production_wait(ready_after=45)
        wait(child,'fixture mount');self.assertGreaterEqual(clock.now,45);self.assertGreater(len(polls),0)
    def test_cold_count_near_new_bound_can_finish(self):
        wait,clock,child,_=production_wait(ready_after=179)
        wait(child,'fixture mount');self.assertGreaterEqual(clock.now,179)
    def test_missing_mount_still_has_finite_deadline(self):
        wait,clock,child,_=production_wait()
        with self.assertRaises(TimeoutError):wait(child,'fixture mount')
        self.assertGreater(clock.now,180);self.assertLess(clock.now,181)
    def test_failed_storage_child_reports_immediately(self):
        wait,clock,child,_=production_wait(ready_after=90,exit_after=2)
        with self.assertRaises(RuntimeError):wait(child,'fixture mount')
        self.assertLess(clock.now,3)
    def test_existing_overlay_count_still_enforces_size_cap(self):
        tree=ast.parse((TOOLS/'linux_vhd_storage.py').read_text())
        node=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=='CowDisk')
        with tempfile.TemporaryDirectory() as folder:
            source=Path(folder)/'owned-source-fixture';source.write_bytes(b'owned fixture only')
            overlay=Path(folder)/'owned-overlay.sqlite3'
            before=hashlib.sha256(source.read_bytes()).hexdigest()
            with sqlite3.connect(overlay) as db:
                db.execute('CREATE TABLE pages (number INTEGER PRIMARY KEY,data BLOB NOT NULL)')
                db.executemany('INSERT INTO pages VALUES (?,?)',[(0,bytes(4096)),(1,bytes(4096))])
            db.close()
            class FakeVhd:
                def __init__(self,path):self.size=4*4096;self.f=Path(path).open('rb')
                def read(self,offset,length):return bytes(length)
            namespace={'VHD':FakeVhd,'PAGE':4096,'sqlite3':sqlite3,'Path':Path,'json':json,
                       'time':time,'errno':errno}
            exec(compile(ast.Module(body=[node],type_ignores=[]),'production-CowDisk','exec'),namespace)
            output=io.StringIO()
            with contextlib.redirect_stdout(output):disk=namespace['CowDisk'](source,overlay,max_bytes=8192)
            try:
                self.assertEqual(disk.page_count,2)
                self.assertEqual(disk.write(0,b'update existing'),15)
                with self.assertRaises(OSError) as raised:disk.write(8192,b'new page')
                self.assertEqual(raised.exception.errno,errno.ENOSPC)
                self.assertEqual(disk.page_count,2)
                self.assertEqual(disk.database.execute('SELECT COUNT(*) FROM pages').fetchone()[0],2)
                self.assertIn('OPENTE3_STORAGE_COUNTING_PAGES',output.getvalue())
                self.assertIn('OPENTE3_STORAGE_OVERLAY_READY pages=2',output.getvalue())
            finally:disk.close()
            self.assertEqual(before,hashlib.sha256(source.read_bytes()).hexdigest())

if __name__=='__main__':unittest.main()
