# Native typed subscription, including the controller's actual card-slot count.
proc npk_event {args} {
 foreach value $args {
  if {![catch {tvidl serialtoxml $value} xml]} {puts "OPENTE3_NPK_EVENT $xml"}
 }
}
set request [list .type TvNpkStatusListenerRequest interestList {CONDITIONAL_ACCESS STARTUP_STATUS TUNING_RESOLVER} clientPriority STANDARD]
if {[catch {set session [tvbus client TvNpkStatusService npk_event]} error]} {
 puts "OPENTE3_NPK_CLIENT_ERROR $error"
 exit
}
puts "OPENTE3_NPK_CLIENT $session"
tvbus send $session [tvidl listtoserial $request]
after 5000 {set done 1}
vwait done
tvbus close $session
exit
