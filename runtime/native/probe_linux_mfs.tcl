# Read-only verification through the original interpreter and database code.
puts "OPENTE3_ORIGINAL_TCL [info patchlevel]"
set database [dbopen /]
transaction {
    set software [db $database open /SwSystem/ACTIVE]
    puts "OPENTE3_ORIGINAL_MFS_SOFTWARE [dbobj $software get Name]"
}
dbclose $database
puts OPENTE3_MFS_ATTACH_OK
