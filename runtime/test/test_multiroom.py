"""Other MIPSdvr boxes in My Shows > Devices: found, asked, allowed, browsed (Release55)."""
import json
import os
import sqlite3
import struct
import tempfile
import threading
import unittest
import zlib
from pathlib import Path
from unittest import mock
from urllib.error import HTTPError
from urllib.request import Request,urlopen

import mfs_reader
import multiroom
from desktop_libraries import Registry
from desktop_library_tivoconnect import Shares

A,B='a'*32,'b'*32


def box(folder,identity,name,clock=lambda:1000.,**options):
    state=Path(folder)/name;data=state/'data';data.mkdir(parents=True)
    registry=Registry(state/'pc-libraries.json')
    return multiroom.Rooms(state,data,registry,identity,lambda:dict(name=name,version='0.1.5'),clock=clock,**options)


class AccessTest(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory();self.addCleanup(folder.cleanup);self.now=[1000.]
        self.rooms=box(folder.name,B,'Bedroom',clock=lambda:self.now[0]);self.folder=folder.name
        self.request=dict(id=A,name='Living Room',token='t'*40,new=True);self.bearer='Bearer '+'t'*40

    def test_nothing_is_allowed_until_somebody_answers(self):
        self.assertEqual(self.rooms.ask(self.request,'192.168.0.5'),{'status':'pending'})
        self.assertFalse(self.rooms.allowed(self.bearer))
        key,notice,name=multiroom.question(self.rooms.data)
        self.assertEqual((notice,name),('Allow Living Room?','Living Room'))
        self.assertTrue(self.rooms.decide(key,'allowed'));self.assertTrue(self.rooms.allowed(self.bearer))
        self.assertIsNone(multiroom.question(self.rooms.data))
        self.assertEqual(self.rooms.ask(self.request,'192.168.0.9'),{'status':'allowed'})

    def test_key_is_not_stored_and_survives_a_restart(self):
        self.rooms.ask(self.request,'192.168.0.5');self.rooms.decide(multiroom.digest('t'*40),'allowed')
        self.assertNotIn('t'*40,self.rooms.path.read_text())
        again=multiroom.Rooms(self.rooms.path.parent,self.rooms.data,self.rooms.registry,B,self.rooms.info)
        self.assertTrue(again.allowed(self.bearer));self.assertFalse(again.allowed('Bearer '+'u'*40))

    def test_another_key_with_the_same_box_id_gets_nothing(self):
        self.rooms.ask(self.request,'192.168.0.5');self.rooms.decide(multiroom.digest('t'*40),'allowed')
        self.assertEqual(self.rooms.ask(dict(self.request,token='x'*40),'192.168.0.66'),{'status':'pending'})
        self.assertFalse(self.rooms.allowed('Bearer '+'x'*40));self.assertTrue(self.rooms.allowed(self.bearer))

    def test_a_refusal_holds_for_a_day_even_with_a_new_key(self):
        self.rooms.ask(self.request,'192.168.0.5');self.rooms.decide(multiroom.digest('t'*40),'declined')
        self.assertEqual(self.rooms.ask(dict(self.request,token='x'*40),'192.168.0.5'),{'status':'declined'})
        self.assertIsNone(multiroom.question(self.rooms.data))
        self.now[0]+=multiroom.DECLINED_SECONDS+1
        self.assertEqual(self.rooms.ask(self.request,'192.168.0.5'),{'status':'pending'})

    def test_bad_requests_and_floods_are_refused(self):
        for wrong in ({},dict(self.request,id='x'),dict(self.request,token='short'),dict(self.request,id=B),dict(self.request,more=1)):
            with self.assertRaises(ValueError):self.rooms.ask(wrong,'192.168.0.5')
        with self.assertRaises(PermissionError):self.rooms.ask(self.request,'8.8.8.8')
        for _ in range(30):self.rooms.ask(self.request,'192.168.0.7')
        with self.assertRaises(PermissionError):self.rooms.ask(self.request,'192.168.0.7')

    def test_name_cannot_add_lines_to_the_notice(self):
        self.rooms.ask(dict(self.request,name='Evil\nbox\r\x07 name'),'192.168.0.5')
        self.assertEqual(multiroom.question(self.rooms.data)[2],'Evil box name')

    def test_central_question_answers_only_its_own_ticket(self):
        import usb_update_state as state
        self.rooms.ask(self.request,'192.168.0.5');data=self.rooms.data;answers=[]
        with mock.patch.object(state,'available',lambda *_:None),mock.patch.object(state,'active',lambda *_:False),\
                mock.patch.object(multiroom,'local',lambda path,value:answers.append(value) or {'ok':True}):
            self.assertTrue(state.prepare_confirmation(data))
            lines=(data/'system-info/update-confirmation.tsv').read_text().splitlines()
            self.assertEqual(len(lines),5);self.assertEqual(lines[3:],['Allow',"Don't Allow"]);self.assertIn('Living Room',lines[1])
            self.assertFalse(state.request_start(data,'0'*32));self.assertEqual(answers,[])
            self.assertTrue(state.request_start(data,lines[0]))
            self.assertEqual(answers,[{'key':multiroom.digest('t'*40),'status':'allowed'}])
            self.assertFalse(state.request_start(data,lines[0]));self.assertEqual(len(answers),1)
            self.assertFalse((data/'usb-update-request').exists())


class AnnouncementTest(unittest.TestCase):
    def test_a_restarted_companion_is_announced_again(self):
        import io
        import pc_share_beacon
        def answer(session,body=b'<Item>x</Item>'):
            class Reply(io.BytesIO):headers={'X-MIPSdvr-Session':session} if session else {}
            with mock.patch.object(pc_share_beacon.urllib.request,'urlopen',lambda *_,**__:Reply(body)):return pc_share_beacon.shares(1)
        self.assertEqual(answer('a'),answer('a'));self.assertNotEqual(answer('a'),answer('b'))
        self.assertTrue(answer(''));self.assertIsNone(answer('a',b'<Empty/>'))


class FindingTest(unittest.TestCase):
    def test_small_home_networks_are_searched_address_by_address(self):
        row=lambda local,prefix,broadcast:{'addr_info':[{'local':local,'prefixlen':prefix,'broadcast':broadcast,'scope':'global'}]}
        wide,single=multiroom.networks([row('192.168.0.20',24,'192.168.0.255'),{'addr_info':[{'local':'127.0.0.1','prefixlen':8,'scope':'host'}]}])
        self.assertEqual(wide,['192.168.0.255']);self.assertEqual(len(single),253);self.assertNotIn('192.168.0.20',single)
        self.assertEqual(multiroom.networks([row('10.1.2.3',8,'10.255.255.255')]),(['10.255.255.255'],[]))
        self.assertEqual(multiroom.networks([]),(['255.255.255.255'],[]))

    def test_only_other_mipsdvr_boxes_with_rooms_are_listed(self):
        with tempfile.TemporaryDirectory() as folder:
            rooms=box(folder,A,'Living Room');good=dict(id=B,name='Bedroom',version='0.1.5',platform='OpenTiVo',capabilities=['rooms'],nonce='n')
            for wrong in (dict(good,id=A),dict(good,nonce='x'),dict(good,capabilities=[]),dict(good,platform='PC'),dict(good,id='../x'),[]):
                self.assertFalse(rooms.heard(json.dumps(wrong).encode(),'192.168.0.6','n'))
            self.assertFalse(rooms.heard(json.dumps(good).encode(),'8.8.8.8','n'))
            self.assertTrue(rooms.heard(json.dumps(good).encode(),'192.168.0.6','n'));self.assertEqual(list(rooms.known()),[B])

    def test_a_searching_box_is_asked_back(self):
        with tempfile.TemporaryDirectory() as folder:
            now=[1000.];rooms=box(folder,A,'Living Room',clock=lambda:now[0]);sent=[]
            class Socket:
                def __enter__(self):return self
                def __exit__(self,*_):pass
                def setsockopt(self,*_):pass
                def settimeout(self,_):pass
                def sendto(self,packet,address):sent.append(address[0])
                def recvfrom(self,_):raise OSError
            rooms.searched_by('192.168.0.6')
            with mock.patch.object(multiroom.socket,'socket',lambda *_:Socket()),mock.patch.object(multiroom,'networks',lambda:(['192.168.0.255'],[])):
                rooms.discover(0);self.assertEqual(sorted(sent),['192.168.0.255','192.168.0.6'])
            for n in range(60):rooms.searched_by(f'10.0.0.{n}')
            self.assertEqual(len(rooms.searching),32);now[0]+=multiroom.FOUND_SECONDS+1
            rooms.searched_by('192.168.0.7');self.assertEqual(list(rooms.searching),['192.168.0.7'])

    def test_unanswered_box_shows_only_simple_details(self):
        with tempfile.TemporaryDirectory() as folder:
            rooms=box(folder,A,'Living Room')
            rooms.found[B]=dict(name='Bedroom',version='0.1.5',address='192.168.0.6',seen=1000.)
            with mock.patch.object(rooms,'check') as check:
                shares=Shares(rooms.registry,rooms);title,rows=shares.entries('/',False)
                self.assertEqual([row[1:3] for row in rows],[('Bedroom',B)]);check.assert_not_called()
                title,rows=shares.entries(B,False);check.assert_called_once_with(B,True)
            self.assertEqual([row[1] for row in rows],['Choose Allow on TiVo Central on Bedroom','MIPSdvr 0.1.5'])
            self.assertIn('x-tivo-container',shares.query_container({'Container':[B]}))


def chunk(number,packets=694):
    body=b''.join(bytes((0x47,1 if n else 0x41,0,0x10|(number*packets+n)&15))+bytes((number&255,))*184 for n in range(packets))
    if not number:
        first=bytes((0x47,0x41,0,0x10))+bytes((0,0,1,0xe0,0,0,0x80,0,0,0,0,1,9))
        sound=bytes((0x47,0x41,1,0x10))+bytes((0,0,1,0xc0,0,0,0x80,0,0,0xff,0xf1))
        body=first.ljust(188,b'\0')+sound.ljust(188,b'\0')+body[376:]
    return (struct.pack('>HH3I',0x1fdc,1,1,16,len(body))+body).ljust(mfs_reader.CHUNK,b'\0')


def disk(folder,fsid,chunks):
    """A tiny TiVo disk: one inode zone and one recording in two runs."""
    S=512;image=bytearray(4096*S);folder.mkdir(parents=True)
    struct.pack_into('>I',image,4,0x77353136);image[36:46]=b'/dev/sda10';struct.pack_into('>Q',image,208,8)
    struct.pack_into('>Q',image,8*S+40,16);struct.pack_into('>Q',image,8*S+56,128);struct.pack_into('>I',image,8*S+92,0)
    data=bytes(mfs_reader.CHUNK)+b''.join(chunk(n) for n in range(chunks));half=mfs_reader.CHUNK//S
    inode=bytearray(S);struct.pack_into('>2I',inode,0,fsid,1);struct.pack_into('>3I',inode,24,chunks+1,mfs_reader.CHUNK,chunks+1)
    inode[40]=2;struct.pack_into('>I',inode,44,0xD1231EBC);struct.pack_into('>2I',inode,52,0,2)
    struct.pack_into('>QI',inode,60,1024,half);struct.pack_into('>QI',inode,72,2048,len(data)//S-half)
    struct.pack_into('>I',inode,48,zlib.crc32(bytes(inode[:48])+b'\xde\xad\xf0\x0d'+bytes(inode[52:]),0xffffffff)^0xffffffff)
    at=(16+(fsid*0x106d9&0xffffffff&63)*2)*S;image[at:at+S]=inode
    image[1024*S:1024*S+half*S]=data[:half*S];image[2048*S:2048*S+len(data)-half*S]=data[half*S:]
    (folder/'sda10').write_bytes(image)


@unittest.skipIf(os.name=='nt','Reads the disk with pread')
class SharingTest(unittest.TestCase):
    """Box A opens box B, B allows it, and A lists and reads a recording."""
    def setUp(self):
        folder=tempfile.TemporaryDirectory();self.addCleanup(folder.cleanup);self.calls=[]
        def execute(script,timeout=0):
            self.calls.append(script.read_text());return 'noise\nOPENTIVO_RECORDING 700 4242\n'
        state=Path(folder.name)/'Bedroom';data=state/'data'
        (data/'linuxfs/runtime/db').mkdir(parents=True);(data/'jellyfin').mkdir();disk(data/'linuxfs/disk-views',4242,5)
        db=sqlite3.connect(data/'linuxfs/runtime/db/RecordingDb.sqlite')
        db.execute('CREATE TABLE recording(recordingId,mfsRecordingLiteId,startTime,recordedDuration,npkChannelDefinition,state,trioId)')
        db.executemany('INSERT INTO recording VALUES(?,?,?,?,?,?,?)',[(388,700,1796240310,858,b'\0BBC One\0',4,5019),(389,701,1796240310,0,b'',3,5020)])
        db.commit();db.close()
        self.recordings=multiroom.Recordings(data,state,B,execute)
        self.b=multiroom.Rooms(state,data,Registry(state/'r.json'),B,lambda:dict(name='Bedroom',version='0.1.5'),recordings=self.recordings)
        self.server=multiroom.Server(('127.0.0.1',0),multiroom.handler(self.b));threading.Thread(target=self.server.serve_forever,daemon=True).start()
        self.addCleanup(self.server.server_close);self.addCleanup(self.server.shutdown)
        self.port=self.server.server_address[1];self.a=box(folder.name,A,'Living Room')
        self.a.found[B]=dict(name='Bedroom',version='0.1.5',address='127.0.0.1',seen=1000.)
        test=self
        class Opener:
            def open(self,request,timeout=0):
                value=json.loads(request.data);answer=test.b.ask(value,'192.168.0.5')
                class Reply:
                    def __enter__(self):return self
                    def __exit__(self,*_):pass
                    def read(self,_):return json.dumps(answer).encode()
                return Reply()
        self.a.opener=Opener()

    def open(self,path,**headers):
        token=self.a.asked[B]['token'] if B in self.a.asked else 'z'*40
        return urlopen(Request(f'http://127.0.0.1:{self.port}{path}',headers={'Authorization':'Bearer '+token,**headers}),timeout=5)

    def allow(self):
        self.a.request_access(B);self.b.decide(multiroom.question(self.b.data)[0],'allowed')
        with mock.patch('desktop_libraries.PORT',self.port),mock.patch.object(multiroom,'MEDIA_PORT',self.port):self.a.check(B)

    def test_refuses_everything_before_it_is_allowed(self):
        self.a.request_access(B)
        for path in ('/v1/info','/v1/libraries',f'/v1/items/{self.recordings.key(388)}/stream'):
            with self.assertRaises(HTTPError) as error:self.open(path)
            self.assertEqual(error.exception.code,401)
        self.assertEqual(self.calls,[]);self.assertNotIn(B,self.a.registry.pcs)

    def test_lists_and_plays_after_it_was_allowed(self):
        (self.b.data/'jellyfin/native-recordings.json').write_text(json.dumps({'5019':{'title':'EastEnders','subtitle':'Friday','description':'Drama.','seasonNumber':41,'episodeNum':[7]}}))
        self.allow();self.assertEqual(self.a.state(B),'allowed');self.assertEqual(self.a.registry.pcs[B]['capabilities'],['shows'])
        with mock.patch('desktop_libraries.PORT',self.port):
            shares=Shares(self.a.registry,self.a);_,rows=shares.entries('/',False);self.assertEqual([row[1] for row in rows],['Bedroom'])
            _,rows=shares.entries(B,True);self.assertEqual(len(rows),1);item=rows[0][1]
            self.assertEqual((item['series_title'],item['title'],item['season'],item['episode'],item['duration_seconds']),('EastEnders','Friday',41,7,858))
            response,current=self.a.registry.transport(item['native_id'],'stream','bytes=200000-399999')
            data=response.read();response.close();self.assertEqual(len(data),200000);self.assertTrue(current())
        whole=self.open(f'/v1/items/{self.recordings.key(388)}/file').read()
        self.assertEqual(len(whole),5*mfs_reader.ROOM);self.assertEqual(whole[200000:400000],data)
        self.assertTrue(all(whole[at]==0x47 for at in range(0,len(whole),188)))
        film=b''.join(whole[at:at+188] for at in range(0,len(whole),188) if whole[at+1:at+3] in (bytes((1,0)),bytes((0x41,0)),bytes((0x41,1))))
        self.assertEqual(len(film),5*694*188)
        self.assertEqual(len(self.calls),1)

    def test_tables_describe_the_streams(self):
        with self.recordings.volume() as volume:tables=mfs_reader.Recording([volume.open(4242)]).tables
        self.assertEqual(len(tables),376);self.assertEqual(tables[188+5],2)
        self.assertIn(bytes((0x1b,0xe1,0,0xf0,0)),tables);self.assertIn(bytes((0x0f,0xe1,1,0xf0,0)),tables)

    def test_untitled_recording_uses_its_channel(self):
        self.recordings.refresh();self.assertEqual(self.recordings.rows[0]['series_title'],'BBC One')

    def test_taking_access_back_ends_it_on_both_boxes(self):
        self.allow();self.b.decide(multiroom.digest(self.a.asked[B]['token']),'declined')
        with self.assertRaises(HTTPError):self.open('/v1/libraries')
        self.a.check(B);self.assertNotIn(B,self.a.registry.pcs)

    def test_a_removed_box_does_not_ask_again_by_itself(self):
        self.allow();self.b.decide(multiroom.digest(self.a.asked[B]['token']),None)
        self.a.check(B);self.assertIsNone(self.a.state(B));self.assertNotIn(B,self.a.registry.pcs)
        self.assertEqual(self.b.guests,{});self.assertIsNone(multiroom.question(self.b.data))
        self.assertEqual(self.a.request_access(B),'pending');self.assertEqual(multiroom.question(self.b.data)[2],'Living Room')

    def test_deleted_recording_is_not_served(self):
        self.allow()
        with self.assertRaises(HTTPError) as error:self.open('/v1/items/'+'c'*32+'/stream')
        self.assertEqual(error.exception.code,404)
        with self.recordings.volume() as volume,self.assertRaises(mfs_reader.MfsError):volume.open(4243)


if __name__=='__main__':unittest.main()
