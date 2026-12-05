set criteria [list .type TvNpkChannelDefinition channelNumber [list .type TvBusChannelNumberV2 major 93]]
set request [list .type TvNpkChannelFindRequest channelSearchCriteria $criteria eDefinitionFlags ALL fFindOnlyOneChannel true]
puts [tvidl serialtoxml [tvbus simplecall TvNpkChannelFindQuery [tvidl listtoserial $request]]]
exit
