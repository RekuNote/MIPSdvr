# Read the firmware-created schemas before MyWorld starts. Never synthesize
# application tables here: the original converter and upgraders own them.
foreach {database table} {TrioDb dvr LdrDb Showing} {
    set path "/db/${database}.sqlite"
    if {![file exists $path]} {
        error "missing firmware database $path"
    }
    sqlite3 opente3sql $path
    set count [opente3sql eval {
        SELECT count(*) FROM sqlite_master
        WHERE type='table' AND lower(name)=lower($table)
    }]
    if {$count != 1} {
        opente3sql close
        error "missing firmware table ${database}.${table}"
    }
    set integrity [opente3sql eval {PRAGMA quick_check}]
    opente3sql close
    if {$integrity ne "ok"} {
        error "firmware database $database failed quick_check: $integrity"
    }
    puts "OPENTE3_SQL_SCHEMA_OK ${database}.${table}"
}
