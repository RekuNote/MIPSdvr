# Read-only inspection of the firmware's service-policy object.
set db [dbopen /]
transaction {
 foreach path {/State/ServiceConfig /State/GeneralConfig} {
  if {[catch {set object [db $db open $path]} error]} {puts "OPENTE3_SERVICE_OPEN $path $error"; continue}
  foreach attribute {ServiceState State AccountStatus ServiceStatus ProgramGuideDataType} {
   if {![catch {dbobj $object get $attribute} value]} {puts "OPENTE3_SERVICE_FIELD $path $attribute $value"}
  }
 }
}
dbclose $db
exit
