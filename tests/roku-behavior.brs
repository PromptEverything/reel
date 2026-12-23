sub Main()
    m.checks = 0
    check(PreferredAudioIndex({audioTracks: [{index: 1, language: "por"}, {index: 2, language: "eng"}]}) = 2, "English second retains absolute stream index")
    check(PreferredAudioIndex({audioTracks: [{index: 4, language: "eng"}, {index: 7, language: "por"}]}) = 4, "English first remains selected")
    check(PreferredAudioIndex({audioTracks: [{index: 4, language: "spa"}, {index: 7, language: "jpn"}]}) = 4, "No English falls back to source first")
    check(PreferredAudioIndex({audioTracks: [{index: 4}, {index: 7}]}) = 4, "Missing language and label safely fall back")
    check(PreferredAudioIndex({audioTracks: [{index: 4, language: "por"}, {index: 7, language: "EN_us"}]}) = 7, "Regional English tags are recognized")
    check(PreferredAudioIndex({audioTracks: [{index: 4, label: "por - eac3"}, {index: 7, label: "eng - eac3"}]}) = 7, "Older server label supports English preference")
    check(PreferredAudioIndex({audioTracks: []}) = invalid, "No tracks safely selects no audio")
    check(PreferredAudioIndex({defaultAudioIndex: 7, audioTracks: [{index: 4}, {index: 7}]}) = 7, "Server default index is matched to an actual track")
    _brs_.mockComponent("ApiTask", {observeField: sub(field, callback):end sub})
    _brs_.mockComponent("Dialog", {observeField: sub(field, callback):end sub})
    setupPlayer()
    m.active.audioTracks = [{index: 1, language: "por", label: "por - eac3"}, {index: 2, language: "eng", label: "eng - eac3"}]
    beginItem(m.active, 12)
    sent = latestPlayRequest()
    check(sent.body.audio = 2 and sent.body.position = 12, "initial playback requests English absolute stream 2")
    check(m.active.audioTracks[0].index = 1 and m.active.audioTracks[1].index = 2, "Preferred initialization preserves original track order")
    m.pending = false
    m.player.state = "paused"
    m.wantPaused = true
    m.optionItemId = m.active.id
    m.optionValues = [1]
    m.optionKind = "language"
    m.top.dialog = CreateObject("roSGNode", "Group")
    playbackChoiceSelected(fakeEvent(0, invalid))
    sent = latestPlayRequest()
    check(sent.body.audio = 1, "Manual Portuguese requests actual stream 1")
    check(m.wantPaused, "Manual Portuguese keeps pause intent")
    m.pending = false
    m.optionValues = ["720"]
    m.optionKind = "quality"
    m.top.dialog = CreateObject("roSGNode", "Group")
    playbackChoiceSelected(fakeEvent(0, invalid))
    sent = latestPlayRequest()
    check(sent.body.audio = 1 and sent.body.quality = "720", "Quality change preserves manually chosen Portuguese")
    beginItem(m.active, 0)
    sent = latestPlayRequest()
    check(sent.body.audio = 2, "Reopening a title restores the English default")
    setupPlayer()
    m.active.audioTracks = [{index: 3, language: "spa"}, {index: 7, language: "jpn"}]
    beginItem(m.active, 0)
    check(latestPlayRequest().body.audio = 3, "No English requests the first available absolute stream")
    setupPlayer()
    m.active.audioTracks = [{index: 3}, {index: 7}]
    beginItem(m.active, 0)
    check(latestPlayRequest().body.audio = 3, "Missing language tags safely request the first track")
    setupPlayer()
    m.active.audioTracks = [{index: 5, language: "eng"}, {index: 7, language: "por"}]
    beginItem(m.active, 0)
    check(latestPlayRequest().body.audio = 5, "English-first playback preserves its absolute index")
    setupPlayer()
    m.active.audioTracks = [{index: 1}, {index: 9}]
    m.active.defaultAudioIndex = 9
    beginItem(m.active, 0)
    check(latestPlayRequest().body.audio = 9, "Server preferred index is honored in actual playback request")

    setupPlayer()
    togglePlayback()
    check(m.player.control = "pause", "Pause uses the current player")
    m.player.state = "paused"
    togglePlayback()
    check(m.player.control = "resume", "Resume uses the same stream")
    check(m.requestId = 0, "Pause/resume creates no transcode requests")
    m.player.state = "playing"
    togglePlayback()
    togglePlayback()
    check(not m.wantPaused, "Rapid repeated presses retain final intent")
    m.player.state = "paused"
    playStateChanged(fakeEvent("paused", m.player))
    check(m.player.control = "resume", "Delayed pause event honors final resume intent")
    m.pending = true
    togglePlayback()
    check(m.wantPaused, "Pause intent survives buffering")
    m.pending = false
    playStateChanged(fakeEvent("playing", m.player))
    check(m.player.control = "pause", "Buffered stream honors pending pause")

    setupPlayer()
    m.player.state = "paused"
    m.wantPaused = true
    m.pauseClock = {TotalSeconds: function():return 95:end function}
    togglePlayback()
    check(m.pending and not m.wantPaused, "Long pause reconnects after HLS lease can expire")
    check(m.tasks[m.requestId.ToStr()].request.body.position = 125, "Long pause reconnects at saved position")

    setupPlayer()
    m.player.state = "paused"
    m.wantPaused = true
    m.audioIndex = 1
    m.top.dialog = CreateObject("roSGNode", "Group")
    m.optionValues = [3]
    m.optionKind = "language"
    playbackChoiceSelected(fakeEvent(0, invalid))
    sent = m.tasks[m.requestId.ToStr()].request
    check(sent.body.audio = 3 and sent.body.position = 125, "Language selector sends chosen audio stream at current time")
    check(m.wantPaused, "Language change retains paused state")
    m.pending = false
    m.player.position = 0
    m.optionKind = "quality"
    m.optionValues = ["480"]
    playbackChoiceSelected(fakeEvent(0, invalid))
    sent = m.tasks[m.requestId.ToStr()].request
    check(sent.body.quality = "480" and sent.body.audio = 3, "Quality change preserves selected audio")
    check(m.wantPaused, "Quality change retains paused state")

    setupPlayer()
    m.player.state = "paused"
    m.wantPaused = true
    m.audioIndex = 3
    m.captionId = "sidecar-0"
    m.quality = "720"
    skipBy(30)
    check(m.wantPaused and m.pending, "Seeking while paused preserves pause")
    sent = m.tasks[m.requestId.ToStr()].request
    check(sent.body.position = 155 and sent.body.audio = 3 and sent.body.quality = "720", "Seek sends absolute time, chosen audio and quality")
    check(m.captionId = "sidecar-0", "Seeking preserves caption choice")
    m.player.position = 125
    check(currentPosition() = 155, "Pending seek ignores old player position")
    setupPlayer()
    previewSeek(-300)
    check(m.seekTarget = 0, "Backward seek clamps at zero")
    previewSeek(5000)
    check(m.seekTarget = 1199, "Forward seek clamps before the end")
    check(m.requestId = 0, "Scrubbing does not spawn streams before OK")
    onKeyEvent("back", true)
    check(not m.seekPreview and m.active <> invalid, "Back cancels scrubbing without closing movie")
    m.optionOpen = true
    consumed = onKeyEvent("back", true)
    check(not consumed and m.active <> invalid, "Back belongs to open settings")

    raw = "WEBVTT" + Chr(10) + Chr(10) + "one" + Chr(10) + "00:00:02.000 --> 00:00:06.000 align:center" + Chr(10) + "<i>Hello &amp; welcome</i>" + Chr(10) + Chr(10) + "00:00:04.000 --> 00:00:05.000" + Chr(10) + "Second line" + Chr(10) + Chr(10) + "bad --> " + Chr(10) + "Ignored" + Chr(10) + Chr(10) + "01:00:00.000 --> 01:00:01.000" + Chr(10) + "An hour in"
    cues = ParseCaptions(raw)
    check(cues.Count() = 3, "WebVTT identifiers, settings and malformed cue handling")
    check(CaptionAt(cues, 1) = "", "Captions hidden before first cue")
    check(CaptionAt(cues, 2) = "Hello & welcome", "Markup and entities produce readable captions")
    check(CaptionAt(cues, 4.5) = "Hello & welcome" + Chr(10) + "Second line", "Overlapping cues render together")
    check(CaptionAt(cues, 5) = "Hello & welcome", "Captions end at exact cue boundary")
    check(CaptionAt(cues, 3600) = "An hour in", "Absolute timeline works after forward seek")
    check(CaptionAt(cues, 2) = "Hello & welcome", "Backward seek restores earlier captions")
    check(CaptionTime("02:03.456") > 123.45, "Minute timestamps parse")
    check(TrackLabel("eng Ã‚Â· aac") = "English Ã‚Â· aac", "Audio language names are readable")
    selectCaptions("sidecar-1")
    oldTag = "captions:" + m.captionVersion.ToStr()
    selectCaptions("")
    captionsLoaded({tag: oldTag, status: 200, data: {cues: cues}})
    check(m.cues.Count() = 0 and m.captionId = "", "Late caption response cannot turn captions back on")

    setupPlayer()
    m.active = invalid
    m.viewVersion = 0
    browse("movies")
    sent = m.tasks[m.requestId.ToStr()].request
    check(Instr(1, sent.path, "limit=50&offset=0&kind=movies") > 0, "Movies request 50 titles")
    renderView(page(0, 50, 123))
    check(m.catalog.content.GetChildCount() = 50 and m.rows.visible = false, "Movies use flat grid content")
    m.catalog.itemFocused = 40
    catalogFocused()
    sent = m.tasks[m.requestId.ToStr()].request
    check(Instr(1, sent.path, "offset=50") > 0, "Near bottom automatically requests next page")
    before = m.requestId
    catalogFocused()
    check(m.requestId = before, "Repeated focus events do not duplicate page requests")
    requestFinished(fakeEvent({tag: "view:" + m.viewVersion.ToStr(), status: 503, requestId: m.requestId.ToStr(), base: m.base, data: {}}, invalid))
    check(m.offset = 50 and m.pageFailed, "Failed page leaves offset unchanged")
    catalogSelected(fakeEvent(40, invalid))
    sent = m.tasks[m.requestId.ToStr()].request
    check(Instr(1, sent.path, "offset=50") > 0, "Retry requests the failed page again")
    renderView(page(50, 50, 123))
    renderView(page(100, 23, 123))
    check(m.catalog.content.GetChildCount() = 123 and not m.hasMore, "All 123 titles stay in one grid, with no Load more tiles")
    for i = 0 to 122
        if m.content.GetChild(i).reelItem.id <> i.ToStr() then check(false, "Contiguous catalog titles")
    end for
    check(m.offset = 123, "Pagination has no gaps or duplicates")
    oldVersion = m.viewVersion
    browse("music")
    requestFinished(fakeEvent({tag: "view:" + oldVersion.ToStr(), status: 200, requestId: "old", base: m.base, data: page(0, 50, 123)}, invalid))
    check(m.content.GetChildCount() = 0, "Stale page cannot populate a different section")
    renderView(page(0, 7, 19))
    check(m.offset = 7 and m.hasMore, "Short server page advances by actual result count")
    browse("movies")
    renderView(page(0, 0, 0))
    check(not m.hasMore and m.message.visible, "Empty library shows a message and stops paging")
    setupPlayer()
    m.playVersion = 2
    requestFinished(fakeEvent({tag: "play:1", requestId: "old", base: m.base, status: 201, data: {id: "stale-job"}}, invalid))
    sent = m.tasks[m.requestId.ToStr()].request
    check(sent.method = "DELETE" and sent.path = "/api/hls/stale-job", "Obsolete playback response cleans up its job")
    m.nextItem = {id: "next-movie", title: "Next"}
    m.advancePending = true
    m.advanceFinished = false
    continueNext()
    sent = m.tasks[m.requestId.ToStr()].request
    check(sent.path = "/api/items/next-movie", "Next title fetches complete caption and language metadata")

    setupPlayer()
    m.active.kind = "tv"
    m.active.series = "Example"
    m.active.markers = {credits: [1090, 1200]}
    m.nextItem = {id: "episode2", series: "Example"}
    m.nextReady = true
    m.wantPaused = false
    m.player.position = 1000
    positionChanged()
    check(m.completed and m.progressTimer.control = "stop", "Early credits complete the episode before autoplay")
    sent = m.tasks["1"].request
    check(sent.path = "/api/items/movie/progress" and sent.body.watched and sent.body.position = 1200, "Credits save a watched record for the outgoing episode")
    check(m.tasks["2"].request.path = "/api/items/episode2", "Next episode opens after the watched record")
    progressTick()
    check(m.queuedProgress = invalid, "A late tick cannot undo the completed episode")

    setupPlayer()
    ' Reproduce Roku returning focus to the grid after a Dialog teardown.
    m.catalog.setFocus(true)
    restorePlaybackFocus()
    check(m.playbackInput.hasFocus(), "Playback input reclaims focus after a dialog restores the grid")
    m.optionOpen = true
    m.catalog.setFocus(true)
    restorePlaybackFocus()
    check(m.catalog.hasFocus(), "Open options retain their own focus")
    playbackChoicesClosed()
    check(m.playbackInput.hasFocus() and m.focusTimer.control = "start", "Closing options restores playback and checks after teardown")
    m.catalog.setFocus(true)
    detailDismissed()
    check(m.playbackInput.hasFocus(), "Closing title details during playback cannot reactivate the grid")
    m.catalog.setFocus(true)
    focusCatalog()
    check(m.playbackInput.hasFocus(), "A late catalog response cannot steal playback focus")

    before = m.requestId
    catalogSelected(fakeEvent(0, invalid))
    itemSelected(fakeEvent([0, 0], invalid))
    navSelected(fakeEvent(1, invalid))
    selectItem({id: "wrong-movie"})
    detailSelected(fakeEvent(0, invalid))
    requestFinished(fakeEvent({tag: "detail:" + m.viewVersion.ToStr(), requestId: "late", base: m.base, status: 200, data: {id: "wrong-movie"}}, invalid))
    check(m.requestId = before and m.active.id = "movie", "Background catalog events and late details cannot select another movie")

    m.controlIndex = 0
    for i = 1 to 8
        onKeyEvent("right", true)
        check(m.controlIndex = i, "Right reaches bottom control " + i.ToStr())
    end for
    for i = 7 to 0 step -1
        onKeyEvent("left", true)
        check(m.controlIndex = i, "Left reaches bottom control " + i.ToStr())
    end for
    m.controlIndex = 2
    onKeyEvent("OK", true)
    check(m.wantPaused and m.player.control = "pause", "Bottom Pause handles a single OK directly")
    m.player.state = "paused"
    onKeyEvent("OK", true)
    check(not m.wantPaused and m.player.control = "resume", "Bottom Play resumes with one OK")
    onKeyEvent("right", true)
    onKeyEvent("OK", true)
    sent = m.tasks[m.requestId.ToStr()].request
    check(sent.path = "/api/items/movie/play" and sent.body.position = 155, "+30 OK seeks the current movie only")
    m.pending = false
    m.controlIndex = 4
    onKeyEvent("OK", true)
    check(m.optionKind = "captions" and m.top.dialog.title = "Captions", "CC opens the subtitle selector, not title details")
    check(m.optionValues.Count() = 2 and m.optionValues[1] = "sidecar-1", "CC selector contains available subtitles and Off")
    playbackChoicesClosed()
    m.controlIndex = 5
    onKeyEvent("OK", true)
    check(m.optionKind = "language" and m.optionValues.Count() = 2, "Language control opens both audio tracks")
    playbackChoicesClosed()
    m.controlIndex = 6
    onKeyEvent("OK", true)
    check(m.optionKind = "quality" and m.optionValues.Count() = 4, "Quality control opens all four qualities")

    setupPlayer()
    restorePlaybackFocus()
    for pass = 1 to 3
        hideControls()
        check(not m.overlay.visible and m.playbackInput.hasFocus(), "Hidden controls retain the playback input focus")
        playbackKeyPressed(fakeEvent("OK", invalid))
        check(m.overlay.visible and m.controlIndex = 2 and m.playbackInput.hasFocus(), "OK reveals controls with input ready immediately")
        playbackKeyPressed(fakeEvent("right", invalid))
        check(m.controlIndex = 3, "First Right after opening moves exactly once")
        playbackKeyPressed(fakeEvent("left", invalid))
        check(m.controlIndex = 2, "First Left moves back immediately")
    end for
    playbackKeyPressed(fakeEvent("right", invalid))
    playbackKeyPressed(fakeEvent("right", invalid))
    check(m.controlIndex = 4 and m.drawnControlIndex = 4, "Repeated Right presses each move and paint the highlight")
    check(m.controlNodes[3].background.color = "0x253244ff" and m.controlNodes[4].background.color = "0xedbf75ff", "Only the current bottom control stays highlighted")
    m.optionOpen = true
    playbackKeyPressed(fakeEvent("left", invalid))
    check(m.controlIndex = 4, "Dialog input does not move the underlying playback bar")
    m.optionOpen = false
    m.pending = true
    playbackKeyPressed(fakeEvent("left", invalid))
    check(m.controlIndex = 3, "Control navigation stays responsive while video prepares")

    setupPlayer()
    m.castTimer = {}
    m.castVersion = 0
    m.history = []
    m.registry = {Read: function(key):return "":end function, Write: sub(key, value):end sub, Delete: sub(key):end sub, Flush: sub():end sub}
    startCastReceiver()
    sent = m.tasks[m.requestId.ToStr()].request
    check(sent.path = "/api/cast/receiver/register" and sent.body.kind = "roku", "Roku registers itself after account sign in")
    before = m.requestId
    castTick()
    check(m.requestId = before, "Receiver does not overlap heartbeat requests")
    castResult(201, {id: "tv1", token: "receiver-secret"})
    sent = m.tasks[m.requestId.ToStr()].request
    check(sent.path = "/api/cast/receiver/poll" and sent.body.id = "tv1", "Registered receiver immediately polls with its identity")
    castResult(200, {command: {id: "old-command", itemId: "cast-movie", position: 180}})
    sent = m.tasks[m.requestId.ToStr()].request
    check(sent.body.ack = "old-command" and m.active.id = "movie", "Receiving a command acknowledges before touching playback")
    castResult(200, {accepted: invalid, command: invalid})
    check(m.active.id = "movie" and m.castCommand = invalid, "Expired or superseded command never plays")
    castTick()
    castResult(200, {command: {id: "command2", itemId: "cast-movie", position: 180}})
    castResult(200, {accepted: "command2", command: invalid})
    sent = m.tasks[m.requestId.ToStr()].request
    check(sent.path = "/api/items/cast-movie" and m.active.id = "movie", "Accepted command fetches full selected title metadata")
    castResult(200, {id: "cast-movie", title: "Cast movie", kind: "movies", duration: 800, audioTracks: [], subtitles: []})
    check(m.active.id = "cast-movie" and m.mediaOffset = 180, "Casting opens the selected title at the phone's position")
    before = m.requestId
    castRequestFinished({tag: "cast:" + m.castVersion.ToStr() + ":poll", status: 200, data: {command: {id: "command2", itemId: "cast-movie", position: 180}}})
    check(m.requestId = before, "Repeated command cannot restart the movie")
    castTick()
    castResult(409, {error: "Session changed"})
    check(not m.castRegistered and m.castIdentity.id = "tv1", "A changed session preserves receiver identity for registration")
    castTick()
    sent = m.tasks[m.requestId.ToStr()].request
    check(sent.path = "/api/cast/receiver/register" and sent.body.token = "receiver-secret", "Reconnection proves the saved receiver identity")
    oldTag = sent.tag
    stopCastReceiver()
    castRequestFinished({tag: oldTag, status: 201, data: {id: "tv1", token: "receiver-secret"}})
    check(not m.castEnabled and m.castIdentity = invalid, "Sign out discards pending registration responses")
    subsectionChecks()
    print "PASS: "; m.checks; " Roku behavior checks"
end sub

sub subsectionChecks()
    setupPlayer()
    m.active = invalid
    check(not m.sections.visible, "Home does not show the subsection row")
    browse("movies")
    check(m.sections.visible and m.sectionNodes.Count() = 3, "Movies show All, Kids and Non-kids")
    check(m.sectionNodes[0].label.text = "All" and m.sectionNodes[1].label.text = "Kids" and m.sectionNodes[2].label.text = "Non-kids", "The row reads All, Kids, Non-kids")
    check(Instr(1, lastPath(), "subsection") = 0, "All requests every movie")
    check(m.sectionNodes[0].background.color = "0xedbf75ff" and m.sectionNodes[1].background.color = "0x253244ff", "Only the chosen subsection is gold")
    renderView(page(0, 50, 60))
    check(m.catalog.hasFocus(), "Opening Movies still lands on the first title")
    m.catalog.itemFocused = 7
    check(not onKeyEvent("up", true), "Up inside the grid stays with the grid")
    m.catalog.itemFocused = 2
    check(onKeyEvent("up", true) and m.sections.hasFocus() and m.sectionIndex = 0, "Up from the first row reaches the subsection row")
    check(m.sectionNodes[0].border.color = "0xffffffff", "The remote's place on the row is framed")
    onKeyEvent("left", true)
    check(m.sectionIndex = 0, "Left stops at All")
    onKeyEvent("right", true)
    check(m.sectionIndex = 1 and m.sectionNodes[1].border.color = "0xffffffff" and m.sectionNodes[0].border.color = "0x00000000", "Right moves one subsection")
    onKeyEvent("OK", true)
    check(Instr(1, lastPath(), "offset=0&kind=movies&subsection=kids") > 0, "Kids asks the server for Kids movies")
    check(m.content.GetChildCount() = 0 and m.sections.hasFocus(), "Choosing a subsection clears the grid and keeps the remote's place")
    onKeyEvent("down", true)
    check(m.sections.hasFocus(), "Down waits on the row while titles load")
    renderView(page(0, 50, 60))
    check(m.sections.hasFocus() and m.sectionNodes[1].background.color = "0xedbf75ff", "Loaded titles do not take the remote off the row")
    onKeyEvent("down", true)
    check(m.catalog.hasFocus() and m.sectionNodes[1].border.color = "0x00000000", "Down enters the titles")
    m.catalog.itemFocused = 45
    catalogFocused()
    check(Instr(1, lastPath(), "offset=50&kind=movies&subsection=kids") > 0, "The next page stays in Kids")
    oldVersion = m.viewVersion
    m.catalog.itemFocused = 0
    onKeyEvent("up", true)
    check(m.sectionIndex = 1, "Returning to the row lands on the chosen subsection")
    onKeyEvent("right", true)
    onKeyEvent("right", true)
    onKeyEvent("OK", true)
    check(Instr(1, lastPath(), "subsection=non-kids") > 0, "Non-kids asks the server for Non-kids movies")
    requestFinished(fakeEvent({tag: "view:" + oldVersion.ToStr(), status: 200, requestId: "old", base: m.base, data: page(50, 10, 60)}, invalid))
    check(m.content.GetChildCount() = 0, "A late Kids page cannot appear under Non-kids")
    requestFinished(fakeEvent({tag: "view:" + m.viewVersion.ToStr(), status: 503, requestId: "x", base: m.base, data: {}}, invalid))
    check(m.pageFailed, "A failed subsection offers a retry")
    onKeyEvent("OK", true)
    check(Instr(1, lastPath(), "subsection=non-kids") > 0, "Retry asks for the same subsection")
    renderView(page(0, 0, 0))
    check(m.sections.hasFocus() and m.message.visible and Instr(1, m.message.text, "No Non-kids titles yet") = 1, "An empty subsection says so and leaves the remote on the row")
    onKeyEvent("up", true)
    check(m.nav.hasFocus(), "Up from the row reaches the menu")
    onKeyEvent("down", true)
    check(m.sections.hasFocus() and m.sectionIndex = 2, "Down from the menu reaches the row")

    ' A failed later page is retried from the grid, never by choosing a subsection.
    m.pageFailed = true
    onKeyEvent("left", true)
    onKeyEvent("OK", true)
    check(Instr(1, lastPath(), "subsection=kids") > 0 and not m.pageFailed, "Choosing a subsection after a failed page changes the subsection")

    browse("shows")
    check(m.sections.visible and lastPath() = "/api/series", "TV shows keep their own choice, starting on All")
    renderView([{id: "a", series: "Forest Friends", count: 2}])
    focusSections()
    onKeyEvent("right", true)
    onKeyEvent("OK", true)
    check(lastPath() = "/api/series?subsection=kids", "Kids asks the server for Kids shows")
    renderView([{id: "a", series: "Forest Friends", count: 2}])
    catalogSelected(fakeEvent(0, invalid))
    check(m.group = "Forest Friends" and not m.sections.visible and not m.sections.hasFocus(), "A show's episodes do not show the row")
    check(Instr(1, lastPath(), "series=Forest%20Friends") > 0 and Instr(1, lastPath(), "subsection") = 0, "A show lists all of its episodes")
    onKeyEvent("back", true)
    check(m.group = "" and lastPath() = "/api/series?subsection=kids", "Back returns to the chosen subsection")
    browse("movies")
    check(Instr(1, lastPath(), "subsection=kids") > 0, "Movies remember their own choice")
    browse("home")
    check(not m.sections.visible and not m.sections.hasFocus(), "Home hides the row")
    selectItem({shelf_type: "series", series: "City Stories"})
    onKeyEvent("back", true)
    check(lastPath() = "/api/series", "A show opened from Home returns to every show")
    for each view in ["home", "books", "music", "favorites", "search"]
        browse(view)
        check(not m.sections.visible and Instr(1, lastPath(), "subsection") = 0, "No subsection row in " + view)
    end for

    browse("movies")
    focusSections()
    onKeyEvent("back", true)
    check(m.view = "home" and not m.sections.hasFocus(), "Back from the row returns Home")

    before = m.top.dialog
    requestFinished(fakeEvent({tag: "subsections", status: 404, requestId: "s", base: m.base, data: {error: "This operation is not available on Reel TV."}}, invalid))
    check(m.subsections.Count() = 2 and m.sectionNodes.Count() = 3, "An older companion leaves the built-in names in use, without a message")
    requestFinished(fakeEvent({tag: "subsections", status: 200, requestId: "s", base: m.base, data: [{id: "kids", name: "Little ones"}, {id: "non-kids", name: "Non-kids"}, {id: "teens", name: "Teens"}]}, invalid))
    check(m.sectionNodes.Count() = 4 and m.sectionNodes[1].label.text = "Little ones" and m.sectionNodes[3].id = "teens", "The server's own names replace the built-in ones")
    check(m.sections.GetChildCount() = 4, "Redrawing leaves no old buttons behind")
    m.sectionChoice.movies = "teens"
    requestFinished(fakeEvent({tag: "subsections", status: 200, requestId: "s", base: m.base, data: [{id: "kids", name: "Kids"}, {id: "non-kids", name: "Non-kids"}]}, invalid))
    check(m.sectionChoice.movies = "" and m.sectionChoice.shows = "", "A subsection the server no longer has returns to All")
    for each bad in [invalid, [], "text", [{id: "kids"}], ["kids"], {error: "x"}]
        subsectionsLoaded({status: 200, data: bad})
    end for
    check(m.subsections.Count() = 2 and m.subsections[0].name = "Kids", "Unreadable replies are ignored")
    m.sectionChoice.movies = "kids"
    resetSections()
    check(m.sectionChoice.movies = "" and lastPath() = "/api/subsections", "A new sign-in starts on All and asks for the server's names")

    ' A cast arriving while the remote is on the row must take over the remote.
    browse("movies")
    renderView(page(0, 5, 5))
    focusSections()
    m.history = []
    m.active = invalid
    beginItem({id: "cast", title: "Cast", kind: "movies", duration: 100, audioTracks: [], subtitles: []}, 0)
    check(m.playbackInput.hasFocus(), "Playback takes the remote from the row")
    index = m.sectionIndex
    playbackKeyPressed(fakeEvent("right", invalid))
    check(m.sectionIndex = index, "Playback keys do not move the row underneath")
    m.pending = false
    stopPlayback()
    check(m.catalog.hasFocus() and m.sections.visible, "Leaving playback returns to the titles")
end sub

function lastPath() as string
    return m.tasks[m.requestId.ToStr()].request.path
end function

sub castResult(status as integer, data as object)
    sent = m.tasks[m.requestId.ToStr()].request
    requestFinished(fakeEvent({tag: sent.tag, requestId: m.requestId.ToStr(), base: m.base, status: status, data: data}, invalid))
end sub

sub setupPlayer()
    m.top = CreateObject("roSGNode", "Group")
    m.playbackInput = m.top.CreateChild("Group")
    for each id in ["transport", "captionBox", "captionText", "playStatus", "seekTrack", "seekFill", "catalogStatus", "audioBackground", "playTitle", "playHint", "sections"]
        node = m.top.CreateChild("Group")
        node.id = id
    end for
    m.top.findNode("playHint").font = CreateObject("roSGNode", "Font")
    m.top.setFocus(true)
    m.player = {state: "playing", position: 25, control: "", isSameNode: function(other):return true:end function}
    m.video = m.player
    m.audio = {}
    m.overlay = {visible: true}
    m.progressTimer = {}
    m.hideTimer = {}
    m.focusTimer = {}
    m.nav = CreateObject("roSGNode", "Group")
    m.rows = CreateObject("roSGNode", "Group")
    m.catalog = CreateObject("roSGNode", "Group")
    m.catalog.itemFocused = 0
    m.heading = {}
    m.message = {}
    m.registry = {Write: sub(key, value):end sub, Flush: sub():end sub}
    m.profileId = "test"
    m.optionItemId = "movie"
    m.base = "http://example.invalid"
    m.cookie = ""
    m.csrf = ""
    m.tasks = {}
    m.requestId = 0
    m.active = {id: "movie", title: "Movie", duration: 1200, kind: "movies", audioTracks: [{index: 1, label: "English"}, {index: 3, label: "Spanish"}], subtitles: [{id: "sidecar-1", label: "English"}]}
    m.mediaOffset = 100
    m.pending = false
    m.playVersion = 0
    m.viewVersion = 0
    m.selectionVersion = 0
    m.job = invalid
    m.progressBusy = false
    m.queuedProgress = invalid
    m.advancePending = false
    m.playbackFailed = false
    m.completed = false
    m.quality = "auto"
    m.autoplay = true
    m.pauseClock = invalid
    m.view = "home"
    m.group = ""
    m.query = ""
    m.content = invalid
    initPlaybackControls()
    initSections()
    m.sections.visible = false
end sub

function fakeEvent(value as dynamic, node as dynamic) as object
    return {value: value, node: node, GetData: function():return m.value:end function, GetRoSGNode: function():return m.node:end function}
end function

function page(offset as integer, count as integer, total as integer) as object
    items = []
    for i = offset to offset + count - 1
        items.Push({id: i.ToStr(), title: "Movie " + i.ToStr()})
    end for
    return {items: items, offset: offset, total: total}
end function

sub check(ok as boolean, name as string)
    if not ok
        print "FAIL: "; name
        stop
    end if
    m.checks++
    print "PASS "; name
end sub

function latestPlayRequest() as object
    for each key in m.tasks
        sent = m.tasks[key].request
        if sent.tag = "play:" + m.playVersion.ToStr() then return sent
    end for
    return {}
end function
