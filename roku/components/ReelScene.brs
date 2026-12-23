sub init()
    initPairing()
    m.top.backgroundColor = "0x0c0f14ff"
    m.top.backgroundUri = ""
    m.nav = m.top.findNode("nav")
    m.rows = m.top.findNode("rows")
    m.catalog = m.top.findNode("catalog")
    m.message = m.top.findNode("message")
    m.heading = m.top.findNode("heading")
    m.video = m.top.findNode("video")
    m.audio = m.top.findNode("audio")
    m.overlay = m.top.findNode("playOverlay")
    m.playbackInput = m.top.findNode("playbackInput")
    m.progressTimer = m.top.findNode("progressTimer")
    m.hideTimer = m.top.findNode("hideTimer")
    m.focusTimer = m.top.findNode("focusTimer")
    m.registry = CreateObject("roRegistrySection", "ReelTV")
    m.base = m.registry.Read("server")
    m.cookie = m.registry.Read("session")
    m.csrf = ""
    m.tasks = {}
    m.requestId = 0
    m.viewVersion = 0
    m.playVersion = 0
    m.view = "home"
    m.group = ""
    m.offset = 0
    m.query = ""
    m.detail = invalid
    m.active = invalid
    m.job = invalid
    m.player = m.video
    m.mediaOffset = 0
    m.loading = false
    m.pageFailed = false
    m.pending = false
    m.nextItem = invalid
    m.selectionVersion = 0
    m.nextLoading = false
    m.nextReady = false
    m.advancePending = false
    m.advanceFinished = false
    m.playbackFailed = false
    m.completed = false
    m.history = []
    m.autoplay = m.registry.Read("autoplay") <> "off"
    m.quality = "auto"
    m.catalog.observeField("itemSelected", "catalogSelected")
    m.catalog.observeField("itemFocused", "catalogFocused")
    initPlaybackControls()
    initSections()
    m.sections.observeField("focusedChild", "updateSections")
    m.progressBusy = false
    m.queuedProgress = invalid
    m.activityId = "roku-" + CreateObject("roDateTime").AsSeconds().ToStr() + "-" + Rnd(1000000).ToStr()
    m.activitySequence = 0
    m.nav.buttons = ["Home", "Movies", "TV shows", "Books", "Music", "Saved", "Search", "Account"]
    m.nav.observeField("buttonSelected", "navSelected")
    m.rows.observeField("rowItemSelected", "itemSelected")
    m.video.observeField("state", "playStateChanged")
    m.audio.observeField("state", "playStateChanged")
    m.video.observeField("position", "positionChanged")
    m.audio.observeField("position", "positionChanged")
    m.progressTimer.observeField("fire", "progressTick")
    m.hideTimer.observeField("fire", "hideControls")
    m.focusTimer.observeField("fire", "restorePlaybackFocus")
    m.top.observeField("focusedChild", "restorePlaybackFocus")
    m.playbackInput.observeField("keyPressed", "playbackKeyPressed")
    initCastReceiver()
    initConnect()
    m.nav.setFocus(true)
    if ServerOrigin(m.base) = ""
        keyboard("server", "Reel TV companion address", "http://", false)
    else
        request("status", "/api/status")
    end if
end sub

sub request(tag as string, path as string, method = "GET" as string, body = invalid as dynamic)
    if body = invalid then body = {}
    m.requestId++
    key = m.requestId.ToStr()
    task = CreateObject("roSGNode", "ApiTask")
    task.request = {tag: tag, requestId: key, base: m.base, path: path, method: method, body: body, cookie: m.cookie, csrf: m.csrf}
    task.observeField("result", "requestFinished")
    m.tasks[key] = task
    task.control = "RUN"
end sub

sub requestFinished(event as object)
    result = event.GetData()
    m.tasks.Delete(result.requestId)
    if result.base <> m.base then return
    tag = result.tag
    if Left(tag,4)="pair"
        if not pairingResult(result) then return
        tag="login"
    end if
    ok = result.status >= 200 and result.status < 300
    if Left(tag,8)="connect:"
        connectResult(result)
        return
    else if Left(tag,11)="screenItem:"
        connectItem(result)
        return
    end if
    if tag = "cleanup" or tag = "activity" then return
    if tag = "subsections"
        subsectionsLoaded(result)
        return
    end if
    if Left(tag, 5) = "cast:"
        castRequestFinished(result)
        return
    end if
    if Left(tag, 9) = "captions:"
        captionsLoaded(result)
        return
    end if
    if Left(tag, 7) = "detail:" and tag <> "detail:" + m.viewVersion.ToStr() then return
    if Left(tag, 7) = "detail:" and m.active <> invalid then return
    if Left(tag, 11) = "nextDetail:" and tag <> "nextDetail:" + m.selectionVersion.ToStr() then return
    if Left(tag, 5) = "next:" and tag <> "next:" + m.selectionVersion.ToStr() then return
    if tag = "progress"
        m.progressBusy = false
        if not ok then m.top.findNode("playStatus").text = "Progress could not sync. Check your server."
        if m.queuedProgress <> invalid
            queued = m.queuedProgress
            m.queuedProgress = invalid
            sendProgress(queued)
        end if
        return
    end if
    if Left(tag, 5) = "view:" and tag <> "view:" + m.viewVersion.ToStr() then return
    if Left(tag, 5) = "play:" and tag <> "play:" + m.playVersion.ToStr()
        if ok and result.data.id <> invalid then request("cleanup", "/api/hls/" + result.data.id, "DELETE")
        return
    end if
    if not ok
        if result.status = 401 and tag <> "login"
            clearSession()
            keyboard("username", "Sign in to Reel - username", "", false)
            return
        end if
        if Left(tag, 5) = "view:"
            m.loading = false
            m.pageFailed = true
            m.message.visible = m.content.GetChildCount() = 0
            m.message.text = "Could not load titles. Press OK to retry."
            if m.content.GetChildCount() = 0 then m.top.setFocus(true)
            m.top.findNode("catalogStatus").text = "Could not load more titles. Press OK to retry."
            return
        end if
        if Left(tag, 11) = "nextDetail:"
            m.advancePending = false
            showMessage("Could not open the next title", "Choose Next to try again.")
            return
        end if
        if Left(tag, 5) = "next:"
            m.nextLoading = false
            m.nextReady = false
            m.advancePending = false
            m.top.findNode("playStatus").text = "Could not find the next title. Choose Next to retry."
            return
        end if
        m.loading = false
        if Left(tag, 5) = "play:"
            m.pending = false
            m.playbackFailed = true
        end if
        if result.status = 401 and tag <> "login"
            clearSession()
            keyboard("username", "Sign in to Reel - username", "", false)
        else
            message = "Could not reach Reel. Check your server and TV companion."
            if result.data.error <> invalid then message = Text(result.data.error)
            if tag = "login"
                m.message.text = message
                keyboard("username", "Sign in again - username", "", false)
            else
                showMessage("Could not complete that", message)
            end if
        end if
        return
    end if
    data = result.data
    if tag = "status"
        m.supportsPairing = data.features <> invalid and data.features.screenPairing = 1
        m.supportsConnect = data.features <> invalid and data.features.reelConnect = 1
        if data.app <> "ReelMedia"
            showMessage("Wrong server", "Enter the Reel TV companion address shown on your computer.")
        else if data.setupRequired
            showMessage("Set up Reel first", "Create your account on the Reel server computer, then open this app again.")
        else if m.cookie <> ""
            request("me", "/api/me")
        else
            signInOptions()
        end if
    else if tag = "login" or tag = "me"
        if tag = "login"
            if result.cookie = ""
                showMessage("Sign-in failed", "The server did not return a session. Check the companion address.")
                return
            end if
            m.cookie = result.cookie
            m.registry.Write("session", m.cookie)
            m.registry.Flush()
        end if
        m.csrf = data.csrf
        resetConnect()
        if m.supportsConnect then m.connectTimer.control = "start"
        m.profileId = data.id
        m.quality = m.registry.Read("quality-" + m.profileId)
        if m.quality <> "720" and m.quality <> "1080" and m.quality <> "480" then m.quality = "auto"
        m.autoplay = m.registry.Read("autoplay-" + m.profileId) <> "off"
        m.top.findNode("accountLabel").text = data.name
        agent = CreateObject("roHttpAgent")
        agent.SetCertificatesFile("common:/certs/ca-bundle.crt")
        agent.AddHeader("Cookie", m.cookie)
        m.top.setHttpAgent(agent)
        startCastReceiver()
        resetSections()
        browse("home")
    else if Left(tag, 5) = "view:"
        renderView(data)
    else if Left(tag, 7) = "detail:"
        m.detail = data
        m.detail.favorite = data.favorite = 1
        m.detail.watched = data.watched = 1
        showDetail()
    else if tag = "favorite"
        m.detail.favorite = not m.detail.favorite
        showDetail()
    else if Left(tag, 11) = "nextDetail:"
        beginItem(data, 0, true)
    else if Left(tag, 5) = "play:"
        m.job = data
        m.mediaOffset = data.offset
        content = CreateObject("roSGNode", "ContentNode")
        content.title = m.active.title
        content.url = m.base + data.url
        content.streamFormat = "hls"
        content.playStart = 0
        content.HttpHeaders = ["Cookie: " + m.cookie]
        content.HttpCertificatesFile = "common:/certs/ca-bundle.crt"
        if m.active.kind = "audiobooks" or m.active.kind = "music" then content.contentType = "audio"
        m.player.content = content
        m.pending = false
        m.player.control = "play"
        m.progressTimer.control = "start"
    else if Left(tag, 5) = "next:"
        m.nextLoading = false
        m.nextReady = true
        m.nextItem = data.item
        if m.advancePending then continueNext()
    else if tag = "logout"
        clearSession()
        signInOptions()
    end if
end sub

sub keyboard(mode as string, title as string, value as string, secure as boolean)
    dialog = CreateObject("roSGNode", "StandardKeyboardDialog")
    dialog.title = title
    dialog.text = value
    dialog.buttons = ["Continue", "Cancel"]
    if secure
        dialog.keyboardDomain = "password"
        dialog.textEditBox.secureMode = true
    end if
    m.keyboardMode = mode
    dialog.observeField("buttonSelected", "keyboardSelected")
    m.top.dialog = dialog
end sub

sub keyboardSelected(event as object)
    dialog = m.top.dialog
    textValue = dialog.text
    selected = event.GetData()
    dialog.text = ""
    dialog.close = true
    if selected <> 0
        m.nav.setFocus(true)
        return
    end if
    if m.keyboardMode = "server"
        origin = ServerOrigin(textValue)
        if origin = ""
            keyboard("server", "Enter the TV companion address and port (default 8098)", textValue, false)
            return
        end if
        clearSession()
        m.base = origin
        m.registry.Write("server", origin)
        m.registry.Flush()
        request("status", "/api/status")
    else if m.keyboardMode = "username"
        m.username = textValue.Trim()
        keyboard("password", "Reel password", "", true)
    else if m.keyboardMode = "password"
        request("login", "/api/login", "POST", {name: m.username, password: textValue})
        m.message.text = "Signing in..."
    else if m.keyboardMode = "search"
        m.query = textValue.Trim()
        if m.query <> "" then browse("search")
    end if
end sub

sub clearSession()
    resetConnect()
    reportActivity("stopped")
    stopCastReceiver()
    m.selectionVersion++
    m.advancePending = false
    m.history = []
    m.queuedProgress = invalid
    m.playVersion++
    m.viewVersion++
    m.pending = true
    m.video.control = "stop"
    m.audio.control = "stop"
    m.active = invalid
    m.job = invalid
    m.overlay.visible = false
    m.video.visible = false
    m.progressTimer.control = "stop"
    m.hideTimer.control = "stop"
    m.pending = false
    m.optionOpen = false
    m.seekPreview = false
    m.sections.visible = false
    m.message.visible = true
    m.message.text = "Sign in to your Reel library."
    m.cookie = ""
    m.csrf = ""
    m.registry.Delete("session")
    m.registry.Flush()
    m.rows.content = invalid
    m.catalog.content = invalid
    clearCaptions()
    m.top.findNode("accountLabel").text = ""
end sub

sub showMessage(title as string, message as string)
    dialog = CreateObject("roSGNode", "Dialog")
    dialog.title = title
    dialog.message = message
    dialog.buttons = ["OK"]
    dialog.observeField("buttonSelected", "messageClosed")
    dialog.observeField("wasClosed", "messageDismissed")
    m.optionOpen = true
    m.top.dialog = dialog
end sub

sub messageClosed()
    m.top.dialog.close = true
end sub

sub messageDismissed()
    m.optionOpen = false
    if m.active <> invalid
        showControls()
        m.focusTimer.control = "start"
    else
        focusCatalog()
    end if
end sub

sub navSelected(event as object)
    if m.active <> invalid then return
    choice = event.GetData()
    if choice = 7
        showAccount()
    else if m.csrf = ""
        if m.base = "" then keyboard("server", "Reel TV companion address", "http://", false) else request("status", "/api/status")
    else if choice = 6
        keyboard("search", "Search titles, shows, or authors", "", false)
    else
        views = ["home", "movies", "shows", "books", "music", "favorites"]
        browse(views[choice])
    end if
end sub

sub browse(view as string, group = "" as string)
    ' A show opened from elsewhere returns to every show, as in the phone app.
    if view = "shows" and group <> "" and m.view <> "shows" then m.sectionChoice.shows = ""
    m.view = view
    m.group = group
    showSections()
    m.offset = 0
    m.loaded = 0
    m.total = 0
    m.hasMore = false
    m.pageFailed = false
    m.content = CreateObject("roSGNode", "ContentNode")
    m.rows.visible = view = "home"
    m.catalog.visible = view <> "home"
    m.catalog.content = invalid
    m.rows.content = invalid
    m.top.findNode("catalogStatus").text = ""
    m.message.visible = true
    loadView()
end sub

sub loadView()
    m.viewVersion++
    m.loading = true
    m.pageFailed = false
    m.top.findNode("catalogStatus").text = "Loading titles..."
    titles = {home: "What are you in the mood for?", movies: "Movies", shows: "TV shows", books: "Audiobooks", music: "Music", favorites: "Favorites", search: "Search results"}
    m.heading.text = titles[m.view]
    m.message.text = "Loading your library..."
    if m.view = "home"
        path = "/api/home"
    else if m.view = "shows" and m.group = ""
        path = "/api/series"
        if currentSection() <> "" then path += "?subsection=" + Encode(currentSection())
    else if m.view = "books" and m.group = ""
        path = "/api/books"
    else
        path = "/api/items?limit=50&offset=" + m.offset.ToStr()
        if m.view = "movies" then path += "&kind=movies"
        if m.view = "movies" and currentSection() <> "" then path += "&subsection=" + Encode(currentSection())
        if m.view = "music" then path += "&kind=music"
        if m.view = "favorites" then path += "&view=favorites"
        if m.view = "search" then path += "&search=" + Encode(m.query)
        if m.view = "shows" then path += "&series=" + Encode(m.group)
        if m.view = "books" then path += "&book=" + Encode(m.group)
    end if
    request("view:" + m.viewVersion.ToStr(), path)
end sub

sub addRow(title as string, items as object)
    if items.Count() = 0 then return
    row = m.content.CreateChild("ContentNode")
    row.title = title
    for each item in items
        child = row.CreateChild("ContentNode")
        child.AddField("reelItem", "assocarray", false)
        child.reelItem = item
        if item.title <> invalid then child.title = item.title else child.title = Text(item.series)
        if item.image <> invalid and Left(item.image, 9) = "/api/art/" then child.HDPosterUrl = m.base + item.image
    end for
end sub

sub renderView(data as dynamic)
    m.loading = false
    firstPage = m.content.GetChildCount() = 0
    if m.view = "home"
        addRow("Continue watching", data.resume)
        addRow("Recently added", data.recent)
        m.rows.content = m.content
    else if (m.view = "shows" or m.view = "books") and m.group = ""
        appendCatalog(data)
        m.total = data.Count()
        m.loaded = m.total
        m.hasMore = false
    else
        appendCatalog(data.items)
        ' Advance only after a successful page, by the actual number returned.
        m.offset = data.offset + data.items.Count()
        m.loaded = m.offset
        m.total = data.total
        m.hasMore = m.offset < m.total and data.items.Count() > 0
    end if
    if m.view <> "home" and firstPage then m.catalog.content = m.content
    m.message.visible = m.content.GetChildCount() = 0
    m.message.text = "No titles here yet. Add media in Reel on your computer, or try another search."
    if currentSection() <> "" then m.message.text = "No " + sectionName(currentSection()) + " titles yet. Choose All to see everything. Titles are labeled in Reel on your phone or computer."
    if sectionsFocused()
        updateSections()
    else if m.content.GetChildCount() > 0
        if firstPage then focusCatalog()
    else
        focusAboveCatalog()
    end if
    updateCatalogStatus()
end sub

sub appendCatalog(items as object)
    for each item in items
        child = m.content.CreateChild("ContentNode")
        child.AddField("reelItem", "assocarray", false)
        child.reelItem = item
        if item.title <> invalid then child.title = item.title else child.title = Text(item.series)
        if item.image <> invalid and Left(item.image, 9) = "/api/art/" then child.HDPosterUrl = m.base + item.image
    end for
end sub

sub focusCatalog()
    if m.active <> invalid
        restorePlaybackFocus()
        return
    end if
    if m.content = invalid then return
    if m.content.GetChildCount() = 0
        focusAboveCatalog()
    else if m.view = "home"
        m.rows.setFocus(true)
    else
        m.catalog.setFocus(true)
    end if
end sub

sub updateCatalogStatus()
    if m.view = "home" then return
    label = m.loaded.ToStr() + " of " + m.total.ToStr() + " titles"
    if m.hasMore then label += " - Scroll down for more"
    if m.loading then label += " - Loading..."
    if m.catalog.itemFocused >= 0 and m.catalog.itemFocused < m.content.GetChildCount()
        label = m.content.GetChild(m.catalog.itemFocused).title + "   |   " + label
    end if
    m.top.findNode("catalogStatus").text = label
end sub

sub catalogFocused()
    if m.active <> invalid or m.view = "home" then return
    if m.pageFailed then return
    if m.hasMore and not m.loading and m.catalog.itemFocused >= m.content.GetChildCount() - 12 then loadView()
    updateCatalogStatus()
end sub

sub catalogSelected(event as object)
    if m.active <> invalid then return
    if m.pageFailed
        loadView()
        return
    end if
    child = m.content.GetChild(event.GetData())
    if child <> invalid then selectItem(child.reelItem)
end sub

sub itemSelected(event as object)
    if m.active <> invalid then return
    if m.loading then return
    selected = event.GetData()
    selectItem(m.rows.content.GetChild(selected[0]).GetChild(selected[1]).reelItem)
end sub

sub selectItem(item as object)
    if m.active <> invalid then return
    if item.shelf_type = "series" or (m.view = "shows" and m.group = "")
        browse("shows", item.series)
    else if item.shelf_type = "book"
        browse("books", item.book_key)
    else
        request("detail:" + m.viewVersion.ToStr(), "/api/items/" + item.id)
    end if
end sub

sub showDetail()
    if m.active <> invalid then return
    dialog = CreateObject("roSGNode", "Dialog")
    dialog.title = m.detail.title
    dialog.message = Text(m.detail.overview)
    if dialog.message = "" then dialog.message = "Part of your private Reel collection."
    playLabel = "Play"
    if m.detail.position > 5 and not m.detail.watched then playLabel = "Resume " + ClockText(m.detail.position) + " / " + ClockText(m.detail.duration)
    favoriteLabel = "Save to favorites"
    if m.detail.favorite then favoriteLabel = "Remove from favorites"
    dialog.buttons = [playLabel, "Start from beginning", favoriteLabel, "Back"]
    dialog.observeField("buttonSelected", "detailSelected")
    dialog.observeField("wasClosed", "detailDismissed")
    ' Roku restores the focus saved when opening a dialog. Save the scene,
    ' not the grid, so closing Play cannot reactivate the catalog underneath.
    m.top.setFocus(true)
    m.optionOpen = true
    m.top.dialog = dialog
end sub

sub detailDismissed()
    m.optionOpen = false
    if m.active <> invalid
        restorePlaybackFocus()
        m.focusTimer.control = "start"
    else
        focusCatalog()
    end if
end sub

sub detailSelected(event as object)
    if m.active <> invalid then return
    selected = event.GetData()
    m.top.dialog.close = true
    if selected = 0 or selected = 1
        at = 0
        if selected = 0 and not m.detail.watched then at = m.detail.position
        beginItem(m.detail, at)
    else if selected = 2
        request("favorite", "/api/items/" + m.detail.id + "/favorite", "POST", {favorite: not m.detail.favorite})
    else
        focusCatalog()
    end if
end sub

sub beginItem(item as object, at as double, continuing = false as boolean)
    m.pending = true
    m.player.control = "stop"
    m.selectionVersion++
    m.advancePending = false
    m.nextLoading = false
    m.nextReady = false
    m.completed = false
    if not continuing then m.history = []
    for index = m.history.Count() - 1 to 0 step -1
        if m.history[index] = item.id then m.history.Delete(index)
    end for
    m.history.Push(item.id)
    if m.history.Count() > 32 then m.history.Shift()
    m.active = item
    m.rows.visible = false
    m.catalog.visible = false
    m.audioIndex = PreferredAudioIndex(item)
    clearCaptions()
    m.controlIndex = 2
    m.wantPaused = false
    m.seekPreview = false
    m.optionOpen = false
    m.nextItem = invalid
    m.player = m.video
    isAudio = item.kind = "audiobooks" or item.kind = "music"
    if isAudio then m.player = m.audio
    m.video.visible = not isAudio
    m.top.findNode("audioBackground").visible = isAudio
    m.top.findNode("playTitle").text = item.title
    startPlayback(at)
    loadNext()
    restorePlaybackFocus()
    m.focusTimer.control = "start"
end sub

sub startPlayback(at as double, paused = false as boolean)
    m.playVersion++
    m.pending = true
    reportActivity("stopped")
    m.playbackFailed = false
    m.completed = false
    m.wantPaused = paused
    m.lastPosition = ClampPosition(at, m.active.duration)
    m.player.control = "stop"
    if m.job <> invalid then request("cleanup", "/api/hls/" + m.job.id, "DELETE")
    m.job = invalid
    at = ClampPosition(at, m.active.duration)
    m.mediaOffset = at
    m.top.findNode("playStatus").text = "Starting at " + ClockText(at) + "..."
    m.overlay.visible = true
    showControls()
    updateCaptions()
    request("play:" + m.playVersion.ToStr(), "/api/items/" + m.active.id + "/play", "POST", {position: at, quality: m.quality, audio: m.audioIndex})
end sub

sub loadNext()
    if m.active = invalid or m.nextLoading then return
    m.nextLoading = true
    request("next:" + m.selectionVersion.ToStr(), "/api/items/" + m.active.id + "/next?continuous=1&exclude=" + Encode(m.history.Join(",")))
end sub

sub advanceNext(finished as boolean)
    if m.active = invalid or m.pending or m.advancePending then return
    m.advancePending = true
    m.advanceFinished = finished
    if m.nextReady
        continueNext()
    else
        m.top.findNode("playStatus").text = "Finding the next media..."
        m.overlay.visible = true
        loadNext()
    end if
end sub

sub continueNext()
    if m.active = invalid or not m.advancePending then return
    if m.nextItem = invalid
        m.advancePending = false
        m.nextReady = false
        m.top.findNode("playStatus").text = "No other media is available. Choose Next to retry."
        m.overlay.visible = true
        return
    end if
    if m.nextItem.id = m.active.id
        m.advancePending = false
        return
    end if
    if m.advanceFinished and not m.autoplay
        m.advancePending = false
        m.top.findNode("playStatus").text = "Finished. Choose Next to continue."
        return
    end if
    if not m.advanceFinished then progressTick()
    ' Next returns summary metadata; fetch the full audio and caption track lists.
    request("nextDetail:" + m.selectionVersion.ToStr(), "/api/items/" + m.nextItem.id)
end sub

function currentPosition() as double
    if m.active = invalid then return 0
    if m.pending or m.playbackFailed then return m.lastPosition
    at = m.player.position
    if at = invalid then at = 0
    return ClampPosition(m.mediaOffset + at, m.active.duration)
end function

sub sendProgress(record as object)
    if record.session = invalid then record.session = m.cookie
    if record.session <> m.cookie then return
    if m.progressBusy
        m.queuedProgress = record
        return
    end if
    m.progressBusy = true
    request("progress", "/api/items/" + record.id + "/progress", "POST", {position: record.position, watched: record.watched})
end sub

sub reportActivity(state as string)
    if m.csrf = "" then return
    if state <> "stopped" and m.active = invalid then return
    m.activitySequence++
    body = {clientId: m.activityId, sequence: m.activitySequence, state: state, device: "roku"}
    if state <> "stopped" then body.itemId = m.active.id
    request("activity", "/api/activity", "POST", body)
end sub

sub progressTick()
    if m.active = invalid or m.pending or m.playbackFailed or m.completed then return
    if m.player.state = "playing" then reportActivity("playing")
    if m.player.state = "paused" then reportActivity("paused")
    sendProgress({id: m.active.id, position: currentPosition(), watched: false})
end sub

sub stopPlayback()
    if m.active = invalid then return
    progressTick()
    reportActivity("stopped")
    m.selectionVersion++
    m.advancePending = false
    m.pending = true
    m.playVersion++
    m.progressTimer.control = "stop"
    m.hideTimer.control = "stop"
    m.focusTimer.control = "stop"
    m.player.control = "stop"
    if m.job <> invalid then request("cleanup", "/api/hls/" + m.job.id, "DELETE")
    m.job = invalid
    m.active = invalid
    clearCaptions()
    m.overlay.visible = false
    m.video.visible = false
    m.pending = false
    m.rows.visible = m.view = "home"
    m.catalog.visible = m.view <> "home"
    focusCatalog()
end sub

sub playStateChanged(event as object)
    if m.active = invalid or m.pending then return
    if not event.GetRoSGNode().isSameNode(m.player) then return
    state = event.GetData()
    if state = "playing"
        m.playbackFailed = false
        if not m.wantPaused then reportActivity("playing")
        if m.wantPaused
            m.player.control = "pause"
        else
            m.hideTimer.control = "start"
        end if
    else if state = "paused"
        if not m.wantPaused
            m.player.control = "resume"
            return
        end if
        m.pauseClock = CreateObject("roTimespan")
        m.pauseClock.Mark()
        reportActivity("paused")
        progressTick()
        m.overlay.visible = true
        m.hideTimer.control = "stop"
    else if state = "error"
        m.playbackFailed = true
        reportActivity("stopped")
        m.wantPaused = true
        m.overlay.visible = true
        m.top.findNode("playStatus").text = "Playback interrupted. Choose Retry or a lower Quality."
    else if state = "finished"
        if m.playbackFailed or m.completed or m.advancePending then return
        reportActivity("stopped")
        if m.active.duration > 0 and m.mediaOffset + m.player.position < m.active.duration * 0.95
            m.playbackFailed = true
            m.top.findNode("playStatus").text = "Playback ended early. Choose Retry or Next."
            m.overlay.visible = true
            return
        end if
        markPlaybackComplete()
        m.overlay.visible = true
        if m.autoplay then advanceNext(true) else m.top.findNode("playStatus").text = "Finished. Choose Next to continue."
    end if
    updateControls()
    updateCaptions()
end sub

sub markPlaybackComplete()
    m.completed = true
    m.progressTimer.control = "stop"
    sendProgress({id: m.active.id, position: m.active.duration, watched: true})
end sub

sub positionChanged()
    if m.active = invalid or m.pending then return
    if m.playbackFailed or m.completed then return
    m.lastPosition = currentPosition()
    if markerAt() = "credits" and m.autoplay and not m.wantPaused and m.nextItem <> invalid and m.active.kind = "tv" and m.active.series = m.nextItem.series and m.active.id <> m.nextItem.id and not m.advancePending
        markPlaybackComplete()
        advanceNext(true)
        return
    end if
    m.top.findNode("playStatus").text = ClockText(currentPosition()) + " / " + ClockText(m.active.duration) + "    " + m.player.state
    updateTimeline()
    updateCaptions()
end sub

sub hideControls()
    if m.active <> invalid
        if m.active.kind <> "audiobooks" and m.active.kind <> "music" and m.player.state = "playing" and not m.wantPaused and not m.optionOpen and not m.seekPreview then m.overlay.visible = false
        updateCaptions()
    end if
end sub

sub showAccount()
    dialog = CreateObject("roSGNode", "Dialog")
    dialog.title = "Your Reel"
    dialog.message = "Companion: " + m.base + Chr(10) + "The Reel server and TV companion must stay on while you watch."
    dialog.buttons = ["Change server", "Sign out", "Refresh", "Close"]
    dialog.observeField("buttonSelected", "accountSelected")
    m.top.dialog = dialog
end sub

sub accountSelected(event as object)
    m.top.dialog.close = true
    selected = event.GetData()
    if selected = 0
        keyboard("server", "Reel TV companion address", m.base, false)
    else if selected = 1
        if m.csrf <> "" then request("logout", "/api/logout", "POST") else signInOptions()
    else if selected = 2
        if m.csrf <> "" then browse(m.view, m.group) else request("status", "/api/status")
    else
        m.nav.setFocus(true)
    end if
end sub

