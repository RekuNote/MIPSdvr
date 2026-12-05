# Update the local boot state using the Premiere's native MFS transaction API.
set db [dbopen /]
transaction {
    if {[catch {set config [db $db open /State/GeneralConfig]} message]} {
        if {$::errorCode ne "TV_DB_NOT_FOUND"} {
            error $message
        }
        set config [db $db create GeneralConfig]
    }

    # Configured stores the flag's index in the high bits and its value below.
    # The stock scheduler fixture uses these values for Guided and Network Setup.
    set previous [dbobj $config get Configured]
    dbobj $config clear Configured
    dbobj $config add Configured 1
    dbobj $config add Configured 257
    foreach value [lrange $previous 2 end] {
        dbobj $config add Configured $value
    }
    if {[file exists /etc/opente3-enable-tcp-remote]} {
        # IDA: DbSetupGeneralConfigUtil::SetTcpRemoteControl, attribute
        # 0x10080060. Native DbEnum TcpRemoteControlState::Enabled is 2.
        dbobj $config set TcpRemoteControl 2
    }
}
transaction {
    set config [db $db open /State/GeneralConfig]
    set values [dbobj $config get Configured]
    if {[lrange $values 0 1] ne {1 257}} {
        error "Guided and Network Setup flags could not be read back"
    }
    puts "OPENTE3_SETUP_AFTER $values"
}
if {[file exists /etc/opente3-jellyfin-channel-map.tsv]} {
    # IDA DbMwStateUtil::SetGuideChannelList 0x24c49d4, attribute
    # 0x0dff003c. Native GuideChannelList::Surf (3) is "My Channels".
    # The transport adapter updates RECEIVED through NPK, so failed channels
    # leave number gaps in the original renderer instead of stale guide rows.
    transaction {
        set state [db $db open /State/MyWorld]
        dbobj $state set GuideChannelList 3
        if {[dbobj $state get GuideChannelList] != 3} {error "Guide channel preference readback failed"}
    }
}
dbclose $db
