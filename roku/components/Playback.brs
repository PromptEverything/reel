' PlaybackInput owns remote keys even when the visual control bar is hidden.
sub initPlaybackControls()
    m.controlIndex = 2
    m.controlNodes = []
    m.drawnControlIndex = -2
    m.optionOpen = false
    m.seekPreview = false
    m.wantPaused = false
    m.lastPosition = 0
    m.captionVersion = 0
    m.captionId = ""
    m.cues = []
    m.captionCursor = 0
    m.captionLastTime = -1
    names = ["Back", "-30 sec", "Play", "+30 sec", "Captions", "Language", "Quality", "Next", "Autoplay"]
    for i = 0 to names.Count() - 1
        group = m.top.findNode("transport").CreateChild("Group")
        group.translation = [i * 131, 0]
        background = group.CreateChild("Rectangle")
        background.width = 122
        background.height = 54
        background.color = "0x253244ff"
        label = group.CreateChild("Label")
        label.translation = [4, 10]
        label.width = 114
        label.height = 34
        label.horizAlign = "center"
        label.vertAlign = "center"
        label.font = m.top.findNode("playHint").font
        label.text = names[i]
        label.color = "0xffffffff"
        m.controlNodes.Push({background: background, label: label})
    end for
end sub

sub updateControls()
    label = "Pause"
    if m.wantPaused or m.player.state = "paused" then label = "Play"
    if m.playbackFailed then label = "Retry"
    if m.completed then label = "Replay"
    m.controlNodes[2].label.text = label
    m.controlNodes[4].label.text = "CC: Off"
    if m.captionId <> "" then m.controlNodes[4].label.text = "CC: On"
    m.controlNodes[6].label.text = "Quality"
    if m.quality <> "auto" then m.controlNodes[6].label.text = m.quality + "p"
    m.controlNodes[8].label.text = "Auto: Off"
    if m.autoplay then m.controlNodes[8].label.text = "Auto: On"
    updateControlFocus()
end sub

sub showControls()
    ' Establish input first. It stays on the same node when this bar appears.
    restorePlaybackFocus()
    m.overlay.visible = true
    restartControlTimer()
    updateControls()
    updateCaptions()
end sub

sub restartControlTimer()
    m.hideTimer.control = "stop"
    if not m.wantPaused and not m.optionOpen and not m.seekPreview then m.hideTimer.control = "start"
end sub

sub updateControlFocus()
    if m.drawnControlIndex = m.controlIndex then return
    if m.drawnControlIndex >= 0 and m.drawnControlIndex < m.controlNodes.Count()
        oldButton = m.controlNodes[m.drawnControlIndex]
        oldButton.background.color = "0x253244ff"
        oldButton.label.color = "0xffffffff"
    end if
    if m.controlIndex >= 0
        button = m.controlNodes[m.controlIndex]
        button.background.color = "0xedbf75ff"
        button.label.color = "0x0c0f14ff"
    end if
    m.top.findNode("seekTrack").color = "0x596473ff"
    if m.controlIndex = -1 then m.top.findNode("seekTrack").color = "0xffffffff"
    m.drawnControlIndex = m.controlIndex
end sub

sub playbackKeyPressed(event as object)
    if m.active = invalid or m.optionOpen then return
    onKeyEvent(event.GetData(), true)
end sub

sub restorePlaybackFocus()
    ' Dialog teardown and asynchronous catalog replies must not leave an
    ' invisible grid consuming arrows/OK ahead of the scene's playback handler.
    if m.active = invalid or m.optionOpen then return
    if not m.playbackInput.hasFocus() then m.playbackInput.setFocus(true)
end sub

sub updateTimeline()
    if m.active = invalid then return
    at = currentPosition()
    if m.seekPreview then at = m.seekTarget
    previewFrame(at,m.seekPreview)
    marker=markerAt()
    if marker = "" then m.controlNodes[3].label.text="+30 sec" else m.controlNodes[3].label.text="Skip "+marker
    width = 0
    if m.active.duration > 0 then width = 1170 * at / m.active.duration
    m.top.findNode("seekFill").width = width
    if m.seekPreview then m.top.findNode("playStatus").text = "Seek to " + ClockText(at) + " / " + ClockText(m.active.duration) + "    OK to play here - BACK to cancel"
end sub

sub togglePlayback()
    if m.advancePending then return
    if m.playbackFailed or m.completed
        at = currentPosition()
        if m.completed then at = 0
        startPlayback(at)
    else
        ' Track intent too, so rapid presses and buffering do not issue duplicate pauses.
        m.wantPaused = not m.wantPaused
        if not m.pending
            if m.wantPaused
                if m.player.state = "playing" then m.player.control = "pause"
            else if m.player.state = "paused"
                ' A long pause can outlive the server's two-minute HLS lease.
                if m.pauseClock <> invalid and m.pauseClock.TotalSeconds() >= 90
                    startPlayback(currentPosition())
                else
                    m.player.control = "resume"
                end if
            end if
        end if
        showControls()
    end if
end sub

sub previewSeek(delta as integer)
    if m.pending or m.advancePending then return
    if not m.seekPreview then m.seekTarget = currentPosition()
    m.seekPreview = true
    m.seekTarget = ClampPosition(m.seekTarget + delta, m.active.duration)
    m.controlIndex = -1
    showControls()
    updateTimeline()
end sub

sub commitSeek()
    if not m.seekPreview then return
    at = m.seekTarget
    m.seekPreview = false
    m.controlIndex = 2
    progressTick()
    ' The server serves a rolling HLS window. Restart at an absolute position
    ' for arbitrary seeks, retaining audio selection, captions and pause intent.
    startPlayback(at, m.wantPaused)
end sub

sub skipBy(delta as integer)
    previewSeek(delta)
    commitSeek()
end sub

sub activateControl()
    if m.controlIndex = -1
        commitSeek()
    else if m.controlIndex = 0
        stopPlayback()
    else if m.controlIndex = 1
        skipBy(-30)
    else if m.controlIndex = 2
        togglePlayback()
    else if m.controlIndex = 3
        if markerAt() <> "" then skipMarker() else skipBy(30)
    else if m.controlIndex = 4
        showPlaybackChoices("captions")
    else if m.controlIndex = 5
        showPlaybackChoices("language")
    else if m.controlIndex = 6
        showPlaybackChoices("quality")
    else if m.controlIndex = 7
        advanceNext(false)
    else if m.controlIndex = 8
        m.autoplay = not m.autoplay
        value = "off"
        if m.autoplay then value = "on"
        m.registry.Write("autoplay-" + m.profileId, value)
        m.registry.Flush()
        showControls()
    end if
end sub

sub showPlaybackChoices(kind as string)
    if kind <> "captions" and (m.pending or m.advancePending)
        showMessage("Preparing playback", "Language and quality can be changed as soon as this stream is ready.")
        return
    end if
    dialog = CreateObject("roSGNode", "Dialog")
    m.optionKind = kind
    m.optionItemId = m.active.id
    m.optionValues = []
    buttons = []
    if kind = "quality"
        dialog.title = "Video quality"
        dialog.message = "Auto keeps compatible original video where possible. Lower quality uses less bandwidth. Changing quality keeps your position."
        labels = ["Auto", "1080p", "720p", "480p"]
        values = ["auto", "1080", "720", "480"]
        for i = 0 to values.Count() - 1
            label = labels[i]
            if values[i] = m.quality then label += " (selected)"
            buttons.Push(label)
            m.optionValues.Push(values[i])
        end for
    else if kind = "language"
        dialog.title = "Audio language"
        dialog.message = "Choose an audio track included in this title."
        if m.active.audioTracks <> invalid
            for each track in m.active.audioTracks
                label = TrackLabel(Text(track.label))
                if track.index = m.audioIndex then label += " (selected)"
                buttons.Push(label)
                m.optionValues.Push(track.index)
            end for
        end if
        if buttons.Count() = 0 then dialog.message = "No audio tracks are available for this title."
        if buttons.Count() = 1 then dialog.message = "This title contains one audio track. Additional languages need to be included in the media file."
    else
        dialog.title = "Captions"
        dialog.message = "Choose a subtitle track included with this title."
        offLabel = "Off"
        if m.captionId = "" then offLabel += " (selected)"
        buttons.Push(offLabel)
        m.optionValues.Push("")
        if m.active.subtitles <> invalid
            for each track in m.active.subtitles
                label = TrackLabel(Text(track.label))
                if track.id = m.captionId then label += " (selected)"
                buttons.Push(label)
                m.optionValues.Push(track.id)
            end for
        end if
        if buttons.Count() = 1 then dialog.message = "No text captions are available. Add an SRT or VTT file beside the video, or use a video containing text subtitles."
    end if
    buttons.Push("Close")
    dialog.buttons = buttons
    dialog.observeField("buttonSelected", "playbackChoiceSelected")
    dialog.observeField("wasClosed", "playbackChoicesClosed")
    m.optionOpen = true
    m.hideTimer.control = "stop"
    m.top.dialog = dialog
end sub

sub playbackChoiceSelected(event as object)
    selected = event.GetData()
    m.top.dialog.close = true
    if m.active = invalid or selected >= m.optionValues.Count() then return
    if m.optionItemId <> m.active.id then return
    value = m.optionValues[selected]
    if m.optionKind = "captions"
        selectCaptions(value)
    else if not m.pending and not m.advancePending
        at = currentPosition()
        if m.optionKind = "quality"
            if value = m.quality then return
            m.quality = value
            m.registry.Write("quality-" + m.profileId, value)
            m.registry.Flush()
        else
            if value = m.audioIndex then return
            m.audioIndex = value
        end if
        progressTick()
        startPlayback(at, m.wantPaused)
    end if
end sub

sub playbackChoicesClosed()
    m.optionOpen = false
    if m.active <> invalid
        showControls()
        m.focusTimer.control = "start"
    end if
end sub

function onKeyEvent(key as string, press as boolean) as boolean
    if m.pairVisible
        if press and key = "back"
            endPairing()
            keyboard("username","Reel username","",false)
        else if press and key = "OK"
            signInOptions()
        end if
        return true
    end if
    if not press then return false
    if m.optionOpen then return false
    if m.active <> invalid
        ' Dialog owns its keys, including BACK. Never stop playback beneath it.
        if key = "back"
            if m.seekPreview
                m.seekPreview = false
                m.controlIndex = 2
                showControls()
                updateTimeline()
            else
                stopPlayback()
            end if
        else if key = "play"
            togglePlayback()
        else if key = "options"
            showPlaybackChoices("captions")
        else if key = "fastforward"
            skipBy(30)
        else if key = "rewind" or key = "replay"
            skipBy(-30)
        else if not m.overlay.visible
            if key = "left"
                previewSeek(-30)
            else if key = "right"
                previewSeek(30)
            else
                m.controlIndex = 2
                showControls()
            end if
        else if key = "OK"
            activateControl()
        else if key = "up"
            m.controlIndex = -1
            showControls()
        else if key = "down"
            m.seekPreview = false
            m.controlIndex = 2
            showControls()
            updateTimeline()
        else if key = "left" or key = "right"
            delta = 1
            if key = "left" then delta = -1
            if m.controlIndex = -1
                previewSeek(delta * 30)
            else
                m.controlIndex += delta
                if m.controlIndex < 0 then m.controlIndex = 0
                if m.controlIndex > 8 then m.controlIndex = 8
                updateControlFocus()
                restartControlTimer()
            end if
        end if
        return true
    end if
    if sectionsFocused()
        if sectionKey(key) then return true
    end if
    if key = "OK" and m.pageFailed
        loadView()
        return true
    else if key = "options"
        showAccount()
        return true
    else if key = "up" and m.catalog.hasFocus()
        if m.catalog.itemFocused < 6
            focusAboveCatalog()
            return true
        end if
    else if key = "up" and m.rows.hasFocus()
        if m.rows.rowItemFocused[0] = 0
            m.nav.setFocus(true)
            return true
        end if
    else if key = "down" and m.nav.isInFocusChain()
        if m.sections.visible then focusSections() else focusCatalog()
        return true
    else if key = "down" and m.catalog.hasFocus() and m.pageFailed
        loadView()
        return true
    else if (key = "left" or key = "right") and m.nav.isInFocusChain()
        index = m.nav.buttonFocused
        if key = "left" then index-- else index++
        if index < 0 then index = 0
        if index > 7 then index = 7
        m.nav.focusButton = index
        return true
    else if key = "back"
        if m.group <> ""
            browse(m.view)
            return true
        else if m.view <> "home"
            browse("home")
            return true
        end if
    end if
    return false
end function
