// LudodexLogger for System Shock 2 (NewDark 2.4x, squirrel.osm)
//
// dbmods/ludodex.dml attaches LudodexLogger to the player and LudodexKill to every monster.
// Both write "LUDODEX ..." lines into the engine's log (SS2.log, next to SS2.exe), which
// Ludodex reads. Totals that must survive level changes and the log being rewritten at each
// launch (kills) are kept in campaign quest variables (ldx_*), so they follow your saves.

const LDX_VERSION = "1.0.0";

function LdxSay(s)
{
	Debug.Log("LUDODEX " + s);
}

function LdxQ(name)
{
	return Quest.Exists(name) ? Quest.Get(name) : 0;
}

function LdxMap()
{
	local s = string();
	Version.GetMap(s);
	local m = s.tostring().tolower();
	local dot = m.find(".");
	return dot == null ? m : m.slice(0, dot);
}

// ---------------------------------------------------------------- monsters
class LudodexKill extends SqRootScript
{
	static GROUPS = ["Hybrids", "Annelids", "Robots", "Cyborgs", "Monkeys"];

	function OnSlain()
	{
		local arch = ShockGame.GetArchetypeName(self);
		local group = "other";
		foreach (g in GROUPS)
		{
			local a = Object.Named(g);
			if (a != 0 && Object.InheritsFrom(self, a))
			{
				group = g.tolower();
				break;
			}
		}
		Quest.Set("ldx_kills", LdxQ("ldx_kills") + 1, eQuestDataType.kQuestDataCampaign);
		Quest.Set("ldx_k_" + group, LdxQ("ldx_k_" + group) + 1, eQuestDataType.kQuestDataCampaign);
		LdxSay(format("KILL %s | arch=%s | map=%s | group_total=%d | kills=%d",
			group, arch, LdxMap(), LdxQ("ldx_k_" + group), LdxQ("ldx_kills")));
	}
}

// ---------------------------------------------------------------- player
class LudodexLogger extends SqRootScript
{
	static TRAITS = [
		["metabolism", eTrait.kTraitMetabolism], ["pharmo", eTrait.kTraitPharmo],
		["packrat", eTrait.kTraitPackRat], ["speedy", eTrait.kTraitSpeedy],
		["sharpshooter", eTrait.kTraitSharpshooter], ["able", eTrait.kTraitAble],
		["cybernetic", eTrait.kTraitCybernetic], ["tank", eTrait.kTraitTank],
		["lethal", eTrait.kTraitLethal], ["security", eTrait.kTraitSecurity],
		["smasher", eTrait.kTraitSmasher], ["borg", eTrait.kTraitBorg],
		["replicator", eTrait.kTraitReplicator], ["psionic", eTrait.kTraitPsionic]
	];

	function Bits(n)
	{
		local c = 0;
		while (n != 0)
		{
			c += n & 1;
			n = n >>> 1;
		}
		return c;
	}

	function P(prop, field)
	{
		try
		{
			local v = Property.Get(self, prop, field);
			return v == null ? 0 : v.tointeger();
		}
		catch (e)
		{
			return 0;
		}
	}

	function Nanites()
	{
		local arch = Object.Named("Nanites");
		local n = 0;
		if (arch == 0)
			return 0;
		foreach (l in Link.GetAll("Contains", self))
		{
			local o = LinkDest(l);
			if (Object.InheritsFrom(o, arch))
				n += Property.Possessed(o, "StackCount") ? Property.Get(o, "StackCount") : 1;
		}
		return n;
	}

	function State()
	{
		local logs = 0, emails = 0, notes = 0, videos = 0;
		for (local i = 1; i <= 9; i++)
		{
			local p = "Logs" + i;
			logs += Bits(P(p, "Logs"));
			emails += Bits(P(p, "Emails"));
			notes += Bits(P(p, "Notes"));
			videos += Bits(P(p, "Videos"));
		}
		local traits = "";
		foreach (t in TRAITS)
			if (ShockGame.HasTrait(self, t[1]))
				traits += (traits == "" ? "" : ",") + t[0];
		return format("STATE map=%s | str=%d | end=%d | psi=%d | agi=%d | cyb=%d | conventional=%d | energy=%d | heavy=%d | annelid=%d | hack=%d | repair=%d | modify=%d | maintain=%d | research=%d | psimax=%d | nanites=%d | logs=%d | emails=%d | notes=%d | videos=%d | traits=%s",
			LdxMap(),
			ShockGame.GetStat(self, eStats.kStatStrength), ShockGame.GetStat(self, eStats.kStatEndurance),
			ShockGame.GetStat(self, eStats.kStatPsi), ShockGame.GetStat(self, eStats.kStatAgility),
			ShockGame.GetStat(self, eStats.kStatCyber),
			P("BaseWeaponDesc", "Conventional"), P("BaseWeaponDesc", "Energy"),
			P("BaseWeaponDesc", "Heavy"), P("BaseWeaponDesc", "Annelid"),
			P("BaseTechDesc", "Hack"), P("BaseTechDesc", "Repair"), P("BaseTechDesc", "Modify"),
			P("BaseTechDesc", "Maintain"), P("BaseTechDesc", "Research"),
			ShockGame.GetPlayerMaxPsiPoints(), Nanites(), logs, emails, notes, videos, traits);
	}

	function Check()
	{
		local s;
		try { s = State(); } catch (e) { s = "STATE ERROR " + e; }
		if (!IsDataSet("state") || GetData("state") != s)
		{
			SetData("state", s);
			LdxSay(s);
		}
	}

	function OnBeginScript()
	{
		SetOneShotTimer("LudodexTick", 2.0);
	}

	function OnSim()
	{
		if (message().starting)
			LdxSay(format("MAP START | map=%s | kills=%d | logger=%s", LdxMap(), LdxQ("ldx_kills"), LDX_VERSION));
	}

	function OnSlain()
	{
		LdxSay(format("PLAYER DIED | map=%s", LdxMap()));
	}

	function OnTimer()
	{
		if (message().name != "LudodexTick")
			return;
		Check();
		SetOneShotTimer("LudodexTick", 2.0);
	}
}
