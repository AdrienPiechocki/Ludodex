-- main.lua — LudodexLogger template for Unreal Engine games, as a UE4SS Lua mod.
--
-- Install: <game>/<Project>/Binaries/Win64/ue4ss/Mods/LudodexLogger/Scripts/main.lua (+ enabled.txt), see README.
-- The log is ludodex.log in the process's working directory, which for UE4SS is Binaries/Win64.
--
-- Lessons from the Pseudoregalia and Voices of the Void loggers:
--   * ASCII only, one line per event, LF endings, a timestamp first.
--   * Emit TRANSITIONS (a new value), never a snapshot of the state every tick.
--   * Wrap every hook and every tick in pcall: an error in a callback must not kill the game or the loop.
--   * FindFirstOf() does not return nil when nothing matches in UE4SS 3.0.1: test :IsValid() on the result.
--   * Hooks run on the game thread; LoopAsync runs on another: use ExecuteInGameThread for object access.
--   * Keep FindAllOf / ForEachUObject calls rare (every few seconds at most): they have crashed games.
--   * Under Proton add the launch option WINEDLLOVERRIDES="dwmapi=n,b" or UE4SS never loads.
local VERSION = "1.0"
local LOG_PATH = "ludodex.log"
local Ludodex = {}

-- "[2026-03-04 21:05:09] KEY | a=1 | b=two"
local function clean(v)
  return (tostring(v):gsub("[%c|]", " "):gsub("[^\32-\126]", "?"))     -- no pipe, no control, ASCII only
end

function Ludodex.event(key, ...)
  local line = "[" .. os.date("%Y-%m-%d %H:%M:%S") .. "] " .. key
  for _, d in ipairs({ ... }) do line = line .. " | " .. clean(d) end
  local ok, f = pcall(io.open, LOG_PATH, "a")
  if ok and f then
    f:write(line .. "\n")
    f:close()                      -- closing flushes: the auto-splitter reads the file while the game runs
  end
end

-- Hook a Blueprint or native function by its path, e.g.
--   Ludodex.hook("/Game/Blueprints/BP_Boss.BP_Boss_C:OnDeath", function(self) Ludodex.boss_defeated("boss") end)
-- Returns true when the hook was registered. Failures are logged as "HOOK KO", never raised.
Ludodex.hooked, Ludodex.missing = 0, {}
function Ludodex.hook(path, callback)
  if type(RegisterHook) ~= "function" then return false end        -- running outside UE4SS (tests)
  local ok, err = pcall(RegisterHook, path, function(self, ...)
    local ok2, err2 = pcall(callback, self, ...)
    if not ok2 then Ludodex.event("HOOK ERROR", path, err2) end
  end)
  if ok then
    Ludodex.hooked = Ludodex.hooked + 1
  else
    Ludodex.missing[#Ludodex.missing + 1] = path
    Ludodex.event("HOOK KO", path, err)
  end
  return ok
end

-- Run `fn` every `ms` milliseconds (never faster than 250: speedrun splits are then within a quarter second).
function Ludodex.poll(ms, fn)
  if type(LoopAsync) ~= "function" then return end
  LoopAsync(math.max(ms, 250), function()
    local ok, err = pcall(fn)
    if not ok then Ludodex.event("POLL ERROR", err) end
    return false                    -- false: keep looping
  end)
end

-- Read a property that may come back as a UE4SS wrapper (`:get()`) or a plain value.
function Ludodex.get(obj, name)
  local ok, v = pcall(function() return obj[name] end)
  if not ok or v == nil then return nil end
  if type(v) == "userdata" and v.get then
    local ok2, inner = pcall(v.get, v)
    if ok2 then return inner end
  end
  return v
end

Ludodex.event("SESSION START", "logger=" .. VERSION)

-- LUDODEX-EVENTS

-- Hook the events where they happen in the game. Find the paths with the UE4SS object dump (Live View, or
-- "Dump all objects" in the GUI console) and test each one in game before trusting it:
--   Ludodex.hook("/Game/Path/BP_Thing.BP_Thing_C:SomeFunction", function(self) Ludodex.some_event() end)

Ludodex.event("LUDODEX LOGGER READY", "version=" .. VERSION, "hooked=" .. Ludodex.hooked,
              "missing=" .. (#Ludodex.missing > 0 and table.concat(Ludodex.missing, ",") or "none"))
