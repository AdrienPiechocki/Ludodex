// LudodexLogger template for Unity games running BepInEx 5 (Mono).
// Writes BepInEx/ludodex.log. Build with the .csproj next to this file, drop the DLL into BepInEx/plugins.
//
// Log an event from anywhere:   Plugin.Log("BOSS DEFEATED", "name=Dragon");
// Hook game methods with Harmony (see the commented example) so the game's own code reports its events.
using System;
using System.IO;
using BepInEx;
using HarmonyLib;

namespace LudodexLogger
{
    [BepInPlugin("ludodex.logger.template", "LudodexLogger", "1.0.0")]
    public class Plugin : BaseUnityPlugin
    {
        static readonly object Lock = new object();
        static string LogPath;

        void Awake()
        {
            LogPath = Path.Combine(Paths.BepInExRootPath, "ludodex.log");
            Log("SESSION START", "logger=1.0.0");
            new Harmony("ludodex.logger.template").PatchAll();
        }

        // "[2026-03-04 21:05:09] KEY | a=1 | b=two"
        public static string Format(DateTime now, string key, params string[] details)
        {
            var line = $"[{now:yyyy-MM-dd HH:mm:ss}] {key}";
            foreach (var d in details) line += " | " + d;
            return line;
        }

        public static void Log(string key, params string[] details)
        {
            lock (Lock)
            {
                try { File.AppendAllText(LogPath, Format(DateTime.Now, key, details) + "\n"); }
                catch (IOException) { /* log busy: skipping a line beats breaking the game */ }
            }
        }
    }

    // Example: report when the game's own method runs. Replace Boss/Die with a real class and method.
    // [HarmonyPatch(typeof(Boss), "Die")]
    // static class BossDie { static void Postfix(Boss __instance) => Plugin.Log("BOSS DEFEATED", "name=" + __instance.name); }
}
