# Export via SQLite's backup API, without copying a live WAL database.
foreach name {Npk Ucl Ldr} {
 sqlite3 export /db/${name}Db.sqlite
 if {[catch {export backup /run/${name}Db.backup.sqlite} error]} {
  puts "OPENTE3_GUIDE_BACKUP_ERROR $name $error"
 } else {puts "OPENTE3_GUIDE_BACKUP_OK $name"}
 export eval {SELECT name FROM sqlite_master WHERE type='table'} row {
  if {[string match *Channel* $row(name)] || [string match *Station* $row(name)]} {
   set table $row(name)
   set count [export onecolumn "SELECT COUNT(*) FROM \"$table\""]
   puts "OPENTE3_GUIDE_TABLE $name $table $count"
  }
 }
 export close
}
exit
