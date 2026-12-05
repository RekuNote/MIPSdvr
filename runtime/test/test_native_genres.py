"""Execute authored original-Tcl bootstrap against SQLite and a transactional MFS fixture."""
from copy import deepcopy
from datetime import datetime,timedelta,timezone
from pathlib import Path
import ast
import os
import re
import json
import sqlite3
import subprocess
import sys
import tempfile
import tkinter
import unittest
import uuid
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools'))
from native_genres import GENRES,TCL,programme_labels,owned_category_ids,bootstrap_script
ROOT=Path(__file__).resolve().parents[1]


class Guest:
    def __init__(self,folder):
        self.folder=Path(folder);self.tcl=tkinter.Tcl();self.nodes={};self.paths={};self.next_id=1200
        self.mutations=[];self.sql=[];self.output=[]
        self.sqlite=sqlite3.connect(':memory:',isolation_level=None)
        self.sqlite.executescript('''
CREATE TABLE categorySystemObject(objectId INTEGER PRIMARY KEY,objectVersion INTEGER,categorySystemTitle TEXT,isRoot INTEGER);
CREATE TABLE categorySystemLabel(objectIdPositionIndex INTEGER PRIMARY KEY,objectId INTEGER,position INTEGER,categoryLabelIndex INTEGER,subcategoryObjectId INTEGER,serverId INTEGER,categoryLabel TEXT);
CREATE TABLE recordingFilter(recordingFilterId INTEGER PRIMARY KEY,active INTEGER);
CREATE TABLE genre(programGenreId INTEGER PRIMARY KEY,programId INTEGER,genreId INTEGER,position INTEGER);
CREATE TABLE seriesGenre(seriesGenreId INTEGER PRIMARY KEY,serverId INTEGER,genreId INTEGER,position INTEGER);
INSERT INTO recordingFilter VALUES(99,0);
''')
        self.tcl.eval('rename puts fixtureOriginalPuts')
        self.tcl.createcommand('pg',self.pg);self.tcl.createcommand('db',self.db)
        self.tcl.createcommand('dbobj',self.dbobj);self.tcl.createcommand('puts',self.puts)
        self.tcl.createcommand('fixtureBegin',self.begin);self.tcl.createcommand('fixtureRollback',self.rollback)
        self.tcl.createcommand('fixtureCommit',self.commit)
        self.tcl.eval('''proc transaction {body} {
fixtureBegin
set status [catch {uplevel 1 $body} result]
if {$status} {fixtureRollback;return -code $status $result}
fixtureCommit
return $result
}''')
        self.tcl.setvar('db','fixture');self.tcl.setvar('opente3GenreAuditDirectory',str(self.folder))
        self.tcl.eval(TCL)

    def close(self):self.sqlite.close()
    def begin(self):
        self.paths={node['Path']:key for key,node in self.nodes.items() if 'Path' in node}
        self.before=deepcopy(self.nodes),self.next_id,list(self.mutations),dict(self.paths)
    def commit(self):self.paths={node['Path']:key for key,node in self.nodes.items() if 'Path' in node}
    def rollback(self):self.nodes,self.next_id,self.mutations,self.paths=self.before
    def puts(self,*args):
        if len(args)==1:self.output.append(str(args[0]));return
        return self.tcl.call('fixtureOriginalPuts',*args)

    def pg(self,command,sql=None):
        if command=='close':return ''
        self.sql.append(sql)
        parameters={key:self.tcl.getvar(key) for key in set(re.findall(r'\$([A-Za-z_][A-Za-z0-9_]*)',sql))}
        rows=self.sqlite.execute(sql,parameters).fetchall()
        if command=='onecolumn':return rows[0][0] if rows and rows[0][0] is not None else ''
        return tuple('' if value is None else value for row in rows for value in row)

    def db(self,handle,command,*args):
        if command=='open':
            # Original MFS Path indexes become visible at transaction commit.
            # Newly created objects remain usable through their real handles.
            return self.paths[args[0]]
        if command=='create':
            key='g'+str(self.next_id);self.nodes[key]=dict(type=args[0],fsid=self.next_id)
            self.next_id+=1;self.mutations.append(('create',key));return key
        raise AssertionError(command)

    def dbobj(self,key,command,*args):
        node=self.nodes[key]
        if command in ('type','fsid'):return node[command]
        if command=='get':
            value=node.get(args[-1],[] if args[-1] in ('Child','Genre') else '')
            return tuple(value) if isinstance(value,list) else value
        if command=='set':
            node[args[0]]=args[1];self.mutations.append((command,key,args[0]));return ''
        if command=='add':
            node.setdefault(args[0],[]).append(args[1]);self.mutations.append((command,key,args[0]));return ''
        if command=='remove':node.pop(args[0],None);self.mutations.append((command,key,args[0]));return ''
        raise AssertionError(command)

    def bootstrap(self):return int(self.tcl.eval('opente3BootstrapGenres'))
    def rows(self,table):return self.sqlite.execute('SELECT * FROM '+table+' ORDER BY 1').fetchall()


class NativeGenreBootstrap(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.guest=Guest(self.temp.name);self.addCleanup(self.guest.close)

    def test_empty_taxonomy_uses_real_mfs_ids_and_original_label_mapping(self):
        self.assertEqual(self.guest.bootstrap(),1)
        root=self.guest.rows('categorySystemObject')[0]
        self.assertEqual(root,(1200,1,'Genres',1));rows=self.guest.rows('categorySystemLabel')
        self.assertEqual([row[3] for row in rows],[label for label,_ in GENRES])
        for row in rows:
            self.assertEqual(row[0],(root[0]<<32)|row[2]);self.assertEqual(row[4],-1)
            self.assertEqual(self.guest.nodes['g'+str(row[5])]['ServerId'],'A'+str(row[5]))
            self.assertNotEqual(row[5],row[3])
        self.assertEqual(self.guest.rows('recordingFilter'),[(99,0)])
        self.assertEqual([self.guest.nodes[key]['fsid'] for key in self.guest.nodes['g1200']['Child']],
                         [row[5] for row in rows])
        self.assertEqual(sum(sql=='BEGIN IMMEDIATE' for sql in self.guest.sql),1)

    def test_new_mfs_path_is_invisible_until_commit_but_object_handle_is_usable(self):
        self.guest.tcl.eval('''transaction {
set object [db $db create Genre]
dbobj $object set Path /owned/new
set hidden [catch {db $db open /owned/new}]
set usable [dbobj $object fsid]
}''')
        self.assertEqual(int(self.guest.tcl.getvar('hidden')),1)
        self.assertEqual(int(self.guest.tcl.getvar('usable')),1200)
        self.assertEqual(self.guest.db('fixture','open','/owned/new'),'g1200')

    def test_second_bootstrap_is_a_noop_including_backups_and_sql_transactions(self):
        self.guest.bootstrap();before=deepcopy(self.guest.nodes),list(self.guest.mutations),self.guest.rows('categorySystemLabel')
        files={path.name:path.read_bytes() for path in Path(self.temp.name).iterdir()}
        self.guest.sql.clear();self.assertEqual(self.guest.bootstrap(),1)
        self.assertEqual(before,(self.guest.nodes,self.guest.mutations,self.guest.rows('categorySystemLabel')))
        self.assertEqual(files,{path.name:path.read_bytes() for path in Path(self.temp.name).iterdir()})
        self.assertNotIn('BEGIN IMMEDIATE',self.guest.sql)

    def test_foreign_taxonomy_is_preserved_without_creating_mfs_or_journal(self):
        self.guest.sqlite.execute("INSERT INTO categorySystemObject VALUES(7,3,'User taxonomy',1)")
        before=self.guest.rows('categorySystemObject');self.assertEqual(self.guest.bootstrap(),0)
        self.assertEqual(self.guest.rows('categorySystemObject'),before);self.assertEqual(self.guest.mutations,[])
        self.assertEqual(list(Path(self.temp.name).iterdir()),[])

    def test_owned_partial_projection_is_completed_without_replacing_existing_rows(self):
        self.guest.bootstrap();before=self.guest.rows('categorySystemLabel');nodes=deepcopy(self.guest.nodes)
        self.guest.sqlite.execute('DELETE FROM categorySystemLabel WHERE categoryLabelIndex=73')
        self.assertEqual(self.guest.bootstrap(),1);self.assertEqual(self.guest.rows('categorySystemLabel'),before)
        self.assertEqual(self.guest.nodes,nodes)

    def test_foreign_row_inside_owned_parent_is_not_overwritten(self):
        self.guest.bootstrap();self.guest.sqlite.execute("UPDATE categorySystemLabel SET categoryLabel='User label' WHERE categoryLabelIndex=73")
        before=self.guest.rows('categorySystemLabel'),deepcopy(self.guest.nodes),list(self.guest.mutations)
        self.assertEqual(self.guest.bootstrap(),0)
        self.assertEqual(before,(self.guest.rows('categorySystemLabel'),self.guest.nodes,self.guest.mutations))

    def test_sql_failure_rolls_back_all_projection_and_replays_owned_mfs_ids(self):
        self.guest.sqlite.execute("CREATE TRIGGER reject_genre BEFORE INSERT ON categorySystemLabel WHEN NEW.categoryLabelIndex=73 BEGIN SELECT RAISE(ABORT,'fixture'); END")
        with self.assertRaises(tkinter.TclError):self.guest.bootstrap()
        self.assertEqual(self.guest.rows('categorySystemObject'),[]);self.assertEqual(self.guest.rows('categorySystemLabel'),[])
        nodes=deepcopy(self.guest.nodes);self.assertEqual(len(nodes),len(GENRES)+1)
        journal=next(Path(self.temp.name).glob('journal-*.tcl')).read_text();self.assertIn('ROLLBACK',journal)
        self.guest.sqlite.execute('DROP TRIGGER reject_genre');self.assertEqual(self.guest.bootstrap(),1)
        self.assertEqual(self.guest.nodes,nodes)

    def test_programme_genres_keep_foreign_labels_and_unknown_positive_history(self):
        self.guest.nodes['programme']=dict(type='Program',fsid=77,Genre=[555,1009])
        self.assertEqual(tuple(map(str,self.guest.tcl.splitlist(self.guest.tcl.call('opente3MergeProgrammeGenres','programme','')))),('555','1009'))
        self.assertEqual(tuple(map(str,self.guest.tcl.splitlist(self.guest.tcl.call('opente3MergeProgrammeGenres','programme',(1006,22))))),('555','1006','22'))

    def test_foreign_mfs_object_aborts_without_sql_or_other_mfs_mutation(self):
        self.guest.nodes['foreign']=dict(type='Genre',fsid=8,Path='/OpenTE3/Jellyfin/Genres/1006',
                                        Name='My choice',Value=1006,ServerId='A8')
        before=deepcopy(self.guest.nodes)
        with self.assertRaises(tkinter.TclError):self.guest.bootstrap()
        self.assertEqual(self.guest.nodes,before);self.assertEqual(self.guest.rows('categorySystemObject'),[])
        self.assertNotIn('BEGIN IMMEDIATE',self.guest.sql)

    def test_projection_uses_native_label_relations_and_station_transaction_rollback(self):
        self.guest.sqlite.execute('BEGIN IMMEDIATE')
        self.guest.tcl.call('opente3ProjectGenres','program',77,(1006,555,1006,-1,'invalid',70000))
        self.guest.tcl.call('opente3ProjectGenres','series',88,(22,1009))
        self.assertEqual(self.guest.rows('genre'),[((77<<32)|555,77,555,2),((77<<32)|1006,77,1006,1)])
        self.assertEqual(self.guest.rows('seriesGenre'),[((88<<32)|22,88,22,1),((88<<32)|1009,88,1009,2)])
        self.guest.sqlite.execute('ROLLBACK')
        self.assertEqual(self.guest.rows('genre'),[]);self.assertEqual(self.guest.rows('seriesGenre'),[])

    def test_corrected_programme_reconciles_owned_sql_genres_without_recursive_triggers(self):
        self.assertEqual(self.guest.sqlite.execute('PRAGMA recursive_triggers').fetchone()[0],0)
        self.guest.nodes['programme']=dict(type='Program',fsid=77,Genre=[555,1009])
        self.guest.tcl.call('opente3ProjectGenres','program',77,(555,1009))
        self.guest.tcl.call('opente3ProjectGenres','program',78,(1009,))
        effective=self.guest.tcl.call('opente3MergeProgrammeGenres','programme',(1006,))
        self.guest.sqlite.execute('BEGIN IMMEDIATE')
        self.guest.tcl.call('opente3ProjectGenres','program',77,effective)
        self.assertEqual(self.guest.sqlite.execute('SELECT genreId FROM genre WHERE programId=77 ORDER BY genreId').fetchall(),[(555,),(1006,)])
        self.assertEqual(self.guest.sqlite.execute('SELECT genreId FROM genre WHERE programId=78').fetchall(),[(1009,)])
        self.guest.sqlite.execute('ROLLBACK')
        self.assertEqual(self.guest.sqlite.execute('SELECT genreId FROM genre WHERE programId=77 ORDER BY genreId').fetchall(),[(555,),(1009,)])
        self.guest.tcl.call('opente3ProjectGenres','program',77,effective)
        before=self.guest.rows('genre')
        self.guest.tcl.call('opente3ProjectGenres','program',77,effective)
        self.assertEqual(self.guest.rows('genre'),before)
        self.assertEqual(self.guest.sqlite.execute('SELECT genreId FROM genre WHERE programId=77 ORDER BY genreId').fetchall(),[(555,),(1006,)])

    def test_series_categories_union_real_programmes_without_removing_existing(self):
        self.guest.nodes['series']=dict(type='Series',fsid=88,Genre=[555,1009])
        self.guest.tcl.call('opente3MergeSeriesGenres','series',(1006,22,'Movies'))
        self.assertEqual(tuple(map(str,self.guest.nodes['series']['Genre'])),('555','1009','1006','22'))

    def test_category_receipt_authorizes_native_label_ids_separately_from_mfs_ids(self):
        self.guest.bootstrap();path=Path(self.temp.name)/'category-ids.json'
        mapping=owned_category_ids(path)
        self.assertEqual(mapping['tivo:ca.1006'],1006);self.assertNotIn('tivo:ca.1201',mapping)
        self.assertEqual(mapping['tivo:ca.1009'],1009);self.assertEqual(mapping['tivo:ca.22'],22)
        self.assertNotIn('tivo:ca.999',mapping)
        good=path.read_text();row=json.loads(good);row['categories']['1006']=row['root']
        path.write_text(json.dumps(row));self.assertEqual(owned_category_ids(path),{})
        path.write_text(good);row=json.loads(good);row['categories']['1006']=True
        path.write_text(json.dumps(row));self.assertEqual(owned_category_ids(path),{})

    def test_standalone_boot_script_closes_handles_and_reports_foreign_or_partial_failure_honestly(self):
        self.guest.tcl.createcommand('sqlite3',lambda *args:'')
        self.guest.tcl.createcommand('dbopen',lambda path:'fixture')
        closed=[];self.guest.tcl.createcommand('dbclose',lambda db:closed.append(db) or '')
        self.guest.tcl.eval('proc exit {code} {error FIXTURE_EXIT_$code}')
        self.guest.sqlite.execute("CREATE TRIGGER reject_genre BEFORE INSERT ON categorySystemLabel BEGIN SELECT RAISE(ABORT,'fixture'); END")
        with self.assertRaisesRegex(tkinter.TclError,'FIXTURE_EXIT_2'):self.guest.tcl.eval(bootstrap_script())
        self.assertEqual(closed,['fixture']);self.assertEqual(self.guest.rows('categorySystemLabel'),[])
        self.assertIn('OPENTE3_NATIVE_GENRE_BOOTSTRAP ready=0 failed=1 reason=OPENTE3_GENRE_SQL_ROLLBACK',self.guest.output)

    def test_standalone_foreign_taxonomy_preserves_everything_and_exits_successfully(self):
        self.guest.sqlite.execute("INSERT INTO categorySystemObject VALUES(9,4,'Existing',1)")
        self.guest.tcl.createcommand('sqlite3',lambda *args:'')
        self.guest.tcl.createcommand('dbopen',lambda path:'fixture')
        self.guest.tcl.createcommand('dbclose',lambda db:'')
        self.guest.tcl.eval('proc exit {code} {error FIXTURE_EXIT_$code}')
        with self.assertRaisesRegex(tkinter.TclError,'FIXTURE_EXIT_0'):self.guest.tcl.eval(bootstrap_script())
        self.assertEqual(self.guest.rows('categorySystemObject'),[(9,4,'Existing',1)])
        self.assertEqual(self.guest.nodes,{})
        self.assertIn('OPENTE3_NATIVE_GENRE_BOOTSTRAP ready=0 foreign=1 preserved=1',self.guest.output)


class BroadcastLabels(unittest.TestCase):
    def test_categories_require_actual_broadcast_facts(self):
        self.assertEqual(programme_labels(dict(Name='Kids sports movie channel')),[])
        self.assertEqual(programme_labels(dict(IsMovie=True,IsKids=True)),[1006,22])
        self.assertEqual(programme_labels(dict(Genres=['SPORT','News','Documentary','Music'])),[1009,73,34,69])

    def test_animation_alone_and_malformed_metadata_do_not_invent_children(self):
        for genres in (['Animation'],None,'Kids',{'Sports':True},42):
            self.assertEqual(programme_labels(dict(Genres=genres)),[])
        self.assertEqual(programme_labels(dict(IsKids=1,IsSports='true',IsMovie='yes')),[])

    def test_prepared_programme_row_carries_real_genres_without_changing_native_field_positions(self):
        import prepare_native_epg as importer
        channel=uuid.UUID(int=1).hex;now=datetime.now(timezone.utc)
        programme=dict(Id=uuid.UUID(int=2).hex,ChannelId=channel,Name='Live family movie',IsMovie=True,
                       Genres=['Family'],StartDate=(now-timedelta(minutes=10)).isoformat(),
                       EndDate=(now+timedelta(hours=1)).isoformat())
        class Source:
            def channels(self,*args,**kwargs):return {'Items':[{'Id':channel,'Name':'Channel'}],'TotalRecordCount':1}
            def programs(self,*args):return {'Items':[programme],'TotalRecordCount':1}
        entry=dict(id=channel,name='Channel',number=(45,0))
        with tempfile.TemporaryDirectory() as folder,patch.object(importer,'allocate_numbers',return_value=[entry]),patch.dict(sys.modules,{'video_quality':SimpleNamespace(read=lambda:{},HD=4096)}):
            output=Path(folder)/'guide.tcl';importer.prepare(Source(),output);script=output.read_text()
        tcl=tkinter.Tcl();tcl.eval('set programmes {}')
        for line in script.splitlines():
            if line.startswith('lappend programmes '):tcl.eval(line)
        row=tcl.splitlist(tcl.call('lindex',tcl.getvar('programmes'),0))
        self.assertEqual(len(row),14);self.assertEqual(row[3],'Live family movie')
        self.assertEqual(str(row[6]),'0');self.assertEqual(tuple(map(str,tcl.splitlist(row[-1]))),('1006','22'))


class StartupActivation(unittest.TestCase):
    def test_actual_session_staging_works_without_epg_and_removes_disabled_payload(self):
        tree=ast.parse((ROOT/'tools/linux_translation.py').read_text())
        function=next(node for node in tree.body if isinstance(node,ast.FunctionDef) and node.name=='prepare_native_genres')
        context={};exec(compile(ast.fix_missing_locations(ast.Module(body=[function],type_ignores=[])),'session-staging','exec'),context)
        with tempfile.TemporaryDirectory() as folder:
            data=Path(folder)/'data';session=Path(folder)/'session';data.mkdir();(session/'etc').mkdir(parents=True)
            (data/'native-tuners').touch()
            self.assertTrue(context['prepare_native_genres'](session,data))
            target=session/'etc/opente3-native-genres.tcl'
            self.assertEqual(target.read_text(),bootstrap_script())
            self.assertFalse((session/'etc/opente3-native-epg-startup.tcl').exists())
            (data/'native-tuners').unlink()
            self.assertFalse(context['prepare_native_genres'](session,data));self.assertFalse(target.exists())

    def shell(self,epg=False,failure=False):
        with tempfile.TemporaryDirectory() as folder:
            base=Path(folder);etc=base/'etc';etc.mkdir();log=base/'calls';runner=base/'tivosh'
            runner.write_text('#!/bin/sh\nname=${1##*/}\nprintf "%s\\n" "$name" >> "$TEST_LOG"\ncase "$name" in *native-genres*) exit "${TEST_FAILURE:-0}";; esac\n')
            runner.chmod(0o755);(etc/'opente3-native-genres.tcl').touch()
            if epg:
                (etc/'opente3-import-channels.tcl').write_text('puts noop\n')
                (etc/'opente3-native-epg-startup.tcl').touch()
            shell=(ROOT/'native/linux_ui_session.sh').read_text()
            shell=shell[shell.index('if [ -f /etc/opente3-import-channels.tcl ]; then'):shell.index('start_service mindd')]
            shell=shell.replace('/etc/',etc.as_posix()+'/').replace('/tvbin/tivosh',runner.as_posix())
            result=subprocess.run(['sh','-eu','-c',shell+'\nprintf "UI_STARTED\\n" >> "$TEST_LOG"\n'],
                env={**os.environ,'TEST_LOG':str(log),'TEST_FAILURE':str(2 if failure else 0)},capture_output=True,text=True)
            return result.returncode,log.read_text().splitlines()

    def test_offline_boot_still_runs_bootstrap_before_original_ui(self):
        self.assertEqual(self.shell(),(0,['opente3-native-genres.tcl','UI_STARTED']))

    def test_epg_and_taxonomy_are_serial_and_partial_failure_stops_before_ui(self):
        code,calls=self.shell(epg=True)
        self.assertEqual(code,0);self.assertLess(calls.index('opente3-native-epg-startup.tcl'),calls.index('opente3-native-genres.tcl'))
        self.assertEqual(calls[-1],'UI_STARTED')
        code,calls=self.shell(failure=True);self.assertEqual(code,2);self.assertNotIn('UI_STARTED',calls)


if __name__=='__main__':unittest.main(verbosity=2)
