sub init()
    m.top.functionName = "runRequest"
end sub

sub runRequest()
    request = m.top.request
    result = {tag: request.tag, requestId: request.requestId, base: request.base, status: 0, data: {error: "Cannot reach Reel. Check your server and TV companion."}, cookie: ""}
    transfer = CreateObject("roUrlTransfer")
    port = CreateObject("roMessagePort")
    transfer.SetMessagePort(port)
    transfer.SetCertificatesFile("common:/certs/ca-bundle.crt")
    transfer.InitClientCertificates()
    transfer.SetUrl(request.base + request.path)
    transfer.RetainBodyOnError(true)
    transfer.AddHeader("X-Reel-Request", "1")
    if request.cookie <> "" then transfer.AddHeader("Cookie", request.cookie)
    if request.method <> "GET"
        transfer.AddHeader("Content-Type", "application/json")
        if request.csrf <> "" then transfer.AddHeader("X-Reel-CSRF", request.csrf)
        transfer.SetRequest(request.method)
        started = transfer.AsyncPostFromString(FormatJson(request.body))
    else
        started = transfer.AsyncGetToString()
    end if
    if started
        timeout = 28000
        if Left(request.tag, 9) = "captions:" then timeout = 55000
        event = wait(timeout, port)
        if type(event) = "roUrlEvent"
            result.status = event.GetResponseCode()
            raw = event.GetString()
            if Left(request.tag, 9) = "captions:" and result.status = 200
                data = invalid
                if Len(raw) <= 4194304 then data = {cues: ParseCaptions(raw)}
            else
                data = ParseJson(raw)
            end if
            if data <> invalid then result.data = data
            headers = event.GetResponseHeaders()
            if headers <> invalid
                for each name in headers
                    if LCase(name) = "set-cookie"
                        cookie = headers[name].Split(";")[0]
                        if Left(cookie, 13) = "reel_session=" then result.cookie = cookie
                    end if
                end for
            end if
        else
            transfer.AsyncCancel()
            result.data = {error: "Reel took too long to respond. Try again."}
        end if
    end if
    m.top.result = result
end sub
