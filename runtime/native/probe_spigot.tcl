proc spigot_reply {args} {
 foreach value $args {
  if {![catch {tvidl serialtoxml $value} xml]} {
   puts "OPENTE3_SPIGOT $xml"
   if {[string first {xs:type="TvSpigotUpdate"} $xml] >= 0} {set ::done 1}
  }
 }
}
set session [tvbus client TvSpigotProtocol spigot_reply]
tvbus send $session [tvidl listtoserial [list .type TvSpigotRegister serviceId 3]]
after 10000 {set ::done 1}
vwait done
tvbus close $session
exit
