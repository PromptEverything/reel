sub initPairing()
    m.pairVisible = false
    m.pairEpoch = 0
    m.pairTimer = m.top.findNode("pairTimer")
    m.pairTimer.observeField("fire","pollPairing")
end sub

sub signInOptions()
    if m.supportsPairing <> true
        keyboard("username","Reel username","",false)
        return
    end if
    endPairing()
    m.pairVisible = true
    m.top.findNode("pairCard").visible = true
    m.top.findNode("pairCode").text = "Preparing QR code..."
    m.top.findNode("pairImage").uri = ""
    m.top.setFocus(true)
    request("pairStart:"+m.pairEpoch.ToStr(),"/api/pair/start","POST",{device:"Roku"})
end sub

sub endPairing()
    m.pairEpoch++
    m.pairVisible = false
    m.pairTimer.control = "stop"
    m.pairBusy = false
    m.pair = invalid
    m.top.findNode("pairCard").visible = false
end sub

sub pollPairing()
    if not m.pairVisible or m.pair = invalid or m.pairBusy then return
    m.pairBusy = true
    request("pairPoll:"+m.pairEpoch.ToStr(),"/api/pair/poll","POST",{code:m.pair.code, secret:m.pair.secret})
end sub

function pairingResult(result as object) as boolean
    if result.tag <> "pairStart:"+m.pairEpoch.ToStr() and result.tag <> "pairPoll:"+m.pairEpoch.ToStr() then return false
    m.pairBusy = false
    if result.status < 200 or result.status >= 300
        m.pairTimer.control = "stop"
        m.top.findNode("pairCode").text = "Code expired. Press OK to renew."
        return false
    end if
    if Left(result.tag,10) = "pairStart:"
        m.pair=result.data
        m.top.findNode("pairImage").uri=m.base+m.pair.image
        m.top.findNode("pairCode").text="TV code: "+m.pair.code
        m.pairTimer.control="start"
        return false
    end if
    if result.data.pending=true then return false
    endPairing()
    return true
end function
