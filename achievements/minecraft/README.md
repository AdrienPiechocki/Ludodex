# Minecraft

The YAML reads the advancements announced in chat, which Minecraft copies to `logs/latest.log`.
The vanilla advancements need nothing else.

## Ludodex Advancements datapack (Java 26.3)

`LudodexAdvancements.zip` adds 65 advancements in a **Ludodex** tab: mining, travel (including
Happy Ghast and nautilus rides), combat, life, collection and exploration. Most of them read the
world's statistics, so what you already did in that world counts as soon as the pack is added.

1. Copy `LudodexAdvancements.zip` (do not unzip it) into the world's `datapacks/` folder, e.g.
   `~/.local/share/PrismLauncher/instances/<instance>/minecraft/saves/<world>/datapacks/`.
   For a new world: *Create New World → More → Data Packs* and drag the zip in.
2. Load the world (or type `/reload` in a loaded one). `/datapack list` should show
   `file/LudodexAdvancements.zip`.

Chat must stay in English (`lang:en_us`): Ludodex matches the English chat lines.

The pack is generated: edit `tools/minecraft_datapack.py`, then run
`python3 tools/minecraft_datapack.py --yaml` and paste the printed entries into the YAML.
