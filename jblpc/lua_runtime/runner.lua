-- TuneDeck Sandboxed Lua Runner
-- Executed by Python (jblpc/lua_engine.py) via luajit/lua.
-- Mode 1 (inspect): Loads user init.lua in a sandbox and prints JSON config + declared hooks/actions/presets.
-- Mode 2 (hook):    Reads a JSON event from argv[3], invokes the matching Lua hook, and prints safe action requests + state_patch JSON.

-- ─── Minimal JSON Encoder / Decoder (Pure Lua, zero external deps) ───────────

local json = {}

local function escape_str(s)
    local replacements = {
        ['\\'] = '\\\\',
        ['"']  = '\\"',
        ['\b'] = '\\b',
        ['\f'] = '\\f',
        ['\n'] = '\\n',
        ['\r'] = '\\r',
        ['\t'] = '\\t',
    }
    return '"' .. s:gsub('[\\"\b\f\n\r\t]', replacements):gsub('[%z\1-\31]', function(c)
        return string.format('\\u%04x', string.byte(c))
    end) .. '"'
end

local function is_array(t)
    if type(t) ~= 'table' then return false end
    local max = 0
    local count = 0
    for k, _ in pairs(t) do
        if type(k) ~= 'number' or k <= 0 or math.floor(k) ~= k then
            return false
        end
        if k > max then max = k end
        count = count + 1
    end
    return count == max
end

function json.encode(val, seen)
    seen = seen or {}
    local t = type(val)
    if val == nil then
        return 'null'
    elseif t == 'boolean' then
        return val and 'true' or 'false'
    elseif t == 'number' then
        if val ~= val or val == math.huge or val == -math.huge then
            return 'null'
        end
        return tostring(val)
    elseif t == 'string' then
        return escape_str(val)
    elseif t == 'table' then
        if seen[val] then return 'null' end
        seen[val] = true
        local parts = {}
        if is_array(val) then
            for i = 1, #val do
                parts[#parts + 1] = json.encode(val[i], seen)
            end
            seen[val] = nil
            return '[' .. table.concat(parts, ',') .. ']'
        else
            for k, v in pairs(val) do
                if type(k) == 'string' or type(k) == 'number' then
                    local vt = type(v)
                    if vt ~= 'function' and vt ~= 'userdata' and vt ~= 'thread' then
                        parts[#parts + 1] = escape_str(tostring(k)) .. ':' .. json.encode(v, seen)
                    end
                end
            end
            seen[val] = nil
            return '{' .. table.concat(parts, ',') .. '}'
        end
    else
        return 'null'
    end
end

local function skip_ws(s, pos)
    return s:match('^%s*()', pos)
end

local decode_val

local function decode_str(s, pos)
    pos = pos + 1
    local out = {}
    while pos <= #s do
        local c = s:sub(pos, pos)
        if c == '"' then
            return table.concat(out), pos + 1
        elseif c == '\\' then
            local nxt = s:sub(pos + 1, pos + 1)
            local map = { ['"'] = '"', ['\\'] = '\\', ['/'] = '/', b = '\b', f = '\f', n = '\n', r = '\r', t = '\t' }
            if map[nxt] then
                out[#out + 1] = map[nxt]
                pos = pos + 2
            elseif nxt == 'u' then
                local hex = s:sub(pos + 2, pos + 5)
                local code = tonumber(hex, 16) or 32
                out[#out + 1] = string.char(code < 128 and code or 63)
                pos = pos + 6
            else
                out[#out + 1] = nxt
                pos = pos + 2
            end
        else
            out[#out + 1] = c
            pos = pos + 1
        end
    end
    error('Unterminated JSON string')
end

local function decode_arr(s, pos)
    pos = skip_ws(s, pos + 1)
    local arr = {}
    if s:sub(pos, pos) == ']' then return arr, pos + 1 end
    while pos <= #s do
        local v
        v, pos = decode_val(s, pos)
        arr[#arr + 1] = v
        pos = skip_ws(s, pos)
        local c = s:sub(pos, pos)
        if c == ']' then return arr, pos + 1 end
        if c ~= ',' then error('Expected , or ] in JSON array at ' .. pos) end
        pos = skip_ws(s, pos + 1)
    end
    error('Unterminated JSON array')
end

local function decode_obj(s, pos)
    pos = skip_ws(s, pos + 1)
    local obj = {}
    if s:sub(pos, pos) == '}' then return obj, pos + 1 end
    while pos <= #s do
        if s:sub(pos, pos) ~= '"' then error('Expected string key in JSON object at ' .. pos) end
        local k
        k, pos = decode_str(s, pos)
        pos = skip_ws(s, pos)
        if s:sub(pos, pos) ~= ':' then error('Expected : in JSON object at ' .. pos) end
        pos = skip_ws(s, pos + 1)
        local v
        v, pos = decode_val(s, pos)
        obj[k] = v
        pos = skip_ws(s, pos)
        local c = s:sub(pos, pos)
        if c == '}' then return obj, pos + 1 end
        if c ~= ',' then error('Expected , or } in JSON object at ' .. pos) end
        pos = skip_ws(s, pos + 1)
    end
    error('Unterminated JSON object')
end

decode_val = function(s, pos)
    pos = skip_ws(s, pos)
    local c = s:sub(pos, pos)
    if c == '"' then
        return decode_str(s, pos)
    elseif c == '{' then
        return decode_obj(s, pos)
    elseif c == '[' then
        return decode_arr(s, pos)
    elseif s:sub(pos, pos + 3) == 'true' then
        return true, pos + 4
    elseif s:sub(pos, pos + 4) == 'false' then
        return false, pos + 5
    elseif s:sub(pos, pos + 3) == 'null' then
        return nil, pos + 4
    else
        local num_str, next_pos = s:match('^(-?%d+%.?%d*[eE]?[+-]?%d*)()', pos)
        if num_str and #num_str > 0 then
            return tonumber(num_str), next_pos
        end
        error('Invalid JSON token at ' .. pos)
    end
end

function json.decode(s)
    local v, _ = decode_val(s, 1)
    return v
end

-- ─── CLI Args & Persistent State Store ───────────────────────────────────────

local mode = arg[1]
local script_path = arg[2]
local event_or_state_arg = arg[3]
local state_arg = arg[4]

if not mode or not script_path then
    io.stdout:write(json.encode({ ok = false, error = 'Usage: runner.lua <inspect|hook> <script_path> [event_json] [state_json]' }))
    os.exit(1)
end

-- Read payloads from stdin when invoked with --stdin to bypass Windows ANSI argv limits.
if event_or_state_arg == '--stdin' then
    local stdin_raw = io.read('*a') or ''
    local nl = stdin_raw:find('\n', 1, true)
    if mode == 'inspect' then
        event_or_state_arg = stdin_raw
        state_arg = nil
    elseif nl then
        event_or_state_arg = stdin_raw:sub(1, nl - 1)
        state_arg = stdin_raw:sub(nl + 1)
    else
        event_or_state_arg = stdin_raw
        state_arg = '{}'
    end
end

local user_state = {}
local state_patch = {}
local state_dirty = false

local initial_state_raw = (mode == 'inspect') and event_or_state_arg or state_arg
if initial_state_raw and #initial_state_raw > 0 then
    local ok_st, decoded = pcall(json.decode, initial_state_raw)
    if ok_st and type(decoded) == 'table' then
        user_state = decoded
    end
end

-- ─── Sandboxed TuneDeck SDK ──────────────────────────────────────────────────

local queued_actions = {}

local tunedeck_api = {
    -- Hardware-safe commands (validated & rate-limited on Python side)
    set_noise_mode = function(noise_mode)
        queued_actions[#queued_actions + 1] = { type = 'set_noise_mode', mode = tostring(noise_mode) }
    end,
    set_eq_preset = function(preset)
        queued_actions[#queued_actions + 1] = { type = 'set_eq_preset', preset = tostring(preset) }
    end,
    set_eq_bands = function(bands)
        if type(bands) == 'table' then
            local clean = {}
            for i = 1, #bands do
                clean[i] = tonumber(bands[i]) or 0
            end
            queued_actions[#queued_actions + 1] = { type = 'set_eq_bands', bands = clean }
        end
    end,
    -- OS-level safe actions & UI feedback
    set_system_volume = function(percent)
        queued_actions[#queued_actions + 1] = { type = 'set_system_volume', percent = tonumber(percent) or 50 }
    end,
    notify = function(title, body)
        queued_actions[#queued_actions + 1] = { type = 'notify', title = tostring(title or 'TuneDeck'), body = tostring(body or '') }
    end,
    toast = function(title, body)
        queued_actions[#queued_actions + 1] = { type = 'toast', title = tostring(title or ''), body = tostring(body or '') }
    end,
    hypr_dispatch = function(cmd)
        queued_actions[#queued_actions + 1] = { type = 'hypr_dispatch', cmd = tostring(cmd or '') }
    end,
    log = function(msg)
        queued_actions[#queued_actions + 1] = { type = 'log', message = tostring(msg or '') }
    end,
    show_sidebar = function()
        queued_actions[#queued_actions + 1] = { type = 'show_sidebar' }
    end,
    hide_sidebar = function()
        queued_actions[#queued_actions + 1] = { type = 'hide_sidebar' }
    end,
    set_badge = function(text)
        queued_actions[#queued_actions + 1] = { type = 'set_badge', text = tostring(text or '') }
    end,
    set_tray_accent = function(hex)
        queued_actions[#queued_actions + 1] = { type = 'set_tray_accent', color = tostring(hex or '') }
    end,
    -- Persistent sandboxed state (stored by Python in ~/.local/state/tunedeck/lua-state.json)
    get_state = function(key, default)
        if key == nil then return default end
        local k = tostring(key)
        if k == '_ui' then return default end
        local v = user_state[k]
        if v == nil then return default end
        return v
    end,
    set_state = function(key, val)
        if key == nil then return end
        local k = tostring(key)
        if k == '_ui' then return end
        user_state[k] = val
        state_patch[k] = val
        state_dirty = true
    end,
}

-- Sandboxed require(): allows local helper modules only under <script_dir>/lua/*.lua
local script_dir = script_path:match('^(.+)[/\\][^/\\]+$') or '.'
local loaded_modules = {}
local safe_env

local function safe_require(modname)
    if type(modname) ~= 'string' or modname:match('%.%.') or modname:match('[/\\]') then
        error('Invalid module name in sandboxed require: ' .. tostring(modname))
    end
    local clean = modname:gsub('[^%w_%-%.]', '')
    if clean == '' then
        error('Empty module name')
    end
    if loaded_modules[clean] ~= nil then
        return loaded_modules[clean]
    end
    local rel = clean:gsub('%.', '/')
    local mod_path = script_dir .. '/lua/' .. rel .. '.lua'
    local f = io.open(mod_path, 'r')
    if not f then
        error('Module not found in ' .. script_dir .. '/lua/: ' .. clean)
    end
    local src = f:read('*a')
    f:close()
    -- Strip UTF-8 BOM if present (e.g. files written by Windows PowerShell 5.1)
    src = src:gsub('^\239\187\191', '')
    local chunk, load_err
    if setfenv then
        chunk, load_err = loadstring(src, '@' .. mod_path)
        if chunk then setfenv(chunk, safe_env) end
    else
        chunk, load_err = load(src, '@' .. mod_path, 't', safe_env)
    end
    if not chunk then
        error('Syntax error in module ' .. clean .. ': ' .. tostring(load_err))
    end
    local res = chunk()
    loaded_modules[clean] = res ~= nil and res or true
    return loaded_modules[clean]
end

-- Build restricted environment (blocks os.execute, io.popen, package.loadlib, debug)
safe_env = {
    pairs = pairs,
    ipairs = ipairs,
    next = next,
    tonumber = tonumber,
    tostring = tostring,
    type = type,
    select = select,
    unpack = unpack or table.unpack,
    pcall = pcall,
    xpcall = xpcall,
    error = error,
    assert = assert,
    require = safe_require,
    math = math,
    string = string,
    table = table,
    os = {
        time = os.time,
        date = os.date,
        clock = os.clock,
        difftime = os.difftime,
        getenv = os.getenv,
    },
    tunedeck = tunedeck_api,
}
safe_env._G = safe_env

local function load_sandboxed(filepath)
    local f, err = io.open(filepath, 'r')
    if not f then
        return nil, 'Cannot open script: ' .. tostring(err)
    end
    local src = f:read('*a')
    f:close()
    -- Strip UTF-8 BOM if present (e.g. files written by Windows PowerShell 5.1)
    src = src:gsub('^\239\187\191', '')

    local chunk, load_err
    if setfenv then
        chunk, load_err = loadstring(src, '@' .. filepath)
        if chunk then setfenv(chunk, safe_env) end
    else
        chunk, load_err = load(src, '@' .. filepath, 't', safe_env)
    end
    if not chunk then
        return nil, 'Syntax error: ' .. tostring(load_err)
    end

    local ok, res = pcall(chunk)
    if not ok then
        return nil, 'Runtime error: ' .. tostring(res)
    end
    if type(res) ~= 'table' then
        res = {}
    end
    return res, nil
end

-- ─── Execution ───────────────────────────────────────────────────────────────

local cfg, err = load_sandboxed(script_path)
if not cfg then
    io.stdout:write(json.encode({ ok = false, error = err }))
    os.exit(0)
end

if mode == 'inspect' then
    local hooks_present = {}
    if type(cfg.hooks) == 'table' then
        for k, v in pairs(cfg.hooks) do
            if type(v) == 'function' then
                hooks_present[#hooks_present + 1] = k
            end
        end
    end

    local actions_meta = {}
    if type(cfg.actions) == 'table' then
        for i, act in ipairs(cfg.actions) do
            if type(act) == 'table' then
                actions_meta[#actions_meta + 1] = {
                    id = act.id or ('action_' .. i),
                    label = act.label or act.id or ('Action ' .. i),
                    subtitle = act.subtitle or '',
                    icon = act.icon or '',
                    description = act.description or '',
                    kind = act.type or 'button',
                    default = act.default,
                    min = act.min or 0,
                    max = act.max or 100,
                    unit = act.unit or '',
                    hidden = act.hidden == true,
                }
            end
        end
    end

    io.stdout:write(json.encode({
        ok = true,
        sidebar = cfg.sidebar or {},
        theme = cfg.theme or {},
        headsets = cfg.headsets or {},
        presets = cfg.presets or {},
        actions = actions_meta,
        hooks = hooks_present,
    }))
elseif mode == 'hook' then
    local event_raw = event_or_state_arg or '{}'
    local ok_dec, event = pcall(json.decode, event_raw)
    if not ok_dec or type(event) ~= 'table' then
        io.stdout:write(json.encode({ ok = false, error = 'Invalid event JSON' }))
        os.exit(0)
    end

    local hook_name = event.hook
    local payload = event.data or {}
    local hook_fn = nil

    if type(cfg.hooks) == 'table' and type(cfg.hooks[hook_name]) == 'function' then
        hook_fn = cfg.hooks[hook_name]
    end

    if hook_name == 'on_action' and type(cfg.actions) == 'table' then
        for _, act in ipairs(cfg.actions) do
            if type(act) == 'table' and act.id == payload.action_id then
                local fn = act.on_click or act.on_toggle or act.on_change
                if type(fn) == 'function' then
                    local ok_act, act_err
                    if payload.value ~= nil then
                        ok_act, act_err = pcall(fn, payload.value, payload.device or {}, tunedeck_api)
                    else
                        ok_act, act_err = pcall(fn, payload.device or {}, tunedeck_api)
                    end
                    if not ok_act then
                        io.stdout:write(json.encode({ ok = false, error = tostring(act_err), actions = queued_actions }))
                        os.exit(0)
                    end
                end
            end
        end
    end

    if hook_fn then
        local ok_call, call_err = pcall(hook_fn, payload, tunedeck_api)
        if not ok_call then
            io.stdout:write(json.encode({ ok = false, error = tostring(call_err), actions = queued_actions }))
            os.exit(0)
        end
    end

    local out = {
        ok = true,
        actions = queued_actions,
    }
    if state_dirty then
        out.state_patch = state_patch
    end
    io.stdout:write(json.encode(out))
else
    io.stdout:write(json.encode({ ok = false, error = 'Unknown mode: ' .. tostring(mode) }))
end
