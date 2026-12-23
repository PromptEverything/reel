sub initConnect()
    m.connectEpoch = 0
    m.syncLead = 3
    m.prepareClock = invalid
    m.connectAck = ""
    m.screenId = "roku-" + CreateObject("roDateTime").AsSeconds().ToStr() + "-" + Rnd(1000000).ToStr()
    m.connectTimer = m.top.findNode("connectTimer")
    m.connectTimer.observeField("fire", "connectTick")
end sub

sub resetConnect()
    m.connectEpoch++
    m.connectAck = ""
    m.connectOpening = invalid
    m.connectBusy = false
    m.connectTimer.control = "stop"
end sub

sub connectTick()
    if m.connectBusy or m.csrf = "" then return
    state = "idle"
    row = {client: m.screenId, name: "Roku TV", ack: m.connectAck, position: 0, duration: 0}
    if m.active <> invalid
        state = "loading"
        if not m.pending and (m.player.state = "playing" or m.player.state = "paused") then state = m.player.state
        row.item = m.active.id
        row.duration = m.active.duration
        row.position = currentPosition()
        row.audio = Text(m.audioIndex)
        row.subtitles = m.captionId
        if m.prepareClock <> invalid and state <> "loading"
            m.syncLead = m.prepareClock.TotalSeconds()
            if m.syncLead < 1 then m.syncLead = 1
            if m.syncLead > 12 then m.syncLead = 12
            m.prepareClock = invalid
        end if
        if m.connectOpening <> invalid and row.item = m.connectOpening.item and state <> "loading"
            if m.connectOpening.paused and state = "playing"
                connectPause(true)
            else if not m.connectOpening.paused and state="paused"
                connectPause(false)
            else
                m.connectAck = m.connectOpening.id
                row.ack = m.connectAck
                m.connectOpening = invalid
            end if
        end if
    end if
    row.state = state
    m.connectBusy = true
    request("connect:" + m.connectEpoch.ToStr(), "/api/connect/poll", "POST", row)
end sub

sub connectResult(result as object)
    if result.tag <> "connect:" + m.connectEpoch.ToStr() then return
    m.connectBusy = false
    if result.status <> 200 then return
    cmd = result.data.command
    if cmd = invalid
        clock = result.data.sync
        if clock = invalid or m.pending then return
        if m.active = invalid or m.active.id <> clock.item
            connectOpen({id:"", item:clock.item, position:clock.position, paused:clock.state="paused"})
        else if Abs(currentPosition()-clock.position)>1.5
            drift = clock.position-currentPosition()
            if clock.state="playing" and drift<0 and drift>=-m.syncLead-2
                connectPause(true)
            else
                at = clock.position
                if clock.state="playing" then at += m.syncLead
                m.prepareClock = CreateObject("roTimespan")
                connectSeek(at,clock.state="paused")
            end if
        else
            connectPause(clock.state="paused")
        end if
        return
    end if
    if cmd.id = m.connectAck then return
    if cmd.action = "open"
        if m.connectOpening = invalid or m.connectOpening.id <> cmd.id then connectOpen(cmd)
        return
    end if
    if m.active <> invalid and m.active.id = cmd.item
        if m.pending then return
        if cmd.action = "seek"
            connectSeek(cmd.value,m.player.state="paused")
        else if cmd.action = "pause" or cmd.action = "play"
            connectPause(cmd.action="pause")
        else if cmd.action = "next"
            connectNext()
        else if cmd.action = "stop"
            stopPlayback()
        else if cmd.action = "audio"
            for each track in m.active.audioTracks
                if Text(track.index) = cmd.value
                    m.audioIndex = track.index
                    connectSeek(currentPosition(),m.player.state="paused")
                    exit for
                end if
            end for
        else if cmd.action = "subtitles"
            selectCaptions(cmd.value)
        end if
    end if
    m.connectAck = cmd.id
end sub

sub connectOpen(cmd as object)
    m.prepareClock = CreateObject("roTimespan")
    m.connectOpening = cmd
    m.connectBusy = true
    request("screenItem:" + m.connectEpoch.ToStr(), "/api/items/" + Encode(cmd.item))
end sub

sub connectItem(result as object)
    if result.tag <> "screenItem:" + m.connectEpoch.ToStr() then return
    m.connectBusy = false
    cmd = m.connectOpening
    if result.status <> 200 or cmd = invalid
        m.connectOpening = invalid
        return
    end if
    if m.active <> invalid then progressTick()
    if m.top.dialog <> invalid then m.top.dialog.close = true
    beginItem(result.data,cmd.position)
end sub

function markerAt() as string
    if m.active = invalid or m.active.markers = invalid then return ""
    marks = m.active.markers
    at = currentPosition()
    if marks.intro <> invalid and at >= marks.intro[0] and at < marks.intro[1] then return "intro"
    if marks.credits <> invalid and at >= marks.credits[0] then return "credits"
    return ""
end function

sub skipMarker()
    kind = markerAt()
    if kind = "intro"
        connectSeek(m.active.markers.intro[1], false)
    else if kind = "credits"
        if m.nextItem <> invalid then connectNext() else connectSeek(m.active.duration-1,false)
    end if
end sub

sub previewFrame(at as double, visible as boolean)
    poster = m.top.findNode("previewFrame")
    if poster = invalid then return
    if not visible or m.active = invalid or m.active.markers = invalid or m.active.markers.frames = invalid or m.active.markers.frames = 0
        poster.visible = false
        return
    end if
    index = Int(at / m.active.markers.step)
    if index >= m.active.markers.frames then index = m.active.markers.frames-1
    uri = m.base + "/api/items/" + m.active.id + "/preview/" + index.ToStr()
    if poster.uri <> uri then poster.uri = uri
    poster.visible = true
end sub

sub connectPause(paused as boolean)
    if paused <> m.wantPaused then togglePlayback()
end sub
sub connectSeek(at as double, paused as boolean)
    startPlayback(at,paused)
end sub
sub connectNext()
    advanceNext(false)
end sub
