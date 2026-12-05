"""Private candidate tests; no services, accounts or network connections."""
import importlib.util
import io
import json
import queue
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

HERE = Path(__file__).resolve().parent
TOOLS = HERE.parent/'tools'
sys.path.insert(0, str(TOOLS))
from tuner_failure_diagnostics import FailureStats, summarize
import tuner_feeder


def owned_fixture_stream(marker=None):
    """The real production launcher and reader; only the child is a fixture."""
    import jellyfin_media
    from media_process import owned_command
    stream=jellyfin_media.LiveStream.__new__(jellyfin_media.LiveStream)
    stream.client=SimpleNamespace();stream.source=None;stream.manifest_server=None
    stream.first_read=True;stream.opening_timeout=2;stream.warning_counts={}
    program=('import os,sys,time;from pathlib import Path;'
             'Path(sys.argv[1]).write_text(str(os.getpid())) if sys.argv[1] else None;'
             'packet=bytes([71,0,0,16])+bytes(184)\n'
             'while True:\n sys.stdout.buffer.write(packet*64);sys.stdout.buffer.flush();time.sleep(.02)\n')
    stream.process=subprocess.Popen(owned_command([sys.executable,'-c',program,str(marker or '')]),
                                    stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
    return stream


def production_error():
    namespace = {'HTTPError': HTTPError}
    exec(compile('def get():\n try:\n  raise HTTPError("https://secret.invalid/?token=TOPSECRET", 404, "TOPSECRET", None, None)\n except HTTPError as error:\n  raise ValueError("TOPSECRET") from error\n', 'jellyfin_catalog.py', 'exec'), namespace)
    try:
        namespace['get']()
    except ValueError as error:
        return error


class Diagnostics(unittest.TestCase):
    def test_real_cause_http_status_and_origin_without_secret(self):
        result = summarize(production_error())
        self.assertEqual(result['exceptions'], [{'type': 'ValueError'}, {'type': 'HTTPError', 'http_status': 404}])
        self.assertIn({'file': 'jellyfin_catalog.py', 'function': 'get', 'line': 5}, result['traceback'])
        self.assertNotIn('TOPSECRET', json.dumps(result))
        self.assertNotIn('https', json.dumps(result))

    def test_rate_limit_records_every_failure(self):
        stats = FailureStats()
        self.assertIsNotNone(stats.record(production_error(), now=10))
        for n in range(100):
            self.assertIsNone(stats.record(production_error(), now=10+n/100))
        self.assertEqual(stats.snapshot()['count'], 101)
        self.assertEqual(stats.snapshot()['suppressed'], 100)
        self.assertIsNotNone(stats.record(production_error(), now=40))
        self.assertEqual(stats.snapshot()['last']['exceptions'][-1]['http_status'], 404)

    def test_deep_cyclic_context_and_frame_bounds(self):
        errors = [ValueError('TOPSECRET') for _ in range(100)]
        for a, b in zip(errors, errors[1:] + errors[:1]):
            a.__cause__ = b
        result = summarize(errors[0])
        self.assertEqual(len(result['exceptions']), 4)
        self.assertLessEqual(len(result['traceback']), 8)

    def test_real_tuner_attach_closes_failed_connection_and_publishes_status(self):
        spec = importlib.util.spec_from_file_location('candidate_tuner', TOOLS/'tuner_feeder.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        tuner = module.Tuner(2, object(), 'unused')
        class Connection:
            closed = False
            def close(self): self.closed = True
        connection = Connection()
        output = io.StringIO()
        with patch.object(module, 'tuned', return_value='a'*32), patch.object(tuner, 'start', side_effect=production_error()), patch('sys.stdout', output):
            tuner.attach(connection)
        self.assertTrue(connection.closed)
        self.assertFalse(tuner.clients)
        self.assertEqual(tuner.snapshot()['failures']['count'], 1)
        self.assertIn('http_status', output.getvalue())
        self.assertNotIn('TOPSECRET', output.getvalue())


class FeederReads(unittest.TestCase):
    def tuner(self):return tuner_feeder.Tuner(0,object(),'unused')

    def connect(self,tuner):
        output=queue.Queue(maxsize=4)
        class Connection:
            def __init__(self):self.shutdowns=0;self.closed=False;self.sent=[]
            def shutdown(self,how):self.shutdowns+=1
            def close(self):self.closed=True
            def sendall(self,value):self.sent.append(value)
        connection=Connection();tuner.clients.add(output);tuner.connections[output]=connection
        return output,connection

    def stream(self,tuner,read):
        owner=self
        class Stream:
            closed=0
            def read(self):return read()
            def close(self):
                owner.assertTrue(tuner.lock.acquire(False),'Blocking close held the tuner lock')
                tuner.lock.release();self.closed+=1
        value=Stream();tuner.stream=value;return value

    def test_large_bounded_reads_preserve_queue_budget_and_complete_byte_order(self):
        tuner=self.tuner();chunks=iter([bytes(range(256))*256,b'']);seen=[]
        stream=self.stream(tuner,lambda:next(chunks));output,connection=self.connect(tuner)
        original=tuner.broadcast
        def broadcast(chunk):seen.append(chunk);original(chunk)
        # A real8MiB queue accommodates the six bounded pieces.
        output.maxsize=(tuner_feeder.CLIENT_BYTES+tuner_feeder.CHUNK-1)//tuner_feeder.CHUNK
        with patch.object(tuner,'broadcast',side_effect=broadcast),patch('sys.stdout',io.StringIO()):tuner.pump(stream)
        self.assertTrue(all(len(chunk)<=tuner_feeder.CHUNK for chunk in seen))
        self.assertEqual(b''.join(seen),bytes(range(256))*256)
        self.assertEqual(tuner.bytes_received,65536);self.assertEqual(stream.closed,1)
        self.assertIsNone(tuner.stream);self.assertEqual(connection.shutdowns,1)
        self.assertIsNone(output.get_nowait());self.assertFalse(tuner.clients)

    def test_reader_exception_is_redacted_and_retires_only_current_clients(self):
        tuner=self.tuner();output,connection=self.connect(tuner)
        def failed():raise ValueError('TOPSECRET https://private.invalid/?token=TOPSECRET')
        stream=self.stream(tuner,failed);log=io.StringIO()
        with patch('sys.stdout',log):tuner.pump(stream)
        self.assertEqual(stream.closed,1);self.assertEqual(connection.shutdowns,1)
        self.assertEqual(tuner.failures.snapshot()['last']['exceptions'][0]['type'],'ValueError')
        self.assertNotIn('TOPSECRET',log.getvalue());self.assertIsNone(output.get_nowait())

    def test_old_reader_after_retune_cannot_broadcast_or_close_replacement(self):
        for closed_process in (False,True):
            with self.subTest(closed_process=closed_process):
                tuner=self.tuner();reading=threading.Event();release=threading.Event()
                def delayed():
                    reading.set();release.wait(2)
                    if closed_process:raise AttributeError('Old stream process is nowNone')
                    return b'OLD GENERATION'
                old=self.stream(tuner,delayed);old_output,old_connection=self.connect(tuner)
                thread=threading.Thread(target=tuner.pump,args=(old,));thread.start()
                self.assertTrue(reading.wait(1))
                with patch('sys.stdout',io.StringIO()):tuner.stop(retune=True)
                replacement=self.stream(tuner,lambda:b'');new_output,new_connection=self.connect(tuner)
                release.set();thread.join(timeout=2);self.assertFalse(thread.is_alive())
                self.assertIs(tuner.stream,replacement);self.assertEqual(replacement.closed,0)
                self.assertEqual(old.closed,1);self.assertEqual(tuner.bytes_received,0)
                self.assertEqual(old_connection.shutdowns,1);self.assertEqual(new_connection.shutdowns,0)
                self.assertTrue(new_output.empty());self.assertEqual(tuner.failures.count,0)
                tuner.stop()

    def test_attach_retune_closes_old_stream_and_client_without_holding_lock(self):
        tuner=self.tuner();tuner.identity='a'*32;old_output,old_connection=self.connect(tuner)
        old=self.stream(tuner,lambda:b'');started=threading.Event();replacement=[]
        # Reuse only the connection fixture, not its manually attached queue.
        temporary,new_connection=self.connect(tuner);tuner.clients.remove(temporary);tuner.connections.pop(temporary)
        def start():
            replacement.append(self.stream(tuner,lambda:b''));tuner.identity='b'*32;started.set()
        thread=threading.Thread(target=tuner.attach,args=(new_connection,))
        with patch.object(tuner_feeder,'tuned',return_value='b'*32),patch.object(tuner,'start',side_effect=start),patch('sys.stdout',io.StringIO()):
            thread.start();self.assertTrue(started.wait(1));tuner.stop();thread.join(timeout=2)
        self.assertFalse(thread.is_alive());self.assertTrue(new_connection.closed)
        self.assertEqual(old.closed,1);self.assertEqual(replacement[0].closed,1)
        self.assertEqual(old_connection.shutdowns,1);self.assertEqual(tuner.retunes,1)
        self.assertFalse(tuner.clients);self.assertIsNone(old_output.get_nowait())

    def test_reap_closes_retuned_stream_outside_lock_and_disconnects_clients(self):
        tuner=self.tuner();tuner.identity='a'*32;output,connection=self.connect(tuner)
        stream=self.stream(tuner,lambda:b'')
        with patch.object(tuner_feeder,'tuned',return_value='b'*32),patch('sys.stdout',io.StringIO()):tuner.reap()
        self.assertEqual(stream.closed,1);self.assertEqual(connection.shutdowns,1)
        self.assertEqual(tuner.retunes,1);self.assertIsNone(tuner.stream)
        self.assertIsNone(output.get_nowait());self.assertFalse(tuner.clients)

    @unittest.skipUnless(sys.platform=='linux','Real LiveStream pipe deadlines run on Linux')
    def test_real_opening_timeout_kills_owned_ffmpeg_and_releases_clients(self):
        import jellyfin_media
        tuner=self.tuner();output,connection=self.connect(tuner)
        process=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)'],
                                 stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        self.addCleanup(lambda:process.kill() if process.poll() is None else None)
        stream=jellyfin_media.LiveStream.__new__(jellyfin_media.LiveStream)
        stream.client=SimpleNamespace();stream.source=None;stream.process=process;stream.manifest_server=None
        stream.first_read=True;stream.opening_timeout=.15;stream.warning_counts={}
        tuner.stream=stream;started=time.monotonic()
        with patch('sys.stdout',io.StringIO()):tuner.pump(stream)
        self.assertLess(time.monotonic()-started,2);self.assertIsNotNone(process.poll())
        self.assertIsNone(stream.process);self.assertIsNone(tuner.stream)
        self.assertTrue(stream.read_timed_out);self.assertEqual(connection.shutdowns,1)
        self.assertEqual(tuner.failures.snapshot()['last']['exceptions'][0]['type'],'TimeoutError')
        self.assertIsNone(output.get_nowait())

    @unittest.skipUnless(sys.platform=='linux','Real LiveStream pipe deadlines run on Linux')
    def test_real_postopening_timeout_uses_existing_read_deadline(self):
        import jellyfin_media
        tuner=self.tuner();output,connection=self.connect(tuner)
        process=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)'],
                                 stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        self.addCleanup(lambda:process.kill() if process.poll() is None else None)
        stream=jellyfin_media.LiveStream.__new__(jellyfin_media.LiveStream)
        stream.client=SimpleNamespace();stream.source=None;stream.process=process;stream.manifest_server=None
        stream.first_read=False;stream.warning_counts={};tuner.stream=stream
        clock=iter((0,26))
        with patch.object(jellyfin_media,'time',SimpleNamespace(monotonic=lambda:next(clock))),patch('sys.stdout',io.StringIO()):
            tuner.pump(stream)
        self.assertIsNotNone(process.poll());self.assertTrue(stream.read_timed_out)
        self.assertEqual(connection.shutdowns,1);self.assertIsNone(output.get_nowait())


@unittest.skipUnless(sys.platform=='linux','Production PDEATHSIG semantics require Linux')
class SharedStreamOwner(unittest.TestCase):
    def wait(self,predicate,seconds=4):
        deadline=time.monotonic()+seconds
        while time.monotonic()<deadline:
            if predicate():return
            time.sleep(.01)
        self.fail('Owned fixture did not reach expected state')

    def test_first_attach_thread_can_exit_while_two_clients_keep_real_child_alive(self):
        tuner=tuner_feeder.Tuner(0,object(),'unused');self.addCleanup(tuner.shutdown)
        streams=[];creator=[];clients=[];threads=[]
        class Connection:
            def __init__(self):self.leave=threading.Event();self.closed=False
            def sendall(self,value):
                if self.leave.is_set():raise OSError('Fixture client departed')
            def shutdown(self,how):self.leave.set()
            def close(self):self.closed=True
        def construct(identity,source,*,ticket=None):
            creator.append(threading.get_ident());stream=owned_fixture_stream();streams.append(stream)
            return stream,source
        with patch.object(tuner_feeder,'tuned',return_value='a'*32),patch.object(tuner,'_open_stream',side_effect=construct),patch('sys.stdout',io.StringIO()):
            for _ in range(3):
                client=Connection();clients.append(client);thread=threading.Thread(target=tuner.attach,args=(client,));threads.append(thread);thread.start()
            self.wait(lambda:tuner.snapshot()['clients']==3 and tuner.bytes_received>0)
            process=streams[0].process
            self.assertEqual(creator,[tuner.owner_worker.ident]);self.assertNotIn(creator[0],[thread.ident for thread in threads])
            clients[0].leave.set();threads[0].join(timeout=2);self.assertFalse(threads[0].is_alive())
            time.sleep(.15)
            self.assertIsNone(process.poll());self.assertEqual(tuner.snapshot()['clients'],2)
            self.assertEqual(tuner.failures.count,0);self.assertEqual(len(streams),1)
            tuner.stop();self.assertIsNotNone(process.poll());self.assertIsNone(streams[0].process)
            for thread in threads:thread.join(timeout=2);self.assertFalse(thread.is_alive())
            self.assertTrue(all(client.closed for client in clients))

    def test_stale_construction_is_reaped_before_latest_ticket_without_publishing_source(self):
        source=object();tuner=tuner_feeder.Tuner(0,source,'unused');self.addCleanup(tuner.shutdown)
        constructing=threading.Event();release=threading.Event();reads=threading.Event();created=[]
        owner=self
        class Stream:
            def __init__(self):self.closed=0;self.stop=threading.Event()
            def read(self):reads.set();self.stop.wait(3);return b''
            def _kill(self):self.stop.set()
            def close(self):
                owner.assertTrue(tuner.lock.acquire(False));tuner.lock.release();self.closed+=1
        wrong_source=object()
        def construct(identity,current_source,*,ticket=None):
            stream=Stream();created.append(stream)
            if identity=='a'*32:constructing.set();release.wait(3);return stream,wrong_source
            return stream,current_source
        with patch.object(tuner,'_open_stream',side_effect=construct),patch('sys.stdout',io.StringIO()):
            with patch.object(tuner_feeder,'tuned',return_value='a'*32),tuner.lock:tuner.start();old=tuner.owner
            self.assertTrue(constructing.wait(1))
            with patch.object(tuner_feeder,'tuned',return_value='b'*32):tuner.reap()
            with patch.object(tuner_feeder,'tuned',return_value='b'*32),tuner.lock:tuner.start();latest=tuner.owner
            release.set();self.assertTrue(latest.ready.wait(2));self.assertTrue(reads.wait(1))
            self.assertTrue(old.done.is_set());self.assertEqual(created[0].closed,1)
            self.assertIs(tuner.stream,created[1]);self.assertIs(tuner.source,source)
            self.assertEqual(created[1].closed,0);self.assertEqual(tuner.failures.count,0)
            tuner.stop();self.assertEqual(created[1].closed,1)

    def test_whole_feeder_parent_death_still_kills_exact_owned_child(self):
        with tempfile.TemporaryDirectory() as raw:
            marker=Path(raw)/'child-pid'
            program=('import sys,time;sys.path[:0]=sys.argv[1:3];'
                     'from test_tuner_failure_diagnostics import owned_fixture_stream;'
                     'from tuner_feeder import Tuner;import tuner_feeder;'
                     'tuner_feeder.tuned=lambda index:"a"*32;'
                     't=Tuner(0,object(),"unused");'
                     't._open_stream=lambda identity,source,**kwargs:(owned_fixture_stream(sys.argv[3]),source)\n'
                     'with t.lock:t.start()\n'
                     'time.sleep(60)\n')
            parent=subprocess.Popen([sys.executable,'-c',program,str(TOOLS),str(HERE),str(marker)],
                                    stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            try:
                self.wait(marker.exists);child=int(marker.read_text());parent.kill();parent.wait(timeout=3)
                def gone():
                    try:state=(Path('/proc')/str(child)/'stat').read_text().rsplit(')',1)[1].split()[0]
                    except FileNotFoundError:return True
                    return state in ('Z','X')
                self.wait(gone)
            finally:
                if parent.poll() is None:parent.kill()
                parent.wait(timeout=3)


if __name__ == '__main__':
    unittest.main()
