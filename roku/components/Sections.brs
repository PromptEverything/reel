' The All / Kids / Non-kids row above Movies and TV shows. The row itself takes
' focus; its keys bubble to the scene, as the playback bar's do.
sub initSections()
    m.sections = m.top.findNode("sections")
    ' These names are used until the companion relays the server's own list.
    m.subsections = [{id: "kids", name: "Kids"}, {id: "non-kids", name: "Non-kids"}]
    m.sectionChoice = {movies: "", shows: ""}
    m.sectionIndex = 0
    m.sectionNodes = []
    drawSections()
end sub

' A new sign-in starts on All, as the phone and web apps do.
sub resetSections()
    m.sectionChoice = {movies: "", shows: ""}
    request("subsections", "/api/subsections")
end sub

function hasSections() as boolean
    return (m.view = "movies" or m.view = "shows") and m.group = ""
end function

function currentSection() as string
    if not hasSections() then return ""
    return m.sectionChoice[m.view]
end function

function sectionName(id as string) as string
    for each section in m.subsections
        if section.id = id then return section.name
    end for
    return ""
end function

sub drawSections()
    for i = m.sections.GetChildCount() - 1 to 0 step -1
        m.sections.RemoveChildIndex(i)
    end for
    m.sectionNodes = []
    choices = [{id: "", name: "All"}]
    choices.Append(m.subsections)
    for i = 0 to choices.Count() - 1
        group = m.sections.CreateChild("Group")
        group.translation = [i * 150, 0]
        border = group.CreateChild("Rectangle")
        border.width = 138
        border.height = 46
        background = group.CreateChild("Rectangle")
        background.translation = [4, 4]
        background.width = 130
        background.height = 38
        label = group.CreateChild("Label")
        label.translation = [10, 6]
        label.width = 118
        label.height = 34
        label.horizAlign = "center"
        label.vertAlign = "center"
        label.font = m.top.findNode("playHint").font
        label.text = choices[i].name
        m.sectionNodes.Push({id: choices[i].id, border: border, background: background, label: label})
    end for
    updateSections()
end sub

' Gold marks the choice; a white frame marks the remote's place.
sub updateSections()
    choice = currentSection()
    focused = m.sections.hasFocus()
    for i = 0 to m.sectionNodes.Count() - 1
        node = m.sectionNodes[i]
        node.border.color = "0x00000000"
        if focused and i = m.sectionIndex then node.border.color = "0xffffffff"
        node.background.color = "0x253244ff"
        node.label.color = "0xffffffff"
        if node.id = choice
            node.background.color = "0xedbf75ff"
            node.label.color = "0x0c0f14ff"
        end if
    end for
end sub

' Shown only on the Movies grid and the list of shows.
sub showSections()
    m.sections.visible = hasSections()
    if not m.sections.visible and m.sections.hasFocus() then m.nav.setFocus(true)
    updateSections()
end sub

function sectionsFocused() as boolean
    return m.sections.visible and m.sections.hasFocus()
end function

sub focusSections()
    m.sectionIndex = 0
    for i = 0 to m.sectionNodes.Count() - 1
        if m.sectionNodes[i].id = currentSection() then m.sectionIndex = i
    end for
    m.sections.setFocus(true)
    updateSections()
end sub

' The row above the titles: All / Kids / Non-kids where it is shown, else the menu.
sub focusAboveCatalog()
    if m.sections.visible
        focusSections()
    else
        m.nav.setFocus(true)
    end if
end sub

function sectionKey(key as string) as boolean
    if key = "left" or key = "right"
        if key = "left" then m.sectionIndex-- else m.sectionIndex++
        if m.sectionIndex < 0 then m.sectionIndex = 0
        if m.sectionIndex > m.sectionNodes.Count() - 1 then m.sectionIndex = m.sectionNodes.Count() - 1
        updateSections()
    else if key = "up"
        m.nav.setFocus(true)
        updateSections()
    else if key = "down"
        if m.content <> invalid and m.content.GetChildCount() > 0
            focusCatalog()
            updateSections()
        end if
    else if key = "OK"
        m.sectionChoice[m.view] = m.sectionNodes[m.sectionIndex].id
        browse(m.view)
    else
        return false
    end if
    return true
end function

' An older companion does not relay the list; the built-in names then stay in use.
sub subsectionsLoaded(result as object)
    if result.status <> 200 or type(result.data) <> "roArray" then return
    found = []
    for each section in result.data
        if type(section) <> "roAssociativeArray" then return
        if Text(section.id) = "" or Text(section.name) = "" then return
        found.Push({id: Text(section.id), name: Text(section.name)})
    end for
    if found.Count() = 0 then return
    m.subsections = found
    for each view in ["movies", "shows"]
        if sectionName(m.sectionChoice[view]) = "" then m.sectionChoice[view] = ""
    end for
    drawSections()
end sub
