// Ludodex speedrun logger for Inscryption, Kaycee's Mod (Unity Mono, BepInEx 5).
// Writes BepInEx/ludodex-speedrun.log:
//   SESSION START | logger=1.0.0
//   RUN NEW                       a new Kaycee's Mod run is created (resets the timer)
//   RUN START                     first move on the map of a run in its first region (starts the timer)
//   REGION | tier=N               region N is cleared (1, 2, 3)
//   RUN WON                       the final boss is beaten
using System;
using System.IO;
using BepInEx;
using DiskCardGame;
using HarmonyLib;

namespace LudodexSpeedrun
{
    [BepInPlugin("ludodex.speedrun.inscryption", "LudodexSpeedrun", "1.0.0")]
    public class Plugin : BaseUnityPlugin
    {
        static string LogPath;
        // set by a new run or by "Continue": the next move on the map may start the timer
        internal static bool Armed;

        void Awake()
        {
            LogPath = Path.Combine(Paths.BepInExRootPath, "ludodex-speedrun.log");
            Write("SESSION START | logger=1.0.0");
            var h = new Harmony("ludodex.speedrun.inscryption");
            // each class patched on its own: one missing method must not take the others down
            foreach (var t in new[] { typeof(NewRun), typeof(Continue), typeof(Move), typeof(Region), typeof(Won) })
            {
                try { h.PatchAll(t); }
                catch (Exception e) { Write("ERROR patch " + t.Name + ": " + e.Message); }
            }
        }

        internal static void Write(string line)
        {
            try { File.AppendAllText(LogPath, $"[{DateTime.Now:yyyy-MM-dd HH:mm:ss}] {line}\n"); }
            catch (Exception) { }
        }

        internal static bool Ascension
        {
            get
            {
                try { return SaveFile.IsAscension; }
                catch (Exception) { return false; }
            }
        }
    }

    [HarmonyPatch(typeof(AscensionSaveData), nameof(AscensionSaveData.NewRun))]
    static class NewRun
    {
        static void Postfix()
        {
            Plugin.Armed = true;
            Plugin.Write("RUN NEW");
        }
    }

    [HarmonyPatch(typeof(MenuController), nameof(MenuController.LoadGameFromMenu))]
    static class Continue
    {
        static void Prefix() => Plugin.Armed = true;
    }

    [HarmonyPatch(typeof(MapNodeManager), nameof(MapNodeManager.OnNodeSelected))]
    static class Move
    {
        static void Prefix()
        {
            if (!Plugin.Armed || !Plugin.Ascension) return;
            Plugin.Armed = false;
            try { if (RunState.Run.regionTier != 0) return; }
            catch (Exception e) { Plugin.Write("ERROR tier: " + e.Message); }
            Plugin.Write("RUN START");
        }
    }

    [HarmonyPatch(typeof(RunState), nameof(RunState.NextRegion))]
    static class Region
    {
        static void Postfix()
        {
            if (!Plugin.Ascension) return;
            try { Plugin.Write("REGION | tier=" + RunState.Run.regionTier); }
            catch (Exception e) { Plugin.Write("ERROR region: " + e.Message); }
        }
    }

    [HarmonyPatch(typeof(Part1BossOpponent), "EndAscensionRun")]
    static class Won
    {
        static void Prefix() => Plugin.Write("RUN WON");
    }
}
