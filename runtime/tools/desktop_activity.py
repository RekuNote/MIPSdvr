"""Bounded native watching/recording status for the paired Desktop API.

Never use a highlighted item, Jellyfin recording inventory or host SQLite for
these facts. The original firmware's MAIN output and read-only SQLite plugin
supply the snapshot. HTTP requests only inspect a lease-aware background cache.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import copy
import json
import math
import os
from pathlib import Path
import re
import tempfile
import threading
import time
import unicodedata
import uuid


SCRIPT = r'''
proc actGet {value key {fallback {}}} {
 catch {array unset row}
 if {[catch {array set row $value}] || ![info exists row($key)]} {return $fallback}
 return $row($key)
}
proc actHex {value {maximum 256}} {
 if {[string length $value]>$maximum} {set value [string range $value 0 [expr {$maximum-1}]]}
 binary scan [encoding convertto utf-8 $value] H* hex
 if {$hex eq {}} {return -}
 return $hex
}
proc actBool {value} {expr {$value eq {1} || $value eq {true}}}
proc actNumber {value {fallback 0}} {
 if {![regexp {^[0-9]{1,18}$} $value]} {return $fallback}
 return $value
}
proc actProgramTitle {showing} {
 set program [actGet $showing program]
 return [actGet $program title]
}
proc actOpen {name path} {
 if {![file exists $path]} {return 0}
 if {[catch {
  sqlite3 $name $path -readonly 1 -create 0
  $name eval {PRAGMA query_only=ON}
  if {[$name onecolumn {PRAGMA query_only}]!=1} {error READ_ONLY}
  $name timeout 80
  $name progress 500 {expr {[clock seconds]>=$::actDeadline}}
 }]} {catch {$name close};return 0}
 return 1
}
set actNow [clock seconds]
set actDeadline [expr {$actNow+2}]
set watchAvailable 0
set watchType IDLE
set watchPicture 0
set watchPaused 0
set watchTitle {}
set watchChannel {}
set watchNumber {}
if {[catch {
 set output [tvidl serialtolist [tvbillboard get 10 7 tvidl]]
 if {[actGet $output .type] ne {TvVideoOutputStateList}} {error OUTPUT_TYPE}
 set state [lindex [actGet $output vOutputState] 0]
 set onnow [lindex [actGet $output vOutputOnNow] 0]
 if {[actGet $state .type] ne {TvVideoPlayerState}} {error STATE_TYPE}
 set watchAvailable 1
 set watchType [actGet $state videoType IDLE]
 if {![regexp {^[A-Z_]{1,32}$} $watchType]} {set watchType IDLE;set watchAvailable 0}
 set watchPicture [actBool [actGet $state fVideoDisplayed]]
 set speed [actGet $state nPlayModeSpeed]
 if {$speed eq {0}} {set watchPaused 1}
 set watchTitle [actProgramTitle [actGet $onnow showing]]
 if {$watchTitle eq {}} {set watchTitle [actProgramTitle [actGet [actGet $onnow recording] showing]]}
 set channel [actGet $onnow currentChannel]
 if {$channel eq {}} {set channel [actGet [actGet $onnow recording] npkChannelDefinition]}
 set watchChannel [actGet $channel strLongName [actGet $channel strCallSign]]
 set number [actGet $channel channelNumber]
 set major [actNumber [actGet $number major] -1]
 set minor [actNumber [actGet $number minor] 0]
 if {$major>0 && $major<100000} {
  set watchNumber $major
  if {$minor>0 && $minor<1000} {append watchNumber .$minor}
 }
}]} {set watchAvailable 0;set watchPicture 0;set watchTitle {}}
puts "OTACT_W\t$watchAvailable\t$watchType\t$watchPicture\t$watchPaused\t[actHex $watchTitle]\t[actHex $watchChannel 128]\t$watchNumber"
set pgReady [actOpen activityPg /db/PgDb.sqlite]
set npkReady [actOpen activityNpk /db/NpkDb.sqlite]
set recReady [actOpen activityRec /db/RecordingDb.sqlite]
set inputAvailable 0
set activeIds {}
if {[catch {
 set inputs [tvidl serialtolist [tvbillboard get 10 6 tvidl]]
 if {[actGet $inputs .type] ne {TvVideoInputStateList}} {error INPUT_TYPE}
 set states [actGet $inputs vInputState __MISSING__]
 if {$states eq {__MISSING__}} {error INPUT_FIELDS}
 if {[llength $states]>8} {error INPUT_BOUND}
 foreach input $states {
  if {[actGet $input .type] ne {TvVideoInputState}} {error INPUT_STATE_TYPE}
  # idLiveCache identifies a rolling tuner buffer, not an owned recording.
  # An original active idRecording is TvRecordingId: row ID in the high word.
  set encoded [actGet $input idRecording]
  if {$encoded eq {} || $encoded eq {0}} {continue}
  if {![regexp {^[0-9]{1,20}$} $encoded]} {error RECORDING_ID}
  set identity [expr {(wide($encoded)>>32)&0xffffffff}]
  if {$identity<=0 || $identity>2147483647} {error RECORDING_ID_RANGE}
  lappend activeIds $identity
 }
 set activeIds [lsort -unique -integer $activeIds]
 set inputAvailable 1
}]} {set activeIds {};set inputAvailable 0}
set recordAvailable 0
set recordCount 0
set recordRows {}
if {$recReady && $inputAvailable} {
 if {[catch {
  foreach activeId $activeIds {
   set dbState [activityRec onecolumn {SELECT state FROM recording WHERE recordingId=$activeId LIMIT 1}]
   if {$dbState eq {}} {error RECORDING_NOT_FOUND}
   if {$dbState!=3} {continue}
   activityRec eval {SELECT recordingId,state,startTime,stopTime FROM recording WHERE recordingId=$activeId AND state=3 LIMIT 1} r {
   set recordingId $r(recordingId)
   set first [expr {wide($recordingId)<<32}]
   set last [expr {(wide($recordingId)+1)<<32}]
   set programId {}
   set stationId {}
   activityRec eval {SELECT programId,stationId FROM vShowing WHERE recordingIdPosition>=$first AND recordingIdPosition<$last ORDER BY recordingIdPosition LIMIT 1} s {
    set programId $s(programId);set stationId $s(stationId)
   }
   set title {}
   if {$pgReady && [regexp {^[0-9]+$} $programId]} {
    catch {set title [activityPg onecolumn {SELECT title FROM program WHERE programId=$programId LIMIT 1}]}
   }
   set channel {}
   set number {}
   if {$npkReady && [regexp {^[0-9]+$} $stationId]} {
    catch {
     set found [activityNpk eval {SELECT majorNumber,minorNumber,stationName,callsign FROM MergedChannel WHERE stationId=$stationId AND minorNumber IN (-1,0) ORDER BY majorNumber LIMIT 2}]
     if {[llength $found]==4} {
      set number [lindex $found 0];set channel [lindex $found 2]
      if {$channel eq {}} {set channel [lindex $found 3]}
     }
    }
   }
   lappend recordRows "OTACT_R\t$recordingId\t$r(state)\t$r(startTime)\t$r(stopTime)\t[actHex $title]\t[actHex $channel 128]\t$number"
   }
  }
  set recordCount [llength $recordRows]
  set recordAvailable 1
 }]} {set recordRows {};set recordAvailable 0}
}
foreach row $recordRows {puts $row}
foreach database {activityRec activityPg activityNpk} {catch {$database progress 0 {}};catch {$database close}}
puts "OTACT_DONE\t[clock seconds]\t$recordAvailable\t$recordCount"
exit
'''


def clean(value, maximum=256):
    if not isinstance(value, str):
        return ''
    value=' '.join(unicodedata.normalize('NFKC',value).split())[:maximum]
    if re.search(r'https?://|[?&](?:token|api_key|access_token|auth)=',value,re.I):
        return ''
    return ''.join(c for c in value if not unicodedata.category(c).startswith('C'))


def text_hex(value, maximum=256):
    if value=='-':return ''
    if len(value)>maximum*8 or len(value)%2 or not re.fullmatch('[0-9a-f]*',value):
        raise ValueError('Invalid native activity text')
    return clean(bytes.fromhex(value).decode('utf-8'),maximum)


def inactive(pending=False):
    return dict(schema=1,watching=dict(active=False,available=False,title='',paused=False),
                recording_available=False,recordings=[],pending=pending,updated_at='')


def parse(output):
    if not isinstance(output,str) or len(output)>65536:
        raise ValueError('Native activity response exceeds bound')
    watch=None;records=[];done=None
    for line in output.splitlines():
        if not line.startswith('OTACT_'):continue
        fields=line.split('\t')
        if fields[0]=='OTACT_W' and len(fields)==8 and watch is None:
            _,available,kind,picture,paused,title,channel,number=fields
            if available not in ('0','1') or picture not in ('0','1') or paused not in ('0','1') or not re.fullmatch('[A-Z_]{1,32}',kind):
                raise ValueError('Invalid native output state')
            watch=dict(available=available=='1',kind=kind,picture=picture=='1',paused=paused=='1',
                       title=text_hex(title),channel=text_hex(channel,128),channel_number=clean(number,16))
        elif fields[0]=='OTACT_R' and len(fields)==8 and len(records)<8:
            _,identity,state,begin,end,title,channel,number=fields
            if any(not re.fullmatch('[0-9]{1,18}',v) for v in (identity,state,begin,end)):
                raise ValueError('Invalid native recording state')
            records.append(dict(id='tivo:rc.'+identity,state=int(state),start=int(begin),end=int(end),
                                title=text_hex(title),channel=text_hex(channel,128),channel_number=clean(number,16)))
        elif fields[0]=='OTACT_DONE' and len(fields)==4 and done is None:
            _,now,available,count=fields
            if not re.fullmatch('[0-9]{1,12}',now) or available not in ('0','1') or not re.fullmatch('[0-9]{1,8}',count):
                raise ValueError('Invalid native activity completion')
            done=int(now),available=='1',int(count)
        else:raise ValueError('Unexpected native activity row')
    if watch is None or done is None:raise ValueError('Incomplete native activity response')
    now,available,count=done
    if available and (count!=len(records) or len({r['id'] for r in records})!=len(records)):
        raise ValueError('Inconsistent native recording count')
    if any(row['state']!=3 for row in records):
        raise ValueError('Non-active native recording returned')
    return dict(watching=watch,recording_available=available,recordings=records if available else[],native_now=now)


def json_file(path, maximum=262144):
    if path.stat().st_size>maximum:raise ValueError('Oversized runtime state')
    value=json.loads(path.read_text())
    if not isinstance(value,dict):raise ValueError('Invalid runtime state')
    return value


def lease(data):
    try:
        view=json_file(data/'viewer-session.json',65536)
        identity=view.get('session_id','')
        if (view.get('running') is not True or not re.fullmatch(r'[A-Za-z0-9_-]{1,80}',identity)
                or view.get('engine','qemu-linux-user')!='qemu-linux-user'):
            return None
        return identity
    except (OSError,ValueError,TypeError):return None


def decoder(data, now):
    try:
        row=json_file(data/'native-video.status.json')
        at=float(row['observed_at'])
        if not math.isfinite(at) or not -.5<=now-at<=3 or row.get('visible') is not True or int(row.get('published_video_frames',0))<=0:
            return False,False
        held=(row.get('owner') is None and row.get('channel_change_mode')==3 and bool(row.get('window_input_mask')))
        active=row.get('owner') is not None and row.get('decode_thread_alive') is not False
        return active or held,bool(row.get('paused') is True or held)
    except (OSError,ValueError,TypeError,KeyError,OverflowError):return False,False


class NativeReader:
    def __init__(self,data):self.data=Path(data)
    def __call__(self,identity):
        if lease(self.data)!=identity:raise RuntimeError('Runtime lease changed')
        from linux_guest import execute
        body=SCRIPT+'\n# desktop_activity_request_'+uuid.uuid4().hex+'\n'
        with tempfile.NamedTemporaryFile('wb',prefix='opentivo-desktop-activity-',suffix='.tcl',delete=False) as script:
            path=Path(script.name);script.write(body.encode('utf-8'))
        try:
            result=parse(execute(path,timeout=6,session_id=identity))
        finally:
            path.unlink(missing_ok=True)
            # linux_guest's normal path removes its namespace copy. A timed-
            # out helper can leave that copy behind; remove only this request's
            # exact random-tagged bytes, never another probe or firmware file.
            expected=body.encode()
            folder=self.data/'linuxfs/sessions'/identity/'etc'
            for owned in sorted(folder.glob('opente3-live-probe-'+str(os.getpid())+'-*.tcl'))[-16:]:
                try:
                    if owned.stat().st_size==len(expected) and owned.read_bytes()==expected:owned.unlink()
                except OSError:pass
        if lease(self.data)!=identity:raise RuntimeError('Runtime lease changed')
        return result


class NativeActivity:
    def __init__(self,data,reader=None,clock=time.monotonic,wall=time.time):
        self.data=Path(data);self.reader=reader or NativeReader(self.data);self.clock=clock;self.wall=wall
        self.pool=ThreadPoolExecutor(max_workers=1,thread_name_prefix='Native DVR activity')
        self.lock=threading.Lock();self.future=None;self.identity=None;self.value=None;self.at=0
        self.last_attempt=float('-inf')
        self.interested_until=0;self.wake=threading.Event();self.stopped=threading.Event();self.refresher=None

    def _read(self,identity):
        return identity,self.reader(identity),self.clock()

    def _advance(self,current,now):
        if current!=self.identity:
            self.identity=current;self.value=None;self.at=0;self.last_attempt=float('-inf')
        if self.future is not None and self.future.done():
            try:
                identity,value,finished=self.future.result()
                if identity==current and current is not None:
                    self.value=value;self.at=finished
            except Exception:
                self.value=None;self.at=now
            self.future=None
        if current is not None and not self.stopped.is_set() and self.future is None and now-self.last_attempt>=1 and (self.value is None or now-self.at>=1):
            self.last_attempt=now
            self.future=self.pool.submit(self._read,current)

    def _refresh(self):
        # Desktop polls every five seconds. Refresh between those requests so a
        # three-second freshness limit cannot make every poll miss the snapshot.
        # No firmware work runs until an authenticated caller has shown interest,
        # and native polling stops fifteen seconds after the last request.
        while not self.stopped.is_set():
            with self.lock:interested=self.clock()<=self.interested_until
            if interested:
                current=lease(self.data);now=self.clock()
                with self.lock:self._advance(current,now)
            self.wake.wait(.5 if interested else None);self.wake.clear()

    def status(self):
        current=lease(self.data);now=self.clock()
        with self.lock:
            if self.stopped.is_set():return inactive()
            self.interested_until=now+15
            if self.refresher is None:
                self.refresher=threading.Thread(target=self._refresh,name='Native DVR activity refresh',daemon=True)
                self.refresher.start()
            self.wake.set();self._advance(current,now)
            if current is None:return inactive()
            if self.value is None or not 0<=now-self.at<=3:return inactive(self.future is not None)
            value=copy.deepcopy(self.value)
            fresh,pause=decoder(self.data,now)
            for app in ('youtube','netflix'):
                if (self.data/app/'control/active').exists():fresh=False
            native=value['watching'];title=clean(native.get('title'))
            known=native.get('available') is True
            active=known and native.get('picture') is True and native.get('kind') in ('LIVE_TV','RECORDING','URL_STREAM','VOD_STREAM','IP_STREAM') and bool(title) and fresh
            watching=dict(available=known and (bool(title) or native.get('kind')=='IDLE'),active=bool(active),
                          title=title if active else '',paused=bool(active and (pause or native.get('paused'))))
            if active:
                watching.update(kind=native['kind'],channel=clean(native.get('channel'),128),channel_number=clean(native.get('channel_number'),16))
            rows=[]
            for row in value['recordings']:
                if row['state']==3:
                    rows.append(dict(id=row['id'],active=True,title=clean(row['title']),title_available=bool(clean(row['title'])),
                                     channel=clean(row.get('channel'),128),channel_number=clean(row.get('channel_number'),16),
                                     start_time=row['start']))
            return dict(schema=1,watching=watching,recording_available=value['recording_available'],recordings=rows,
                        pending=self.future is not None,updated_at=datetime.fromtimestamp(self.wall(),timezone.utc).isoformat().replace('+00:00','Z'))

    def close(self):
        with self.lock:
            self.stopped.set();self.wake.set()
            self.pool.shutdown(wait=False,cancel_futures=True)
