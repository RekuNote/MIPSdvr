"""Owned broadcast taxonomy for the original native My Shows filter factory.

Native filter category IDs carry original APG label indices. Their separate
backing SQL server IDs come from real owned MFS Genre objects. Only the
original guest Tcl SQLite API projects those objects into its PgDb, as for EPG.
"""
import json
from pathlib import Path

GENRES=((1006,'Movies'),(1009,'Sports'),(22,'Kids'),(73,'News'),
        (34,'Documentary'),(69,'Music'))


def programme_labels(item):
    source=item.get('Genres') or []
    genres={str(value).strip().casefold() for value in (source if isinstance(source,(list,tuple)) else [])
            if isinstance(value,str)}
    labels=[]
    for label,positive in (
        (1006,item.get('IsMovie') is True or item.get('Type')=='Movie' or bool(genres&{'movie','movies'})),
        (1009,item.get('IsSports') is True or bool(genres&{'sports','sport'})),
        (22,item.get('IsKids') is True or bool(genres&{'kids','children',"children's",'childrens','family'})),
        (73,item.get('IsNews') is True or bool(genres&{'news','current affairs'})),
        (34,bool(genres&{'documentary','documentaries','factual'})),
        (69,bool(genres&{'music','concert','concerts'})),
    ):
        if positive:labels.append(label)
    return labels


def owned_category_ids(path=None):
    """Authorize native label identities using our genuine MFS receipt.

    Original recordingFilterSearch categoryFilterSource uses ca.<labelIndex>
    (Movies is ca.1006), independently of the backing Genre object's fsid.
    The six original category identities are accepted only after validating
    ownership of every projected Genre. No live SQLite reads are needed.
    """
    if path is None:
        from setup_linux_translation import data_root
        path=Path(data_root())/'linuxfs/runtime/db/opente3-jellyfin-genres/category-ids.json'
    try:
        path=Path(path)
        if path.is_symlink() or path.stat().st_size>4096:return {}
        row=json.loads(path.read_text(encoding='ascii'))
        ids=row['categories'];root=row['root']
        if row.get('version')!=1 or type(root) is not int or not 0<root<2**31:return {}
        if set(ids)!={str(label) for label,_ in GENRES}:return {}
        numbers=list(ids.values())
        if any(type(n) is not int or not 0<n<2**31 or n==root for n in numbers) or len(set(numbers))!=len(numbers):return {}
        return {'tivo:ca.'+label:int(label) for label in ids}
    except (OSError,ValueError,KeyError,TypeError):return {}


TCL = r'''
# Authored metadata only: original Genre objects and the original guest PgDb.
set opente3GenreDefinitions {1006 Movies 1009 Sports 22 Kids 73 News 34 Documentary 69 Music}
if {![info exists opente3GenreAuditDirectory]} {set opente3GenreAuditDirectory /db/opente3-jellyfin-genres}

proc opente3GenreLookup {path name value} {
 global db
 if {[catch {set object [db $db open $path]}]} {return 0}
 set id [dbobj $object fsid]
 if {[dbobj $object type] ne "Genre" || ![string is integer -strict $id] || $id<=0 || $id>=2147483648 ||
     [dbobj $object get -noerror Name] ne $name || [dbobj $object get -noerror Value]!=$value ||
     [dbobj $object get -noerror ServerId] ne "A$id"} {error OPENTE3_GENRE_FOREIGN_MFS}
 return $id
}

proc opente3GenreCreate {path name value} {
 global db
 set object [db $db create Genre]
 set id [dbobj $object fsid]
 if {![string is integer -strict $id] || $id<=0 || $id>=2147483648} {error OPENTE3_GENRE_ID_RANGE}
 dbobj $object set Path $path
 dbobj $object set Name $name
 dbobj $object set Value $value
 dbobj $object set ServerId A$id
 return [list $id $object]
}

proc opente3GenreRows {root ids} {
 global opente3GenreDefinitions
 array set known $ids
 set rows {};set position 0
 foreach {label name} $opente3GenreDefinitions {
  incr position
  if {![info exists known($label)] || !$known($label)} {continue}
  set key [expr {(wide($root)<<32)|wide($position)}]
  lappend rows [list $key $root $position $label -1 $known($label) $name]
 }
 return $rows
}

proc opente3GenreSqlState {root ids} {
 global opente3GenreDefinitions
 # -1 means foreign,0 means an empty/owned partial projection,1 is complete.
 set objects [pg eval {SELECT objectId,objectVersion,categorySystemTitle,isRoot FROM categorySystemObject ORDER BY objectId}]
 if {[llength $objects] && $objects ne [list $root 1 Genres 1]} {return -1}
 set expected [opente3GenreRows $root $ids]
 set rows [pg eval {SELECT objectIdPositionIndex,objectId,position,categoryLabelIndex,subcategoryObjectId,serverId,categoryLabel FROM categorySystemLabel ORDER BY objectIdPositionIndex}]
 foreach {key parent position label child server name} $rows {
  if {[lsearch -exact $expected [list $key $parent $position $label $child $server $name]]<0} {return -1}
 }
 return [expr {[llength $objects]==4 && [llength $rows]==7*[llength $expected] && [llength $expected]==[llength $opente3GenreDefinitions]/2}]
}

proc opente3GenreJournal {path phase root} {
 if {[file exists $path] && [file type $path] ne "file"} {error OPENTE3_GENRE_JOURNAL_NOT_REGULAR}
 set output [open $path a]
 file attributes $path -permissions 0600
 puts $output [list OPENTE3_GENRE_JOURNAL 1 $phase $root [clock seconds]]
 close $output
}

proc opente3GenreReceipt {root ids} {
 global opente3GenreAuditDirectory
 set path $opente3GenreAuditDirectory/category-ids.json
 set pairs {};foreach {label id} $ids {lappend pairs "\"$label\":$id"}
 set content "\{\"version\":1,\"root\":$root,\"categories\":\{[join $pairs ,]\}\}"
 if {[file exists $path]} {
  if {[file type $path] ne "file"} {error OPENTE3_GENRE_RECEIPT_NOT_REGULAR}
  set input [open $path r];set previous [read $input];close $input
  if {$previous eq "$content\n"} {return}
 }
 set temporary $path.[pid].tmp
 set output [open $temporary {WRONLY CREAT EXCL}]
 file attributes $temporary -permissions 0600
 puts $output $content
 close $output
 file rename -force $temporary $path
}

proc opente3BootstrapGenres {} {
 global db opente3GenreDefinitions opente3GenreAuditDirectory
 # Require the real original schema. Never upgrade or replace user tables.
 foreach {table fields} {
  categorySystemObject {objectId objectVersion categorySystemTitle isRoot}
  categorySystemLabel {objectIdPositionIndex objectId position categoryLabelIndex subcategoryObjectId serverId categoryLabel}
 } {
  set columns {}
  foreach {cid name type notnull default primary} [pg eval "PRAGMA table_info($table)"] {lappend columns $name}
  foreach field $fields {if {[lsearch -exact $columns $field]<0} {error OPENTE3_GENRE_SCHEMA}}
 }
 set prefix /OpenTE3/Jellyfin/Genres
 set root 0;set ids {};set allowed 1;set sqlCount [pg onecolumn {SELECT COUNT(*) FROM categorySystemObject}]
 incr sqlCount [pg onecolumn {SELECT COUNT(*) FROM categorySystemLabel}]
 transaction {
  set root [opente3GenreLookup $prefix/Root Genres 0]
  foreach {label name} $opente3GenreDefinitions {
   lappend ids $label [opente3GenreLookup $prefix/$label $name $label]
  }
  # All reads/foreign guards precede every MFS mutation in this transaction.
  array set known $ids
  set childIds {};foreach {label id} $ids {if {$id} {lappend childIds $id}}
  set children {}
  if {$root} {
   set parent [db $db open $prefix/Root]
   foreach child [dbobj $parent get -noerror Child] {
    set id [dbobj $child fsid]
    if {[lsearch -exact $childIds $id]<0} {error OPENTE3_GENRE_FOREIGN_CHILD}
    lappend children $id
   }
  }
  if {$sqlCount && (!$root || [opente3GenreSqlState $root $ids]<0)} {set allowed 0}
  if {$allowed} {
   if {!$root} {
    foreach {root parent} [opente3GenreCreate $prefix/Root Genres 0] break
   } else {set parent [db $db open $prefix/Root]}
   set ids {}
   foreach {label name} $opente3GenreDefinitions {
    set id $known($label)
    set child {}
    if {!$id} {
     # Native Path indexing is visible after commit. Keep the actual newly
     # created handle while this original MFS transaction is still active.
     foreach {id child} [opente3GenreCreate $prefix/$label $name $label] break
    }
    lappend ids $label $id
    if {[lsearch -exact $children $id]<0} {
     if {$child eq ""} {set child [db $db open $prefix/$label]}
     dbobj $parent add Child $child
     lappend children $id
    }
   }
  }
 }
 if {!$allowed} {return 0}
 set state [opente3GenreSqlState $root $ids]
 if {$state<0} {return 0}
 if {[file exists $opente3GenreAuditDirectory] && [file type $opente3GenreAuditDirectory] ne "directory"} {error OPENTE3_GENRE_AUDIT_NOT_DIRECTORY}
 file mkdir $opente3GenreAuditDirectory
 file attributes $opente3GenreAuditDirectory -permissions 0700
 if {$state==1} {opente3GenreReceipt $root $ids;return 1}
 set backup $opente3GenreAuditDirectory/backup-$root.tcl
 set header [list OPENTE3_GENRE_BACKUP 1 $root]
 if {[file exists $backup]} {
  if {[file type $backup] ne "file"} {error OPENTE3_GENRE_BACKUP_NOT_REGULAR}
  set input [open $backup r];set first [gets $input];close $input
  if {$first ne $header} {error OPENTE3_GENRE_BACKUP_IDENTITY}
 } else {
  set output [open $backup {WRONLY CREAT EXCL}]
  file attributes $backup -permissions 0600
  puts $output $header
  puts $output [list categorySystemObject [pg eval {SELECT objectId,objectVersion,categorySystemTitle,isRoot FROM categorySystemObject ORDER BY objectId}]]
  puts $output [list categorySystemLabel [pg eval {SELECT objectIdPositionIndex,objectId,position,categoryLabelIndex,subcategoryObjectId,serverId,categoryLabel FROM categorySystemLabel ORDER BY objectIdPositionIndex}]]
  close $output
 }
 set journal $opente3GenreAuditDirectory/journal-$root.tcl
 opente3GenreJournal $journal BEGIN $root
 set begun 0
 if {[catch {
  pg eval {BEGIN IMMEDIATE}
  set begun 1
  if {[opente3GenreSqlState $root $ids]<0} {error OPENTE3_GENRE_FOREIGN_SQL}
  pg eval {INSERT OR IGNORE INTO categorySystemObject(objectId,objectVersion,categorySystemTitle,isRoot) VALUES($root,1,'Genres',1)}
  foreach row [opente3GenreRows $root $ids] {
   foreach {key parent position label child server name} $row break
   pg eval {INSERT OR IGNORE INTO categorySystemLabel(objectIdPositionIndex,objectId,position,categoryLabelIndex,subcategoryObjectId,serverId,categoryLabel) VALUES($key,$parent,$position,$label,$child,$server,$name)}
  }
  if {[opente3GenreSqlState $root $ids]!=1} {error OPENTE3_GENRE_VALIDATION}
  pg eval {COMMIT}
  set begun 0
 } message]} {
  if {$begun} {pg eval {ROLLBACK}}
  opente3GenreJournal $journal ROLLBACK $root
  error OPENTE3_GENRE_SQL_ROLLBACK
 }
 opente3GenreJournal $journal COMMIT $root
 opente3GenreReceipt $root $ids
 puts "OPENTE3_NATIVE_GENRE_BOOTSTRAP ready=1 categories=[expr {[llength $opente3GenreDefinitions]/2}]"
 flush stdout
 return 1
}

proc opente3MergeProgrammeGenres {object labels} {
 global opente3GenreDefinitions
 set existing [dbobj $object get -noerror Genre]
 if {![llength $labels]} {return $existing}
 set owned {};foreach {label name} $opente3GenreDefinitions {lappend owned $label}
 set result {}
 foreach value $existing {if {[lsearch -exact $owned $value]<0 && [lsearch -exact $result $value]<0} {lappend result $value}}
 foreach label $labels {if {[lsearch -exact $owned $label]>=0 && [lsearch -exact $result $label]<0} {lappend result $label}}
 dbobj $object remove Genre
 foreach label $result {dbobj $object add Genre $label}
 return $result
}

proc opente3MergeSeriesGenres {object labels} {
 global opente3GenreDefinitions
 set result [dbobj $object get -noerror Genre]
 set owned {};foreach {label name} $opente3GenreDefinitions {lappend owned $label}
 foreach label $labels {
  if {[lsearch -exact $owned $label]>=0 && [lsearch -exact $result $label]<0} {
   dbobj $object add Genre $label
   lappend result $label
  }
 }
 return $result
}

proc opente3ProjectGenres {kind identity labels} {
 global opente3GenreDefinitions
 # The surrounding original station transaction owns COMMIT/ROLLBACK.
 if {![string is integer -strict $identity] || $identity<=0 || $identity>=2147483648} {error OPENTE3_GENRE_PROGRAM_ID}
 if {$kind eq "program"} {
  # REPLACE does not reliably run the original ClobberProgram delete trigger
  # when recursive_triggers is disabled. Reconcile only our six categories;
  # retain every foreign relation and the original series union semantics.
  foreach {owned name} $opente3GenreDefinitions {
   if {[lsearch -exact $labels $owned]<0} {
    pg eval {DELETE FROM genre WHERE programId=$identity AND genreId=$owned}
   }
  }
 }
 set position 0
 foreach label $labels {
  if {![string is integer -strict $label] || $label<0 || $label>65535} {continue}
  incr position
  set key [expr {(wide($identity)<<32)|wide($label)}]
  if {$kind eq "program"} {
   pg eval {INSERT OR IGNORE INTO genre(programGenreId,programId,genreId,position) VALUES($key,$identity,$label,$position)}
  } elseif {$kind eq "series"} {
   pg eval {INSERT OR IGNORE INTO seriesGenre(seriesGenreId,serverId,genreId,position) VALUES($key,$identity,$label,$position)}
  } else {error OPENTE3_GENRE_PROGRAM_KIND}
 }
}
'''


def bootstrap_script():
    """Serialized boot helper, also usable before a deliberate guide refresh."""
    return r'''
sqlite3 pg /db/PgDb.sqlite
set db [dbopen /]
rename transaction opente3OriginalGenreTransaction
proc transaction {body} {
 for {set attempt 0} {1} {incr attempt} {
  if {![catch {uplevel 1 [list opente3OriginalGenreTransaction $body]} result]} {return $result}
  if {$attempt>=30 || ![string match *LOCK_CONFLICT* $result]} {error $result $::errorInfo $::errorCode}
  after [expr {100+$attempt*50}]
 }
}
''' + TCL + r'''
if {[catch {set ready [opente3BootstrapGenres]} message]} {
 set reason UNKNOWN
 regexp {OPENTE3_GENRE_[A-Z_]+|TV_DB_[A-Z_]+|SQLITE_[A-Z_]+} $message reason
 puts "OPENTE3_NATIVE_GENRE_BOOTSTRAP ready=0 failed=1 reason=$reason"
 flush stdout
 dbclose $db
 pg close
 flush stdout
 exit 2
}
if {!$ready} {puts "OPENTE3_NATIVE_GENRE_BOOTSTRAP ready=0 foreign=1 preserved=1"}
flush stdout
dbclose $db
pg close
flush stdout
exit 0
'''
