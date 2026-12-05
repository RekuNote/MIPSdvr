# Select the original guide's All Channels and Grid Guide preferences.
# Native DbEnum: GuideChannelList.All=1, GuideStyle.GridGuide=2.
set db [dbopen /]
transaction {
 set state [db $db open /State/MyWorld]
 puts "OPENTE3_GUIDE_PREFS_BEFORE channels=[dbobj $state get GuideChannelList] style=[dbobj $state get GuideStyle]"
 dbobj $state set GuideChannelList 1
 dbobj $state set GuideStyle 2
 puts "OPENTE3_GUIDE_PREFS_AFTER channels=[dbobj $state get GuideChannelList] style=[dbobj $state get GuideStyle]"
}
dbclose $db
set request [list .type TvSettingsTypesValueList settings [list \
 [list .type TvSettingsTypesValue type 22 longValue 2] \
 [list .type TvSettingsTypesValue type 52 longValue 1]]]
puts "OPENTE3_GUIDE_SETTINGS [tvidl serialtoxml [tvbus simplecall TvSettingsCommonProtocol [tvidl listtoserial $request]]]"
exit
