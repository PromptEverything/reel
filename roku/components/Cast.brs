' The existing authenticated Reel session owns this receiver. Polling never
' starts playback until the server accepts the exact unexpired command.
sub initCastReceiver()
    m.castTimer = m.top.findNode("castTimer")
    m.castTimer.observeField("fire", "castTick")
    m.castVersion = 0
    m.castEnabled = false
    m.castBusy = false
    m.castIdentity = invalid
    m.castCommand = invalid
    m.castLastPlayed = ""
end sub

sub stopCastReceiver()
    if m.castVersion = invalid then m.castVersion = 0
    m.castVersion++
    m.castEnabled = false
    m.castBusy = false
    m.castIdentity = invalid
    m.castCommand = invalid
    if m.castTimer <> invalid then m.castTimer.control = "stop"
end sub

sub startCastReceiver()
    stopCastReceiver()
    m.castEnabled = true
    m.castRegistered = false
    m.castLastPlayed = ""
    m.castKey = "cast-" + m.profileId
    m.castIdentity = invalid
    saved = m.registry.Read(m.castKey)
    if saved <> "" then m.castIdentity = ParseJson(saved)
    if not validCastIdentity(m.castIdentity) then m.castIdentity = invalid
    m.castTimer.control = "start"
    castTick()
end sub

function validCastIdentity(value as dynamic) as boolean
    if type(value) <> "roAssociativeArray" then return false
    return Text(value.id) <> "" and Text(value.token) <> ""
end function

sub castRequest(action as string, path as string, method = "POST" as string, body = invalid as dynamic)
    m.castBusy = true
    request("cast:" + m.castVersion.ToStr() + ":" + action, path, method, body)
end sub

sub castTick()
    if not m.castEnabled or m.castBusy then return
    if not m.castRegistered
        body = {name: "Roku TV", kind: "roku"}
        if validCastIdentity(m.castIdentity)
            body.id = m.castIdentity.id
            body.token = m.castIdentity.token
        end if
        castRequest("register", "/api/cast/receiver/register", "POST", body)
    else
        if m.castCommand <> invalid
            if m.castCommand.id = m.castLastPlayed
                castRequest("detail", "/api/items/" + Encode(Text(m.castCommand.itemId)), "GET")
            else
                castRequest("ack", "/api/cast/receiver/poll", "POST", {id: m.castIdentity.id, token: m.castIdentity.token, ack: m.castCommand.id})
            end if
        else
            castRequest("poll", "/api/cast/receiver/poll", "POST", m.castIdentity)
        end if
    end if
end sub

sub castRequestFinished(result as object)
    if m.castVersion = invalid then return
    prefix = "cast:" + m.castVersion.ToStr() + ":"
    if Left(result.tag, Len(prefix)) <> prefix or not m.castEnabled then return
    m.castBusy = false
    action = Mid(result.tag, Len(prefix) + 1)
    ok = result.status >= 200 and result.status < 300
    if not ok
        if action = "detail" and result.status = 404
            m.castCommand = invalid
        else if result.status = 401 or (result.status = 404 and action = "register" and not validCastIdentity(m.castIdentity))
            stopCastReceiver()
        else if result.status = 403 or result.status = 404
            m.castCommand = invalid
            m.castIdentity = invalid
            m.castRegistered = false
            m.registry.Delete(m.castKey)
            m.registry.Flush()
        else if result.status = 409
            m.castCommand = invalid
            m.castRegistered = false
        end if
        return
    end if
    data = result.data
    if action = "register"
        if not validCastIdentity(data) then return
        m.castIdentity = {id: data.id, token: data.token}
        m.registry.Write(m.castKey, FormatJson(m.castIdentity))
        m.registry.Flush()
        m.castRegistered = true
        castTick()
    else if action = "poll"
        command = data.command
        if type(command) <> "roAssociativeArray" then return
        if Text(command.id) = "" or Text(command.itemId) = "" or command.id = m.castLastPlayed then return
        m.castCommand = command
        castRequest("ack", "/api/cast/receiver/poll", "POST", {id: m.castIdentity.id, token: m.castIdentity.token, ack: command.id})
    else if action = "ack"
        if m.castCommand = invalid then return
        if data.accepted <> m.castCommand.id
            m.castCommand = invalid
            return
        end if
        if m.castCommand.id = m.castLastPlayed then return
        m.castLastPlayed = m.castCommand.id
        castRequest("detail", "/api/items/" + Encode(Text(m.castCommand.itemId)), "GET")
    else if action = "detail"
        if m.castCommand = invalid then return
        if data.id <> m.castCommand.itemId then return
        at = Val(Text(m.castCommand.position))
        m.castCommand = invalid
        if m.active <> invalid then progressTick()
        if m.top.dialog <> invalid then m.top.dialog.close = true
        beginItem(data, at)
    end if
end sub
