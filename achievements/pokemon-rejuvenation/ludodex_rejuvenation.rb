# Ludodex logging mod for Pokémon Rejuvenation (v14).
#
# Install: copy this file into <game folder>/patch/Mods/ (no game file is replaced).
#
# Every few seconds the mod reads the save being played and writes what changed to ludodex.log,
# in the save folder. Reading the state (instead of hooking each action) means that what was
# done before installing the mod counts too. A broken logger must never crash the game: every
# entry point swallows its errors.

module LudodexLogger
  VERSION = '1.0'
  INTERVAL = 5 # seconds between two readings of the game state
  MAIN_QUEST_TYPES = ['Main Story', 'Main', 'Story']

  @last = {}
  @trainer = nil
  @next_poll = 0

  class << self
    def path
      RTP.getSaveFileName('ludodex.log')
    end

    def write(line)
      File.open(path, 'a') { |f| f.puts("[#{Time.now.strftime('%Y-%m-%d %H:%M:%S')}] #{line}") }
    rescue StandardError
      nil
    end

    # Writes the line only when the value of this key changed since the last time.
    def state(key, value, line)
      return if value.nil? || @last[key] == value

      @last[key] = value
      write(line)
    end

    # One broken reading (a renamed attribute in a game update) must not stop the others.
    def guard(what)
      yield
    rescue StandardError => e
      state("error #{what}", e.class.name, "LOGGER ERROR | in=#{what} | #{e.class}: #{e.message[0, 200]}")
    end

    def tick
      now = Process.clock_gettime(Process::CLOCK_MONOTONIC)
      return if now < @next_poll

      @next_poll = now + INTERVAL
      poll
    rescue StandardError
      nil
    end

    def poll
      return unless $Trainer && $game_switches && $PokemonGlobal

      # Another save file was loaded: write everything again.
      unless @trainer.equal?($Trainer)
        @trainer = $Trainer
        @last = {}
        write("GAME LOADED | version=#{GAME_VERSION}")
      end

      guard('achievements') { poll_achievements }
      guard('badges') { state('badges', $Trainer.numbadges, "BADGES | count=#{$Trainer.numbadges}") }
      guard('pokedex') do
        owned = $Trainer.pokedex.getOwnedCount
        state('dex', owned, "DEX | owned=#{owned}")
      end
      guard('money') { state('money', $Trainer.money, "MONEY | value=#{$Trainer.money}") }
      guard('level') do
        level = $Trainer.party.compact.reject(&:isEgg?).map(&:level).max
        state('level', level, "PARTY | max_level=#{level}")
      end
      guard('quests') { poll_quests }
      guard('riftdex') do
        next unless defined?(RIFTDATA)

        rifts = RIFTDATA.keys - [:RIFTWEAVILE, :RIFTNIHILEGO] # not listed in the Rift Dex
        count = rifts.count { |rift| $game_switches[rift] }
        state('riftdex', count, "RIFTDEX | count=#{count} | total=#{rifts.length}")
      end
    end

    # The game's own achievements (Pokégear): progress of each category.
    def poll_achievements
      achievements = $Trainer.achievements
      return unless achievements

      achievementText.each_key do |key|
        progress = achievements.getProgress(key)
        state("ach #{key}", progress, "ACH | id=#{key} | progress=#{progress}")
      end
    end

    def poll_quests
      $PokemonGlobal.quests.completed_quests.each do |quest|
        id = quest.id.to_s
        next if @last["quest #{id}"]

        type = QuestModule.const_defined?(id) ? QuestModule.const_get(id)[:Type] : nil
        kind = id.start_with?('Chapter') || MAIN_QUEST_TYPES.include?(type) ? 'main' : 'side'
        state("quest #{id}", true, "QUEST DONE | id=#{id} | kind=#{kind}")
      end
    end

    # Boss Pokémon on the other side of a battle that was won (or ended by a catch).
    def battle_ended(battle)
      return unless battle.decision == 1 || battle.decision == 4

      battle.party2.flatten.compact.each do |pokemon|
        next unless pokemon.respond_to?(:isbossmon) && pokemon.isbossmon && pokemon.bossID

        write("BOSS DEFEATED | id=#{pokemon.bossID}")
      end
    rescue StandardError
      nil
    end
  end
end

LudodexLogger.write("SESSION START | logger=#{LudodexLogger::VERSION}")

Events.onMapUpdate += proc { |_sender, _e| LudodexLogger.tick }

class PokeBattle_Battle
  alias __ludodex_pbEndOfBattle pbEndOfBattle unless method_defined?(:__ludodex_pbEndOfBattle)
  def pbEndOfBattle(*args)
    ret = __ludodex_pbEndOfBattle(*args)
    LudodexLogger.battle_ended(self)
    ret
  end
end
