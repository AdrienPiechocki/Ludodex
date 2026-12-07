"""Generates the Ludodex Advancements datapack (Minecraft Java 26.3, data pack format 121).

    python3 tools/minecraft_datapack.py              # writes achievements/minecraft/LudodexAdvancements.zip
    python3 tools/minecraft_datapack.py --yaml       # also prints the matching Ludodex YAML entries

Each advancement is announced in chat ("<player> has made the advancement [Title]"), which
Minecraft copies to logs/latest.log, where the Minecraft pack of Ludodex reads it. Most are
statistics checked every tick, so progress made before the pack was added counts at once.
"""
import io, json, os, re, sys, zipfile

NS = "ludodex"
PACK_FORMAT = 121


def player(pred):
    return {"player": {"type": "minecraft:entity_properties", "entity": "this", "predicate": pred}}


def stat(type_, stat_, n):
    return {"trigger": "minecraft:tick",
            "conditions": player({"minecraft:type_specific/player": {
                "stats": [{"type": f"minecraft:{type_}", "stat": f"minecraft:{stat_}", "value": {"min": n}}]}})}


def custom(stat_, n):
    return stat("custom", stat_, n)


def level(n):
    return {"trigger": "minecraft:tick",
            "conditions": player({"minecraft:type_specific/player": {"level": {"min": n}}})}


def has(*items):
    return {"trigger": "minecraft:inventory_changed",
            "conditions": {"items": [{"items": i} for i in items]}}


def has_pred(item, preds):
    return {"trigger": "minecraft:inventory_changed",
            "conditions": {"items": [{"items": item, "predicates": preds}]}}


def structure(s):
    return {"trigger": "minecraft:location",
            "conditions": player({"minecraft:location": {"structures": s if s.startswith("#") else f"minecraft:{s}"}})}


def summoned(entity):
    return {"trigger": "minecraft:summoned_entity",
            "conditions": {"entity": {"type": "minecraft:entity_properties", "entity": "this",
                                      "predicate": {"minecraft:entity_type": f"minecraft:{entity}"}}}}


def placed(block):
    return {"trigger": "minecraft:placed_block",
            "conditions": {"location": {"type": "minecraft:match_block", "blocks": f"minecraft:{block}"}}}


def height(lo=None, hi=None, dim="minecraft:overworld"):
    y = {}
    if lo is not None: y["min"] = lo
    if hi is not None: y["max"] = hi
    return {"trigger": "minecraft:location",
            "conditions": player({"minecraft:location": {"dimension": dim, "position": {"y": y}}})}


LOGS = ["oak_log", "spruce_log", "birch_log", "jungle_log", "acacia_log", "dark_oak_log",
        "mangrove_log", "cherry_log", "pale_oak_log", "poplar_log", "crimson_stem", "warped_stem"]

# (category, id, title, description, icon, frame, criteria {name: criterion} or one criterion,
#  requirement "any"|"all", hidden)
A = []


def add(cat, id_, title, desc, icon, crit, frame="task", req="all", hidden=False):
    if "trigger" in crit:
        crit = {"done": crit}
    A.append(dict(cat=cat, id=id_, title=title, desc=desc, icon=icon, frame=frame,
                  crit=crit, req=req, hidden=hidden))


KM = 100_000          # cm per km
HOUR = 72_000         # ticks per hour
DAY = 24_000          # ticks per Minecraft day

# --------------------------------------------------------------- mining
add("mining", "rock_collector", "Rock Collector", "Mine 1,000 stone", "cobblestone", stat("mined", "stone", 1000))
add("mining", "quarry", "Quarry", "Mine 10,000 stone", "stone_pickaxe", stat("mined", "stone", 10000), "goal")
add("mining", "deep_diver", "Deep Diver", "Mine 1,000 deepslate", "deepslate", stat("mined", "deepslate", 1000))
add("mining", "lumberjack", "Lumberjack", "Chop 256 logs of a single kind of wood", "iron_axe",
    {l: stat("mined", l, 256) for l in LOGS}, req="any")
add("mining", "diamond_hoarder", "Diamond Hoarder", "Pick up 64 diamonds", "diamond",
    stat("picked_up", "diamond", 64), "goal")
add("mining", "debris_diver", "Debris Diver", "Mine 16 Ancient Debris", "ancient_debris",
    stat("mined", "ancient_debris", 16), "goal")
add("mining", "worn_out", "Worn Out", "Wear out 5 iron pickaxes", "iron_pickaxe",
    stat("broken", "iron_pickaxe", 5))
add("mining", "rock_bottom", "Rock Bottom", "Reach the bottom of the Overworld (Y -60 or lower)", "bedrock",
    height(hi=-60))
add("mining", "top_of_the_world", "Top of the World", "Stand at the build limit of the Overworld (Y 319)",
    "feather", height(lo=319))

# --------------------------------------------------------------- travel
add("travel", "rambler", "Rambler", "Walk 10 km", "leather_boots", custom("walk_one_cm", 10 * KM))
add("travel", "marathon", "Marathon", "Walk 100 km", "iron_boots", custom("walk_one_cm", 100 * KM), "goal")
add("travel", "sprinter", "Sprinter", "Sprint 10 km", "sugar", custom("sprint_one_cm", 10 * KM))
add("travel", "swimmer", "Swimmer", "Swim 5 km", "prismarine_shard", custom("swim_one_cm", 5 * KM))
add("travel", "sea_legs", "Sea Legs", "Travel 10 km by boat", "oak_boat", custom("boat_one_cm", 10 * KM))
add("travel", "rail_rider", "Rail Rider", "Travel 5 km by minecart", "minecart", custom("minecart_one_cm", 5 * KM))
add("travel", "saddle_sore", "Saddle Sore", "Travel 10 km on horseback", "saddle", custom("horse_one_cm", 10 * KM))
add("travel", "hog_wild", "Hog Wild", "Ride a pig for 1 km", "carrot_on_a_stick", custom("pig_one_cm", KM))
add("travel", "lava_surfer", "Lava Surfer", "Ride a strider for 1 km", "warped_fungus_on_a_stick",
    custom("strider_one_cm", KM))
add("travel", "cloud_cruiser", "Cloud Cruiser", "Travel 1 km on a Happy Ghast", "white_harness",
    custom("happy_ghast_one_cm", KM))
add("travel", "deep_sea_rider", "Deep Sea Rider", "Travel 1 km on a nautilus", "nautilus_shell",
    custom("nautilus_one_cm", KM))
add("travel", "frequent_flyer", "Frequent Flyer", "Fly 100 km with an elytra", "elytra",
    custom("aviate_one_cm", 100 * KM), "challenge")

# --------------------------------------------------------------- combat
add("combat", "zombie_slayer", "Zombie Slayer", "Kill 100 zombies", "rotten_flesh", stat("killed", "zombie", 100))
add("combat", "bone_breaker", "Bone Breaker", "Kill 100 skeletons", "bone", stat("killed", "skeleton", 100))
add("combat", "arachnophobia", "Arachnophobia", "Kill 100 spiders", "spider_eye", stat("killed", "spider", 100))
add("combat", "bomb_squad", "Bomb Squad", "Kill 50 creepers", "gunpowder", stat("killed", "creeper", 50))
add("combat", "ender_hunter", "Ender Hunter", "Kill 50 endermen", "ender_pearl", stat("killed", "enderman", 50))
add("combat", "monster_slayer", "Monster Slayer", "Kill 1,000 mobs", "iron_sword", custom("mob_kills", 1000), "goal")
add("combat", "exterminator", "Exterminator", "Kill 5,000 mobs", "netherite_sword", custom("mob_kills", 5000),
    "challenge")
add("combat", "shield_wall", "Shield Wall", "Block 1,000 damage with a shield", "shield",
    custom("damage_blocked_by_shield", 10000))
add("combat", "monument_raider", "Monument Raider", "Kill 3 Elder Guardians", "sponge",
    stat("killed", "elder_guardian", 3), "goal")
add("combat", "raid_breaker", "Raid Breaker", "Win 5 raids", "white_banner", custom("raid_win", 5), "goal")
add("combat", "wither_hunter", "Wither Hunter", "Kill the Wither 3 times", "nether_star",
    stat("killed", "wither", 3), "challenge")
add("combat", "dragon_farmer", "Dragon Farmer", "Kill the Ender Dragon 3 times", "dragon_head",
    stat("killed", "ender_dragon", 3), "challenge")
add("combat", "silence", "Silence", "Kill a Warden", "sculk_shrieker", stat("killed", "warden", 1),
    "challenge", hidden=True)

# ----------------------------------------------------------------- life
add("life", "settler", "Settler", "Play for 10 hours", "clock", custom("play_time", 10 * HOUR))
add("life", "veteran", "Veteran", "Play for 100 hours", "recovery_compass", custom("play_time", 100 * HOUR), "goal")
add("life", "survivor", "Survivor", "Survive 7 Minecraft days without dying", "golden_apple",
    custom("time_since_death", 7 * DAY))
add("life", "iron_will", "Iron Will", "Survive 30 Minecraft days without dying", "totem_of_undying",
    custom("time_since_death", 30 * DAY), "challenge")
add("life", "sleepyhead", "Sleepyhead", "Sleep in a bed 100 times", "red_bed", custom("sleep_in_bed", 100))
add("life", "hay_dreams", "Hay Dreams", "Sleep in a straw bed", "straw_bed", custom("sleep_in_straw_bed", 1))
add("life", "angler", "Angler", "Catch 100 fish", "fishing_rod", custom("fish_caught", 100))
add("life", "master_angler", "Master Angler", "Catch 500 fish", "pufferfish", custom("fish_caught", 500), "goal")
add("life", "rancher", "Rancher", "Breed 100 animals", "wheat", custom("animals_bred", 100))
add("life", "haggler", "Haggler", "Trade 100 times with villagers", "emerald", custom("traded_with_villager", 100))
add("life", "tycoon", "Tycoon", "Trade 1,000 times with villagers", "emerald_block",
    custom("traded_with_villager", 1000), "goal")
add("life", "spellbinder", "Spellbinder", "Enchant 50 items", "enchanting_table", custom("enchant_item", 50))
add("life", "disc_jockey", "Disc Jockey", "Play 10 music discs in a jukebox", "jukebox", custom("play_record", 10))
add("life", "cake_day", "Cake Day", "Eat 50 slices of cake", "cake", custom("eat_cake_slice", 50))
add("life", "bunny_hop", "Bunny Hop", "Jump 10,000 times", "rabbit_foot", custom("jump", 10000))
add("life", "respawn_regular", "Respawn Regular", "Die 50 times", "skeleton_skull", custom("deaths", 50),
    hidden=True)

# ----------------------------------------------------------- collection
add("collection", "thirty_something", "Thirty Something", "Reach experience level 30", "experience_bottle", level(30))
add("collection", "centurion", "Centurion", "Reach experience level 100", "enchanted_golden_apple", level(100),
    "challenge")
add("collection", "mend_me", "Mend Me", "Obtain a Mending enchanted book", "enchanted_book",
    has_pred("minecraft:enchanted_book",
             {"minecraft:stored_enchantments": [{"enchantments": "minecraft:mending"}]}))
add("collection", "pocket_dimension", "Pocket Dimension", "Obtain a shulker box", "shulker_box",
    has("#minecraft:shulker_boxes"))
add("collection", "netherite_toolbox", "Netherite Toolbox",
    "Have a netherite sword, pickaxe, axe, shovel and hoe in your inventory", "netherite_pickaxe",
    has("minecraft:netherite_sword", "minecraft:netherite_pickaxe", "minecraft:netherite_axe",
        "minecraft:netherite_shovel", "minecraft:netherite_hoe"), "goal")
add("collection", "bottled_fury", "Bottled Fury", "Obtain Dragon's Breath", "dragon_breath",
    has("minecraft:dragon_breath"))
add("collection", "core_memory", "Core Memory", "Obtain a Heavy Core", "heavy_core", has("minecraft:heavy_core"))
add("collection", "conduit_power", "Conduit Power", "Place a conduit", "conduit", placed("conduit"))
add("collection", "frosty", "Frosty", "Build a snow golem", "carved_pumpkin", summoned("snow_golem"))

# ---------------------------------------------------------- exploration
add("exploration", "mansion_guest", "Mansion Guest", "Enter a Woodland Mansion", "totem_of_undying",
    structure("mansion"), "goal")
add("exploration", "deep_dark_explorer", "Deep Dark Explorer", "Enter an Ancient City", "echo_shard",
    structure("ancient_city"))
add("exploration", "monument_visitor", "Monument Visitor", "Enter an Ocean Monument", "prismarine",
    structure("monument"))
add("exploration", "happy_camper", "Happy Camper", "Find an abandoned camp", "campfire",
    structure("#minecraft:abandoned_camp"))
add("exploration", "village_hopper", "Village Hopper", "Visit a plains, desert, savanna, snowy and taiga village",
    "bell", {s.split(":")[-1]: structure(s) for s in ["village_plains", "village_desert", "village_savanna", "village_snowy",
                                       "village_taiga"]}, "goal")
add("exploration", "tourist", "Tourist",
    "Visit a desert pyramid, a jungle temple, an igloo, a pillager outpost, a shipwreck and a witch hut", "map",
    {s.split(":")[-1]: structure(s) for s in ["desert_pyramid", "jungle_pyramid", "igloo", "pillager_outpost", "#minecraft:shipwreck", "swamp_hut"]},
    "goal")

CATS = {
    "mining": ("Mining", "iron_pickaxe"),
    "travel": ("Travel", "compass"),
    "combat": ("Combat", "iron_sword"),
    "life": ("Life", "bread"),
    "collection": ("Collection", "chest"),
    "exploration": ("Exploration", "filled_map"),
}


def display(title, desc, icon, frame="task", chat=True, toast=True, hidden=False, background=None):
    d = {"icon": {"id": f"minecraft:{icon}"}, "title": {"text": title}, "description": {"text": desc},
         "frame": frame, "show_toast": toast, "announce_to_chat": chat, "hidden": hidden}
    if background:
        d["background"] = background
    return d


FILES = {}


def write(path, obj):
    FILES[path] = json.dumps(obj, indent=2) + "\n"


def build():
    write( "pack.mcmeta", {"pack": {
        "description": "Ludodex Advancements: extra advancements tracked by Ludodex",
        "min_format": PACK_FORMAT, "max_format": PACK_FORMAT}})
    adv = f"data/{NS}/advancement"
    tick = {"trigger": "minecraft:tick"}
    write(f"{adv}/root.json", {
        "display": display("Ludodex", "Extra advancements tracked by Ludodex", "writable_book",
                           chat=False, toast=False,
                           background="minecraft:gui/advancements/backgrounds/stone"),
        "criteria": {"tick": tick}})
    for cat, (title, icon) in CATS.items():
        write(f"{adv}/{cat}/root.json", {
            "parent": f"{NS}:root",
            "display": display(title, f"{title} advancements", icon, chat=False, toast=False),
            "criteria": {"tick": tick}})
    parents = {}
    for a in A:
        names = list(a["crit"])
        req = [names] if a["req"] == "any" else [[n] for n in names]
        write(f"{adv}/{a['cat']}/{a['id']}.json", {
            "parent": parents.get(a["cat"], f"{NS}:{a['cat']}/root"),
            "display": display(a["title"], a["desc"], a["icon"], a["frame"], hidden=a["hidden"]),
            "criteria": a["crit"], "requirements": req})
        parents[a["cat"]] = f"{NS}:{a['cat']}/{a['id']}"


def yaml_entries():

    icons = {"mining": "⛏️", "travel": "🧭", "combat": "⚔️", "life": "🏡", "collection": "🎒",
             "exploration": "🗺️"}
    lines = []
    for a in A:
        verb = {"task": "made the advancement", "goal": "reached the goal",
                "challenge": "completed the challenge"}[a["frame"]]
        lines.append(f'  - name: "{a["title"]}"')
        lines.append(f'    description: "{a["desc"]}."')
        lines.append(f'    icon: "{icons[a["cat"]]}"')
        lines.append(f"    match: 'has {verb} \\[{re.sub(r'([][().*+?^$|\\{}])', r'\\\1', a['title'])}\\]$'")
        if a["hidden"]:
            lines.append("    hidden: true")
        lines.append("")
    return "\n".join(lines)


def main():
    build()
    out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "achievements", "minecraft",
                       "LudodexAdvancements.zip")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for path in sorted(FILES):     # fixed order and date: same input, same zip
            info = zipfile.ZipInfo(path, date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(info, FILES[path])
    with open(out, "wb") as f:
        f.write(buf.getvalue())
    print(f"{os.path.normpath(out)}: {len(A)} advancements", file=sys.stderr)
    if "--yaml" in sys.argv:
        print(yaml_entries())


if __name__ == "__main__":
    main()
