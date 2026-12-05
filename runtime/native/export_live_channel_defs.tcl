# Preserve the original NPK channel records in the original wire format.
# The transport adapter reads these records; it does not generate UI metadata.
file mkdir /run/opente3-channel-defs
set map [open /etc/opente3-jellyfin-channel-map.tsv r]
array set allowed {}
while {[gets $map line]>=0} {
 if {[llength $line]==3} {
  foreach {major minor identity} $line break
  set allowed($major.$minor) 1
 }
}
close $map
set exported 0
set index [open /run/opente3-channel-index.pending w]
proc compareChannelNumbers {a b} {
 foreach {aMajor aMinor} [split $a .] break
 foreach {bMajor bMinor} [split $b .] break
 if {$aMajor!=$bMajor} {return [expr {$aMajor-$bMajor}]}
 return [expr {$aMinor-$bMinor}]
}
# Initial Live TV needs an original channel definition before its first draw.
# Later explicit tunes already carry their complete original NPK definition.
foreach key [lsort -command compareChannelNumbers [array names allowed]] {
 foreach {major minor} [split $key .] break
 set searchNumber [list .type TvBusChannelNumberV2 major $major]
 if {$minor!=0} {lappend searchNumber minor $minor}
 set query [list .type TvNpkChannelFindRequest channelSearchCriteria [list .type TvNpkChannelDefinition channelNumber $searchNumber] eDefinitionFlags ALL fFindOnlyOneChannel true]
 array unset reply
 array set reply [tvidl serialtolist [tvbus simplecall TvNpkChannelFindQuery [tvidl listtoserial $query]]]
 if {$reply(eStatus) ne "OK"} {continue}
 foreach record $reply(vChannels) {
  array unset channel
  array set channel $record
  if {![info exists channel(channelNumber)]} {continue}
  array unset number
  array set number $channel(channelNumber)
  set minor 0
  if {[info exists number(minor)]} {set minor $number(minor)}
  set key $number(major).$minor
  if {![info exists allowed($key)]} {continue}
  puts $index "$channel(idChannel) $number(major) $minor $channel(channelBits)"
  set output [open /run/opente3-channel-defs/$key.idl w]
  fconfigure $output -translation binary
  puts -nonewline $output [tvidl listtoserial $record]
  close $output
  incr exported
 }
}
close $index
file rename -force /run/opente3-channel-index.pending /run/opente3-channel-index.tsv
puts "OPENTE3_NATIVE_CHANNEL_DEFS exported=$exported"
exit
