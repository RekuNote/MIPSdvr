# Read the real programme probe through the original guide query service.
set criteria [list .type TvNpkChannelDefinition channelNumber [list .type TvBusChannelNumberV2 major 4]]
set find [list .type TvNpkChannelFindRequest channelSearchCriteria $criteria eDefinitionFlags ALL fFindOnlyOneChannel true]
set response [tvbus simplecall TvNpkChannelFindQuery [tvidl listtoserial $find]]
puts "OPENTE3_EPG_FIND [tvidl serialtoxml $response]"
array set found [tvidl serialtolist $response]
if {$found(eStatus) ne "OK" || [llength $found(vChannels)] != 1} {error "Probe channel unavailable"}
array set channel [lindex $found(vChannels) 0]
set channel(idStation) [expr {(wide(1879048196)<<32)|wide(4294967295)}]
set now [clock seconds]
set query [list .type TvDbGridGuideQueryRequest startChannel [array get channel] offset 0 numChannelsToGet 1 startSecond $now endSecond [expr {$now+10800}] vGenreFilter {} bOption 0]
puts "OPENTE3_EPG_GUIDE [tvidl serialtoxml [tvbus simplecall TvDbGridGuideQuery [tvidl listtoserial $query]]]"
# Test a partial, unsaved CREATE_REAL request before changing the channel map.
set partial [list .type TvNpkChannelDefinition channelNumber [list .type TvBusChannelNumberV2 major 4] channelBits 256 idStation $channel(idStation) strCallSign AWSN strLongName AWSN]
set request [list .type TvNpkChannelCreateRealRequest channel $partial fSaveChannel false]
puts "OPENTE3_PARTIAL_LINK_PROBE [tvidl serialtoxml [tvbus simplecall TvNpkChannelCreateRealQuery [tvidl listtoserial $request]]]"
exit
