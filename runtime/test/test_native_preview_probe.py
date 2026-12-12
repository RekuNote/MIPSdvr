"""Exact current-account cache diagnostics never discover a server or print secrets."""
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import json,os,sqlite3,subprocess,sys,tempfile,time,unittest,uuid
TOOLS=Path(__file__).resolve().parents[1]/'tools';sys.path.insert(0,str(TOOLS))
from jellyfin_library_cache import account_key
import native_preview_probe as probe

class CachedProbe(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory();self.addCleanup(folder.cleanup);self.root=Path(folder.name)
        self.number=0x20000001;self.series=uuid.UUID(int=1).hex
        (self.root/'jellyfin').mkdir();self.config=self.root/'settings.ini'
        self.config.write_text('[jellyfin]\nserver=https://fixture.invalid/base\nuser_id=fixture-user\naccess_token=fixture-token\n')
        (self.root/'jellyfin/watchlist.json').write_text(json.dumps({str(self.number):dict(collectionId=f'tivo:cl.{self.number}')}))
        (self.root/'jellyfin/on-demand-identities.json').write_text(json.dumps({str(self.number):self.series}))
        client=SimpleNamespace(url='https://fixture.invalid/base',user_id='fixture-user',
            authorization='MediaBrowser Client="OpenTiVo fixture", Device="Fixture", Version="20", Token="fixture-token"')
        self.database=self.root/'jellyfin/library-cache'/account_key(client)/'library.sqlite3';self.database.parent.mkdir(parents=True)
        with closing(sqlite3.connect(self.database)) as db:
            db.executescript('CREATE TABLE items(id TEXT,kind TEXT,parent TEXT,body TEXT);CREATE TABLE scans(scope TEXT,complete INTEGER,finished REAL);')
            db.execute('INSERT INTO items VALUES(?,?,?,?)',(self.series,'Series','',json.dumps(dict(Id=self.series,Type='Series',Name='Fixture',CanPlay=False,RecursiveItemCount=685))))
            row=dict(Id=uuid.UUID(int=2).hex,Type='Episode',SeriesId=self.series,MediaSources=[dict(MediaStreams=[dict(Type='Video')])])
            db.execute('INSERT INTO items VALUES(?,?,?,?)',(row['Id'],'Episode',self.series,json.dumps(row)))
            db.execute('INSERT INTO scans VALUES(?,?,?)',('Episode:'+self.series,1,time.time()));db.commit()
        environment=patch.dict(os.environ,OPENTE3_LIBRARY_CACHE=str(self.root/'jellyfin/library-cache'))
        environment.start();self.addCleanup(environment.stop)

    def test_exact_current_account_autolocation_without_network_or_constructor(self):
        with patch('urllib.request.urlopen',side_effect=AssertionError('No provider calls')):
            result=probe.locate(self.root,self.number,self.config)
            self.assertEqual(result['reason'],'located');self.assertEqual(result['database'],self.database)
            facts=probe.report(result['database'],result['series'],result['section'],TOOLS)
        self.assertEqual(facts['verified_complete_count'],(1,-1));self.assertEqual(facts['metadata_recursive_count'],685)

    def test_computed_identity_matches_real_app_authorization_header(self):
        from app_identity import authorization
        with patch('app_identity.version',return_value='fixture'),patch('app_identity.dvr_name',return_value='Fixture'):
            header=authorization('fixture-token',identity='fixture-device')
        actual=SimpleNamespace(url='https://fixture.invalid/base',user_id='fixture-user',authorization=header)
        computed=SimpleNamespace(url=actual.url,user_id=actual.user_id,authorization='Token="fixture-token"')
        self.assertEqual(account_key(computed),account_key(actual))

    def test_missing_media_facts_and_stale_scope_stay_unknown(self):
        with closing(sqlite3.connect(self.database)) as db:
            row=dict(Id=uuid.UUID(int=2).hex,Type='Episode',SeriesId=self.series)
            db.execute("UPDATE items SET body=? WHERE kind='Episode'",(json.dumps(row),));db.commit()
        facts=probe.report(self.database,self.series,'jellyfin',TOOLS)
        self.assertEqual(facts['media_states']['unknown'],1);self.assertEqual(facts['verified_complete_count'],(-1,-1))

    def test_other_or_old_account_caches_cannot_supply_ownership(self):
        self.config.write_text(self.config.read_text().replace('fixture-token','new-account-token'))
        self.assertEqual(probe.locate(self.root,self.number,self.config)['reason'],'current_account_series_not_cached')

    def test_unsaved_or_unconfigured_stamp_cannot_select_cache(self):
        self.assertEqual(probe.locate(self.root,self.number+1,self.config)['reason'],'not_saved')
        record={str(self.number):dict(collectionId=f'tivo:cl.{self.number}',_server='jellyfin.removed')}
        (self.root/'jellyfin/watchlist.json').write_text(json.dumps(record))
        self.assertEqual(probe.locate(self.root,self.number,self.config)['reason'],'saved_owner_not_configured')

    def test_cli_prints_aggregates_only(self):
        result=subprocess.run([sys.executable,str(TOOLS/'native_preview_probe.py'),'--modules',str(TOOLS),'--data',str(self.root),'--native-id',str(self.number),'--config',str(self.config)],capture_output=True,text=True,check=True)
        facts=json.loads(result.stdout);self.assertEqual(facts['verified_complete_count'],[1,-1])
        for private in ('fixture-token','fixture-user','fixture.invalid',self.series,str(self.database),'Fixture'):
            self.assertNotIn(private,result.stdout)

if __name__=='__main__':unittest.main()
