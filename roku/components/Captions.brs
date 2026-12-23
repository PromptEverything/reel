sub clearCaptions()
    m.captionVersion++
    m.captionId = ""
    m.cues = []
    m.top.findNode("captionBox").visible = false
    m.top.findNode("captionText").text = ""
end sub

sub selectCaptions(id as string)
    clearCaptions()
    m.captionId = id
    if id <> "" then request("captions:" + m.captionVersion.ToStr(), "/api/items/" + m.active.id + "/subtitles/" + Encode(id))
    updateControls()
end sub

sub captionsLoaded(result as object)
    if result.tag <> "captions:" + m.captionVersion.ToStr() or m.active = invalid then return
    if result.status < 200 or result.status >= 300 or result.data.cues = invalid
        clearCaptions()
        showMessage("Captions unavailable", "This subtitle track could not be loaded. Choose Captions to try again.")
    else
        m.cues = result.data.cues
        if m.cues.Count() = 0
            clearCaptions()
            showMessage("No captions found", "This track has no readable text captions. Try another track.")
        end if
    end if
    updateControls()
    updateCaptions()
end sub

sub updateCaptions()
    captionGroup = m.top.findNode("captionBox")
    if m.active = invalid or m.pending or m.completed
        captionGroup.visible = false
        return
    end if
    captionValue = CaptionAt(m.cues, currentPosition())
    m.top.findNode("captionText").text = captionValue
    captionGroup.visible = captionValue <> ""
    if m.overlay.visible then captionGroup.translation = [180, 398] else captionGroup.translation = [180, 558]
end sub
