# LudodexLogger template for Godot 4.
#
# Register it as an autoload (Project Settings → Autoload, name "LudodexLog") or, for a game you do not
# build, through an override.cfg next to the executable:
#   [autoload]
#   LudodexLog="*user://ludodex_logger.gd"
#
# Then, anywhere:   LudodexLog.event("BOSS DEFEATED", {"name": "Dragon"})
extends Node

const LOG_PATH := "user://ludodex.log"
const VERSION := "1.0"

var _log: FileAccess

func _ready() -> void:
	process_mode = Node.PROCESS_MODE_ALWAYS
	# READ_WRITE keeps the previous content; seek_end() then appends
	_log = FileAccess.open(LOG_PATH, FileAccess.READ_WRITE) if FileAccess.file_exists(LOG_PATH) \
			else FileAccess.open(LOG_PATH, FileAccess.WRITE)
	if _log:
		_log.seek_end()
	event("SESSION START", {"logger": VERSION})

# One line: "[2026-03-04 21:05:09] KEY | a=1 | b=two"
func format_line(key: String, details: Dictionary = {}) -> String:
	var line := "[%s] %s" % [Time.get_datetime_string_from_system(false, true), key]
	for k in details:
		line += " | %s=%s" % [k, str(details[k])]
	return line

func event(key: String, details: Dictionary = {}) -> void:
	if _log == null:
		return
	_log.store_line(format_line(key, details))
	_log.flush()   # the auto-splitter reads the file while the game runs

# LUDODEX-EVENTS
