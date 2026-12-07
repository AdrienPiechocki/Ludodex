// LudodexLogger for Papers, Please (Unity IL2CPP, BepInEx 6)
// Writes BepInEx/ludodex.log, read by Ludodex to track achievements:
//   SESSION START | logger=1.0.0
//   ALL ACH_A,ACH_B,...        every achievement id the game knows (once per launch)
//   HAS ACH_X                  achievements already earned (once per launch, after the stats load)
//   ACHIEVEMENT ACH_X          awarded right now
//   STATS {...}                the game's all-time stats (once per launch)
using System;
using System.IO;
using System.Collections.Generic;
using BepInEx;
using BepInEx.Unity.IL2CPP;
using HarmonyLib;

namespace LudodexLogger
{
    [BepInPlugin("ludodex.logger.papersplease", "LudodexLogger", "1.0.0")]
    public class Plugin : BasePlugin
    {
        static readonly object Lock = new object();
        static string LogPath;
        static bool Snapshot;
        static readonly HashSet<string> Seen = new HashSet<string>();

        public override void Load()
        {
            LogPath = Path.Combine(Paths.BepInExRootPath, "ludodex.log");
            Write("SESSION START | logger=1.0.0");
            new Harmony("ludodex.logger.papersplease").PatchAll(typeof(Plugin));
        }

        internal static void Write(string line)
        {
            lock (Lock)
            {
                try { File.AppendAllText(LogPath, $"[{DateTime.Now:yyyy-MM-dd HH:mm:ss}] {line}\n"); }
                catch (Exception) { }
            }
        }

        [HarmonyPostfix, HarmonyPatch(typeof(play.AlltimeStats), nameof(play.AlltimeStats.awardAchievement))]
        static void OnAward(string __0)
        {
            if (!string.IsNullOrEmpty(__0) && Seen.Add(__0))
                Write("ACHIEVEMENT " + __0);
        }

        // first frame after the stats are loaded: dump what is already there
        [HarmonyPostfix, HarmonyPatch(typeof(play.AlltimeStats), nameof(play.AlltimeStats.update))]
        static void OnUpdate(play.AlltimeStats __instance)
        {
            if (Snapshot) return;
            Snapshot = true;
            try
            {
                var all = play.AlltimeStats.kAllAchievementIds;
                if (all != null)
                {
                    Write("ALL " + all.join(","));
                    var social = __instance.platformSocial;
                    for (int i = 0; i < all.length; i++)
                    {
                        string id = all.__get(i)?.ToString();
                        if (string.IsNullOrEmpty(id) || social == null) continue;
                        if (social.getAchievementAwarded(id))
                        {
                            Seen.Add(id);
                            Write("HAS " + id);
                        }
                    }
                }
                var hash = __instance.hash;
                if (hash != null) Write("STATS " + hash.toString());
            }
            catch (Exception e) { Write("ERROR snapshot: " + e.Message); }
        }
    }
}
