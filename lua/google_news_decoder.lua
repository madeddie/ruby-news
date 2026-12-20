local _M = {}

local UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"

local function http_get(url)
    local http = require "resty.http"
    local opts = { method = "GET", headers = { ["User-Agent"] = UA }, ssl_verify = false }
    for _ = 1, 5 do
        local httpc = http.new()
        httpc:set_timeout(15000)
        local res, err = httpc:request_uri(url, opts)
        if not res then return nil, err end
        if res.status == 301 or res.status == 302 or res.status == 307 or res.status == 308 then
            url = res.headers["Location"]
            if not url then return nil, "redirect with no Location header" end
        elseif res.status == 200 then
            return res.body
        else
            return nil, "HTTP " .. res.status
        end
    end
    return nil, "too many redirects"
end

local function http_post(url, body)
    local http = require "resty.http"
    local httpc = http.new()
    httpc:set_timeout(15000)
    local res, err = httpc:request_uri(url, {
        method = "POST",
        headers = {
            ["Content-Type"] = "application/x-www-form-urlencoded;charset=UTF-8",
            ["User-Agent"] = UA,
        },
        body = body,
        ssl_verify = false,
    })
    if not res then return nil, err end
    return res.body, res.status
end

-- Short, single-line preview of a response body for the error log.
local function preview(body)
    if not body then return "" end
    return (body:sub(1, 200):gsub("%s+", " "))
end

-- Find the "wrb.fr" entry in a batchexecute response. The body starts with
-- ")]}'" and either holds one JSON array or length-prefixed chunks, one per
-- line, so try the whole rest first and then each line on its own.
local function find_wrb_entry(cjson, response)
    local json_start = response:find("\n\n", 1, true) or response:find("\r\r", 1, true)
    local rest = json_start and response:sub(json_start + 2) or response

    local candidates = { rest }
    for line in rest:gmatch("[^\r\n]+") do
        if line:sub(1, 1) == "[" then
            candidates[#candidates + 1] = line
        end
    end

    for _, chunk in ipairs(candidates) do
        local ok, data = pcall(cjson.decode, chunk)
        if ok and type(data) == "table" then
            for _, entry in ipairs(data) do
                if type(entry) == "table" and entry[1] == "wrb.fr" then
                    return entry
                end
            end
        end
    end
    return nil
end

function _M.get_base64_str(source_url)
    if not source_url:find("news.google.com") then
        return { status = false, message = "Invalid Google News URL format." }
    end

    local m = source_url:match("/articles/([A-Za-z0-9_%-]+)")
    if m then
        return { status = true, base64_str = m }
    end

    return { status = false, message = "Could not extract article ID from URL." }
end

function _M.get_decoding_params(base64_str)
    local urls = {
        "https://news.google.com/articles/" .. base64_str,
        "https://news.google.com/rss/articles/" .. base64_str,
    }

    for _, url in ipairs(urls) do
        local html, err = http_get(url)
        if html then
            local sg_match = html:match('data%-n%-a%-sg="([^"]+)"')
            local ts_match = html:match('data%-n%-a%-ts="([^"]+)"')
            if sg_match and ts_match then
                return { status = true, signature = sg_match, timestamp = ts_match, base64_str = base64_str }
            end
        else
            ngx.log(ngx.WARN, "get_decoding_params fetch failed for ", url, ": ", tostring(err))
        end
    end

    return { status = false, message = "Failed to fetch decoding params from Google News." }
end

function _M.decode_url(signature, timestamp, base64_str)
    local url = "https://news.google.com/_/DotsSplashUi/data/batchexecute"

    local payload = {
        "Fbv4je",
        string.format(
            "[\"garturlreq\",[[\"X\",\"X\",[\"X\",\"X\"],null,null,1,1,\"US:en\",null,1,null,null,null,null,null,0,1],\"X\",\"X\",1,[1,1,1],1,1,null,0,0,null,0],\"%s\",%s,\"%s\"]",
            base64_str, timestamp, signature
        )
    }

    local cjson = require "cjson"
    local encoded_json = cjson.encode({{payload}})
    local post_body = "f.req=" .. encoded_json:gsub("([^A-Za-z0-9 _.%-])", function(c)
        return ("%%%02X"):format(c:byte())
    end):gsub(" ", "+")

    local response, status_or_err = http_post(url, post_body)
    if not response then
        return { status = false, message = "Failed to connect to Google News: " .. tostring(status_or_err) }
    end

    if status_or_err ~= 200 then
        ngx.log(ngx.WARN, "Google News batchexecute HTTP ", status_or_err, ": ", preview(response))
        local message = "Google News returned HTTP " .. tostring(status_or_err) .. "."
        if status_or_err == 429 then
            message = message .. " Google is rate limiting this server; try again in a while."
        end
        return { status = false, message = message }
    end

    local entry = find_wrb_entry(cjson, response)
    if not entry then
        ngx.log(ngx.WARN, "Google News batchexecute unparseable response: ", preview(response))
        return { status = false, message = "Failed to parse decode response." }
    end

    local parsed_data = entry[3]
    if not parsed_data then
        return { status = false, message = "No decoded data in response." }
    end

    local ok2, decoded = pcall(cjson.decode, parsed_data)
    if not ok2 or not decoded then
        return { status = false, message = "Failed to parse inner JSON." }
    end

    if decoded[2] then
        return { status = true, decoded_url = decoded[2] }
    end

    return { status = false, message = "Failed to extract decoded URL." }
end

-- Decoded links never change, so keep them for a day. Repeat clicks on the
-- same article then make no Google requests, which keeps us under its rate limit.
local DECODED_TTL = 86400

function _M.decode_google_news_url(source_url)
    local base64_result = _M.get_base64_str(source_url)
    if not base64_result.status then return base64_result end

    local cache = ngx.shared.article_cache
    local cache_key = "gn:" .. base64_result.base64_str
    local cached = cache and cache:get(cache_key)
    if cached then
        return { status = true, decoded_url = cached }
    end

    local params_result = _M.get_decoding_params(base64_result.base64_str)
    if not params_result.status then return params_result end

    local result = _M.decode_url(params_result.signature, params_result.timestamp, params_result.base64_str)
    if result.status and cache then
        cache:set(cache_key, result.decoded_url, DECODED_TTL)
    end
    return result
end

return _M
