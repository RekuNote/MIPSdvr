# Restore the virtual 1280x720 display using the original settings service.
# IDA: CheckHDSupported asks settings 4 (aspect ratio) and 28 (output formats).
# Use the same typed request as TiVo's own video menu, so observers are notified.
set query [list .type TvSettingsTypesValueList settings [list \
 [list .type TvSettingsTypesValue type 4] \
 [list .type TvSettingsTypesValue type 28]]]
puts "OPENTE3_VIDEO_BEFORE [tvidl serialtoxml [tvbus simplecall TvSettingsCommonProtocol [tvidl listtoserial $query]]]"
set format [list .type TvSettingsVideoDisplayFormat eDisplayFormatMode 1 vDisplayFormats {8}]
set update [list .type TvSettingsTypesValueList settings [list \
 [list .type TvSettingsTypesValue type 4 longValue 2] \
 [list .type TvSettingsTypesValue type 28 idlStructValue $format]]]
puts "OPENTE3_VIDEO_UPDATE [tvidl serialtoxml [tvbus simplecall TvSettingsCommonProtocol [tvidl listtoserial $update]]]"
puts "OPENTE3_VIDEO_AFTER [tvidl serialtoxml [tvbus simplecall TvSettingsCommonProtocol [tvidl listtoserial $query]]]"
set mode [list .type TvSettingsTypesValueList settings [list \
 [list .type TvSettingsTypesValue type 69 longValue 1]]]
puts "OPENTE3_HD_MODE [tvidl serialtoxml [tvbus simplecall TvSettingsCommonProtocol [tvidl listtoserial $mode]]]"
exit
