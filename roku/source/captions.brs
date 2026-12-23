' Reel supplies WebVTT for sidecar SRT/VTT and embedded text subtitles.
' Parse off the render thread. All times remain on the original media timeline.
function CaptionTime(value as string) as double
    value = value.Trim().Replace(",", ".")
    valid = CreateObject("roRegex", "^([0-9]+:)?[0-9]{2}:[0-9]{2}\.[0-9]{3}$", "")
    if not valid.IsMatch(value) then return -1
    parts = value.Split(":")
    seconds = 0.0
    for each part in parts
        seconds = seconds * 60 + Val(part)
    end for
    return seconds
end function

function CaptionPlainText(value as string) as string
    tags = CreateObject("roRegex", "<[^>]*>", "")
    value = tags.ReplaceAll(value, "")
    value = value.Replace("&lt;", "<").Replace("&gt;", ">").Replace("&nbsp;", " ")
    value = value.Replace("&quot;", Chr(34)).Replace("&apos;", "'")
    value = value.Replace("&lrm;", Chr(8206)).Replace("&rlm;", Chr(8207)).Replace("&amp;", "&")
    return Left(value.Trim(), 1024)
end function

function ParseCaptions(raw as string) as object
    cues = []
    lines = raw.Replace(Chr(13), "").Split(Chr(10))
    i = 0
    while i < lines.Count()
        line = lines[i].Trim()
        if Left(line, 4) = "NOTE" or line = "STYLE" or line = "REGION"
            while i < lines.Count() and lines[i].Trim() <> ""
                i++
            end while
        else if Instr(1, line, "-->") > 0
            timing = line.Split("-->")
            startAt = CaptionTime(timing[0])
            endAt = -1
            endParts = timing[1].Trim().Tokenize(" " + Chr(9))
            if endParts.Count() > 0 then endAt = CaptionTime(endParts[0])
            body = ""
            i++
            while i < lines.Count() and lines[i].Trim() <> ""
                if body <> "" then body += Chr(10)
                body += lines[i]
                i++
            end while
            body = CaptionPlainText(body)
            if startAt >= 0 and endAt > startAt and body <> "" then cues.Push({startAt: startAt, endAt: endAt, text: body})
        end if
        i++
    end while
    cues.SortBy("startAt")
    maxEnd = 0.0
    for each cue in cues
        if cue.endAt > maxEnd then maxEnd = cue.endAt
        cue.maxEnd = maxEnd
    end for
    return cues
end function

function CaptionAt(cues as object, at as double) as string
    ' Find the last started cue, then include any still-active overlapping cues.
    low = 0
    high = cues.Count() - 1
    while low <= high
        middle = Int((low + high) / 2)
        if cues[middle].startAt <= at then low = middle + 1 else high = middle - 1
    end while
    value = ""
    i = high
    while i >= 0
        cue = cues[i]
        if cue.maxEnd <= at then exit while
        if cue.endAt > at
            if value <> "" then value = Chr(10) + value
            value = cue.text + value
        end if
        i--
    end while
    return Left(value, 1024)
end function
