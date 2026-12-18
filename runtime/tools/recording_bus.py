"""Original TvSchedulerRequestProtocol adapter for Jellyfin single recordings.

The firmware checks an update plan and commits through its existing recording
confirmation screens. Only explicit Jellyfin-channel sessions are owned here;
all other requests are forwarded to the unchanged original scheduler.
"""
import concurrent.futures
from datetime import datetime, timezone, timedelta
import json
import logging
import os
from pathlib import Path
import socket
import sqlite3
import struct
import threading
import time
import uuid
import zlib
from urllib.parse import quote
from idl_wire import Codec
from jellyfin_source import configured_source
from setup_linux_translation import data_root

PROTOCOL = 170781
PRIVATE_PROTOCOL = 0x4f545244
SERVICE = 0x80000000
HEADER = struct.Struct('>6I')
LOG = logging.getLogger('opente3.dvr')

def stamp(value):
    return int(datetime.fromisoformat(value.replace('Z', '+00:00')).timestamp())

def iso(value):
    return datetime.fromtimestamp(value, timezone.utc).isoformat().replace('+00:00', 'Z')

def tvtime(value):
    return {'.type': 'TvBusTime', 'nanoseconds': int(value) * 1_000_000_000}

def exact(connection, count):
    result = bytearray()
    while len(result) < count:
        part = connection.recv(count - len(result))
        if not part:
            raise ConnectionError('Firmware bus connection closed')
        result.extend(part)
    return bytes(result)

class Bus:
    def __init__(self, path):
        self.socket = socket.socket(socket.AF_UNIX)
        self.socket.settimeout(4)
        self.socket.connect(str(path))
        self.socket.sendall(struct.pack('>13I', 0x12340001, *([0] * 12)))
        self.serial = struct.unpack('>8I', exact(self.socket, 32))[0]
        self.socket.settimeout(None)
        self.lock = threading.Lock()

    def send(self, destination, session, protocol, body):
        with self.lock:
            for at in range(0, len(body), 256):
                part = body[at:at + 256]
                self.socket.sendall(HEADER.pack(destination, session, protocol, len(part),
                    0x200 if at + len(part) < len(body) else 0, 0) + part)

    def read(self):
        header = HEADER.unpack(exact(self.socket, HEADER.size))
        if header[3] > 65536:
            raise ValueError('Oversized bus record')
        return header, exact(self.socket, header[3])

    def close_session(self, destination, session):
        self.send(destination, session, 0, struct.pack('>8I', 1, *([0] * 7)))

    def close(self):
        self.socket.close()

class Dvr:
    def __init__(self, source, root):
        self.source, self.client, self.root = source, source.client, root
        self.lock = threading.Lock()
        self.codec = Codec()

    def permission(self):
        policy = self.client.get('Users/' + self.client.user_id).get('Policy', {})
        if policy.get('IsDisabled') or not policy.get('EnableLiveTvAccess') or not policy.get('EnableLiveTvManagement'):
            raise ValueError('The configured Jellyfin user cannot manage recordings')

    def channel(self, channel):
        number = channel.get('channelNumber', {})
        major, minor = number.get('major'), number.get('minor', 0)
        minor = 0 if minor == 65535 else minor
        for line in (self.root / 'jellyfin/jellyfin-channel-map.tsv').read_text().splitlines():
            fields = line.split()
            if len(fields) == 3 and (int(fields[0]), int(fields[1])) == (major, minor):
                return uuid.UUID(fields[2]).hex
        return None

    def prepare(self, request):
        kind = request.get('.type')
        if kind not in ('TvSchedulerExplicitRequest', 'TvSchedulerExplicitManualRequest'):
            return None
        channel = request.get('pChannel') or {}
        identity = self.channel(channel)
        if identity is None:
            return None
        self.permission()
        options = request.get('options', {})
        if options.get('fRemindUser') or 'WATCH_ONLY' in options.get('vFlags', []):
            return None
        showing_id = int(request.get('idShowing', 0))
        if kind == 'TvSchedulerExplicitManualRequest':
            start = int(request['startTime']['nanoseconds']) // 1_000_000_000
            end = start + int(request['durationSeconds'])
        else:
            # The native guide's Showing ID uses its stationTime key. Read only
            # the current firmware PgDb, including its exact native identifiers.
            station = int(channel.get('idStation', 0)) >> 32
            db = self.root / 'linuxfs/runtime/db/PgDb_1.sqlite'
            with sqlite3.connect(db.as_uri() + '?mode=ro', uri=True) as connection:
                row = connection.execute('SELECT startTime,endTime FROM showing WHERE stationTime=?',
                    (showing_id if showing_id < (1 << 63) else showing_id - (1 << 64),)).fetchone()
            if row is None:
                raise ValueError('The selected native showing is no longer available')
            start, end = row
        if not 0 < end - start <= 86400 or end <= time.time():
            raise ValueError('Invalid or expired recording window')
        programs = []
        query_start = datetime.fromtimestamp(start, timezone.utc)
        query_end = min(query_start + timedelta(hours=8), datetime.fromtimestamp(end, timezone.utc))
        for offset in range(0, 1000, 200):
            page = self.source.programs([identity], query_start, query_end, offset, 200)
            programs.extend(page['Items'])
            if offset + len(page['Items']) >= page['TotalRecordCount']:
                break
        program = next((p for p in programs if stamp(p['StartDate']) <= start < stamp(p['EndDate'])), None)
        if program is None and programs:
            program = min(programs, key=lambda p: abs(stamp(p['StartDate']) - start))
        defaults = self.client.get('LiveTv/Timers/Defaults', **({'programId': program['Id']} if program else {}))
        # Series-only defaults are deliberately excluded from a single recording.
        keys = ('ServiceName','ChannelId','ProgramId','Name','Overview','StartDate','EndDate',
            'PrePaddingSeconds','PostPaddingSeconds','IsPrePaddingRequired',
            'IsPostPaddingRequired','Priority','KeepUntil')
        timer = {k: defaults[k] for k in keys if k in defaults}
        timer.update(ChannelId=identity, Name=(program or {}).get('Name') or
            (request.get('nonStandardProgram') or {}).get('title') or channel.get('strLongName') or 'Manual recording',
            Overview=(program or {}).get('Overview', ''), StartDate=iso(start), EndDate=iso(end))
        if program:
            timer['ProgramId'] = program['Id']
        for key, field in [('PrePaddingSeconds','startPaddingSeconds'),('PostPaddingSeconds','endPaddingSeconds')]:
            if field in options:
                value = int(options[field])
                if not -3600 <= value <= 3600:
                    raise ValueError('Unsupported recording padding')
                timer[key] = value
        requested_end = end + int(timer.get('PostPaddingSeconds', 0))
        if program:
            # Jellyfin always restores the EPG boundaries. Its recorder uses
            # signed pre/post padding to represent manual boundaries instead.
            timer['PrePaddingSeconds'] = int(timer.get('PrePaddingSeconds', 0)) + stamp(program['StartDate']) - start
            timer['PostPaddingSeconds'] = int(timer.get('PostPaddingSeconds', 0)) + end - stamp(program['EndDate'])
            timer['IsPrePaddingRequired'] = True
            timer['IsPostPaddingRequired'] = True
        number = zlib.crc32((identity + str(start) + str(end)).encode()) | 0x40000000
        native_id = (18 << 32) | number
        if not showing_id:
            station = int(channel.get('idStation', 0)) >> 32
            showing_id = (station << 32) | start
        info = {'.type':'TvSchedulerRecordingInfo', 'fCandidate':True,
            'recording':{'.type':'TvDbRecordingInfo','id':native_id,'recState':'SCHEDULED',
                'timeExpire':tvtime(end + 14 * 86400), 'timeStart':tvtime(start), 'timeStop':tvtime(end),
                'presentationBehavior':'SINGLE_EXPLICIT','programGuideBehavior':'SINGLE_EXPLICIT','tunerBehavior':'SINGLE_EXPLICIT'},
            'showing':{'.type':'TvDbShowingInfo','showingId':showing_id,'startTime':tvtime(start),
                'duration':tvtime(end-start),'bits':0},
            'program':{'.type':'TvDbProgramInfo','title':timer['Name'],'description':timer['Overview'],
                'fUniqueEpisode':True,'vGenre':[],'vActor':[],'vAdvisory':[]}, 'pChannel':channel}
        return {'timer':timer, 'info':info, 'native_id':native_id, 'requested_end':requested_end}

    def response(self, plan, result=False):
        update = {'.type':'TvSchedulerRecordingUpdateInfo','recordingInfo':plan['info'],
            'vUpdate':[{'.type':'TvSchedulerSingleUpdate','changeType':'SCHEDULED',
                'eventTime':tvtime(time.time()),'gotInstead':[]}]}
        value = {'.type':'TvSchedulerResult' if result else 'TvSchedulerUpdatePlan', 'status':0,
            'vRecordingUpdate':[update], 'vDiskReservationUpdate':[], 'vPackageUpdate':[]}
        if result:
            value['idProgramSource'] = plan['native_id']
        else:
            value['vFlags'] = []
        return value

    def commit(self, plan):
        self.permission()
        timer = plan['timer']
        with self.lock:
            existing = self.client.get('LiveTv/Timers').get('Items', [])
            def matches(value):
                return (value.get('ChannelId','').replace('-','') == timer['ChannelId'] and
                    value.get('Status') not in ('Cancelled','Error') and
                    abs(stamp(value['EndDate']) + int(value.get('PostPaddingSeconds', 0)) - plan['requested_end']) < 2 and
                    (value.get('ProgramId') == timer.get('ProgramId') if timer.get('ProgramId') else
                     abs(stamp(value['StartDate']) - stamp(timer['StartDate'])) < 3))
            selected = next((t for t in existing if matches(t)), None)
            if selected is None:
                self.client.post('LiveTv/Timers', timer)
                for _ in range(4):
                    selected = next((t for t in self.client.get('LiveTv/Timers').get('Items', []) if matches(t)), None)
                    if selected:break
                    time.sleep(.1)
                if selected is None:
                    candidates = [t for t in self.client.get('LiveTv/Timers').get('Items', [])
                        if t.get('ChannelId','').replace('-','') == timer['ChannelId'] and
                        timer.get('ProgramId') and t.get('ProgramId') == timer['ProgramId']]
                    if len(candidates) == 1:
                        candidate = candidates[0]
                        # Reviving a completed Jellyfin timer keeps its previous
                        # padding. Apply this confirmation's actual options.
                        update = {**candidate, **{k:timer[k] for k in ('PrePaddingSeconds',
                            'PostPaddingSeconds','IsPrePaddingRequired','IsPostPaddingRequired') if k in timer}}
                        self.client.post('LiveTv/Timers/' + quote(candidate['Id'], safe=''), update)
                        selected = next((t for t in self.client.get('LiveTv/Timers').get('Items', []) if matches(t)), None)
            if selected is None:
                raise ValueError('Jellyfin did not confirm the requested recording window')
            timer_id = selected['Id']
            state_path = self.root / 'jellyfin/dvr-timers.json'
            try: state = json.loads(state_path.read_text())
            except (OSError, ValueError): state = {}
            state[str(plan['native_id'])] = {'timer_id':timer_id, 'channel_id':timer['ChannelId'],
                'start':timer['StartDate'],'end':timer['EndDate']}
            temporary = state_path.with_suffix('.tmp')
            temporary.write_text(json.dumps(state, indent=2)+'\n');temporary.replace(state_path)
            LOG.info('OPENTE3_DVR_TIMER_CONFIRMED native_id=%s status=%s', plan['native_id'], selected.get('Status'))
        return selected

class Server:
    def __init__(self, bus, path, dvr):
        self.bus,self.path,self.dvr=bus,path,dvr
        self.fragments={};self.sessions={}
        self.executor=concurrent.futures.ThreadPoolExecutor(max_workers=4)

    def reply(self, key, value):
        self.bus.send(key[0], key[1] | SERVICE, PROTOCOL, self.dvr.codec.encode(value))

    def proxy(self, key, message):
        entry = self.sessions.get(key)
        if not entry:
            proxy=Bus(self.path)
            self.sessions[key]={'proxy':proxy}
            def receive():
                try:
                    while True:
                        header,body=proxy.read()
                        # Preserve original wire fragments; only the destination/session changes.
                        with self.bus.lock:
                            self.bus.socket.sendall(HEADER.pack(key[0],key[1]|SERVICE,header[2],header[3],header[4],header[5])+body)
                        if not header[2]:break
                except (OSError,ValueError):
                    self.bus.close_session(key[0],key[1]|SERVICE)
                finally:
                    proxy.close();self.sessions.pop(key,None)
            threading.Thread(target=receive,daemon=True).start()
            entry=self.sessions[key]
        entry['proxy'].send(0,1,PROTOCOL,self.dvr.codec.encode(message))

    def process(self,key,message):
        try:
            kind=message['.type'];entry=self.sessions.get(key)
            LOG.info('OPENTE3_DVR_REQUEST type=%s session=%s',kind,key[1])
            if entry and 'proxy' in entry:
                self.proxy(key,message);return
            if (data_root()/'native-tuners').is_file():
                # Native tuner DVR: the original scheduler and recorder own every
                # request (OnePass, WishList, single recordings, conflicts).
                self.proxy(key,message);return
            if kind in ('TvSchedulerRequest','TvSchedulerExpressRequest'):
                plan=self.dvr.prepare(message['request'])
                if plan is None:
                    self.proxy(key,message);return
                self.sessions[key]={'plan':plan}
                if kind=='TvSchedulerExpressRequest':
                    self.dvr.commit(plan);self.reply(key,self.dvr.response(plan,True))
                else:self.reply(key,self.dvr.response(plan))
            elif kind=='TvSchedulerCommit' and entry:
                self.dvr.commit(entry['plan']);self.reply(key,self.dvr.response(entry['plan'],True))
            elif kind=='TvSchedulerSaveUnscheduled':
                self.reply(key,{'.type':'TvSchedulerResult','status':0,'vRecordingUpdate':[],
                    'vDiskReservationUpdate':[],'vPackageUpdate':[]})
            else:
                raise ValueError('Unexpected scheduler transition')
        except (OSError,ValueError,KeyError,TypeError,sqlite3.Error) as error:
            LOG.error('OPENTE3_DVR_REQUEST_FAILED type=%s error=%s detail=%s',message.get('.type'),type(error).__name__,str(error))
            self.reply(key,{'.type':'TvSchedulerResult','status':0x30001,'vRecordingUpdate':[],
                'vDiskReservationUpdate':[],'vPackageUpdate':[]})

    def run(self):
        self.bus.send(0,0,0,struct.pack('>2I',2,PRIVATE_PROTOCOL))
        LOG.info('OPENTE3_DVR_BUS_READY serial=%s',self.bus.serial)
        while True:
            header,body=self.bus.read();key=header[0],header[1]&~SERVICE
            if not header[2]:
                entry=self.sessions.pop(key,None);self.fragments.pop(key,None)
                if entry and 'proxy' in entry:entry['proxy'].close()
                continue
            data=self.fragments.get(key,b'')+body
            if len(data)>65536:raise ValueError('Oversized fragmented scheduler request')
            if header[4]&0x200:self.fragments[key]=data;continue
            self.fragments.pop(key,None)
            message=self.dvr.codec.decode(data)
            self.executor.submit(self.process,key,message)

def main():
    logging.basicConfig(level=logging.INFO,format='%(asctime)s %(message)s')
    if Path('/etc/opente3/host.json').is_file():
        from debian_config import read_settings, connection_environment
        os.environ.update(connection_environment(read_settings()))
        os.environ.setdefault('OPENTE3_TRANSLATION_DATA','/var/lib/opente3')
    root=data_root();dvr=Dvr(configured_source(),root)
    try:dvr.permission()
    except ValueError:
        # A playback-only Jellyfin account can still serve VOD and guide data.
        # Keep the scheduler bridge alive so it does not restart in a tight
        # loop. Recording requests perform the same permission check and return
        # the normal scheduler failure response.
        LOG.info('OPENTE3_DVR_RECORDING_DISABLED permission=management')
    while True:
        bus=None
        try:
            session=json.loads((root/'viewer-session.json').read_text())['session_id']
            info=json.loads((root/'linuxfs/sessions'/session/'namespace.json').read_text())
            namespace=Path('/proc')/str(info['child_pid'])/'root'
            candidates=list((namespace/'var/tmp').glob('S_EventSwitcherSocket*'))
            if len(candidates)!=1:raise OSError('Firmware bus not ready')
            bus=Bus(candidates[0]);Server(bus,candidates[0],dvr).run()
        except (OSError,ValueError,KeyError) as error:
            LOG.info('OPENTE3_DVR_BUS_WAIT %s',type(error).__name__)
            time.sleep(1)
        finally:
            if bus:bus.close()

if __name__=='__main__':main()
