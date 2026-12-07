# Papers, Please — LudodexLogger-PP

Logs the game's own achievements (13) to `BepInEx/ludodex.log`. Linux native (GOG) build;
the Windows build works the same way with the Windows BepInEx.

## Install
1. Unzip **BepInEx 6 bleeding edge, Unity.IL2CPP, linux-x64**
   (https://builds.bepinex.dev/projects/bepinex_be) into the folder holding `PapersPlease`
   and `GameAssembly.so`.
2. In `run_bepinex.sh`, set `executable_name="PapersPlease"`.
3. Start the game through BepInEx: in `launch.sh`, replace `./PapersPlease $@` with
   `./run_bepinex.sh ./PapersPlease "$@"` (Heroic/GOG start the game through `launch.sh`;
   verifying the game files in Heroic restores it).
4. Launch once (BepInEx prepares `BepInEx/interop`, ~15 s), quit, then unzip
   `LudodexLogger-PP.zip` into the same folder and launch again.

Achievements already earned show up at the first launch with the mod.

## Build from source
`dotnet build -c Release src -p:GameDir=<game folder>` (needs `BepInEx/interop`, from step 4).
