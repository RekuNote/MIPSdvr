"""Saved notifications require explicit complete rows in native private copies."""
import hashlib
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock,patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import desktop_api
from multiroom import Recordings


class RecordingStatus(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory();self.addCleanup(folder.cleanup);self.data=Path(folder.name)
        self.native=Recordings(self.data,self.data,'a'*32)
        self.database=self.data/self.native.DATABASE;self.database.parent.mkdir(parents=True)
        with sqlite3.connect(self.database) as db:
            db.execute('CREATE TABLE recording(recordingId,mfsRecordingLiteId,startTime,recordedDuration,npkChannelDefinition,state,trioId)')
            db.executemany('INSERT INTO recording VALUES(?,?,?,?,?,?,?)',[
                (11,101,1000,60,b'',3,1001),(12,102,1000,60,b'',4,1002),(13,103,1000,60,b'',5,1003),
                (14,0,1000,60,b'',4,1004),(15,105,1000,0,b'',4,1005)])
        metadata=self.data/self.native.DETAILS;metadata.parent.mkdir(parents=True)
        metadata.write_text(json.dumps({'1002':{'title':'Saved\nFilm','token':'private-must-not-leak'},'1003':{'title':'Deleted'}}))
        self.activity=Mock();self.activity.status.return_value={'recording_available':True,
            'recordings':[{'id':'tivo:rc.11','title':'Active title','active':True}]}
        self.service=SimpleNamespace(data=self.data,activity=self.activity,rooms=SimpleNamespace(recordings=self.native))

    def status(self):return desktop_api.Service.recording_status(self.service)

    def test_only_native_complete_rows_and_actual_active_records_are_reported(self):
        before=hashlib.sha256(self.database.read_bytes()).digest()
        with (patch.object(self.native,'locate',side_effect=AssertionError('No MFS lookup')),
              patch.object(self.native,'volume',side_effect=AssertionError('No recording scan'))):
            value=self.status()
        self.assertEqual(value,{'available':True,'items':[
            {'id':'tivo:rc.12','title':'Saved Film','state':'saved'},
            {'id':'tivo:rc.11','title':'Active title','state':'recording'}]})
        self.assertEqual(hashlib.sha256(self.database.read_bytes()).digest(),before)
        self.assertNotIn('private-must-not-leak',json.dumps(value))

    def test_disappearance_is_not_saved_then_explicit_completion_is_saved(self):
        self.assertEqual(self.status()['items'][-1]['state'],'recording')
        self.activity.status.return_value['recordings']=[]
        self.assertNotIn('tivo:rc.11',[row['id'] for row in self.status()['items']])
        with sqlite3.connect(self.database) as db:db.execute('UPDATE recording SET state=4 WHERE recordingId=11')
        states={row['id']:row['state'] for row in self.status()['items']}
        self.assertEqual(states['tivo:rc.11'],'saved')

    def test_unavailable_or_missing_database_never_becomes_an_empty_success(self):
        self.activity.status.return_value['recording_available']=False
        self.assertEqual(self.status(),{'available':False,'items':[]})
        self.activity.status.return_value['recording_available']=True;self.database.unlink()
        self.assertEqual(self.status(),{'available':False,'items':[]})

    def test_active_sample_wins_until_native_activity_observes_completion(self):
        with sqlite3.connect(self.database) as db:db.execute('UPDATE recording SET state=4 WHERE recordingId=11')
        self.assertEqual(next(row for row in self.status()['items'] if row['id']=='tivo:rc.11')['state'],'recording')

    def test_corrupt_database_and_malformed_activity_fail_closed(self):
        self.activity.status.return_value['recordings']=[{'id':'invalid','active':True}]
        self.assertEqual(self.status(),{'available':False,'items':[]})

    def test_optional_image_failure_keeps_native_states_available(self):
        self.service.recording_art=Mock()
        self.service.recording_art.decorate.side_effect=ValueError('Optional cover unavailable')
        value=self.status()
        self.assertTrue(value['available'])
        self.assertEqual({row['id']:row['state'] for row in value['items']},
                         {'tivo:rc.12':'saved','tivo:rc.11':'recording'})
        self.assertFalse(any('art_url' in row or 'screenshot_url' in row for row in value['items']))
        self.activity.status.return_value['recordings']=[];self.database.write_bytes(b'not sqlite')
        self.assertEqual(self.status(),{'available':False,'items':[]})


if __name__=='__main__':unittest.main()
