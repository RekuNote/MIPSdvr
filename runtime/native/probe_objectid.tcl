# Pure serializer round trips; no channel or database mutation.
foreach value {0 65537 0x80010001ffffffff {fullObjectId 0x80010001ffffffff} {65537 0} {.type TvBusDbObjectId fullObjectId 0x80010001ffffffff}} {
 set channel [list .type TvNpkChannelDefinition idStation $value]
 if {[catch {set wire [tvidl listtoserial $channel]} error]} {
  puts "OPENTE3_OBJECTID_REJECT value=$value error=$error"
 } else {puts "OPENTE3_OBJECTID_ACCEPT value=$value xml=[tvidl serialtoxml $wire]"}
}
exit
