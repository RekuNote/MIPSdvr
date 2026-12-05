# Read-only discovery of the original command surface; always exit tivosh.
foreach command [lsort [info commands]] {
    if {[regexp -nocase {npk|channel|tvbus|sql|guide|station} $command]} {
        puts "OPENTE3_CATALOG_COMMAND $command"
    }
}
exit
