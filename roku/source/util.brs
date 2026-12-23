function Text(value as dynamic) as string
    if value = invalid then return ""
    return value.ToStr()
end function

function Encode(value as string) as string
    bytes = CreateObject("roByteArray")
    bytes.FromAsciiString(value)
    result = ""
    digits = "0123456789ABCDEF"
    for each b in bytes
        if (b >= 65 and b <= 90) or (b >= 97 and b <= 122) or (b >= 48 and b <= 57) or b = 45 or b = 46 or b = 95 or b = 126
            result += Chr(b)
        else
            result += "%" + digits.Mid(Int(b / 16), 1) + digits.Mid(b mod 16, 1)
        end if
    end for
    return result
end function

function ClockText(seconds as dynamic) as string
    if seconds = invalid then seconds = 0
    n = Int(seconds)
    if n < 0 then n = 0
    return Int(n / 60).ToStr() + ":" + Right("0" + (n mod 60).ToStr(), 2)
end function

function ServerOrigin(value as string) as string
    value = value.Trim()
    pattern = CreateObject("roRegex", "^https?://[a-zA-Z0-9.-]+(:[0-9]{1,5})?(/tv/?)?/?$", "")
    if not pattern.IsMatch(value) then return ""
    slash = Instr(9, value, "/")
    if slash > 0 then value = Left(value, slash - 1)
    return value
end function

function ClampPosition(value as double, duration as double) as double
    if value < 0 then value = 0
    if value > duration - 1 then value = duration - 1
    if value < 0 then value = 0
    return value
end function

function TrackLabel(value as string) as string
    languages = {eng: "English", en: "English", spa: "Spanish", es: "Spanish", fra: "French", fre: "French", fr: "French", deu: "German", ger: "German", de: "German", ita: "Italian", it: "Italian", por: "Portuguese", pt: "Portuguese", jpn: "Japanese", ja: "Japanese", kor: "Korean", ko: "Korean", zho: "Chinese", chi: "Chinese", zh: "Chinese", hin: "Hindi", hi: "Hindi", ara: "Arabic", ar: "Arabic", rus: "Russian", ru: "Russian"}
    parts = value.Tokenize(" " + Chr(9))
    if parts.Count() = 0 then return "Unlabeled track"
    code = LCase(parts[0])
    if languages[code] <> invalid then return languages[code] + Mid(value, Len(code) + 1)
    return value
end function

function PreferredAudioIndex(item as object) as dynamic
    tracks = item.audioTracks
    if tracks = invalid or tracks.Count() = 0 then return invalid
    for each track in tracks
        if item.defaultAudioIndex <> invalid and track.index = item.defaultAudioIndex then return track.index
    end for
    for each track in tracks
        language = Text(track.language).Trim()
        if language = ""
            labels = Text(track.label).Tokenize(" " + Chr(9))
            if labels.Count() > 0 then language = labels[0]
        end if
        codes = LCase(language).Tokenize("-_")
        if codes.Count() > 0
            if codes[0] = "en" or codes[0] = "eng" or codes[0] = "english" then return track.index
        end if
    end for
    return tracks[0].index
end function
