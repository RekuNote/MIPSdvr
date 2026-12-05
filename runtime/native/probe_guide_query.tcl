set criteria [list .type TvNpkChannelDefinition channelNumber [list .type TvBusChannelNumberV2 major 1]]
set find [list .type TvNpkChannelFindRequest channelSearchCriteria $criteria eDefinitionFlags ALL fFindOnlyOneChannel true]
set found [tvidl serialtolist [tvbus simplecall TvNpkChannelFindQuery [tvidl listtoserial $find]]]
array set result $found
set channel [lindex $result(vChannels) 0]
set start [clock seconds]
set query [list .type TvDbGridGuideQueryRequest startChannel $channel offset 0 numChannelsToGet 8 startSecond $start endSecond [expr {$start+10800}] vGenreFilter {} bOption 0]
puts "OPENTE3_GUIDE_QUERY [tvidl serialtoxml [tvidl listtoserial $query]]"
puts "OPENTE3_GUIDE_RESULT [tvidl serialtoxml [tvbus simplecall TvDbGridGuideQuery [tvidl listtoserial $query]]]"
exit
