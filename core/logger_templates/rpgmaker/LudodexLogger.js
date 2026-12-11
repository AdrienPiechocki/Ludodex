//=============================================================================
// LudodexLogger.js — template for RPG Maker MV / MZ
//=============================================================================
/*:
 * @plugindesc Writes ludodex.log (switches, variables, common events) for Ludodex.
 * @author Ludodex
 *
 * @param logFile
 * @text Log file
 * @desc Relative to the game folder (the one with index.html), or absolute.
 * @default ludodex.log
 *
 * @param switchIds
 * @text Logged switches
 * @desc Ids or ranges, e.g. 1-50,120. Empty = all.
 * @default
 *
 * @param variableIds
 * @text Logged variables
 * @desc Ids or ranges, e.g. 10,25-30. Empty = none.
 * @default
 */
(() => {
  "use strict";
  const fs = require("fs");
  const path = require("path");
  const params = PluginManager.parameters("LudodexLogger");
  const file = path.resolve(path.dirname(process.mainModule ? process.mainModule.filename : "."), params.logFile || "ludodex.log");

  function ids(text) {
    const set = new Set();
    for (const part of String(text || "").split(",")) {
      const m = part.trim().match(/^(\d+)(?:-(\d+))?$/);
      if (m) for (let i = +m[1]; i <= +(m[2] || m[1]); i++) set.add(i);
    }
    return set;
  }
  const switches = ids(params.switchIds), variables = ids(params.variableIds);
  const pad = n => String(n).padStart(2, "0");

  // "[2026-03-04 21:05:09] KEY | a=1 | b=two"
  function format(key, ...details) {
    const d = new Date();
    const stamp = `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
    return `[${stamp}] ${[key, ...details].join(" | ")}`;
  }
  function event(key, ...details) {
    try { fs.appendFileSync(file, format(key, ...details) + "\n"); } catch (e) { /* never crash the game */ }
  }
  window.LudodexLog = { event, format };
  event("SESSION START", "logger=1.0");

  // LUDODEX-EVENTS

  const setSwitch = Game_Switches.prototype.setValue;
  Game_Switches.prototype.setValue = function (id, value) {
    const was = this.value(id);
    setSwitch.call(this, id, value);
    if (was !== !!value && (!switches.size || switches.has(id))) {
      event("SWITCH", `id=${id}`, `name=${($dataSystem.switches[id] || "").trim()}`, `value=${value ? "ON" : "OFF"}`);
    }
  };
  const setVariable = Game_Variables.prototype.setValue;
  Game_Variables.prototype.setValue = function (id, value) {
    const was = this.value(id);
    setVariable.call(this, id, value);
    if (was !== this.value(id) && variables.has(id)) {
      event("VARIABLE", `id=${id}`, `name=${($dataSystem.variables[id] || "").trim()}`, `value=${this.value(id)}`);
    }
  };
  const newGame = DataManager.setupNewGame;
  DataManager.setupNewGame = function () { newGame.call(this); event("NEW GAME"); };
})();
