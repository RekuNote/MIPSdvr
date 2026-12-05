# Read-only requests using the original typed settings service and serializer.
set remaining 16
set start 0
proc settings_reply {args} {
 global remaining start session
 foreach value $args {
  if {![catch {tvidl serialtoxml $value} xml]} {
   puts "OPENTE3_SETTINGS_LATENCY elapsed_ms=[expr {[clock clicks -milliseconds]-$start}] $xml"
   flush stdout
   incr remaining -1
   if {$remaining > 0} {after 20 request_settings} else {tvbus close $session; set ::done 1}
   return
  }
 }
}
# The protocol has a terminal reply, so use a fresh session for each sample.
proc request_settings {} {
 global start session remaining
 if {[info exists session]} {catch {tvbus close $session}}
 set start [clock clicks -milliseconds]
 set session [tvbus client TvSettingsCommonProtocol settings_reply]
 set settings {}
 if {$remaining % 2} {set settings [list [list .type TvSettingsTypesValue type 1]]}
 set request [list .type TvSettingsTypesValueList settings $settings]
 tvbus send $session [tvidl listtoserial $request]
}
request_settings
after 30000 {set ::done 1}
vwait done
exit
