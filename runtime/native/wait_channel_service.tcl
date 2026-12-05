# Read-only barrier before the original saved channel-creation requests.
# The Eiger startup publishes READY only after installing its UCL service.
proc channel_startup_status {value depth} {
 if {$depth > 1 || [catch {array set item $value}]} {return 0}
 if {![info exists item(.type)]} {return 0}
 if {$item(.type) eq "TvNpkStartupStatus"} {
  if {![info exists item(currentState)]} {return 0}
  return [expr {$item(currentState) eq "READY" || $item(currentState) eq "3"}]
 }
 if {($item(.type) eq "TvNpkStatusListenerEvent" || $item(.type) eq "TvBusEnvelope") && [info exists item(event)]} {
  return [channel_startup_status $item(event) [expr {$depth+1}]]
 }
 return 0
}
proc channel_startup_event {args} {
 foreach value $args {
  if {![catch {tvidl serialtolist $value} item] && [channel_startup_status $item 0]} {
   set ::channelStartupResult READY
  }
 }
}
proc wait_channel_service {} {
 set ::channelStartupResult WAITING
 set request [list .type TvNpkStatusListenerRequest interestList {STARTUP_STATUS} clientPriority STANDARD]
 set session [tvbus client TvNpkStatusService channel_startup_event]
 set timer [after 110000 {set ::channelStartupResult TIMEOUT}]
 set failed [catch {
  tvbus send $session [tvidl listtoserial $request]
  if {$::channelStartupResult eq "WAITING"} {vwait ::channelStartupResult}
 }]
 after cancel $timer
 # Always release the subscription, including send/wait failures, before Find.
 set closeFailed [catch {tvbus close $session}]
 if {$failed || $closeFailed || $::channelStartupResult ne "READY"} {
  error "Native channel startup status unavailable"
 }
 set number [list .type TvBusChannelNumberV2 major 1]
 set criteria [list .type TvNpkChannelDefinition channelNumber $number]
 set query [list .type TvNpkChannelFindRequest channelSearchCriteria $criteria eDefinitionFlags ALL fFindOnlyOneChannel true]
 array set found [tvidl serialtolist [tvbus simplecall TvNpkChannelFindQuery [tvidl listtoserial $query]]]
 if {![info exists found(eStatus)] || $found(eStatus) ne "OK" || ![info exists found(vChannels)]} {
  error "Native channel query unavailable"
 }
 # An empty result is valid on a new installation; no existing channel required.
 if {[llength $found(vChannels)] > 1} {error "Invalid native channel query response"}
}
if {[catch {wait_channel_service}]} {
 puts stderr "OPENTE3_CHANNEL_SERVICE_UNAVAILABLE"
 exit 1
}
puts "OPENTE3_CHANNEL_SERVICE_READY"
exit 0
