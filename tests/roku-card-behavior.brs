sub Main()
    m.top = CreateObject("roSGNode", "Group")
    for each id in ["poster", "title", "fallback", "border"]
        node = m.top.CreateChild("Group")
        node.id = id
    end for
    init()
    item = CreateObject("roSGNode", "ContentNode")
    item.title = "A very long title that must never peek around the poster"
    item.HDPosterUrl = "http://example.invalid/poster.jpg"
    m.top.itemContent = item
    contentChanged()
    check(not m.fallback.visible, "Fallback hidden while artwork loads")
    m.poster.loadStatus = "ready"
    posterLoaded()
    check(not m.fallback.visible and m.title.text = item.title, "Loaded poster has a separate title below and no text behind")
    m.poster.loadStatus = "failed"
    posterLoaded()
    check(m.fallback.visible, "Failed artwork shows readable fallback")
    item.HDPosterUrl = ""
    m.top.itemContent = item
    contentChanged()
    check(m.fallback.visible and m.poster.uri = "", "Recycled card without artwork clears its old poster")
    print "PASS: 4 Roku card checks"
end sub

sub check(ok as boolean, name as string)
    if not ok
        print "FAIL: "; name
        stop
    end if
    print "PASS "; name
end sub
