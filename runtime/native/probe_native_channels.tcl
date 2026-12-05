# Read-only inspection of metadata created through the native NPK service.
foreach name {Npk Ldr} {
 sqlite3 inspect /db/${name}Db.sqlite
 puts "OPENTE3_DB $name"
 inspect eval {SELECT name,sql FROM sqlite_master WHERE type='table'} row {
  if {[string match *Channel* $row(name)] || [string match *Station* $row(name)] || [string match *Program* $row(name)] || [string match *Showing* $row(name)]} {
   puts "OPENTE3_SCHEMA $row(name) $row(sql)"
  }
 }
 inspect close
}
exit
