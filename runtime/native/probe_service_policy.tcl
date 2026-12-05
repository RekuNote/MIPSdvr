proc policy_reply {args} {
 foreach value $args {
  if {![catch {tvidl serialtoxml $value} xml]} {puts "OPENTE3_NATIVE_SERVICE_POLICY $xml";set ::done 1}
 }
}
set request [list .type TvSettingsTypesValueList settings [list [list .type TvSettingsTypesValue type 15]]]
set session [tvbus client TvSettingsInfoProtocol policy_reply]
tvbus send $session [tvidl listtoserial $request]
after 10000 {set ::done 1}
vwait done
tvbus close $session
exit
