# Battle for Wesnoth — no mod required

> ⚠️ **Untested.** Written for Wesnoth 1.18.8 (Steam) from its campaign data;
> never checked against a real `preferences` file.

Wesnoth records every campaign you finish, with the difficulty, in its
preferences file. Ludodex reads that file directly (`snapshot: true`: the file
is rewritten whole, so it is re-read from the start each time).

```
python3 picker.py repo install wesnoth --game "Battle for Wesnoth" --log ~/.config/wesnoth/preferences
```

If the file is elsewhere, Wesnoth's own `--userconfig-path` option prints the
folder that holds it.

Expected content (attributes are written in alphabetical order):

```
[completed_campaigns]
	[campaign]
		difficulty_levels="EASY,HARD"
		name="Heir_To_The_Throne"
	[/campaign]
[/completed_campaigns]
```

Campaign IDs are the `id=` of each `data/campaigns/*/_main.cfg` (e.g. `LOW`,
`eastern_invasion`, `SecretsoftheAncients`). If a campaign does not unlock,
check how its `name=` line is spelled in your preferences file.

Wesnoth 1.18 also has its own in-game achievements (Liberty, Eastern Invasion,
Descent into Darkness…); this pack does not mirror them.
