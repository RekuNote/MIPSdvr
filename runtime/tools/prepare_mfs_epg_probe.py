"""Import one real Jellyfin programme through the firmware's original MFS API.

Object IDs are FSIDs plus subobject IDs, as demonstrated by the firmware's
scheduler-testlib.tcl. They are not arbitrary server identifiers.
"""
import argparse,uuid
from datetime import datetime,timedelta,timezone
from pathlib import Path
from jellyfin_source import configured_source
from jellyfin_guide import allocate_numbers
from prepare_epg_probe import text


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--output',type=Path,required=True)
    cli.add_argument('--channel-number',type=int)
    args=cli.parse_args();source=configured_source()
    channels=[]
    for offset in range(0,10000,200):
        page=source.channels(offset,200);channels.extend(page['Items'])
        if offset+len(page['Items'])>=page['TotalRecordCount']:break
    else:raise ValueError('Channel inventory exceeds probe bound')
    entries=allocate_numbers(channels)
    if args.channel_number is not None:
        wanted={entry['id'] for entry in entries if entry['number']==(args.channel_number,0)}
        channels=[item for item in channels if uuid.UUID(item['Id']).hex in wanted]
        if not channels:raise ValueError('Requested channel is not in the permitted inventory')
    now=datetime.now(timezone.utc)
    programs=[]
    for offset in range(0,min(len(channels),200),20):
        programs=source.programs([i['Id'] for i in channels[offset:offset+20]],now,now+timedelta(hours=3))['Items']
        programs=[p for p in programs if datetime.fromisoformat(p['StartDate'].replace('Z','+00:00'))<=now]
        if programs:break
    if not programs:raise ValueError('No current programme in the bounded channel window')
    item=programs[0];channel=next(i for i in entries if i['id']==uuid.UUID(item['ChannelId']).hex)
    begin=int(datetime.fromisoformat(item['StartDate'].replace('Z','+00:00')).timestamp())
    end=int(datetime.fromisoformat(item['EndDate'].replace('Z','+00:00')).timestamp())
    key=uuid.UUID(item['Id']).hex;day=begin//86400
    major,minor=channel['number']
    lines=[f'set major {major}',f'set minor {minor or -1}',f'set day {day}',f'set begin {begin}',f'set end {end}',
     'sqlite3 npk /db/NpkDb.sqlite',
     'set beforeCount [npk onecolumn {SELECT COUNT(*) FROM CsChannel}]',
     'set rawIds [npk eval {SELECT channelId FROM CsChannel WHERE channelSourceId=1 AND majorNumber=$major AND minorNumber=$minor}]',
     'if {[llength $rawIds]!=1} {error "Expected exactly one native source channel"}',
     'set rawChannelId [lindex $rawIds 0]',
     'set callsign '+text(channel['name']),'set title '+text(item['Name']),
     'set overview '+text(item.get('Overview')),'set episode '+text(item.get('EpisodeTitle')),
     f'set stationPath /OpenTE3/Jellyfin/Stations/{channel["id"]}',
     f'set programPath /OpenTE3/Jellyfin/Programs/{key}',
     f'set dayPath /OpenTE3/Jellyfin/StationDays/{channel["id"]}-{day}',
     'set db [dbopen /]', 'transaction {',
     ' if {[catch {set station [db $db open $stationPath]}]} {',
     '  set station [db $db create Station]',
     '  dbobj $station set Path $stationPath',
     '  dbobj $station set Name $callsign', '  dbobj $station set CallSign $callsign',
     f'  dbobj $station set ServerId OpenTE3JellyfinStation{channel["id"]}', ' }',
     ' if {[catch {set program [db $db open $programPath]}]} {',
     '  set program [db $db create Program]', '  dbobj $program set Path $programPath',
     f'  dbobj $program set ServerId OpenTE3JellyfinProgram{key}', ' }',
     ' dbobj $program set Title $title', ' dbobj $program set EpisodeTitle $episode',
     ' dbobj $program set Description $overview', ' dbobj $program set IsEpisode 1',
     ' if {[catch {set stationDay [db $db open $dayPath]}]} {',
     '  set stationDay [db $db create StationDay]', '  dbobj $stationDay set Path $dayPath',
     '  dbobj $stationDay set Station $station', '  dbobj $stationDay set Day $day',
     '  dbobj $stationDay set StartTime 0', '  dbobj $stationDay set Duration 86400', ' }',
     ' set showing {}',
     ' foreach candidate [dbobj $stationDay get Showing] {',
     '  if {[dbobj $candidate get Time] == $begin%86400} {set showing $candidate;break}', ' }',
     ' if {$showing eq ""} {set showing [db $db createsub Showing $stationDay];dbobj $stationDay add Showing $showing}',
     ' dbobj $showing set Program $program',' dbobj $showing set Station $station',
     ' dbobj $showing set Date $day',' dbobj $showing set Time [expr {$begin%86400}]',
     ' dbobj $showing set Reason 1',' dbobj $showing set Duration [expr {$end-$begin}]',
     ' set fsid [dbobj $station fsid]',
     ' set programId [dbobj $program fsid]',
     ' set scheduleId [dbobj $stationDay fsid]',
     ' set stationId [expr {((wide($fsid)&wide(4294967295))<<32)|wide(4294967295)}]',
     ' puts "OPENTE3_MFS_EPG station=$fsid program=[dbobj $program fsid] day=[dbobj $stationDay fsid]"','}',
     'dbclose $db',
     'set criteria [list .type TvNpkChannelDefinition channelNumber [list .type TvBusChannelNumberV2 major $major]]',
     'set query [list .type TvNpkChannelFindRequest channelSearchCriteria $criteria eDefinitionFlags ALL fFindOnlyOneChannel true]',
     'array set found [tvidl serialtolist [tvbus simplecall TvNpkChannelFindQuery [tvidl listtoserial $query]]]',
     'if {$found(eStatus) ne "OK" || [llength $found(vChannels)]!=1} {error "Native channel lookup failed"}',
     'array set channel [lindex $found(vChannels) 0]',
     '# IDA 0x21b0d18: CREATE_REAL saves idChannel as the source CsChannel ID.',
     '# The public merged idChannel is a different namespace.',
     'set channel(idChannel) $rawChannelId', 'set channel(idStation) $stationId',
     'set request [list .type TvNpkChannelCreateRealRequest channel [array get channel] fSaveChannel true]',
     'set reply [tvbus simplecall TvNpkChannelCreateRealQuery [tvidl listtoserial $request]]',
     'puts "OPENTE3_MFS_CHANNEL_LINK [tvidl serialtoxml $reply]"',
     'array set linked [tvidl serialtolist $reply]',
     'set afterCount [npk onecolumn {SELECT COUNT(*) FROM CsChannel}]',
     'set linkedFsid [npk onecolumn {SELECT stationId FROM CsChannel WHERE channelSourceId=1 AND channelId=$rawChannelId}]',
     'puts "OPENTE3_STATION_LINK_CHECK before=$beforeCount after=$afterCount station=$linkedFsid expected=$fsid status=$linked(eStatus)"',
     'npk close','flush stdout',
     'if {$beforeCount!=$afterCount || $linkedFsid!=$fsid} {error "Native source channel link did not match; discard this VM overlay"}',
     'if {$linked(eStatus) ne "OK"} {puts "OPENTE3_CHANNEL_LINK_REPLY_REQUIRES_REVIEW $linked(eStatus)"}',
     '# The native guide reads PgDb, separate from its MFS object store.',
     'set stationTime [expr {(wide($fsid)<<32)|wide($begin)}]',
     'set dayStart [expr {$day*86400}]',
     'sqlite3 pg /db/PgDb.sqlite','pg eval {BEGIN IMMEDIATE}',
     'if {[catch {',
     ' pg eval {INSERT OR REPLACE INTO program (programId,objectVersion,receiveTime,serverId,bits,title,showType,episodeTitle,isEpisode,guideSource) VALUES($programId,1,$begin,$programId,0,$title,5,$episode,1,0)}',
     ' pg eval {INSERT OR REPLACE INTO programDetail (programId,description,shortDescription) VALUES($programId,$overview,$overview)}',
     ' pg eval {INSERT OR REPLACE INTO schedule (scheduleId,objectVersion,stationId,start,end,beoSource) VALUES($scheduleId,1,$fsid,$dayStart,$dayStart+86400,0)}',
     ' pg eval {INSERT OR REPLACE INTO showing (stationTime,programId,startTime,endTime,stationDayServerId,stationId,partIndex,partCount,premiere,live,bits,reason,dontIndex,totalDuration) VALUES($stationTime,$programId,$begin,$end,$scheduleId,$fsid,1,1,0,0,0,1,0,$end-$begin)}',
     '} message]} {pg eval {ROLLBACK};pg close;error $message}',
     'pg eval {COMMIT};pg close',
     'puts "OPENTE3_NATIVE_PGD_LINK station=$fsid programme=$programId begin=$begin end=$end"',
     'flush stdout','exit']
    args.output.write_text('\n'.join(lines)+'\n',encoding='ascii')
    print(dict(channel=channel['name'],number=channel['number'],program=item['Name']))


if __name__=='__main__':main()
