# Select the firmware's own UI preference in the disposable MFS overlay.
# DbEnum.tcl: ClassicUI=0, FlashUI=1, AtlasHDUI=2.
set mode [lindex $argv 0]
set offlineOptIn [expr {[lindex $argv 1] eq "1"}]
if {[lsearch -exact {0 1 2} $mode] < 0} {
    error "expected an ActiveUIMode of 0, 1, or 2"
}
set db [dbopen /]
transaction {
    if {[catch {set state [db $db open /State/MyWorld]} message]} {
        if {$::errorCode ne "TV_DB_NOT_FOUND"} {
            error $message
        }
        set state [db $db create MyWorldState]
    }
    puts "OPENTE3_UI_MODE_BEFORE [dbobj $state get ActiveUIMode]"
    dbobj $state set ActiveUIMode $mode
}
transaction {
    set state [db $db open /State/MyWorld]
    set result [dbobj $state get ActiveUIMode]
    if {$result != $mode} {
        error "ActiveUIMode did not read back correctly"
    }
    puts "OPENTE3_UI_MODE_AFTER $result"
}
if {$offlineOptIn} {
    # The virtual output is 1280x720. An empty source-image AvConfig otherwise
    # defaults to AUTO with no detected HDMI formats, trapping users in SD:
    # CheckHDSupported (IDA 0x105f9d8) rejects that empty list. Initialize only
    # missing preferences; retain video settings subsequently chosen in TiVo.
    transaction {
        if {[catch {set av [db $db open /State/AvConfig]} message]} {
            if {$::errorCode ne "TV_DB_NOT_FOUND"} {error $message}
            set av [db $db create AvConfig]
        }
        if {[dbobj $av get -noerror AspectRatio] eq ""} {
            dbobj $av set AspectRatio 2
        }
        if {[dbobj $av get -noerror DisplayFormat] eq ""} {
            dbobj $av set DisplayFormat 8
            dbobj $av set DisplayFormatMode 1
        }
        puts "OPENTE3_VIRTUAL_VIDEO aspect=[dbobj $av get AspectRatio] formats=[dbobj $av get DisplayFormat]"
        set mw [db $db open /State/MyWorld]
        set guideStyle [dbobj $mw get -noerror GuideStyle]
        set guideChannels [dbobj $mw get -noerror GuideChannelList]
        if {$guideStyle eq "" || $guideStyle eq "0"} {dbobj $mw set GuideStyle 2}
        if {$guideChannels eq "" || $guideChannels eq "0"} {dbobj $mw set GuideChannelList 1}
    }
    # IDA: IsUserOptInOkForHdui -> GetOptInOutFlags -> GetBackhaulDataOn.
    # This test flag is used only in the offline VM's disposable overlay.
    transaction {
        if {[catch {set arm [db $db open /State/ArmConfig]} message]} {
            if {$::errorCode ne "TV_DB_NOT_FOUND"} {
                error $message
            }
            set arm [db $db create ArmConfig]
        }
        puts "OPENTE3_HDUI_OPT_IN_BEFORE [dbobj $arm get BackhaulDataOn]"
        dbobj $arm set BackhaulDataOn 1
    }
    transaction {
        set arm [db $db open /State/ArmConfig]
        set result [dbobj $arm get BackhaulDataOn]
        if {$result != 1} {
            error "HDUI opt-in flag did not read back correctly"
        }
        puts "OPENTE3_HDUI_OPT_IN_AFTER $result"
    }
}
dbclose $db
