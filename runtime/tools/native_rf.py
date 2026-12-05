"""Persistent original NPK tuning metadata for the virtual clear-QAM board."""
import uuid

from dvr_lineup import frequency, TRANSPORT_STREAM_ID


def network_fields(major, minor=0):
    """AtscV2 is the stock CreateReal variant saved by the TMS source."""
    if type(major) is not int or type(minor) is not int:
        raise ValueError('Native RF channel number must be integral')
    if minor or not 1 <= major <= 9999:
        return ''
    return (' networkInfo [list .type TvNpkChannelDefinitionAtscV2 '
            f'carrierFrequency {frequency(major)} programNumber 1 '
            f'transportStreamId {TRANSPORT_STREAM_ID} eModulation QAM_256 fHasCaDescriptor false]')


def tuning(entries):
    """Opaque current capabilities only; no provider URL enters RF metadata."""
    result = {}
    for entry in entries:
        major, minor = entry['number']
        if not network_fields(major, minor):
            continue
        key, identity = str(frequency(major)), uuid.UUID(entry['id']).hex
        if key in result and result[key] != identity:
            raise ValueError('Ambiguous virtual RF channel frequency')
        result[key] = identity
    return result


# These are original typed API calls, not a shadow channel database. Startup
# owns this phase before the EPG transaction, UI and background SQL writers.
MIGRATION_TCL = r'''
proc opente3RfNetworkMatches {value carrier depth} {
 if {$depth>6 || ![llength $value]} {return 0}
 if {[llength $value]%2==0 && ![catch {array set fields $value}] && [info exists fields(.type)]} {
  if {$fields(.type) eq "TvNpkChannelDefinitionAtscV2"} {
   return [expr {[info exists fields(carrierFrequency)] && $fields(carrierFrequency)==$carrier &&
    [info exists fields(programNumber)] && $fields(programNumber)==1 &&
    [info exists fields(transportStreamId)] && $fields(transportStreamId)==1 &&
    [info exists fields(eModulation)] && [lsearch -exact {QAM_256 16} $fields(eModulation)]>=0 &&
    [info exists fields(fHasCaDescriptor)] && [lsearch -exact {false 0} $fields(fHasCaDescriptor)]>=0}]
  }
  foreach name {networkInfo vNetworks} {
   if {[info exists fields($name)] && [opente3RfNetworkMatches $fields($name) $carrier [expr {$depth+1}]]} {return 1}
  }
 } else {
  foreach child $value {if {[opente3RfNetworkMatches $child $carrier [expr {$depth+1}]]} {return 1}}
 }
 return 0
}
proc opente3RfMapMatches {key identity} {
 if {![file exists /run/opente3-jellyfin-live-tv-authorized]} {return 0}
 set input [open /etc/opente3-jellyfin-channel-map.tsv r]
 set matches 0;set keys 0
 while {[gets $input line]>=0} {
  if {[llength $line]!=3} {continue}
  foreach {major minor current} $line break
  if {![regexp {^[0-9]{1,4}$} $major] || ![regexp {^[0-9]{1,5}$} $minor]} {continue}
  scan $major %d majorValue;scan $minor %d minorValue
  if {"$majorValue.$minorValue" eq $key} {
   incr keys
   if {$current eq $identity} {incr matches}
  }
 }
 close $input
 return [expr {$keys==1 && $matches==1}]
}
proc opente3RfPlan {specification} {
 array set expected $specification
 set plan {};set checked 0;set unchanged 0;set skipped 0
 sqlite3 rf /db/NpkDb.sqlite -create 0
 rf timeout 5000
 rf eval {PRAGMA query_only=ON}
 set failed [catch {
  rf eval {BEGIN}
  rf eval {SELECT channelId,majorNumber,minorNumber,channelBits,sourceType,connectorType FROM CsChannel WHERE channelSourceId=1 AND (channelBits&256)!=0} row {
   set major $row(majorNumber);set minor $row(minorNumber)
   if {$minor<0} {set minor 0}
   set key $major.$minor
   if {![info exists expected($key)]} {continue}
   foreach {carrier identity} $expected($key) break
   incr checked
   set channel $row(channelId)
   set merged [rf eval {SELECT channelId FROM MergedChannel WHERE cs1channelId=$channel AND majorNumber=$major AND minorNumber IN (-1,0)}]
   if {[llength $merged]!=1} {error "Ambiguous owned RF channel identity"}
   if {[rf onecolumn {SELECT count(*) FROM CsChannel WHERE channelSourceId=1 AND majorNumber=$major AND minorNumber IN (-1,0)}]!=1} {error "Duplicate owned RF source channel"}
   if {($row(channelBits)&4096)!=0 && [rf onecolumn {SELECT count(*) FROM CsAtscV2NetworkInfo WHERE channelSourceId=1 AND channelId=$channel AND carrierFrequency=$carrier AND programNumber=1 AND transportStreamId=1 AND eModulation=16 AND fHasCaDescriptor=0}]==1} {
    incr unchanged
    continue
   }
   # This exact stock source loader owns RF/clear digital records, not VOD,
   # broadband, external inputs, or undocumented source-specific user bits.
   if {$minor || $major<1 || $major>9999 ||
       !(($row(sourceType)==1 && $row(connectorType)==1) || ($row(sourceType)==2 && $row(connectorType)==2)) ||
       ($row(channelBits)&~0xF0193B)!=0} {incr skipped;continue}
   lappend plan [list $major $minor $carrier $identity $channel [lindex $merged 0]]
  }
  rf eval {COMMIT}
 }]
 if {$failed} {catch {rf eval {ROLLBACK}}}
 rf close
 if {$failed} {error "Original RF ownership snapshot failed"}
 return [list $plan $checked $unchanged $skipped]
}
proc opente3RfCurrent {major minor} {
 set number [list .type TvBusChannelNumberV2 major $major]
 if {$minor} {lappend number minor $minor}
 set query [list .type TvNpkChannelFindRequest channelSearchCriteria [list .type TvNpkChannelDefinition channelNumber $number] eDefinitionFlags ALL fFindOnlyOneChannel true]
 array set result [tvidl serialtolist [tvbus simplecall TvNpkChannelFindQuery [tvidl listtoserial $query]]]
 if {$result(eStatus) ne "OK" || [llength $result(vChannels)]!=1} {error "Expected one current owned RF channel"}
 return [lindex $result(vChannels) 0]
}
proc opente3RfPrivate {path raw} {
 set output [open $path {WRONLY CREAT EXCL}]
 fconfigure $output -translation binary
 puts -nonewline $output $raw
 flush $output;close $output
 file attributes $path -permissions 0600
}
proc opente3RfRepair {item} {
 foreach {major minor carrier identity sourceId mergedId} $item break
 set key $major.$minor
 if {![opente3RfMapMatches $key $identity]} {error "Owned RF capability changed"}
 array set before [opente3RfCurrent $major $minor]
 if {$before(idChannel)!=$mergedId || ($before(channelBits)&256)==0} {error "Owned RF native identity changed"}
 array set channel [array get before]
 set channel(idChannel) $sourceId
 set channel(channelBits) [expr {$channel(channelBits)|4096}]
 set channel(networkInfo) [list .type TvNpkChannelDefinitionAtscV2 carrierFrequency $carrier programNumber 1 transportStreamId 1 eModulation QAM_256 fHasCaDescriptor false]
 set request [list .type TvNpkChannelCreateRealRequest channel [array get channel] fSaveChannel true]
 set raw [tvidl listtoserial $request]
 tvidl serialtolist $raw
 set base /run/opente3-native-rf-migration
 if {[file exists $base] || ![catch {file type $base}]} {
  if {[file type $base] ne "directory"} {error "RF migration backup root is not a directory"}
 } else {file mkdir $base}
 file attributes $base -permissions 0700
 set folder $base/$key-$sourceId
 if {[file exists $folder] || ![catch {file type $folder}]} {error "Refusing to repeat an outstanding RF update"}
 file mkdir $folder
 file attributes $folder -permissions 0700
 opente3RfPrivate $folder/before.idl [tvidl listtoserial [array get before]]
 opente3RfPrivate $folder/request.idl $raw
 opente3RfPrivate $folder/identity [list major $major minor $minor source $sourceId merged $mergedId carrier $carrier]
 opente3RfPrivate $folder/stages "native_save\n"
 if {![opente3RfMapMatches $key $identity]} {error "Owned RF capability changed before native Save"}
 array set reply [tvidl serialtolist [tvbus simplecall TvNpkChannelCreateRealQuery $raw]]
 if {$reply(.type) ne "TvNpkChannelResult" || [lsearch -exact {OK CREATE_REAL_FAILURE} $reply(eStatus)]<0} {error "Unexpected native RF update response"}
 # The stock existing-source response can report CREATE_REAL_FAILURE because
 # it re-finds a source ID in the merged namespace AFTER committing the Save.
 # That response is never sufficient: verify the independent current native
 # definition. Never repeat Save or manufacture a successful native reply.
 if {![opente3RfMapMatches $key $identity]} {error "Owned RF capability changed after native Save"}
 array set current [opente3RfCurrent $major $minor]
 if {$current(idChannel)!=$mergedId || ($current(channelBits)&4096)==0 ||
     ($current(channelBits)&~(4096|1048576))!=($before(channelBits)&~(4096|1048576)) ||
     ![opente3RfNetworkMatches [array get current] $carrier 0]} {error "Native RF Save outcome remains unverified"}
 if {[info exists before(idStation)] && (![info exists current(idStation)] || $current(idStation)!=$before(idStation))} {error "RF update changed the station identity"}
 set journal [open $folder/stages a]
 puts $journal native_commit_verified
 flush $journal;close $journal
 return 1
}
proc opente3RfMigrate {specification} {
 if {![info exists ::env(OPENTE3_NATIVE_TUNERS)] || $::env(OPENTE3_NATIVE_TUNERS) ne "1" ||
     ![file exists /run/opente3-jellyfin-live-tv-authorized]} {return}
 foreach {plan checked unchanged skipped} [opente3RfPlan $specification] break
 set updated 0
 foreach item $plan {incr updated [opente3RfRepair $item]}
 puts "OPENTE3_NATIVE_RF_METADATA checked=$checked updated=$updated unchanged=$unchanged skipped=$skipped"
 flush stdout
}
'''


def migration_script(entries, existing):
    existing = set(map(tuple, existing))
    fields = []
    for entry in entries:
        major, minor = entry['number']
        if (major, minor) not in existing or not network_fields(major, minor):
            continue
        identity = uuid.UUID(entry['id']).hex
        fields.append(f'{major}.{minor} {{{frequency(major)} {identity}}}')
    if not fields:
        return ''
    return MIGRATION_TCL + '\nopente3RfMigrate {' + ' '.join(fields) + '}\n'
