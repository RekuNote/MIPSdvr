# Mirror this probe's native MFS objects into the legacy guide SQL tables.
# No recording rows or general Jellyfin library objects are involved.
set db [dbopen /]
transaction {
 set station [db $db open /OpenTE3/Jellyfin/Stations/13d351d4111298364d6a921d610aec3c]
 set stationId [dbobj $station fsid]
 set name [dbobj $station get Name]
 set callsign [dbobj $station get CallSign]
 set stationDay [db $db open /OpenTE3/Jellyfin/StationDays/13d351d4111298364d6a921d610aec3c-20780]
 set stationDayId [dbobj $stationDay fsid]
 set day [dbobj $stationDay get Day]
 set showing [lindex [dbobj $stationDay get Showing] 0]
 set showingId [expr {(wide([dbobj $showing fsid])<<32)|wide([dbobj $showing subobjid])}]
 set startTime [expr {$day*86400+[dbobj $showing get Time]}]
 set duration [dbobj $showing get Duration]
 set endTime [expr {$startTime+$duration}]
 set program [dbobj $showing get Program]
 set programId [dbobj $program fsid]
 set title [dbobj $program get Title]
 set episode [dbobj $program get EpisodeTitle]
 set overview [dbobj $program get Description]
}
dbclose $db
sqlite3 ldr /db/LdrDb.sqlite
ldr eval {BEGIN IMMEDIATE}
if {[catch {
 ldr eval {INSERT OR REPLACE INTO Station (StationId,ServerVersion,Name,CallSign) VALUES($stationId,1,$name,$callsign)}
 ldr eval {INSERT OR REPLACE INTO Program (ProgramId,ServerVersion,Title,EpisodeTitle,Description,IsEpisode) VALUES($programId,1,$title,$episode,$overview,1)}
 ldr eval {INSERT OR REPLACE INTO StationDay (StationDayId,ServerVersion,StationId,Day,StartTime,Duration) VALUES($stationDayId,1,$stationId,$day,0,86400)}
 ldr eval {INSERT OR REPLACE INTO Showing (ShowingId,ServerVersion,ProgramId,StationId,FMfsStationResolved,StartTime,EndTime,Duration,PartIndex,PartCount,Reason,DontIndex) VALUES($showingId,1,$programId,$stationId,1,$startTime,$endTime,$duration,1,1,1,0)}
 ldr eval {INSERT OR IGNORE INTO StationDayShowing (StationDayId,ShowingId) VALUES($stationDayId,$showingId)}
} error]} {ldr eval {ROLLBACK};ldr close;error $error}
ldr eval {COMMIT};ldr close
set fullStationId [expr {(wide($stationId)<<32)|wide(4294967295)}]
set channel [list .type TvNpkChannelDefinition channelNumber [list .type TvBusChannelNumberV2 major 4] channelBits 2099482 eSourceType CABLE eConnector RF_2 idStation $fullStationId strCallSign $callsign strLongName $callsign]
set request [list .type TvNpkChannelCreateRealRequest channel $channel fSaveChannel true]
puts "OPENTE3_MIRRORED_STATION_LINK [tvidl serialtoxml [tvbus simplecall TvNpkChannelCreateRealQuery [tvidl listtoserial $request]]]"
set now [clock seconds]
set query [list .type TvDbGridGuideQueryRequest startChannel $channel offset 0 numChannelsToGet 1 startSecond $now endSecond [expr {$now+10800}] vGenreFilter {} bOption 0]
puts "OPENTE3_MIRRORED_EPG [tvidl serialtoxml [tvbus simplecall TvDbGridGuideQuery [tvidl listtoserial $query]]]"
exit
