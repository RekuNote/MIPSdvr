# Read only: inspect the firmware's saved display preferences.
set db [dbopen /]
transaction {
 foreach path {/State/AvConfig /State/MyWorld} {
  if {[catch {set obj [db $db open $path]} message]} {puts "$path $message"; continue}
  foreach attr {LetterboxColor AspectRatio DisplayFormat DisplayFormatMode HybridDisplayFormats ProgressiveVideoFormat ActiveUIMode} {
   if {![catch {set value [dbobj $obj get $attr]}]} {puts "$path $attr=$value"}
  }
 }
}
dbclose $db
exit
