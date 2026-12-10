// LudodexLogger for Papers, Please (Unity IL2CPP, BepInEx 6)
// Writes BepInEx/ludodex.log, read by Ludodex to track achievements:
//   SESSION START | logger=2.0.0
//   ALL ACH_A,ACH_B,...        every achievement id the game knows (once per launch)
//   HAS ACH_X                  achievements already earned (once per launch, after the stats load)
//   ACHIEVEMENT ACH_X          awarded right now
//   STATS {...}                the game's all-time stats (once per launch)
// Story (2.0.0):
//   TRAVELER JORJI2 | day=5                    a scripted traveler steps into the booth
//   SAY JORJI2 | Old friend hello!             a line spoken in the booth (the game's English id)
//   STAMP passport | APPROVED | traveler=JORJI2 | day=5
//   DETAIN | traveler=… | day=…    CONFISCATE <paper> | …    GIVE <paper> | …
//   LEAVE <dir> | traveler=… | day=…           the traveler leaves the booth
//   CITATION <reason> | day=…    NIGHT EVENT <id> | day=…    ATTACK <result> | day=…
//   TIMEBOMB <result> | day=…    FRIENDLY GUARD KILLED | day=…
//   DAY END day=… | paid=… | unpaid=… | penalties=… | bribes=… | detains=… | attack=… | bomber=… | poisoning=… | tokens=… | events=…
//   FAMILY day=… | savings=… | alive=…/… | apartment=… | niece=… | family_passports=… | escape_passports=… | members=wife:ok,son:sick,…
//   ENDING <id>                                the end screen (e.g. ENDING escape)
// Speedrun (2.1.0), read by the Ludodex auto-splitter:
//   STORY START                                the intro of a new story is on screen
//   NEWS | day=…                               the morning newspaper: a day begins
//   NIGHT | day=…                              the budget screen: the day is over
using System;
using System.IO;
using System.Collections.Generic;
using BepInEx;
using BepInEx.Unity.IL2CPP;
using HarmonyLib;
using Il2CppInterop.Runtime.InteropTypes;

namespace LudodexLogger
{
    [BepInPlugin("ludodex.logger.papersplease", "LudodexLogger", "2.1.0")]
    public class Plugin : BasePlugin
    {
        static readonly object Lock = new object();
        static string LogPath;
        static bool Snapshot;
        static readonly HashSet<string> Seen = new HashSet<string>();
        static readonly HashSet<string> DaysLogged = new HashSet<string>();
        internal static string Traveler = "";
        internal static int DayId = -1;

        public override void Load()
        {
            LogPath = Path.Combine(Paths.BepInExRootPath, "ludodex.log");
            Write("SESSION START | logger=2.1.0");
            var h = new Harmony("ludodex.logger.papersplease");
            // each class patched on its own: one missing method must not take the others down
            foreach (var t in new[] { typeof(Plugin), typeof(DayPatches), typeof(BoothPatches), typeof(BorderPatches),
                                      typeof(NightPatches), typeof(EndPatches),
                                      typeof(IntroPatches), typeof(NewsPatches), typeof(NightScreenPatches),
                                      typeof(TitlePatches) })
            {
                try { h.PatchAll(t); }
                catch (Exception e) { Write("ERROR patch " + t.Name + ": " + e.Message); }
            }
        }

        internal static void Write(string line)
        {
            lock (Lock)
            {
                try { File.AppendAllText(LogPath, $"[{DateTime.Now:yyyy-MM-dd HH:mm:ss}] {line}\n"); }
                catch (Exception) { }
            }
        }

        // screens already logged: their update/draw runs every frame
        static readonly Dictionary<string, IntPtr> Screens = new Dictionary<string, IntPtr>();

        internal static bool NewScreen(string kind, Il2CppObjectBase screen)
        {
            if (screen == null) return false;
            if (Screens.TryGetValue(kind, out var last) && last == screen.Pointer) return false;
            Screens[kind] = screen.Pointer;
            return true;
        }

        // back on the title screen: the next screen may reuse the address of an old one
        internal static void ForgetScreens() => Screens.Clear();

        internal static string Clean(string s) =>
            string.IsNullOrEmpty(s) ? "" : s.Replace("\r", " ").Replace("\n", " ").Replace("|", "/").Trim();

        // Haxe enums: their tag ("SOLVED", "APPROVED"…)
        internal static string Tag(Il2CppObjectBase o)
        {
            if (o == null) return "NONE";
            try
            {
                var e = o.TryCast<haxe.lang.Enum>();
                if (e != null) return e.getTag();
            }
            catch (Exception) { }
            return Clean(o.ToString());
        }

        internal static string Join(global::Array a)
        {
            try { return a == null ? "" : Clean(a.join(",")); }
            catch (Exception) { return ""; }
        }

        internal static string Who => string.IsNullOrEmpty(Traveler) ? "-" : Traveler;
        internal static string DayTag => "day=" + DayId;

        internal static void SetDay(play.day.Day d)
        {
            try { if (d != null) DayId = d.id; } catch (Exception) { }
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

        internal static void DaySummary(play.day.Day day, play.day.Summary s)
        {
            if (s == null) return;
            try
            {
                int detains = 0;
                try { detains = day.numDetains; } catch (Exception) { }
                string line = $"DAY END day={s.id} | paid={s.numProcessedTravelersPaid} | unpaid={s.numProcessedTravelersUnpaid}" +
                              $" | penalties={s.numPenalties} | bribes={s.bribeMoney} | detains={detains} | attack={Tag(s.attackResult)}" +
                              $" | bomber={(s.hadBomber ? 1 : 0)} | poisoning={(s.hadPoisoning ? 1 : 0)}" +
                              $" | tokens={Join(s.tokenIds)} | events={Join(s.nightEventIds)}";
                if (DaysLogged.Add(line))
                    Write(line);
            }
            catch (Exception e) { Write("ERROR summary: " + e.Message); }
        }
    }

    static class DayPatches
    {
        [HarmonyPostfix, HarmonyPatch(typeof(play.day.Day), nameof(play.day.Day.getNextTravelerId))]
        static void NextTraveler(play.day.Day __instance, string __result)
        {
            Plugin.SetDay(__instance);
            Plugin.Traveler = Plugin.Clean(__result);
            if (!string.IsNullOrEmpty(Plugin.Traveler))
                Plugin.Write($"TRAVELER {Plugin.Traveler} | {Plugin.DayTag}");
        }

        [HarmonyPostfix, HarmonyPatch(typeof(play.day.Day), nameof(play.day.Day.addDetain))]
        static void Detain(play.day.Day __instance)
        {
            Plugin.SetDay(__instance);
            Plugin.Write($"DETAIN | traveler={Plugin.Who} | {Plugin.DayTag}");
        }

        [HarmonyPostfix, HarmonyPatch(typeof(play.day.Day), nameof(play.day.Day.killFriendlyGuard))]
        static void GuardKilled(play.day.Day __instance)
        {
            Plugin.SetDay(__instance);
            Plugin.Write($"FRIENDLY GUARD KILLED | {Plugin.DayTag}");
        }

        [HarmonyPostfix, HarmonyPatch(typeof(play.day.Day), nameof(play.day.Day.addCitation))]
        static void Citation(play.day.Day __instance, string __0)
        {
            Plugin.SetDay(__instance);
            Plugin.Write($"CITATION {Plugin.Clean(__0)} | traveler={Plugin.Who} | {Plugin.DayTag}");
        }

        [HarmonyPostfix, HarmonyPatch(typeof(play.day.Day), nameof(play.day.Day.addNightEvent))]
        static void NightEvent(play.day.Day __instance, string __0)
        {
            Plugin.SetDay(__instance);
            Plugin.Write($"NIGHT EVENT {Plugin.Clean(__0)} | {Plugin.DayTag}");
        }

        [HarmonyPostfix, HarmonyPatch(typeof(play.day.Day), nameof(play.day.Day.setAttackResultWithPriority))]
        static void Attack(play.day.Day __instance, play.day.AttackResult __0)
        {
            Plugin.SetDay(__instance);
            Plugin.Write($"ATTACK {Plugin.Tag(__0)} | {Plugin.DayTag}");
        }

        [HarmonyPostfix, HarmonyPatch(typeof(play.day.Day), nameof(play.day.Day.getSummary))]
        static void Summary(play.day.Day __instance, play.day.Summary __result)
        {
            Plugin.SetDay(__instance);
            Plugin.DaySummary(__instance, __result);
        }
    }

    static class BoothPatches
    {
        [HarmonyPrefix, HarmonyPatch(typeof(play.day.BoothEngine), nameof(play.day.BoothEngine.speak))]
        static void Speak(string __0)
        {
            if (!string.IsNullOrEmpty(Plugin.Traveler) && !string.IsNullOrEmpty(__0))
                Plugin.Write($"SAY {Plugin.Traveler} | {Plugin.Clean(__0)}");
        }

        [HarmonyPostfix, HarmonyPatch(typeof(play.day.BoothEngine), nameof(play.day.BoothEngine.stampPaper))]
        static void Stamp(string __0, data.StampApprovalKind __1)
        {
            Plugin.Write($"STAMP {Plugin.Clean(__0)} | {Plugin.Tag(__1)} | traveler={Plugin.Who} | {Plugin.DayTag}");
        }

        [HarmonyPostfix, HarmonyPatch(typeof(play.day.BoothEngine), nameof(play.day.BoothEngine.confiscatePaper))]
        static void Confiscate(string __0)
        {
            Plugin.Write($"CONFISCATE {Plugin.Clean(__0)} | traveler={Plugin.Who} | {Plugin.DayTag}");
        }

        [HarmonyPostfix, HarmonyPatch(typeof(play.day.BoothEngine), nameof(play.day.BoothEngine.givePaperToTraveler))]
        static void Give(string __0)
        {
            Plugin.Write($"GIVE {Plugin.Clean(__0)} | traveler={Plugin.Who} | {Plugin.DayTag}");
        }

        [HarmonyPostfix, HarmonyPatch(typeof(play.day.BoothEngine), nameof(play.day.BoothEngine.handleTimeBombCutWire))]
        static void TimeBomb(play.day.TimeBombWireResult __result)
        {
            string tag = Plugin.Tag(__result);
            if (tag != "NONE")
                Plugin.Write($"TIMEBOMB {tag} | {Plugin.DayTag}");
        }
    }

    static class BorderPatches
    {
        [HarmonyPostfix, HarmonyPatch(typeof(play.day.border.Border), nameof(play.day.border.Border.booth_onTravelerLeaves))]
        static void Leaves(string __0)
        {
            Plugin.Write($"LEAVE {Plugin.Clean(__0)} | traveler={Plugin.Who} | {Plugin.DayTag}");
            Plugin.Traveler = "";
        }

        [HarmonyPostfix, HarmonyPatch(typeof(play.day.border.Border), nameof(play.day.border.Border.booth_onDetaineeLeaves))]
        static void DetaineeLeaves()
        {
            Plugin.Write($"LEAVE detained | traveler={Plugin.Who} | {Plugin.DayTag}");
            Plugin.Traveler = "";
        }
    }

    static class NightPatches
    {
        static string Val(int v) => v.ToString();
        static string Val(bool v) => v ? "1" : "0";
        static string Val(data.FactAdaptorString v)
        {
            try { return v == null ? "?" : Plugin.Clean(v.get()); }
            catch (Exception) { return "?"; }
        }
        static string Val(data.FactAdaptorInt v)
        {
            try { return v == null ? "?" : v.get().ToString(); }
            catch (Exception) { return "?"; }
        }

        [HarmonyPostfix, HarmonyPatch(typeof(play.night.Family), nameof(play.night.Family.applyBudget))]
        static void Budget(play.night.Family __instance)
        {
            try
            {
                var f = __instance;
                var parts = new List<string>();
                int total = 0, alive = 0;
                var members = f.members;
                if (members != null)
                {
                    for (int i = 0; i < members.length; i++)
                    {
                        var m = members.__get(i)?.TryCast<play.night.FamilyMember>();
                        if (m == null) continue;
                        total++;
                        bool isAlive = m.get_isAlive();
                        string st = !isAlive ? "dead" : m.get_isVerySick() ? "verysick" : m.get_isSick() ? "sick" : "ok";
                        if (isAlive) alive++;
                        parts.Add($"{Plugin.Clean(m.id)}:{st}");
                    }
                }
                int day = -1;
                try { day = f.daySummary != null ? f.daySummary.id : Plugin.DayId; } catch (Exception) { }
                Plugin.Write($"FAMILY day={day} | savings={Val(f.savings)} | alive={alive}/{total} | apartment={Val(f.apartmentClass)}" +
                             $" | niece={Val(f.haveNiece)} | family_passports={Val(f.haveFamilyPassports)}" +
                             $" | escape_passports={Val(f.numEscapePassports)} | members={string.Join(",", parts)}");
            }
            catch (Exception e) { Plugin.Write("ERROR family: " + e.Message); }
        }
    }

    static class EndPatches
    {
        [HarmonyPostfix, HarmonyPatch(typeof(play.screen.EndScreen), nameof(play.screen.EndScreen.update))]
        static void EndUpdate(play.screen.EndScreen __instance)
        {
            if (!Plugin.NewScreen("end", __instance)) return;
            try { Plugin.Write("ENDING " + Plugin.Clean(__instance.endId)); }
            catch (Exception e) { Plugin.Write("ERROR ending: " + e.Message); }
        }
    }

    static class IntroPatches
    {
        [HarmonyPostfix, HarmonyPatch(typeof(play.screen.IntroScreen), nameof(play.screen.IntroScreen.draw))]
        static void IntroDraw(play.screen.IntroScreen __instance)
        {
            if (Plugin.NewScreen("intro", __instance))
                Plugin.Write("STORY START");
        }
    }

    static class NewsPatches
    {
        [HarmonyPostfix, HarmonyPatch(typeof(play.screen.NewsScreen), nameof(play.screen.NewsScreen.update))]
        static void NewsUpdate(play.screen.NewsScreen __instance)
        {
            if (!Plugin.NewScreen("news", __instance)) return;
            try { Plugin.SetDay(__instance.day); } catch (Exception) { }
            Plugin.Write($"NEWS | {Plugin.DayTag}");
        }
    }

    static class NightScreenPatches
    {
        [HarmonyPostfix, HarmonyPatch(typeof(play.screen.NightScreen), nameof(play.screen.NightScreen.update))]
        static void NightUpdate(play.screen.NightScreen __instance)
        {
            if (!Plugin.NewScreen("night", __instance)) return;
            try { Plugin.SetDay(__instance.day); } catch (Exception) { }
            Plugin.Write($"NIGHT | {Plugin.DayTag}");
        }
    }

    static class TitlePatches
    {
        [HarmonyPostfix, HarmonyPatch(typeof(play.screen.TitleScreen), nameof(play.screen.TitleScreen.update))]
        static void TitleUpdate() => Plugin.ForgetScreens();
    }
}
