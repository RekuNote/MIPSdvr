"""Prepare a bounded real-programme probe for the native guide database."""
import argparse,zlib,uuid
from datetime import datetime,timedelta,timezone
from pathlib import Path
from jellyfin_source import configured_source
from jellyfin_guide import allocate_numbers


def text(value):
    return '[encoding convertfrom utf-8 [binary format H* {'+str(value or '').encode().hex()+'}]]'


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--output',type=Path,required=True)
    args=cli.parse_args();source=configured_source()
    channels=source.channels(0,20)['Items'];entries=allocate_numbers(channels)
    now=datetime.now(timezone.utc)
    programs=source.programs([i['Id'] for i in channels],now,now+timedelta(hours=3))['Items']
    if not programs:raise ValueError('No current programmes in this bounded Jellyfin channel window')
    program=programs[0];channel=next(i for i in entries if i['id']==uuid.UUID(program['ChannelId']).hex)
    major,minor=channel['number'];assert not minor
    station=0x70000000|major
    identity=0x60000000|(zlib.crc32(uuid.UUID(program['Id']).bytes)&0x0fffffff)
    begin=int(datetime.fromisoformat(program['StartDate'].replace('Z','+00:00')).timestamp())
    end=int(datetime.fromisoformat(program['EndDate'].replace('Z','+00:00')).timestamp())
    day=begin//86400*86400;schedule=0x50000000|(zlib.crc32((channel['id']+str(day)).encode())&0x0fffffff)
    showing=(station<<32)|begin
    lines=[f'set major {major}',f'set station {station}',f'set programId {identity}',
           f'set begin {begin}',f'set end {end}',f'set day {day}',f'set schedule {schedule}',f'set showing {showing}',
           'set title '+text(program['Name']),'set overview '+text(program.get('Overview')),
           'set episode '+text(program.get('EpisodeTitle')),
           'set criteria [list .type TvNpkChannelDefinition channelNumber [list .type TvBusChannelNumberV2 major $major]]',
           'set query [list .type TvNpkChannelFindRequest channelSearchCriteria $criteria eDefinitionFlags ALL fFindOnlyOneChannel true]',
           'array set found [tvidl serialtolist [tvbus simplecall TvNpkChannelFindQuery [tvidl listtoserial $query]]]',
           'if {$found(eStatus) ne "OK" || [llength $found(vChannels)] != 1} {error "Expected one imported Jellyfin channel"}',
           'array set channel [lindex $found(vChannels) 0]',
           'if {($channel(channelBits)&256)==0} {error "Expected native CREATE_REAL channel"}',
           'set channel(idStation) [expr {(wide($station)<<32)|wide(4294967295)}]',
           'set update [list .type TvNpkChannelCreateRealRequest channel [array get channel] fSaveChannel true]',
           'set reply [tvbus simplecall TvNpkChannelCreateRealQuery [tvidl listtoserial $update]]',
           'puts "OPENTE3_LINK_STATION [tvidl serialtoxml $reply]"',
           'array set linked [tvidl serialtolist $reply]',
           'if {$linked(eStatus) ne "OK"} {error "Native station link was rejected; EPG import cancelled"}',
           'sqlite3 pg /db/PgDb.sqlite',
           'pg eval {BEGIN IMMEDIATE}',
           'if {[catch {',
           ' pg eval {INSERT OR REPLACE INTO program (programId,objectVersion,receiveTime,serverId,bits,title,showType,episodeTitle,isEpisode,guideSource) VALUES($programId,1,$begin,$programId,0,$title,5,$episode,1,0)}',
           ' pg eval {INSERT OR REPLACE INTO programDetail (programId,description,shortDescription) VALUES($programId,$overview,$overview)}',
           ' pg eval {INSERT OR REPLACE INTO schedule (scheduleId,objectVersion,stationId,start,end,beoSource) VALUES($schedule,1,$station,$day,$day+86400,0)}',
           ' pg eval {INSERT OR REPLACE INTO showing (stationTime,programId,startTime,endTime,stationDayServerId,stationId,partIndex,partCount,premiere,live,bits,reason,dontIndex,totalDuration) VALUES($showing,$programId,$begin,$end,$schedule,$station,1,1,0,0,0,0,0,$end-$begin)}',
           '} error]} {pg eval {ROLLBACK};pg close;error $error}',
           'pg eval {COMMIT}',
           'puts "OPENTE3_EPG_PROBE station=$station programme=$programId begin=$begin end=$end"',
           'pg close','exit']
    args.output.write_text('\n'.join(lines)+'\n',encoding='ascii')
    print(dict(channel=channel['name'],number=major,program=program['Name'],station=station,begin=begin,end=end))


if __name__=='__main__':main()
