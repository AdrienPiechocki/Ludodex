// LudodexLogger for Thief Gold / Thief 2 (NewDark 1.2x, squirrel.osm)
//
// Attached to the player (Garrett) through a metaproperty added by dbmods/ludodex.dml.
// Writes "LUDODEX ..." lines to the game's log file (Thief.log / Thief2.log, next to the exe),
// which Ludodex reads to track achievements. Campaign totals are kept in campaign quest
// variables (ldx_*), so they survive mission changes, saves and the log being rewritten
// at each launch.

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
			Q("DrSScrtCnt"), Q("DrSSecrets"), Q("DrSPocketCnt"), Q("DrSBackStabs"), Q("DrSTime"));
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

	function Check()
	{
		local goals = GoalsSeen();
		if (!IsDataSet("goals") || GetData("goals") != goals)
		{
			local old = IsDataSet("goals") ? GetData("goals") : "";
			for (local i = 0; i < goals.len(); i++)
			{
				if (goals[i] == '1' && (i >= old.len() || old[i] != '1'))
					Say(format("GOAL %d COMPLETE | %s", i, Tag()));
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
			Say(format("MISSION COMPLETE | %s | %s", Tag(), Stats()));
			Say(format("CAMPAIGN | miss=%d | missions=%d | expert=%d | loot=%d | kills=%d | ko=%d | pockets=%d | secrets=%d",
				m, Q("ldx_missions"), Q("ldx_expert"), Q("ldx_loot"), Q("ldx_kills"), Q("ldx_ko"),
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
			Say(format("MISSION START | %s | logger=1.0.0", Tag()));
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
