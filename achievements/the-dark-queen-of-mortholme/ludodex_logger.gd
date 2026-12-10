# LudodexLogger for The Dark Queen of Mortholme (Godot 4.2) — writes user://ludodex.log
#
# Loaded as an autoload through an override.cfg placed next to the game executable:
#   [autoload]
#   LudodexLogger="*user://ludodex_logger.gd"
# The game itself is not modified. Delete override.cfg to remove the logger.
extends Node

const LOG_PATH := "user://ludodex.log"
const VERSION := "1.0.1"

var _log: FileAccess
var _since := 0.0
var _deaths := -1
var _transformed := false
var _afk := false
var _broke := false
var _gone := false
var _pacifist := false
var _credits := false
var _in_game := false   # the credits are an ending only when they follow the game, not the title screen

func _ready() -> void:
	process_mode = Node.PROCESS_MODE_ALWAYS
	if FileAccess.file_exists(LOG_PATH):
		_log = FileAccess.open(LOG_PATH, FileAccess.READ_WRITE)
		if _log:
			_log.seek_end()
	else:
		_log = FileAccess.open(LOG_PATH, FileAccess.WRITE)
	_write("SESSION START | logger=" + VERSION)
	var dm := get_node_or_null("/root/DialogueManager")
	if dm:
		dm.passed_title.connect(_on_title)
		dm.got_dialogue.connect(_on_line)

func _write(msg: String) -> void:
	if _log == null:
		return
	_log.store_line("[%s] %s" % [Time.get_datetime_string_from_system(false, true), msg])
	_log.flush()

func _clean(text: String) -> String:
	var rx := RegEx.new()
	rx.compile("\\[[^\\]]*\\]")
	return rx.sub(text, "", true).strip_edges()

func _on_title(title) -> void:
	_write("TITLE " + str(title))

func _on_line(line) -> void:
	if line == null:
		return
	# translation_key = the English source line, whatever language the game runs in
	var key := str(line.get("translation_key")) if line.get("translation_key") else ""
	var text := _clean(key if key != "" else str(line.text))
	if text != "" and text != "..." and text != "......":
		_write("LINE " + str(line.character) + ": " + text)

func _process(delta: float) -> void:
	_since += delta
	if _since < 0.25:
		return
	_since = 0.0
	var ev := get_node_or_null("/root/Event")
	if ev == null:
		return
	var d = ev.get("hero_death")
	if typeof(d) == TYPE_INT:
		if _deaths >= 0 and d > _deaths:
			_write("HERO DEATH %d | by=%s" % [d, str(ev.get("last_hit_by"))])
		elif _deaths > 0 and d == 0:
			_write("NEW GAME")
		_deaths = d
	var q = ev.get("queen")
	if q != null and is_instance_valid(q):
		var t := bool(q.get("transformed"))
		if t and not _transformed:
			_write("QUEEN TRANSFORMED | deaths=%d" % _deaths)
		_transformed = t
		var a := bool(q.get("afk_die"))
		if a and not _afk:
			_write("QUEEN STANDS STILL | deaths=%d" % _deaths)
		_afk = a
	_flag(ev, "broke_game", "_broke", "HERO BROKEN")
	_flag(ev, "hero_is_gone", "_gone", "HERO GONE")
	_flag(ev, "pacifist", "_pacifist", "PACIFIST")
	var c := false
	for n in get_tree().root.get_children():
		if n.scene_file_path == "res://Scenes/credits.tscn":
			c = true
		elif n.scene_file_path == "res://Scenes/titlescreen.tscn":
			_in_game = false
		elif n.scene_file_path == "res://main.tscn":
			_in_game = true
	if c and not _credits and _in_game:
		_write("CREDITS | deaths=%d | afk=%s | broke=%s" % [_deaths, _afk, _broke])
		_in_game = false
	_credits = c

func _flag(ev: Node, prop: String, mine: String, msg: String) -> void:
	var v := bool(ev.get(prop))
	if v and not bool(get(mine)):
		_write("%s | deaths=%d" % [msg, _deaths])
	set(mine, v)
