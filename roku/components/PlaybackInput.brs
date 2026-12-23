' This empty, always-visible node owns input throughout playback, including
' while the visual controls are hidden. Opening the bar never changes focus.
function onKeyEvent(key as string, press as boolean) as boolean
    if press then m.top.keyPressed = key
    ' Consume releases as well so one gesture cannot reach two handlers.
    return true
end function
