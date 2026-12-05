# IDA: TvAesSqlQueries::{Get,Set}BaseImageUrl (0x01c05034/0x01c0536c)
# use this key in the firmware's own BaseImageUrl table. The original handler
# otherwise waits for remote imageFetchingInstructionsGet while disconnected.
# This is an explicit MIPSdvr content-source setting, not recovered TiVo data.
set input [open /etc/opente3-image-base-url r]
set baseUrl [string trim [read $input]]
close $input
if {$baseUrl eq ""} {error "image base URL cannot be empty"}
sqlite3 opente3images /db/TrioDb.sqlite
opente3images transaction {
    opente3images eval {
        INSERT OR REPLACE INTO BaseImageUrl(key, baseImageUrl)
        VALUES('imageFetchingInfo.baseImageUrl', $baseUrl)
    }
}
set stored [opente3images eval {
    SELECT baseImageUrl FROM BaseImageUrl
    WHERE key='imageFetchingInfo.baseImageUrl'
}]
opente3images close
if {$stored ne $baseUrl} {error "image base URL readback failed"}
puts "OPENTE3_IMAGE_BASE_URL $stored"

# Use the firmware's documented Encore display preference. The shipped
# Trio_v26_v27 upgrader maps VideoWindowShow to displayScaledVideo.
sqlite3 opente3display /db/TrioDb.sqlite
set currentDisplay [opente3display eval {SELECT data FROM trio_local_app_data WHERE appName='tivo_encore' AND key='displaySettings'}]
if {$currentDisplay eq ""} {
 set defaults {"type":"displaySettings","displayScaledVideo":true,"activeUiMode":"hdui"}
 # Keep JSON braces as part of the stored original schema object.
 set defaults [format "{%s}" $defaults]
 opente3display eval {INSERT INTO trio_local_app_data(appName,key,data) VALUES('tivo_encore','displaySettings',$defaults)}
 puts OPENTE3_NATIVE_VIDEO_WINDOW_DEFAULT_ENABLED
}
opente3display close

# Apply the requested default once. The firmware's DbEnum.tcl defines
# LetterboxColor::Black = 1 and Gray = 2. Revision 1 mistakenly wrote Gray;
# migrate that default once, then keep later native Video Settings changes.
set defaultMarker /etc/opentivo-display-defaults
if {[file exists $defaultMarker]} {
 set fd [open $defaultMarker r];set applied [string trim [read $fd]];close $fd
 if {$applied ne "2"} {
  if {[catch {
   set db [dbopen /]
   transaction {set av [db $db open /State/AvConfig];dbobj $av set LetterboxColor 1}
   dbclose $db
   set fd [open $defaultMarker w];puts $fd 2;close $fd
   puts OPENTIVO_NATIVE_LETTERBOX_DEFAULT_BLACK
  } message]} {puts "OPENTIVO_NATIVE_LETTERBOX_DEFAULT_PENDING"}
 }
}
