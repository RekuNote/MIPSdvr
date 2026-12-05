sqlite3 npk /db/NpkDb.sqlite
npk eval {SELECT * FROM CsChannel WHERE majorNumber=4} row {puts "OPENTE3_CS_FOUR [array get row]"}
npk eval {SELECT * FROM MergedChannel WHERE majorNumber=4} row {puts "OPENTE3_MERGED_FOUR [array get row]"}
npk close
# Probe PgDb with the native MFS Station object's identity.
set station 7190206
sqlite3 pg /db/PgDb.sqlite
pg eval {INSERT OR REPLACE INTO showing (stationTime,programId,startTime,endTime,stationDayServerId,stationId,partIndex,partCount,premiere,live,bits,reason,dontIndex,totalDuration) SELECT ($station<<32)|startTime,programId,startTime,endTime,stationDayServerId,$station,partIndex,partCount,premiere,live,bits,reason,dontIndex,totalDuration FROM showing WHERE stationId=1879048196}
pg close
set full [expr {(wide($station)<<32)|wide(4294967295)}]
set channel [list .type TvNpkChannelDefinition idStation $full channelNumber [list .type TvBusChannelNumberV2 major 4] strCallSign AWSN]
set now [clock seconds]
set query [list .type TvDbGridGuideQueryRequest startChannel $channel offset 0 numChannelsToGet 1 startSecond $now endSecond [expr {$now+10800}] vGenreFilter {} bOption 4]
puts "OPENTE3_PG_NATIVE_EPG [tvidl serialtoxml [tvbus simplecall TvDbGridGuideQuery [tvidl listtoserial $query]]]"
exit
