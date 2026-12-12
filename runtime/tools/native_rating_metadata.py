"""Private candidate: real native rating identities, queried by original tivosh.

Called by the fixed root worker. The unprivileged catalog must already have
resolved an authorized playable item and supply the exact current session lease.
This module never fabricates an fsid or writes UserDb.thumbs.
"""
from contextlib import contextmanager
from pathlib import Path
import json,os,re,stat,subprocess,tempfile,time,uuid


def _text(value):
    return '[encoding convertfrom utf-8 [binary format H* {'+str(value).encode().hex()+'}]]'


def identity(item,provider):
    if item.get('Type') not in ('Movie','Episode'):raise ValueError('Only resolved playable movies and episodes')
    if not isinstance(provider,str) or not 1<=len(provider)<=128:raise ValueError('Provider scope required')
    item_id=uuid.UUID(item['Id']).hex
    episode=item['Type']=='Episode'
    title=(item.get('SeriesName') if episode else None) or item.get('Name')
    if not isinstance(title,str) or not title.strip() or len(title)>1000:raise ValueError('Bounded title required')
    if episode:
        parent=item.get('SeriesId')
        anchor='series:'+uuid.UUID(parent).hex if parent else 'episode:'+item_id
    else:
        ids=item.get('ProviderIds') or {};ids=ids if isinstance(ids,dict) else {}
        imdb=str(ids.get('Imdb') or '').strip().lower();tmdb=str(ids.get('Tmdb') or '').strip()
        if re.fullmatch(r'tt[0-9]{4,12}',imdb):anchor='movie:imdb:'+imdb
        elif re.fullmatch(r'[1-9][0-9]{0,11}',tmdb):anchor='movie:tmdb:'+tmdb
        else:anchor='movie:'+item_id
    scope=uuid.uuid5(uuid.NAMESPACE_URL,'OpenTE3/NativeRatings/Provider/'+provider).hex
    key=uuid.uuid5(uuid.NAMESPACE_URL,'OpenTE3/NativeRatings/'+scope+'/'+anchor).hex
    year=item.get('ProductionYear');year=year if type(year) is int and 1000<=year<=9999 and not episode else 0
    return dict(scope=scope,key=key,item_id=item_id,title=title,episode=episode,year=year,
                episode_title=item.get('Name') if episode else '',description=str(item.get('Overview') or '')[:4000])


TCL=r'''
set db [dbopen /]
proc ownedObject {path kind} {
 global db
 if {[catch {set object [db $db open $path]}]} {
  set object [db $db create $kind]
  set fsid [dbobj $object fsid]
  dbobj $object set Path $path
  dbobj $object set ServerId $fsid
  dbobj $object set TmsId TS$fsid
 } else {
  set fsid [dbobj $object fsid]
  if {[dbobj $object type] ne $kind || [dbobj $object get -noerror ServerId] ne "$fsid" ||
      [dbobj $object get -noerror TmsId] ne "TS$fsid"} {error OPENTE3_RATING_FOREIGN_OBJECT}
 }
 if {![string is integer -strict $fsid] || $fsid<=0 || $fsid>=2147483648} {error OPENTE3_RATING_FSID_RANGE}
 return [list $object $fsid]
}
for {set attempt 0} {1} {incr attempt} {
 if {![catch {
  transaction {
   foreach {series seriesId} [ownedObject $seriesPath Series] break
   dbobj $series set Title $title
   dbobj $series set ShortTitle $title
   dbobj $series set Episodic $episode
   dbobj $series set GuideSource 0
   foreach {program programId} [ownedObject $programPath Program] break
   dbobj $program set Title $title
   dbobj $program set EpisodeTitle $episodeTitle
   dbobj $program set Description $description
   dbobj $program set IsEpisode $episode
   dbobj $program set ShowType $showType
   dbobj $program set Series $series
   if {$year>0} {dbobj $program set MovieYear $year} else {dbobj $program remove MovieYear}
  }
 } message]} {break}
 if {$attempt>=8 || ![string match *LOCK_CONFLICT* $message]} {error $message}
 after [expr {100+$attempt*50}]
}
sqlite3 pg /db/PgDb.sqlite
pg timeout 15000
set now [clock seconds]
set localId [expr {(wide(32766)<<48)|wide($programId)}]
pg eval {BEGIN IMMEDIATE}
if {[catch {
 pg eval {INSERT OR IGNORE INTO series(seriesId,nThumbs) VALUES($seriesId,0)}
 pg eval {UPDATE series SET title=$title,indexedTitle=$title,episodic=$episode,shortTitle=$title,serverId=$seriesId,objectVersion=1 WHERE seriesId=$seriesId}
 pg eval {INSERT OR IGNORE INTO program(programId,objectVersion,receiveTime,serverId,tmsId,bits,title,showType,episodeTitle,isEpisode,guideSource,seriesId,movieYear) VALUES($programId,1,$now,$programId,$localId,0,$title,$showType,$episodeTitle,$episode,0,$seriesId,NULLIF($year,0))}
 pg eval {UPDATE program SET title=$title,episodeTitle=$episodeTitle,showType=$showType,isEpisode=$episode,seriesId=$seriesId,movieYear=NULLIF($year,0) WHERE programId=$programId}
 pg eval {INSERT OR REPLACE INTO programDetail(programId,description,shortDescription) VALUES($programId,$description,$description)}
} message]} {pg eval {ROLLBACK};error $message}
pg eval {COMMIT}
pg close
dbclose $db
# Native service performs current UserDb.thumbs lookup while marshalling
# Program.Series.vThumbData. No packed thumbsness encoding is copied here.
# TvSqlMarshallers::ObjectIdToString omits subId when it is -1. Its parser
# rejects negative numeric tokens, so "$programId/-1" is not a valid name.
set request [list .type TvPvrRecordingDataServiceRequest objectName "$programId" objectType PROGRAM fNoPpvInfoRequested true fCheckParentalControl false]
set wire [tvbus simplecall TvPvrRecordingDataServiceProtocol [tvidl listtoserial $request]]
binary scan $wire H* encoded
puts "OPENTE3_NATIVE_RATING_PROGRAM series=$seriesId program=$programId wire=$encoded"
flush stdout
exit
'''


def script(item,provider):
    value=identity(item,provider);base='/OpenTE3/Jellyfin/NativeRatings/'+value['scope']
    variables=dict(seriesPath=base+'/Series/'+value['key'],programPath=base+'/Programs/'+value['item_id'],
        title=value['title'],episodeTitle=value['episode_title'],description=value['description'],
        episode=int(value['episode']),showType=5 if value['episode'] else 8,year=value['year'])
    return '\n'.join('set '+name+' '+_text(value) for name,value in variables.items())+'\n'+TCL


def response(output,codec):
    rows=re.findall(r'^OPENTE3_NATIVE_RATING_PROGRAM series=([0-9]+) program=([0-9]+) wire=([0-9a-f]+)$',output,re.M)
    if len(rows)!=1:raise ValueError('Missing unique native rating response')
    series_id,program_id,wire=rows[0];series_id=int(series_id);program_id=int(program_id)
    if not 0<series_id<2**31 or not 0<program_id<2**31 or series_id==program_id or len(wire)>131072:
        raise ValueError('Invalid native rating response bounds')
    value=codec.decode(bytes.fromhex(wire))
    if value.get('.type')!='TvPvrRecordingDataServiceResponse':
        # Preserve the native error discriminator/status for an owned probe,
        # without logging item metadata or an unbounded decoded response.
        kind=value.get('.type');status=value.get('status')
        kind=kind if isinstance(kind,str) and re.fullmatch(r'[A-Za-z0-9_]{1,100}',kind) else 'unknown'
        detail='type='+kind
        if type(status) is int and 0<=status<2**32:detail+=', status='+str(status)
        raise ValueError('Native rating service refused request ('+detail+')')
    program=value.get('program') or {};series=program.get('series') or {}
    # SQL Series IDs are uint64 and MarshalSeriesFromRow passes their raw
    # words (0, seriesId) to the original DbObjectId formatter. Retain the
    # genuine returned name: the native preference service needs "0/<id>".
    if program.get('objectName')!=str(program_id) or series.get('objectName')!='0/'+str(series_id):
        raise ValueError('Native rating object identities changed')
    if series.get('serverId')!=str(series_id):raise ValueError('Native rating server identity mismatch')
    thumbs=series.get('vThumbData')
    if not isinstance(thumbs,list) or len(thumbs)>8:raise ValueError('Invalid native rating data')
    for thumb in thumbs:
        if thumb.get('.type')!='TvDbThumbsInfo' or thumb.get('type') not in (0,1,2,3) or type(thumb.get('nThumb')) is not int or not -3<=thumb['nThumb']<=3:
            raise ValueError('Invalid native rating value')
    return program


class NativeRatingMetadata:
    def __init__(self,root,*,executor=None,ready=None,codec=None,state_root=None):
        self.root=Path(root).resolve();self.executor=executor;self.ready=ready;self.codec=codec
        self.state_root=Path(state_root) if state_root is not None else self.root/'native-rating-metadata'

    def lease(self,session_id):
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,80}',session_id):raise RuntimeError('Invalid runtime lease')
        view=json.loads((self.root/'viewer-session.json').read_text())
        if not view.get('running') or view.get('session_id')!=session_id:raise RuntimeError('Runtime session changed')
        if self.ready is None:
            from dvr_lineup import startup_complete
            ready=startup_complete(self.root,session_id)
        else:ready=self.ready(self.root,session_id)
        if not ready:raise RuntimeError('Native startup has not completed')

    @contextmanager
    def writer(self):
        # Serializes this helper's provisioners. Other native services retain
        # original MFS/SQLite locking; this is not a global firmware-writer lock.
        import fcntl
        path=self.state_root
        path.mkdir(parents=True,exist_ok=True,mode=0o700)
        info=path.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid!=os.geteuid() or info.st_mode&0o077:
            raise RuntimeError('Rating state directory ownership')
        descriptor=os.open(path/'writer.lock',os.O_CREAT|os.O_RDWR|os.O_CLOEXEC|os.O_NOFOLLOW,0o600)
        try:
            info=os.fstat(descriptor)
            if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.geteuid() or info.st_mode&0o077:
                raise RuntimeError('Rating writer lock ownership')
            deadline=time.monotonic()+10
            while True:
                try:fcntl.flock(descriptor,fcntl.LOCK_EX|fcntl.LOCK_NB);break
                except BlockingIOError:
                    if time.monotonic()>=deadline:raise RuntimeError('Rating writer is busy')
                    time.sleep(.02)
            yield path
        finally:os.close(descriptor)

    def program(self,item,provider,session_id):
        body=script(item,provider);self.lease(session_id)
        with self.writer() as state:
            self.lease(session_id)
            unresolved=state/'unresolved-tcl-timeout'
            if unresolved.exists():raise RuntimeError('Previous native Tcl timeout is unresolved')
            execute=self.executor
            if execute is None:
                from linux_guest import DATA,execute
                if DATA.resolve()!=self.root:raise RuntimeError('Native Tcl executor belongs to another data root')
            codec=self.codec
            if codec is None:
                from idl_wire import Codec
                codec=Codec(self.root/'linuxfs/firmware/tvlib/idl/all.tvbin')
            descriptor,name=tempfile.mkstemp(prefix='provision-',suffix='.tcl',dir=state)
            try:
                with os.fdopen(descriptor,'w',encoding='ascii') as stream:stream.write(body)
                try:output=execute(Path(name),timeout=30,session_id=session_id)
                except subprocess.TimeoutExpired:
                    # The existing executor may leave a namespace child after
                    # its nsenter parent times out. Refuse our own next writer
                    # until the task-owned child has been independently checked.
                    unresolved.write_text('Native Tcl completion was not confirmed.\n')
                    raise
                self.lease(session_id)
                return response(output,codec)
            finally:Path(name).unlink(missing_ok=True)
