// LudodexLogger for Thief Gold / Thief 2 (NewDark 1.2x, squirrel.osm)
//
// Attached to the player (Garrett) through a metaproperty added by dbmods/ludodex.dml.
// Writes "LUDODEX ..." lines to the game's log file (Thief.log / Thief2.log, next to the exe),
// which Ludodex reads to track achievements. Campaign totals are kept in campaign quest
// variables (ldx_*), so they survive mission changes, saves and the log being rewritten
// at each launch.

// Attached to every AI (metaprop on "Creature"): counts, per mission, how many times an AI
// rose to moderate (2, suspicious) or high (3, searching/attacking) alert.
class LudodexAI extends SqRootScript
{
	function OnAlertness()
	{
		local lvl = message().level, old = message().oldLevel;
		if (lvl <= old || lvl < 2)
			return;
		for (local l = old + 1; l <= lvl; l++)
		{
			if (l < 2)
				continue;
			local q = "ldx_alert" + l;
			Quest.Set(q, (Quest.Exists(q) ? Quest.Get(q) : 0) + 1, eQuestDataType.kQuestDataMission);
		}
		Debug.Log(format("LUDODEX ALERT level=%d | ai=%s | miss=%d", lvl,
			Object.GetName(Object.Archetype(self)), DarkGame.GetCurrentMission()));
	}
}

class LudodexLogger extends SqRootScript
{
	function Say(s)
	{
		Debug.Log("LUDODEX " + s);
	}

	function Q(name)
	{
		return Quest.Exists(name) ? Quest.Get(name) : 0;
	}

	function Tag()
	{
		return format("miss=%d | diff=%d", DarkGame.GetCurrentMission(), Q("difficulty"));
	}

	function Stats()
	{
		return format("loot=%d | kills=%d | ko=%d | bodies=%d | innocents=%d | secrets=%d/%d | pockets=%d | backstabs=%d | time=%d",
			Q("DrSLootTotal"), Q("DrSKills"), Q("DrSKnockout"), Q("DrSBodyFound"), Q("DrSInnocent"),
			Q("DrSScrtCnt"), Q("DrSSecrets"), Q("DrSPocketCnt"), Q("DrSBackStabs"), Q("DrSTime"))
			+ format(" | alert2=%d | alert3=%d | dmgdealt=%d | dmgtaken=%d | gassed=%d",
			Q("ldx_alert2"), Q("ldx_alert3"), Q("DrSDmgDealt"), Q("DrSDmgTaken"), Q("DrSGassed"));
	}

	// "complete" = every visible, required goal for this difficulty is met
	function GoalsState()
	{
		local diff = Q("difficulty");
		local required = 0;
		for (local i = 0; Quest.Exists(format("GOAL_STATE_%d", i)); i++)
		{
			if (!Q(format("GOAL_VISIBLE_%d", i)))
				continue;
			if (Quest.Exists(format("GOAL_MIN_DIFF_%d", i)) && diff < Q(format("GOAL_MIN_DIFF_%d", i)))
				continue;
			if (Quest.Exists(format("GOAL_MAX_DIFF_%d", i)) && diff > Q(format("GOAL_MAX_DIFF_%d", i)))
				continue;
			local st = Q(format("GOAL_STATE_%d", i));
			if (st == 3)
				return "failed";
			if (Q(format("GOAL_OPTIONAL_%d", i)) || Q(format("GOAL_BONUS_%d", i)))
				continue;
			if (Q(format("GOAL_REVERSE_%d", i)))
			{
				if (st == 1)
					return "failed";
				continue;
			}
			required++;
			if (st != 1)
				return "open";
		}
		return required > 0 ? "complete" : "open";
	}

	function GoalsSeen()
	{
		local s = "";
		for (local i = 0; Quest.Exists(format("GOAL_STATE_%d", i)); i++)
			s += Q(format("GOAL_STATE_%d", i)).tostring();
		return s;
	}

	// Tools: each kind of consumable has a campaign counter (ldx_used_<kind>), raised when the
	// stack of that archetype in Garrett's inventory goes down (fired, thrown, drunk… or dropped).
	static KINDS = [
		["mine", "mine"], ["water", "water"], ["fire", "fire"], ["firarr", "fire"], ["moss", "moss"],
		["earth", "moss"], ["rope", "rope"], ["vine", "vine"], ["gas", "gas"], ["noise", "noise"],
		["broad", "broadhead"], ["flash", "flash"], ["holyh2o", "holywater"], ["holywater", "holywater"],
		["holy water", "holywater"], ["heal", "heal"], ["airpotion", "breath"], ["breath", "breath"],
		["speed", "speed"], ["invis", "invisible"], ["slowfall", "slowfall"], ["slow fall", "slowfall"],
		["feather", "slowfall"], ["scout", "scout"]
	];
	inv = null;

	function Kind(name)
	{
		local n = name.tolower();
		foreach (k in KINDS)
			if (n.find(k[0]) != null)
				return k[1];
		return null;
	}

	function Inventory()
	{
		local out = {};
		foreach (l in Link.GetAll("Contains", self))
		{
			local o = LinkDest(l);
			local name = Object.GetName(Object.Archetype(o));
			if (name == null || name == "")
				continue;
			local n = Property.Possessed(o, "StackCount") ? Property.Get(o, "StackCount") : 1;
			if (n == null || n < 1)
				n = 1;
			out[name] <- (name in out ? out[name] : 0) + n;
		}
		return out;
	}

	function CheckInventory()
	{
		local now = Inventory();
		if (inv != null)
		{
			foreach (name, n in inv)
			{
				local after = name in now ? now[name] : 0;
				if (after >= n)
					continue;
				local k = Kind(name);
				if (k == null)
					continue;
				local q = "ldx_used_" + k;
				Quest.Set(q, Q(q) + (n - after), eQuestDataType.kQuestDataCampaign);
				Say(format("USED %s | arch=%s | n=%d | total=%d | %s", k, name, n - after, Q(q), Tag()));
			}
		}
		inv = now;
	}

	function Check()
	{
		try { CheckInventory(); } catch (e) { Say("ERROR inventory " + e); inv = {}; }
		local goals = GoalsSeen();
		if (!IsDataSet("goals") || GetData("goals") != goals)
		{
			local old = IsDataSet("goals") ? GetData("goals") : "";
			for (local i = 0; i < goals.len(); i++)
			{
				if (goals[i] == '1' && (i >= old.len() || old[i] != '1'))
				{
					local kind = Q(format("GOAL_BONUS_%d", i)) ? "bonus" : (Q(format("GOAL_OPTIONAL_%d", i)) ? "optional" : "required");
					Say(format("GOAL %d COMPLETE | %s | kind=%s", i, Tag(), kind));
				}
			}
			SetData("goals", goals);
		}
		if (IsDataSet("done"))
			return;
		local st = GoalsState();
		if (st == "complete")
		{
			SetData("done", 1);
			local m = DarkGame.GetCurrentMission();
			local d = Q("difficulty");
			// campaign totals (only once per mission)
			Quest.Set("ldx_missions", Q("ldx_missions") + 1, eQuestDataType.kQuestDataCampaign);
			if (d >= 2)
				Quest.Set("ldx_expert", Q("ldx_expert") + 1, eQuestDataType.kQuestDataCampaign);
			Quest.Set("ldx_loot", Q("ldx_loot") + Q("DrSLootTotal"), eQuestDataType.kQuestDataCampaign);
			Quest.Set("ldx_kills", Q("ldx_kills") + Q("DrSKills"), eQuestDataType.kQuestDataCampaign);
			Quest.Set("ldx_ko", Q("ldx_ko") + Q("DrSKnockout"), eQuestDataType.kQuestDataCampaign);
			Quest.Set("ldx_pockets", Q("ldx_pockets") + Q("DrSPocketCnt"), eQuestDataType.kQuestDataCampaign);
			Quest.Set("ldx_secrets", Q("ldx_secrets") + Q("DrSScrtCnt"), eQuestDataType.kQuestDataCampaign);
			// Ghost: nobody killed, knocked out, gassed or hurt, no body found, no AI ever at full alert.
			// Supreme ghost: on top of that, no AI ever suspicious and Garrett never hurt.
			local ghost = Q("DrSKills") == 0 && Q("DrSKnockout") == 0 && Q("DrSBodyFound") == 0
				&& Q("DrSGassed") == 0 && Q("DrSDmgDealt") == 0 && Q("ldx_alert3") == 0;
			local supreme = ghost && Q("ldx_alert2") == 0 && Q("DrSDmgTaken") == 0;
			if (ghost)
			{
				Quest.Set("ldx_ghost", Q("ldx_ghost") + 1, eQuestDataType.kQuestDataCampaign);
				if (d >= 2)
					Quest.Set("ldx_ghost_expert", Q("ldx_ghost_expert") + 1, eQuestDataType.kQuestDataCampaign);
				if (supreme)
					Quest.Set("ldx_supreme", Q("ldx_supreme") + 1, eQuestDataType.kQuestDataCampaign);
				Say(format("GHOST | %s | level=%s", Tag(), supreme ? "supreme" : "ghost"));
			}
			Say(format("MISSION COMPLETE | %s | %s", Tag(), Stats()));
			Say(format("CAMPAIGN | miss=%d | missions=%d | expert=%d | ghosts=%d | ghosts_expert=%d | supreme=%d | loot=%d | kills=%d | ko=%d | pockets=%d | secrets=%d",
				m, Q("ldx_missions"), Q("ldx_expert"), Q("ldx_ghost"), Q("ldx_ghost_expert"), Q("ldx_supreme"), Q("ldx_loot"), Q("ldx_kills"), Q("ldx_ko"),
				Q("ldx_pockets"), Q("ldx_secrets")));
		}
		else if (st == "failed" && !IsDataSet("failed"))
		{
			SetData("failed", 1);
			Say(format("MISSION FAILED | %s", Tag()));
		}
	}

	function OnBeginScript()
	{
		SetOneShotTimer("LudodexTick", 1.0);
	}

	function OnSim()
	{
		if (message().starting)
			Say(format("MISSION START | %s | logger=1.2.0", Tag()));
		else
			Say(format("MISSION END | %s | %s", Tag(), Stats()));
	}

	function OnSlain()
	{
		Say(format("PLAYER DIED | %s", Tag()));
	}

	function OnTimer()
	{
		if (message().name != "LudodexTick")
			return;
		Check();
		SetOneShotTimer("LudodexTick", 1.0);
	}
}
