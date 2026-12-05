load /run/controlset-probe.so Probe
set bytes {0 7 0 0 0 4 0 112 0 1 0 116 0 1 2 1 0 1 5 224 0 1 255 0 0 0 0 0 0 0 0}
set reply [list .type TvSpigotUpdate status INSECURE validationStatus 0 currentControlSet $bytes]
if {[catch {set serial [tvidl listtoserial $reply]} error]} {puts "OPENTE3_POLICY_SERIAL_ERROR $error";exit}
puts "OPENTE3_POLICY_NATIVE_XML [tvidl serialtoxml $serial]"
binary scan $serial H* hex
puts "OPENTE3_POLICY_NATIVE_WIRE $hex"
exit
puts "OPENTE3_CONTROLSET_PROBE_BEGIN"
flush stdout
