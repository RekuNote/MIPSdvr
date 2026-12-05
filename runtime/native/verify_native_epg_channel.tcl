# Read the original NPK and PgDb services for a single mapped channel.
set major 1
sqlite3 npk /db/NpkDb.sqlite
set stationId [npk onecolumn {SELECT stationId FROM MergedChannel WHERE majorNumber=$major AND minorNumber=-1}]
puts "OPENTE3_EPG_LINK channel=$major station=$stationId"
npk close
sqlite3 pg /db/PgDb.sqlite
set now [clock seconds]
pg eval {SELECT p.title AS title, d.description AS description,
                s.startTime AS begin, s.endTime AS finish
         FROM showing s JOIN program p ON p.programId=s.programId
         LEFT JOIN programDetail d ON d.programId=p.programId
         WHERE s.stationId=$stationId AND s.startTime<=$now AND s.endTime>$now
         LIMIT 1} row {
 puts "OPENTE3_EPG_CURRENT title=$row(title) description=$row(description) begin=$row(begin) end=$row(finish)"
}
pg close
set criteria [list .type TvNpkChannelDefinition channelNumber [list .type TvBusChannelNumberV2 major $major]]
set find [list .type TvNpkChannelFindRequest channelSearchCriteria $criteria eDefinitionFlags ALL fFindOnlyOneChannel true]
array set found [tvidl serialtolist [tvbus simplecall TvNpkChannelFindQuery [tvidl listtoserial $find]]]
set channel [lindex $found(vChannels) 0]
set query [list .type TvDbGridGuideQueryRequest startChannel $channel offset 0 numChannelsToGet 1 startSecond $now endSecond [expr {$now+7200}] vGenreFilter {} bOption 0]
puts "OPENTE3_EPG_NATIVE_GUIDE [tvidl serialtoxml [tvbus simplecall TvDbGridGuideQuery [tvidl listtoserial $query]]]"
exit
