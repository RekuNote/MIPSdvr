# Notify the original NPK service that Guided Setup has completed on this
# virtual board. Bit 0 is done; physical cable/antenna/external inputs are off.
# Channel readiness remains the original service's decision.
set request [list .type TvBusObjectIdStruct id [expr {wide(1)}]]
set payload [tvidl listtoserial $request]
puts "OPENTE3_NPK_SETUP_REQUEST [tvidl serialtoxml $payload]"
tvbus sendandforget TvNpkGSDone $payload
puts OPENTE3_NPK_SETUP_SENT
after 1000 {set done 1}
vwait done
exit
