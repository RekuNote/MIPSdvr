"""Native banner metadata with real Tcl/SQLite and owned synthetic data only."""
from datetime import datetime,timedelta,timezone
from pathlib import Path
import re,sqlite3,sys,tempfile,unittest,uuid
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
import prepare_native_epg as importer
import native_epg_refresher as refresher

try:
    from tkinter import Tcl
except ImportError:
    Tcl=None


class NativeProgramFields:
    """Recovered native dbobj semantics, with task-owned fields and real Tcl.

    Unlike an unrestricted command mock, clear removes all attributes while
    remove takes one attribute name. This makes metadata loss observable.
    No original binary, extracted schema, native database or device is used.
    """
    def __init__(self):
        self.fields={'Title':'Old title','MovieYear':'1','Path':'owned-original-path',
                     'ServerId':'owned-original-server','Unrelated':'preserve-me'}
        self.calls=[];self.tcl=Tcl();self.tcl.createcommand('dbobj',self.command)
    def command(self,handle,operation,*arguments):
        if handle!='owned-program':raise ValueError('Unexpected object')
        self.calls.append((operation,*arguments))
        if operation=='clear':self.fields.clear();return ''
        if operation=='remove' and len(arguments)==1:
            self.fields.pop(arguments[0],None);return ''
        if operation=='set' and len(arguments)==2:
            self.fields[arguments[0]]=arguments[1];return ''
        if operation=='fsid':return 23
        raise ValueError('Operation outside native contract')
    def run(self,procedures,year):
        values={'program':'owned-program','title':'A real title (1)',
                'episode':'Episode title','overview':'Programme synopsis',
                'isEpisode':0,'year':year}
        for key,value in values.items():self.tcl.call('set',key,value)
        begin=procedures.index('   dbobj $program set Title $title')
        end=procedures.index('   set seriesId {}',begin)
        self.tcl.eval(procedures[begin:end])
    def check_required_title(self):
        if 'Title' not in self.fields:raise ValueError('Missing required attribute 0x30011')


class MovieYears(unittest.TestCase):
    def test_malformed_years_and_booleans_are_unknown_without_coercion(self):
        for value in (None,False,True,-1,0,1,999,10000,'2017',2017.0):
            with self.subTest(value=value):self.assertEqual(importer.movie_year({'ProductionYear':value}),0)
        for value in (1000,1888,1900,2017,9999):
            with self.subTest(value=value):self.assertEqual(importer.movie_year({'ProductionYear':value}),value)

    def test_actual_program_insert_uses_SQL_NULL_for_unknown_year(self):
        sql=re.search(r'pg eval \{(INSERT OR REPLACE INTO program \([^\n]+)\}',importer.PROCEDURES)[1]
        columns=sql.split('(',1)[1].split(')',1)[0]
        with sqlite3.connect(':memory:') as database:
            database.execute('CREATE TABLE program('+columns+')')
            values={'programId':23,'begin':1800000000,'localId':(32766<<48)|23,
                    'title':'A real title (1)','showType':8,'episode':'','isEpisode':0,'seriesId':''}
            for year,expected in ((0,None),(2017,2017),(1888,1888)):
                values['year']=year
                database.execute('DELETE FROM program')
                database.execute(sql,values)
                self.assertEqual(database.execute('SELECT title,movieYear,showType,isEpisode FROM program').fetchone(),
                                 ('A real title (1)',expected,8,0))

    @unittest.skipUnless(Tcl,'Python Tcl interpreter required')
    def test_actual_tcl_unknown_year_preserves_other_native_programme_fields(self):
        model=NativeProgramFields()
        model.run(importer.PROCEDURES,0)
        model.check_required_title()
        self.assertNotIn('MovieYear',model.fields)
        self.assertEqual(model.fields['Title'],'A real title (1)')
        self.assertEqual(model.fields['Description'],'Programme synopsis')
        self.assertEqual(model.fields['Path'],'owned-original-path')
        self.assertEqual(model.fields['ServerId'],'owned-original-server')
        self.assertEqual(model.fields['Unrelated'],'preserve-me')
        self.assertEqual(model.fields['TmsId'],'TS23')
        self.assertIn(('remove','MovieYear'),model.calls)
        self.assertFalse(any(c[0]=='clear' for c in model.calls))

    @unittest.skipUnless(Tcl,'Python Tcl interpreter required')
    def test_unknown_native_year_absence_is_idempotent(self):
        model=NativeProgramFields();model.fields.pop('MovieYear')
        for _ in range(2):model.run(importer.PROCEDURES,0);model.check_required_title()
        self.assertNotIn('MovieYear',model.fields)
        self.assertEqual(model.fields['Title'],'A real title (1)')

    @unittest.skipUnless(Tcl,'Python Tcl interpreter required')
    def test_known_native_year_preserves_other_fields(self):
        model=NativeProgramFields();model.run(importer.PROCEDURES,2017)
        model.check_required_title()
        self.assertEqual(model.fields['MovieYear'],'2017')
        self.assertEqual(model.fields['Path'],'owned-original-path')
        self.assertFalse(any(c[0] in ('remove','clear') for c in model.calls))

    @unittest.skipUnless(Tcl,'Python Tcl interpreter required')
    def test_old_clear_operation_reproduces_required_title_loss(self):
        # The original dbobj clear operation clears the entire object and
        # ignores trailing attribute names; remove deletes only that attribute.
        old=importer.PROCEDURES.replace('dbobj $program remove MovieYear',
                                        'dbobj $program clear MovieYear')
        model=NativeProgramFields();model.run(old,0)
        with self.assertRaisesRegex(ValueError,'0x30011'):model.check_required_title()
        self.assertNotIn('Title',model.fields)

    @unittest.skipUnless(Tcl,'Python Tcl interpreter required')
    def test_actual_preparer_preserves_literal_parentheses_and_movie_identity(self):
        channel=uuid.UUID(int=1).hex;now=datetime.now(timezone.utc)
        programme={'Id':uuid.UUID(int=10).hex,'ChannelId':channel,'Name':'A real title (1)',
                   'IsMovie':True,'ProductionYear':1,'EpisodeTitle':'',
                   'StartDate':(now-timedelta(minutes=10)).isoformat(),
                   'EndDate':(now+timedelta(hours=1)).isoformat()}
        class Source:
            def channels(self,offset=0,limit=100):return {'Items':[{'Id':channel,'Name':'Channel'}],'TotalRecordCount':1}
            def programs(self,*args):return {'Items':[programme],'TotalRecordCount':1}
        entry={'id':channel,'name':'Channel','number':(691,0)}
        with tempfile.TemporaryDirectory() as folder,patch.object(importer,'allocate_numbers',return_value=[entry]),patch.dict(sys.modules,{'video_quality':SimpleNamespace(read=lambda:{},HD=4096)}):
            output=Path(folder)/'owned.tcl';report=importer.prepare(Source(),output)
            self.assertEqual(report['programmes'],1)
            script=output.read_text()
        interpreter=Tcl();interpreter.eval('set programmes {}')
        for line in script.splitlines():
            if line.startswith('lappend programmes '):interpreter.eval(line)
        row=interpreter.splitlist(interpreter.call('lindex',interpreter.call('set','programmes'),0))
        self.assertEqual((row[3],int(row[6]),int(row[8])),('A real title (1)',0,0))


class StartupBudget(unittest.TestCase):
    def script(self,**options):
        start=datetime.now(timezone.utc).replace(microsecond=0)
        channels=[{'Id':'%032x'%n,'Name':'Channel %d'%n,'ChannelNumber':str(n)} for n in (1,2,3)]
        class Source:
            def channels(self,offset=0,limit=200):return {'Items':channels,'TotalRecordCount':3}
            def programs(self,ids,begin,end,offset=0,limit=200):
                rows=[{'Id':'%032x'%(100+int(i,16)),'ChannelId':i,'Name':'Show','StartDate':start.isoformat(),
                       'EndDate':(start+timedelta(hours=1)).isoformat()} for i in ids]
                return {'Items':rows,'TotalRecordCount':len(rows)}
        with tempfile.TemporaryDirectory() as folder:
            output=Path(folder)/'s.tcl';importer.prepare(Source(),output,**options)
            return [line for line in output.read_text().splitlines() if 'importStation 0' in line or 'importDeadline [' in line]

    def test_bounded_import_checks_the_deadline_and_starts_with_visible_channels(self):
        lines=self.script(budget=120,first={3})
        self.assertEqual(lines[0],'set importDeadline [expr {[clock seconds]+120}]')
        self.assertTrue(all(line.startswith('if {[clock seconds]<$importDeadline} {importStation ') for line in lines[1:]))
        self.assertEqual([int(line.split('importStation ')[1].split()[0],16) for line in lines[1:]],[3,1,2])

    def test_background_refresh_is_not_bounded(self):
        self.assertTrue(all(line.startswith('importStation ') for line in self.script()))


class CoverageUpgrade(unittest.TestCase):
    def ends(self,year,local=True):
        origin=1800000000;now=origin+1200;finish=now+86400
        def snapshot(path):
            database=sqlite3.connect(':memory:')
            if path.name=='NpkDb.sqlite':
                database.execute('CREATE TABLE MergedChannel(majorNumber,stationId,minorNumber,channelBits)')
                database.execute('INSERT INTO MergedChannel VALUES(691,72,0,256)')
            else:
                database.execute('CREATE TABLE showing(stationId,startTime,endTime,programId)')
                database.execute('CREATE TABLE program(programId,showType,tmsId,serverId,movieYear)')
                database.execute('INSERT INTO showing VALUES(72,?,?,23)',(origin-60,finish))
                database.execute('INSERT INTO program VALUES(23,8,?,23,?)',(((32766 if local else 12)<<48)|23,year))
            return Path('owned-in-memory-only'),database
        with patch.object(refresher,'snapshot',side_effect=snapshot),patch.object(refresher.shutil,'rmtree'),patch.object(refresher.time,'time',return_value=now):
            return refresher.coverage(Path('not-a-runtime'))[691],origin-60,finish

    def test_invalid_legacy_local_year_caps_future_coverage_for_normal_reimport(self):
        for value in (0,1,999,10000):
            with self.subTest(value=value):
                actual,start,_=self.ends(value);self.assertEqual(actual,start)

    def test_nullable_or_real_year_keeps_good_native_coverage(self):
        for value in (None,1888,2017,9999):
            with self.subTest(value=value):
                actual,_,finish=self.ends(value);self.assertEqual(actual,finish)

    def test_foreign_native_programme_metadata_is_never_rewritten(self):
        actual,_,finish=self.ends(1,local=False);self.assertEqual(actual,finish)


if __name__=='__main__':unittest.main(verbosity=2)
