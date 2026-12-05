# Read-only golden wire data, using the original full channel serializer.
set criteria [list .type TvNpkChannelDefinition channelNumber [list .type TvBusChannelNumberV2 major 1]]
set query [list .type TvNpkChannelFindRequest channelSearchCriteria $criteria eDefinitionFlags ALL fFindOnlyOneChannel true]
array set found [tvidl serialtolist [tvbus simplecall TvNpkChannelFindQuery [tvidl listtoserial $query]]]
set start [clock seconds]
set query [list .type TvDbGridGuideQueryRequest startChannel [lindex $found(vChannels) 0] offset 0 numChannelsToGet 9 startSecond $start endSecond [expr {$start+10800}] vGenreFilter {} bOption 6]
set response [tvbus simplecall TvDbGridGuideQuery [tvidl listtoserial $query]]
set file [open /run/guide-wire-full.bin w]
fconfigure $file -translation binary -encoding binary
puts -nonewline $file $response
close $file
puts "OPENTE3_FULL_GUIDE_WIRE [string length $response]"
exit
