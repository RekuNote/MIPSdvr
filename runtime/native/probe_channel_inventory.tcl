foreach name {Npk Ucl} {
 sqlite3 inspect /db/${name}Db.sqlite
 puts "OPENTE3_CHANNEL_DB $name"
 if {$name eq "Npk"} {
  inspect eval {SELECT COUNT(*) AS n FROM MergedChannel} r {puts "OPENTE3_MERGED_COUNT $r(n)"}
  inspect eval {SELECT channelSourceId,channelId,majorNumber,stationId FROM CsChannel LIMIT 8} r {puts "OPENTE3_CS $r(channelSourceId) $r(channelId) $r(majorNumber) $r(stationId)"}
 } else {
  inspect eval {SELECT COUNT(*) AS n FROM UclChannel} r {puts "OPENTE3_UCL_COUNT $r(n)"}
 }
 inspect close
}
foreach criteria [list [list .type TvNpkChannelDefinition channelNumber [list .type TvBusChannelNumberV2 major 1]] [list .type TvNpkChannelDefinition idChannel 537198591]] {
 set query [list .type TvNpkChannelFindRequest channelSearchCriteria $criteria eDefinitionFlags ALL fFindOnlyOneChannel true]
 puts "OPENTE3_LOOKUP [tvidl serialtoxml [tvbus simplecall TvNpkChannelFindQuery [tvidl listtoserial $query]]]"
}
exit
