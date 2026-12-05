# Local emulator policy, using the firmware's own lifetime service state (5).
# TvDbServiceState is the message level minus 100 (ContextUtil::
# ShowErrorBoatAnchor, IDA 0x19d1afc): 11 EVALUATION, 5 LIFETIME. Evaluation
# made the Live TV and On Demand banners read "TiVo Service Unavailable".
# This is not a TiVo subscription or a reply from TiVo's account servers.
# The host must check the selected Jellyfin user's Live TV permission first.
if {![file exists /run/opente3-jellyfin-live-tv-authorized]} {
 error "Jellyfin Live TV permission has not been checked"
}
set db [dbopen /]
transaction {
 if {[catch {set config [db $db open /State/ServiceConfig]} error]} {
  if {$::errorCode ne "TV_DB_NOT_FOUND"} {error $error}
  set config [db $db create ServiceConfig]
 }
 set before [dbobj $config get -noerror ServiceState]
 # Native GetTimeServiceStateExpiration interprets this field as UTC days
 # since the epoch (IDA 0x024eee08). An absent field is 1970, not unlimited.
 # Lifetime service does not lapse; keep the expiration far in the future.
 set expires [expr {[clock seconds] / 86400 + 36500}]
 dbobj $config set ServiceStateExpiration $expires
 dbobj $config set ServiceState 5
 puts "OPENTE3_LOCAL_SERVICE_POLICY previous=$before state=[dbobj $config get ServiceState] expires_utc_day=$expires"
}
dbclose $db
exit
