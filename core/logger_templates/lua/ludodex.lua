-- ludodex.lua — LudodexLog template for Lua (LÖVE, or any Lua with the io library).
--   local ludodex = require("ludodex")
--   ludodex.event("BOSS DEFEATED", "name=Dragon")
-- The log is ludodex.log in the current directory. In LÖVE the file lives in the save directory
-- (love.filesystem.getSaveDirectory()); love.filesystem.append is used when it exists.
local M = { path = "ludodex.log", version = "1.0" }

-- "[2026-03-04 21:05:09] KEY | a=1 | b=two"
function M.format(key, ...)
  local line = "[" .. os.date("%Y-%m-%d %H:%M:%S") .. "] " .. key
  for _, d in ipairs({ ... }) do line = line .. " | " .. tostring(d) end
  return line
end

function M.event(key, ...)
  local line = M.format(key, ...) .. "\n"
  if love and love.filesystem and love.filesystem.append then
    love.filesystem.append(M.path, line)
    return
  end
  local f = io.open(M.path, "a")
  if f then
    f:write(line)
    f:close()                      -- closing flushes: the auto-splitter reads while the game runs
  end
end

M.event("SESSION START", "logger=" .. M.version)

-- LUDODEX-EVENTS

return M
