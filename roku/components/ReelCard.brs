sub init()
    m.poster = m.top.findNode("poster")
    m.title = m.top.findNode("title")
    m.fallback = m.top.findNode("fallback")
    m.border = m.top.findNode("border")
    m.poster.observeField("loadStatus", "posterLoaded")
end sub
sub contentChanged()
    item = m.top.itemContent
    if item = invalid
        m.poster.uri = ""
        m.fallback.text = ""
        m.title.text = ""
        return
    end if
    m.title.text = item.title
    m.fallback.text = item.title
    m.fallback.visible = item.HDPosterUrl = ""
    m.poster.uri = item.HDPosterUrl
end sub

sub posterLoaded()
    m.fallback.visible = m.poster.uri = "" or m.poster.loadStatus = "failed"
end sub
sub focusChanged()
    if m.top.focusPercent > 0.5
        m.border.color = "0xedbf75ff"
    else
        m.border.color = "0x303946ff"
    end if
end sub
