# Inscryption — speedrun logger

Auto-splitter for **Kaycee's Mod**. The mod writes `BepInEx/ludodex-speedrun.log`.

> Untested in play: it compiles against the GOG Linux build, nothing more.

## Install (Linux native build)
1. Unzip **BepInEx 5, linux x64** (https://github.com/BepInEx/BepInEx/releases) into the folder
   holding `Inscryption.x86_64`.
2. In `run_bepinex.sh`, set `executable_name="Inscryption.x86_64"`, then `chmod +x run_bepinex.sh`.
3. Start the game through `./run_bepinex.sh` (in Ludodex: the game's launch command).
4. Unzip `LudodexSpeedrun-Inscryption.zip` into the same folder.

## Build from source
`dotnet build -c Release src -p:GameDir=<game folder>`
