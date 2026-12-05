# Native serializer fixtures and read-only channel/guide database inspection.
foreach request [list \
 [list .type TvSettingsTypesValue type 4 longValue 2 stringValue MIPSdvr idlStructValue [list .type TvBusTime nanoseconds 1234567890000000000]] \
 [list .type TvDbGridGuideQueryRequest startChannel [list .type TvNpkChannelDefinition idChannel 537001983] offset 0 numChannelsToGet 8 startSecond 1795442400 endSecond 1795453200 vGenreFilter {} bOption 0] \
 [list .type TvDbGridGuideQueryResponse vRow [list [list .type TvDbGridGuideRow vCell [list [list .type TvDbGridGuideCell zTitle MIPSdvr startSecond 1795442400 endSecond 1795446000 bDisplayFlag 0]]]]]] {
 if {[catch {set wire [tvidl listtoserial $request]} error]} {puts "OPENTE3_WIRE_ERROR $error";continue}
 binary scan $wire H* hex
 puts "OPENTE3_WIRE $hex"
 puts "OPENTE3_XML [tvidl serialtoxml $wire]"
}
set criteria [list .type TvNpkChannelDefinition channelNumber [list .type TvBusChannelNumberV2 major 1]]
set query [list .type TvNpkChannelFindRequest channelSearchCriteria $criteria eDefinitionFlags ALL fFindOnlyOneChannel true]
puts "OPENTE3_CHANNEL_ONE [tvidl serialtoxml [tvbus simplecall TvNpkChannelFindQuery [tvidl listtoserial $query]]]"
sqlite3 inspect /db/PgDb.sqlite
inspect eval {SELECT name,sql FROM sqlite_master WHERE type='table'} row {puts "OPENTE3_PG_SCHEMA $row(name) $row(sql)"}
inspect close
exit
