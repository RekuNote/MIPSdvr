# Non-saving native requests: find which field combination the provider accepts.
set db [dbopen /]
transaction {
 set object [db $db open /OpenTE3/Jellyfin/Stations/13d351d4111298364d6a921d610aec3c]
 set stationId [expr {(wide([dbobj $object fsid])<<32)|wide(4294967295)}]
}
dbclose $db
set base [list .type TvNpkChannelDefinition channelNumber [list .type TvBusChannelNumberV2 major 4] strCallSign AWSN strLongName AWSN]
set requests [list $base [concat $base [list idStation $stationId]] \
 [concat $base [list idStation $stationId channelBits 256]] \
 [concat $base [list idStation $stationId channelBits 256 eSourceType CABLE eConnector RF_2]] \
 [concat $base [list idStation $stationId channelBits 2099482 eSourceType CABLE eConnector RF_2]]]
set n 0
foreach channel $requests {
 set request [list .type TvNpkChannelCreateRealRequest channel $channel fSaveChannel false]
 puts "OPENTE3_LINK_SHAPE [incr n] [tvidl serialtoxml [tvbus simplecall TvNpkChannelCreateRealQuery [tvidl listtoserial $request]]]"
}
exit
