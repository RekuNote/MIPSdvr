"""Bounded Jellyfin EPG import using native MFS objects and the original PgDb.

No layout, font or screen code is generated. The original guide and metadata
service read the same imported station/programme identities.
"""
import argparse
from datetime import datetime,timedelta,timezone
from pathlib import Path
import uuid
import re
from jellyfin_source import configured_source
from jellyfin_guide import allocate_numbers
from prepare_epg_probe import text
from native_genres import TCL as GENRE_PROCEDURES,programme_labels
from native_display_text import display_text
from epg_titles import programme_title,showing_bits as programme_bits


class ProgrammeWindow(list):
    """A complete provider window retained by the refresher's local cache."""
    def __init__(self,window):
        super().__init__();self.window=window


# Actual Premiere schema: showing has no DELETE trigger. Deleting schedule
# invokes soClobberSchedule; deleting program invokes poClobberProgram. Never
# reconcile those objects or MFS here, and retain all recording references.
RECONCILE_SQL = '''DELETE FROM showing
 WHERE stationId=$stationFsid AND (stationTime>>32)=CAST($stationFsid AS INTEGER)
 AND startTime<$windowEnd AND endTime>$windowStart
 AND stationTime NOT IN (SELECT stationTime FROM opente3EpgExpected)
 AND programId IN (SELECT programId FROM program WHERE (tmsId>>48)=32766 AND serverId=programId)
 AND programId NOT IN (SELECT programId FROM opente3EpgRecorded)'''

RECONCILE_PROCEDURES = r'''
proc opente3ReconcileShowings {stationFsid windowStart windowEnd rows major} {
 if {$windowStart<=0 || $windowEnd<=$windowStart || $windowEnd-$windowStart>28800} {return}
 pg eval {CREATE TEMP TABLE IF NOT EXISTS opente3EpgExpected(stationTime INTEGER PRIMARY KEY)}
 pg eval {CREATE TEMP TABLE IF NOT EXISTS opente3EpgRecorded(programId INTEGER PRIMARY KEY)}
 pg eval {DELETE FROM opente3EpgExpected}
 pg eval {DELETE FROM opente3EpgRecorded}
 foreach row $rows {
  set begin [lindex $row 2]
  set stationTime [expr {(wide($stationFsid)<<32)|wide($begin)}]
  pg eval {INSERT OR IGNORE INTO opente3EpgExpected VALUES($stationTime)}
 }
 # Missing/busy/unreadable reference data cannot authorize guide deletion.
 # All past/current/future recordings protect their programme ID, regardless
 # of station. This opens only the original read-only SQLite interface.
 set ready 0
 if {[file exists /db/RecordingDb.sqlite]} {
  set ::opente3EpgReferenceDeadline [expr {[clock seconds]+2}]
  catch {
   sqlite3 opente3EpgRecordings /db/RecordingDb.sqlite -readonly 1 -create 0
   opente3EpgRecordings timeout 80
   opente3EpgRecordings progress 500 {expr {[clock seconds]>=$::opente3EpgReferenceDeadline}}
   opente3EpgRecordings eval {PRAGMA query_only=ON}
   if {[opente3EpgRecordings onecolumn {PRAGMA query_only}]!=1} {error RECORDING_READ_ONLY}
   set references 0
   opente3EpgRecordings eval {SELECT DISTINCT programId FROM vShowing WHERE programId IS NOT NULL LIMIT 10001} reference {
    if {[incr references]>10000 || ![regexp {^[0-9]{1,18}$} $reference(programId)]} {error RECORDING_REFERENCE_BOUND}
    set recordedProgram $reference(programId)
    pg eval {INSERT OR IGNORE INTO opente3EpgRecorded VALUES($recordedProgram)}
   }
   set ready 1
  }
  catch {opente3EpgRecordings close}
 }
 if {!$ready} {
  puts "OPENTE3_NATIVE_EPG_RECONCILE number=$major skipped=recording-reference-unavailable"
  return
 }
 pg eval {@RECONCILE_SQL@}
 puts "OPENTE3_NATIVE_EPG_RECONCILE number=$major removed=[pg changes]"
}
'''.replace('@RECONCILE_SQL@',RECONCILE_SQL)


PLACEHOLDER_OVERVIEW='No programme information is available for this channel.'
PLACEHOLDER_MINIMUM=600   # shorter gaps would only add slivers to the Guide


def placeholder_title(name):
    """The channel's own name without source tags such as [Not 24/7]."""
    original=programme_title(name or '');title=original
    while True:
        updated=re.sub(r'\s*(\[[^\[\]]*\]|\([^()]*\))\s*$','',title)
        if updated==title or not updated:break
        title=updated
    return title or original or 'Unknown channel'


def placeholder_gaps(listed,window_start,window_end):
    """Whole-hour pieces of the window that no provider listing covers.

    Without a showing the original banner says "Title Not Found". Pieces
    follow clock hours and the hour-aligned window, so they stay identical
    between refreshes until real listings arrive and replace them.
    """
    gaps=[];at=window_start
    for begin,end in sorted((max(b,window_start),min(e,window_end)) for b,e in listed if e>window_start and b<window_end):
        if begin>at:gaps.append((at,begin))
        at=max(at,end)
    if at<window_end:gaps.append((at,window_end))
    pieces=[]
    for begin,end in gaps:
        while begin<end:
            edge=min(end,(begin//3600+1)*3600)
            if edge-begin>=PLACEHOLDER_MINIMUM:pieces.append((begin,edge))
            begin=edge
    return pieces


def movie_year(item):
    """A malformed source year is unknown, never a native banner suffix.

    TvBannerTextUtil::GetProgramTitle formats MovieYear directly. In the
    configured guide a movie's ProductionYear was integer1, producing `(1)`.
    Keep real four-digit facts, excluding bools and guessed/coerced values.
    """
    value=item.get('ProductionYear')
    return value if type(value) is int and 1000<=value<=9999 else 0


def series_identity(item,provider):
    """A series survives EPG airing-ID changes and stays within its provider."""
    if item.get('IsMovie'):
        # The original banner rates Program.Series even for movies. A movie
        # gets its own non-episodic native Series, preserving Program identity,
        # ShowType, movie year and genres. Prefer a stable movie-provider ID;
        # absent one, retain the exact source programme UUID rather than
        # sharing the rating of another same-title film or a channel bucket.
        raw_title=item['Name']
        ids=item.get('ProviderIds') or {}
        imdb=str(ids.get('Imdb') or '').strip().lower() if isinstance(ids,dict) else ''
        tmdb=str(ids.get('Tmdb') or '').strip() if isinstance(ids,dict) else ''
        if re.fullmatch(r'tt[0-9]{4,12}',imdb):identity='imdb:'+imdb
        elif re.fullmatch(r'[1-9][0-9]{0,11}',tmdb):identity='tmdb:'+tmdb
        else:identity='program:'+uuid.UUID(item['Id']).hex
        identity='movie:'+identity
    else:
        raw_title=item.get('SeriesName') or item['Name']
        identity=('id:'+str(item['SeriesId'])) if item.get('SeriesId') else 'title:'+' '.join(raw_title.split()).casefold()
    title=programme_title(raw_title)
    key=uuid.uuid5(uuid.NAMESPACE_URL,'OpenTE3/Jellyfin/Series/'+provider+'/'+identity).hex
    # Original TvProgramFormatUtil::IndexTitle (0x23d0660) moves English
    # leading articles to a comma suffix, retaining the title's spelling.
    indexed=title
    for article in ('the ','an ','a '):
        if title[:len(article)].lower()==article:
            indexed=title[len(article):]+', '+title[:len(article)-1];break
    return key,title,indexed


PROCEDURES = r'''
sqlite3 npk /db/NpkDb.sqlite
sqlite3 pg /db/PgDb.sqlite
npk timeout 15000
pg timeout 15000
# Upgrade earlier native imports whose guide rows predate FTS maintenance.
# Existing index rows and non-local TiVo programme identities are preserved.
pg eval {INSERT INTO keyword (docid,title,episodeTitle,description) SELECT p.programId,p.title,p.episodeTitle,d.description FROM program p LEFT JOIN programDetail d ON d.programId=p.programId WHERE (p.tmsId>>48)=32766 AND p.serverId=p.programId AND NOT EXISTS(SELECT 1 FROM keyword k WHERE k.docid=p.programId)}
set catalogueCount [npk onecolumn {SELECT COUNT(*) FROM CsChannel}]
set db [dbopen /]
rename transaction opente3OriginalTransaction
proc transaction {body} {
 for {set attempt 0} {1} {incr attempt} {
  if {![catch {uplevel 1 [list opente3OriginalTransaction $body]} result]} {return $result}
  if {$attempt>=30 || ![string match *LOCK_CONFLICT* $result]} {error $result $::errorInfo $::errorCode}
  after [expr {100+$attempt*50}]
 }
}
set imported 0
set stations 0
proc importStation {identity major minor callsign programmes {windowStart 0} {windowEnd 0}} {
 global db imported stations catalogueCount
 set rawIds [npk eval {SELECT channelId FROM CsChannel WHERE channelSourceId=1 AND majorNumber=$major AND minorNumber=$minor}]
 if {[llength $rawIds]!=1} {error "Expected exactly one native source channel: $major"}
 set rawChannelId [lindex $rawIds 0]
 set path /OpenTE3/Jellyfin/Stations/$identity
 transaction {
  if {[catch {set station [db $db open $path]}]} {
   set station [db $db create Station]
   dbobj $station set Path $path
   dbobj $station set ServerId OpenTE3JellyfinStation$identity
  }
  dbobj $station set Name $callsign
  dbobj $station set CallSign $callsign
  set stationFsid [dbobj $station fsid]
  if {[dbobj $station get ServerId] ne "OpenTE3JellyfinStation$identity"} {error OPENTE3_FOREIGN_STATION}
 }
 set rows {}
 foreach item $programmes {
  foreach {key begin end title episode overview isEpisode isLive year showingBits seriesKey seriesTitle indexedTitle genreLabels} $item break
  set day [expr {$begin/86400}]
  set programPath /OpenTE3/Jellyfin/Programs/$key
  set dayPath /OpenTE3/Jellyfin/StationDays/$identity-$day
  transaction {
   set station [db $db open $path]
   if {[catch {set program [db $db open $programPath]}]} {
    set program [db $db create Program]
    dbobj $program set Path $programPath
    dbobj $program set ServerId OpenTE3JellyfinProgram$key
   }
   set genreLabels [opente3MergeProgrammeGenres $program $genreLabels]
   dbobj $program set Title $title
   dbobj $program set EpisodeTitle $episode
   dbobj $program set Description $overview
   dbobj $program set IsEpisode $isEpisode
   set showType [expr {$isEpisode ? 5 : 8}]
   dbobj $program set ShowType $showType
   if {$year>0} {dbobj $program set MovieYear $year} else {dbobj $program remove MovieYear}
   set programId [dbobj $program fsid]
   dbobj $program set TmsId TS$programId
   set seriesId {}
   set seriesGenres {}
   if {$seriesKey ne ""} {
    set seriesPath /OpenTE3/Jellyfin/Series/$seriesKey
    if {[catch {set series [db $db open $seriesPath]}]} {
     set series [db $db create Series]
     dbobj $series set Path $seriesPath
     dbobj $series set ServerId OpenTE3JellyfinSeries$seriesKey
    }
    set seriesId [dbobj $series fsid]
    dbobj $series set TmsId TS$seriesId
    dbobj $series set Title $seriesTitle
    dbobj $series set ShortTitle $seriesTitle
    dbobj $series set Episodic $isEpisode
    dbobj $series set GuideSource 0
    set seriesGenres [opente3MergeSeriesGenres $series $genreLabels]
    dbobj $program set Series $series
   }
   if {[catch {set stationDay [db $db open $dayPath]}]} {
    set stationDay [db $db create StationDay]
    dbobj $stationDay set Path $dayPath
    dbobj $stationDay set Station $station
    dbobj $stationDay set Day $day
    dbobj $stationDay set StartTime 0
    dbobj $stationDay set Duration 86400
   }
   set showing {}
   foreach candidate [dbobj $stationDay get Showing] {
    if {[dbobj $candidate get Time]==$begin%86400} {set showing $candidate;break}
   }
   if {$showing eq ""} {
    set showing [db $db createsub Showing $stationDay]
    dbobj $stationDay add Showing $showing
   }
   dbobj $showing set Program $program
   dbobj $showing set Station $station
   dbobj $showing set Date $day
   dbobj $showing set Time [expr {$begin%86400}]
   dbobj $showing set Reason 1
   dbobj $showing set Bits $showingBits
   dbobj $showing set Duration [expr {$end-$begin}]
   set scheduleId [dbobj $stationDay fsid]
  }
  lappend rows [list $programId $scheduleId $begin $end $title $episode $overview $isEpisode $isLive $year $showingBits $seriesId $seriesTitle $indexedTitle $genreLabels $seriesGenres]
 }
 set criteria [list .type TvNpkChannelDefinition channelNumber [list .type TvBusChannelNumberV2 major $major]]
 set query [list .type TvNpkChannelFindRequest channelSearchCriteria $criteria eDefinitionFlags ALL fFindOnlyOneChannel true]
 array set found [tvidl serialtolist [tvbus simplecall TvNpkChannelFindQuery [tvidl listtoserial $query]]]
 if {$found(eStatus) ne "OK" || [llength $found(vChannels)]!=1} {error "Native channel lookup failed: $major"}
 array set channel [lindex $found(vChannels) 0]
 set desiredStation [expr {(wide($stationFsid)<<32)|wide(4294967295)}]
 set actual [npk onecolumn {SELECT stationId FROM CsChannel WHERE channelSourceId=1 AND channelId=$rawChannelId}]
 set merged [npk onecolumn {SELECT stationId FROM MergedChannel WHERE majorNumber=$major AND minorNumber=$minor}]
 array set result {eStatus UNCHANGED}
 # Programme refreshes must not re-publish an unchanged native channel.
 # CreateReal emits lineup changes; only use it to repair a link or name.
 if {$actual!=$stationFsid || $merged!=$stationFsid ||
     ![info exists channel(idStation)] || $channel(idStation)!=$desiredStation ||
     ![info exists channel(strCallSign)] || $channel(strCallSign) ne $callsign ||
     ![info exists channel(strLongName)] || $channel(strLongName) ne $callsign} {
  set channel(idChannel) $rawChannelId
  set channel(idStation) $desiredStation
  set channel(strCallSign) $callsign
  set channel(strLongName) $callsign
  set request [list .type TvNpkChannelCreateRealRequest channel [array get channel] fSaveChannel true]
  set reply [tvbus simplecall TvNpkChannelCreateRealQuery [tvidl listtoserial $request]]
  array set result [tvidl serialtolist $reply]
 }
 # This firmware returns CREATE_REAL_FAILURE when its final public-ID lookup
 # receives a source ID. Validate the actual source and merged records instead.
 set actual [npk onecolumn {SELECT stationId FROM CsChannel WHERE channelSourceId=1 AND channelId=$rawChannelId}]
 set merged [npk onecolumn {SELECT stationId FROM MergedChannel WHERE majorNumber=$major AND minorNumber=$minor}]
 if {$actual!=$stationFsid || $merged!=$stationFsid || [npk onecolumn {SELECT COUNT(*) FROM CsChannel}]!=$catalogueCount} {
  error "Native station link validation failed: $major"
 }
 pg eval {BEGIN IMMEDIATE}
 if {[catch {
  array set schedules {}
  array set programs {}
  foreach row $rows {
   foreach {programId scheduleId begin end title episode overview isEpisode isLive year showingBits seriesId seriesTitle indexedTitle genreLabels seriesGenres} $row break
   set stationTime [expr {(wide($stationFsid)<<32)|wide($begin)}]
   set dayStart [expr {($begin/86400)*86400}]
   # Original DbUtil::ConvertTmsIdStringToLong("TS<fsid>") uses the native
   # internal TiVo namespace 0x7ffe, rather than an external TMS identifier.
   # A missing/zero ID asserts in the original detailed-banner marshaller.
   set localId [expr {(wide(32766)<<48)|wide($programId)}]
   if {$seriesId ne ""} {
    # UPDATE preserves native thumbs and avoids ClobberSeries' DELETE trigger
    # when a guide refresh encounters an existing OnePass series.
    pg eval {INSERT OR IGNORE INTO series (seriesId,nThumbs) VALUES($seriesId,0)}
    pg eval {UPDATE series SET title=$seriesTitle,indexedTitle=$indexedTitle,episodic=$isEpisode,shortTitle=$seriesTitle,serverId=$seriesId,objectVersion=1 WHERE seriesId=$seriesId}
    opente3ProjectGenres series $seriesId $seriesGenres
   }
   if {![info exists programs($programId)]} {
    set showType [expr {$isEpisode ? 5 : 8}]
    pg eval {INSERT OR REPLACE INTO program (programId,objectVersion,receiveTime,serverId,tmsId,bits,title,showType,episodeTitle,isEpisode,guideSource,seriesId,movieYear) VALUES($programId,1,$begin,$programId,$localId,0,$title,$showType,$episode,$isEpisode,0,NULLIF($seriesId,''),NULLIF($year,0))}
    pg eval {INSERT OR REPLACE INTO programDetail (programId,description,shortDescription) VALUES($programId,$overview,$overview)}
    # WishList uses the firmware's FTS4 index, not program.title directly.
    pg eval {INSERT OR REPLACE INTO keyword (docid,title,episodeTitle,description) VALUES($programId,$title,$episode,$overview)}
    opente3ProjectGenres program $programId $genreLabels
    set programs($programId) 1
   }
   # Replacing a StationDay invokes ClobberSchedule and erases every other
   # imported window that day. Keep its stable row across bounded refreshes.
   if {![info exists schedules($scheduleId)]} {
    pg eval {INSERT INTO schedule (scheduleId,objectVersion,stationId,start,end,beoSource) SELECT $scheduleId,1,$stationFsid,$dayStart,$dayStart+86400,0 WHERE NOT EXISTS(SELECT 1 FROM schedule WHERE scheduleId=$scheduleId)}
    set schedules($scheduleId) 1
   }
   pg eval {INSERT OR REPLACE INTO showing (stationTime,programId,startTime,endTime,stationDayServerId,stationId,partIndex,partCount,premiere,live,bits,reason,dontIndex,totalDuration,seriesId) VALUES($stationTime,$programId,$begin,$end,$scheduleId,$stationFsid,1,1,0,$isLive,$showingBits,1,0,$end-$begin,NULLIF($seriesId,''))}
  }
  opente3ReconcileShowings $stationFsid $windowStart $windowEnd $rows $major
  set checkTime [clock seconds]
  set actual [pg onecolumn {SELECT COUNT(*) FROM showing WHERE stationId=$stationFsid AND endTime>$checkTime}]
  if {$actual<1} {error OPENTE3_NO_CURRENT_SHOWINGS}
 } message]} {
  pg eval {ROLLBACK}
  # Listings can expire between preparing and running this script. Skip the
  # station rather than ending tivosh, which would reboot the firmware.
  if {$message eq "OPENTE3_NO_CURRENT_SHOWINGS"} {
   puts "OPENTE3_NATIVE_EPG_SKIP number=$major reason=no-current-showings"
   flush stdout
   dbclose $db
   set db [dbopen /]
   return
  }
  error $message
 }
 pg eval {COMMIT}
 incr imported [llength $rows];incr stations
 puts "OPENTE3_NATIVE_EPG_STATION number=$major programmes=[llength $rows] stations=$stations imported=$imported link_reply=$result(eStatus)"
 flush stdout
 # Release this station's MFS object handles between bounded imports.
 dbclose $db
 set db [dbopen /]
}
'''+RECONCILE_PROCEDURES


def prepare(source,output,hours=3,limit=1000,channel_number=None,channel_numbers=None,start=None,budget=None,first=(),skip=None):
    if not 1<=hours<=8 or not 1<=limit<=1000:
        raise ValueError('Native guide import needs 1–8 hours and at most 1000 channels')
    channels=[];channel_total=None
    for offset in range(0,10000,200):
        page=source.channels(offset,200);items=page.get('Items');total=page.get('TotalRecordCount')
        if (not isinstance(items,list) or type(total) is not int or total<0
                or channel_total is not None and total!=channel_total
                or len(items)!=min(200,max(0,total-offset))):
            raise ValueError('Incomplete native guide channel inventory')
        channel_total=total;channels.extend(items)
        if offset+len(items)>=total:break
    else:raise ValueError('Channel inventory exceeds import bound')
    entries=allocate_numbers(channels)
    providers={uuid.UUID(c['Id']).hex:c.get('_server',getattr(source,'provider_section','jellyfin')) for c in channels}
    if channel_number is not None:
        entries=[entry for entry in entries if entry['number']==(channel_number,0)]
        if len(entries)!=1:
            raise ValueError('Selected channel is not in the permitted Jellyfin inventory')
    if channel_numbers is not None:
        wanted=set(channel_numbers)
        entries=[entry for entry in entries if entry['number'][0] in wanted]
        if {entry['number'][0] for entry in entries}!=wanted:
            raise ValueError('Selected channels are not in the permitted Jellyfin inventory')
    if len(entries)>limit:raise ValueError('Native guide import exceeds channel bound')
    now=datetime.now(timezone.utc)
    # The original Guide queries the programme at its half-hour grid origin,
    # including the preceding show when the current one starts mid-column.
    # Import the leading hour too; visible transport-only cells otherwise have
    # no matching native showing and OK cannot resolve the selection.
    window_start=now.replace(minute=0,second=0,microsecond=0)-timedelta(hours=1)
    window_end=now+timedelta(hours=hours)
    if start is not None:
        window_start=max(window_start,start.replace(minute=0,second=0,microsecond=0))
        window_end=window_start+timedelta(hours=hours)
    # Guide sources accept at most eight hours per request (MultiSource drops
    # a longer request as unavailable), including the leading hour above.
    window_end=min(window_end,window_start+timedelta(hours=8))
    groups={e['id']:[] for e in entries}
    for offset in range(0,len(entries),20):
        ids=[e['id'] for e in entries[offset:offset+20]]
        expected=None;seen=set()
        for at in range(0,2000,200):
            page=source.programs(ids,window_start,window_end,at,200)
            items=page.get('Items');total=page.get('TotalRecordCount')
            if (page.get('Incomplete') or not isinstance(items,list) or type(total) is not int
                    or total<0 or expected is not None and total!=expected
                    or len(items)!=min(200,max(0,total-at))):
                raise ValueError('Incomplete native programme window')
            expected=total
            for item in items:
                identity=uuid.UUID(item['ChannelId']).hex
                key=identity,uuid.UUID(item['Id']).hex
                begin=datetime.fromisoformat(item['StartDate'].replace('Z','+00:00'))
                end=datetime.fromisoformat(item['EndDate'].replace('Z','+00:00'))
                if identity not in ids or key in seen or begin.tzinfo is None or end.tzinfo is None:
                    raise ValueError('Invalid native programme identity or time bounds')
                seen.add(key)
                # Jellyfin also returns listings that only touch the window's
                # edges (ending at its start, starting at its end). Those, and
                # empty or zero-length rows, cannot affect this window; one of
                # them must not stop every channel's guide from refreshing.
                if end<=begin or end<=window_start or begin>=window_end or not programme_title(item['Name']):continue
                groups[identity].append(item)
            if at+len(items)>=total:break
        else:raise ValueError('Native programme batch exceeds bound')
    from video_quality import read as quality_read,HD
    quality=quality_read()
    lines=[PROCEDURES,GENRE_PROCEDURES,
           'if {[catch {set genreReady [opente3BootstrapGenres]}]} {puts "OPENTE3_NATIVE_GENRE_BOOTSTRAP ready=0 failed=1"} elseif {!$genreReady} {puts "OPENTE3_NATIVE_GENRE_BOOTSTRAP ready=0 foreign=1"}']
    if budget:lines.append(f'set importDeadline [expr {{[clock seconds]+{int(budget)}}}]')
    if first:entries=sorted(entries,key=lambda e:(e['number'][0] not in first,e['number']))
    count=0;filled=0;active=[];records={};listed={}
    now_ts=int(now.timestamp())
    span=(int(window_start.timestamp()),int(window_end.timestamp()))
    for entry in entries:
        items=[]
        for item in groups[entry['id']]:
            begin=int(datetime.fromisoformat(item['StartDate'].replace('Z','+00:00')).timestamp())
            end=int(datetime.fromisoformat(item['EndDate'].replace('Z','+00:00')).timestamp())
            if end>begin and end>int(window_start.timestamp()):items.append((item,begin,end))
        # An absent EPG window should not prevent every other channel's native
        # banner metadata from loading. Later windows only extend real
        # listings; the current one also fills gaps with placeholders below.
        if not items and start is not None:continue
        programmes=ProgrammeWindow(span)
        for item,begin,end in items:
            key=uuid.UUID(item['Id']).hex
            year=movie_year(item)
            observed=quality.get(entry['id'])
            high_definition=bool(observed['bits']&HD) if observed else bool(item.get('IsHD'))
            showing_bits=programme_bits(item,high_definition)
            title=programme_title(item['Name'])
            if not title:continue
            series=series_identity(item,providers[entry['id']])
            series_fields=' '.join(text(value) for value in series) if series else '{} {} {}'
            programmes.append((begin,end,f'lappend programmes [list {key} {begin} {end} '+text(title)+' '+
                text(display_text(item.get('EpisodeTitle')))+' '+text(display_text(item.get('Overview')))+
                f' {int(not item.get("IsMovie",False))} {int(bool(item.get("IsLive")))} {int(year)} {showing_bits} {series_fields} '+
                '[list '+' '.join(map(str,programme_labels(item)))+']]'))
        major,minor=entry['number']
        # The refresher judges real provider coverage from these spans, so
        # placeholders never hide listings that are running out.
        listed[major]=[(begin,end) for begin,end,_ in programmes]
        if start is None:
            title=placeholder_title(entry['name'])
            observed=quality.get(entry['id'])
            bits=programme_bits({},bool(observed['bits']&HD) if observed else False)
            for begin,end in placeholder_gaps(listed[major],*span):
                key=uuid.uuid5(uuid.NAMESPACE_URL,f'opente3:no-listing:{entry["id"]}:{begin}:{end}').hex
                programmes.append((begin,end,f'lappend programmes [list {key} {begin} {end} '+text(title)+' '+
                    text('')+' '+text(PLACEHOLDER_OVERVIEW)+f' 1 0 0 {bits} {{}} {{}} {{}} [list ]]'))
        if not programmes:continue
        # (begin, end, exact import line): the refresher compares these.
        if skip is not None and skip(major,programmes):continue
        # Real listings come first; placeholders follow and are counted apart.
        real=len(listed[major])
        active.append(entry);records[major]=programmes;count+=real;filled+=len(programmes)-real
        lines.append('set programmes {}');lines.extend(line for _,_,line in programmes)
        station=f'importStation {entry["id"]} {major} {minor or -1} '+text(entry['name'])+' $programmes '+str(programmes.window[0])+' '+str(programmes.window[1])
        lines.append('if {[clock seconds]<$importDeadline} {'+station+'}' if budget else station)
    lines += ['dbclose $db','npk close','pg close',
              'puts "OPENTE3_NATIVE_EPG_COMPLETE stations=$stations programmes=$imported"','flush stdout','exit']
    output.write_text('\n'.join(lines)+'\n',encoding='ascii')
    return {'channels':len(active),'programmes':count,'hours':hours,'numbers':[e['number'][0] for e in active],'records':records,'listed':listed,'placeholders':filled}


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--output',type=Path,required=True)
    cli.add_argument('--hours',type=int,default=3)
    cli.add_argument('--channel-number',type=int,help='import one native channel for validation')
    cli.add_argument('--experimental',action='store_true',help='acknowledge unresolved native programme-ID and channel-receivability checks')
    args=cli.parse_args()
    if not args.experimental:
        cli.error('This native metadata importer is experimental; use --experimental only with a backed-up translation overlay')
    print(prepare(configured_source(),args.output,args.hours,channel_number=args.channel_number),flush=True)
