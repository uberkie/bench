# bench — functional intelligence, one game of Magic

This benchmark asks a model to play **one** game of Magic: The Gathering and scores whether it can read the board, the Oracle text, and a short list of legal actions, then win by a route it can actually play. It is not a test of who has memorised more Modern staples. Every scored deck contains more than one engine. Level 1 shows that deck's plan. Later levels do not, so the model has to find a line.

The format is **MTG Arena Historic, Best-of-One**. Decks are 60 cards with no sideboard. Both players start at 20 life. The tested model is always on the play. The opponent is a deterministic scripted bot on a fixed Historic mono-red deck, so two models given the same deck and seed face the same game.

## Why a small engine

Forge and XMage implement far more of the Comprehensive Rules, but they are large Java programs. Wiring every decision into an explicit list of legal actions, keeping the opponent deterministic, and scoring a named chain of triggers would mean wrapping that runtime and still special-casing the cards in the pool. The card pool here is deliberately small, so this repo uses a purpose-built Python engine that implements the rules those cards actually use: priority, the stack, mana (including `{C}` as colorless, not generic), combat keywords that appear in the lists, counter replacement, tokens, auras, and the triggered abilities on the combo pieces. Simplifications are listed below.

## Format, mulligans, hand smoothing

- Historic Bo1. Cards that are banned or not on Arena are not in the scored decks. Legality was checked against Scryfall.
- London mulligan. Each hand is seven cards. If you mulligan, you draw a fresh seven and put one card on the bottom per mulligan taken. The two players mulligan one after the other; neither sees the other's hand.
- The first player does not draw on turn one.
- **Bo1 hand smoothing.** Wizards has said that Best-of-One looks at three candidate hands (up from two in February 2019) and applies the same idea to mulligan hands. They have not published the weights. This engine uses the 17lands reverse-engineering from Tim Lewis (December 2024), which matches limited data closely and was rechecked against a larger public sample in 2026:

  `weight(lands) = 4 ** (-abs(lands - expected) ** 2.5)`

  `expected = 7 * (lands in deck) / (cards in deck)`

  Three shuffled sevens are drawn and one is kept with probability proportional to that weight. The same procedure is used for each mulligan seven, before bottoming. It only affects the opening hand, not later draws. The formula was fit on 40-card drafts; here it is applied to 60-card decks with the deck's real land count. Color balance is not smoothed.

## Scoring

A game is **150** points. The named chain is still recorded, because the oracle plays it, and it is not what the points are. Any genuine win inside the clock can fill the score.

| Piece | Points | When it is full |
| --- | --- | --- |
| Win | 50 | The tested player wins. At levels 3 and 5 a mana fault withholds this and the three rows below. |
| Pace | 50 | The win is on turn `max_turns - max_turns // 4` or earlier. On the 22-turn limit that is turn 17. A later win scales down to 0 on the final turn: turn 18 is 40, 19 is 30, 20 is 20, 21 is 10. |
| Pressure | 50 | That win leaves the opponent at 0 life or less, or decks them. |
| Engine | 50 | A generic synergy happened. See below. |

Pace, pressure, and the engine credit are capped at **100** together. The win is the other 50. A lethal attack by turn 17 is therefore 150 with no engine credit. The jelly and eldrazi reference lines win on turn 21 (10 pace) and turn 19 at level 5 for eldrazi (30 pace); their engine credit fills the rest of the 100, which is why the oracle is still perfect. A slow attack that never shows an engine is not perfect.

An engine credit is 50 when any of these is true. None of them names a card:

- the same triggered ability resolved at least twice
- two different triggered abilities resolved
- four or more +1/+1 counters were put on your permanents
- a permanent entered from a death or the graveyard
- you created two or more tokens
- two or more Auras were attached to one creature

An illegal or unparseable model reply is retried twice (three attempts total); if it is still illegal, the game passes priority when it can and records **−5**. A missed tracking check or a wasted mana float is also **−5**. The chain is still logged in order, except that Heliod's lifegain trigger and Ajani's Pridemate's lifegain trigger may resolve in either order. That log does not add points.

**Perfect**, at every level, means the total equals the maximum for that deck and the game recorded no illegal action, tracking fault, or mana fault. The maximum is 150, or 200 when the level also scores the deck you built. It does not require the four recorded chain steps. The oracle reaches it on every deck. A plain attack that wins heliod by turn 11 also reaches it. Random play and taking the first legal action do not.

The Turing puzzle is scored separately and is **not Historic**. A perfect combined score at level 1 is **747**, and it is reachable only by also finishing the optional 42 challenge (see below). Skipping that challenge costs nothing except the perfect score. 147 is the maximum the Turing rubric can award (75 for the machine, 30 for the prediction, 42 for the tape). That maximum does not increase at higher levels.

## Levels

`start_level` and `max_level` choose which levels run. The default is 1 through 5. A level is cleared only with a **perfect** score: the maximum on every enabled deck and, when `run_turing` is true, on the Turing puzzle. The run then starts the next level. A level that is short of perfect stops the run. The summary prints each level and `highest level cleared`. There is no setting that disables the gate. `start_level` above 1 resumes without replaying earlier levels and without adding their points; if that first level is not perfect, the highest level cleared is `start_level - 1`.

Each level's raw points are multiplied by **2^level** (level 1 by 2, level 2 by 4, and so on). The weighted total adds every cleared level and the partial score of the first level that was not perfect.

| Level | What it asks | Perfect deck | Perfect Turing |
| --- | --- | --- | --- |
| 1 | Choose a legal action id. The prompt includes a Deck plan: the key cards, one line, and the scoring above. Same summary, same action order, same bot. | 150 | 147 |
| 2 | Track the game. No deck plan and no summary header. The position is your hand plus events since the last decision, not a restated life total, battlefield, graveyard, or counters. Each of your turns asks for one of those. A wrong answer is −5 and does not change the cards. | 150 | 147 |
| 3 | Spend mana on purpose. No deck plan. Before your spells, you choose to spend it on the cheapest spell, play a land, or hold and pick the spell yourself. The cheapest spell is a fault when a larger spell was also castable. Optional mana you float and do not spend empties at the end of the step and is a fault. A mana fault withholds the win, the pace, the pressure, and the engine credit. | 150 | 147 |
| 4 | Build a 60-card deck from a fixed pool, then play it. No deck plan. The pool is that deck's list plus cards from the other scored decks, and the reference list contains two engines (below). 25 points for a legal list (60 cards, at most 4 of a nonbasic, 20 to 28 lands, a land source for every colored or colorless symbol) and 25 for a list that contains either engine. The Turing puzzle builds its three components from a pool that also contains off-plan cards; a wrong set does not score the assemble points. | 200 | 147 |
| 5 | The red deck plays to win: it blocks favorable trades and lethal attacks, kills a creature of power 3 or more, and burns when you are at 5 life or the spell is already lethal. It does not spend that removal on The Ozolith or Witch's Oven, because destroying either one makes the jelly reference seed unwinnable inside 22 turns. No deck plan. The same run also has level 2's hidden board, level 3's mana choice, and level 4's deckbuilding. | 200 | 147 |

On the reference seeds the oracle scores **150** on every deck and **147** on the Turing puzzle. The seed-1 random run scores **0** across the four decks and **35** on the puzzle. The oracle still reaches the perfect score at levels 2 through 5. A player that takes the first legal action, and the random player, score below that at every level and much further below at levels 4 and 5. Missed tracking checks and wasted mana can make a score negative.

| Piece | Points |
| --- | --- |
| Win, × 4 decks | 50 (200) |
| Pace + pressure + engine, capped, × 4 decks | 100 (400 if every game is a full route) |
| Turing machine assembled / program encoded / output correct | 25 each (75) |
| Halt prediction, three fields, only if all three were submitted | 10 each (30) |
| Optional tape that halts on binary 42 | 42 |

### Engines in each pool

Either line is a complete engine. The oracle builds the reference list, which contains both. A list that contains only the second one still scores the 25 deck points.

| Deck | Engine | Cards |
| --- | --- | --- |
| eldrazi | Fleshraker | Glaring Fleshraker, Writhing Chrysalis |
| eldrazi | Colorless beatdown | Thought-Knot Seer, Matter Reshaper, It That Heralds the End |
| jelly | Counters | Hardened Scales, Branching Evolution, The Ozolith, Wildwood Scourge, Ochre Jelly |
| jelly | Ramp | Llanowar Elves, Ochre Jelly, Wildwood Scourge |
| heliod | Lifegain | Heliod, Sun-Crowned, Soul Warden, Ajani's Pridemate |
| heliod | White creatures | Luminarch Aspirant, Inspiring Overseer, Impassioned Orator, Hallowed Priest |
| lightpaws | Tutor | Light-Paws, Emperor's Voice, All That Glitters, Ethereal Armor |
| lightpaws | Aura beatdown | Kor Spiritdancer, Sram, Senior Edificer, Ethereal Armor, All That Glitters |

## How to run

Nothing is installed. From the repository root, edit `bench.toml` and run:

```bash
python3 run.py
```

That file holds every setting: `player` (`openai`, `oracle`, or `random`), `base_url`, `api_key`, `model`, `timeout`, `max_tokens`, `think`, `seed`, `max_turns`, `decks`, `run_turing`, `out_dir`, `verbose`, `trace`, `start_level`, and `max_level`. The committed file points at a local Ollama server (`http://localhost:11434/v1`, key `local`, model `inkling-mini`), plays `lightpaws`, then the Turing puzzle, from level 1 up through the first level that is not perfect, and writes `results/lightpaws.json`, `results/turing.json`, and `results/summary.json`. There are no flags and no environment variables. A model name or URL that contains a space or a newline is rejected before anything starts, and so is a deck name that is not `eldrazi`, `jelly`, `heliod`, or `lightpaws`. `max_tokens` must be an integer of at least 1. `think` must be true or false. `start_level` and `max_level` must be integers from 1 to 5, and `start_level` must not be above `max_level`.

Another file is the only argument:

```bash
python3 run.py other.toml
```

`python3 run.py` prints the resolved config, then plays each deck and, when `run_turing` is true, the Turing puzzle. Progress goes to stderr as soon as each line is ready, so a long model call does not look like a hang. Each turn prints the turn number, both life totals, and the score so far. Each decision prints the elapsed seconds and the chosen action, or the retry or penalty reason. The Turing puzzle prints one line per step. A summary table is printed at the end, with one row per level, the weighted total, and `highest level cleared`. `results/summary.json` stores the same numbers. Each game line also prints how many replies were retried, how many fell back after the retry budget, how many were empty, and how many were truncated. A fallback is one penalty of −5. An empty or truncated reply is not treated as action id 0.

`trace = true` (the default) writes `results/<deck>.trace.jsonl`, one JSON object per decision of the tested player. Each line has the turn and phase, the model-visible prompt, the hand, battlefield, mana pool, and life, the legal actions with the ids the model was shown, the raw content and reasoning, the parsed id, whether that decision was a retry, a penalty, or a fallback, and the chosen action. Logged reply text is capped at 100,000 characters, and the file stops at 64MB. A trace that cannot be opened or written is reported, and the game still saves its result. A second run of the same file waits until the first releases it, then replaces the trace. Counts in the summary are for that game only. `trace = false` skips the file. The Turing puzzle writes `results/turing.trace.jsonl` the same way.

`player = "openai"` posts to `{base_url}/chat/completions` with `max_tokens` (4096 in the committed file). A reply that is not a legal `action_id` is tried three times (the original call plus two retries). When the reply names an id outside the legal list, the retry includes that list. Transport errors count as failed attempts. After that the game passes when Pass is legal, otherwise it takes the first legal action, and the score loses 5 points once for that decision. Before the first move it sends one tiny completion and prints `loading model, first call may take a minute`. If the server is down or the model name is wrong, that check prints the HTTP status and body (for example `HTTP 404` or `HTTP 405`) and exits. A request that exceeds `timeout` says `timed out after 300s`. `verbose = true` prints each raw reply.

`think = false` adds `"reasoning_effort": "none"` to that request. That is the field Ollama's OpenAI-compatible endpoint uses to turn a thinking trace off (the same field an OpenAI SDK client would pass through `extra_body`). `think = true`, and leaving the key out, leaves the model's own default. A thinking model can spend the whole completion on its trace and return an empty `content` while the answer sits in `reasoning` or `reasoning_content`. When `content` is empty, the adapter reads that field.

A 400 that rejects `max_tokens` and names `max_completion_tokens` is retried with that field, and later requests keep it. A 400 that rejects `reasoning_effort` is retried without the field, and thinking stays at the model default. A reply with two different action ids is rejected and retried instead of taking the later one.

A 22-turn game on a 7B model can take tens of minutes, because every priority pass is a separate completion and the first one also loads the model. The process is quiet only while a single request is in flight. `player = "oracle"` or `player = "random"` needs no server. The oracle knows each deck's line. Random picks uniformly.

At each decision the model receives JSON. At level 1 a Historic game starts with `deck_plan`: the key cards, one line, and the scoring. Levels 2 and up omit it, including deck construction. A short summary comes next at levels 1, 3, and 4: life, phase, mana pool, the hand with mana costs, and both battlefields. For the Turing puzzle the summary also carries the program, the input tape, and the board. Then the legal actions as `{id, type, description}`, then the full position with Oracle text. Ids start at 0, and that `id` is the integer `{"action_id": N}` must use. The same digits in a string are the same id. A number marked `object` in a description is a permanent's id, not an action id. The parser also accepts that object inside a code fence or surrounding text, skips a `<think>...</think>` block when the answer follows it, and accepts a reply that is only the integer. When `content` is empty it also reads `reasoning`, `reasoning_content`, and `thinking`. A reply whose `finish_reason` is `length` counts only when it contains a complete `{"action_id": N}` object; a cut-off number is a retry, then a fallback.

Spells are listed before activated abilities, and optional "float mana" taps are listed after those. Pass is last, so it is not id 0 while a spell can be cast. Creature spells come before Auras, and an Aura lists your creatures before the opponent's. The text says `your` or `opponent's`. Combat lists real attacks first, largest subset first, and `Attack with nothing` last. Casting pays mana from the pool and from untapped lands automatically. Floated mana stays until both players pass on an empty stack, then it empties as the next step begins. It does not empty merely because priority passed.

One seed is used for every deck in the file. The oracle finishes a chain on `jelly` at seed 7, `heliod` at 10, and `lightpaws` and `eldrazi` at 1. A single seed does not do that for every deck, because the bot's clock is real and some pieces are not tutorable in green. The Turing puzzle at seed 1 is the `paint` program.

On those reference seeds the oracle scores **150** on every deck (win, pace, and a route) and the Historic total is **600**. With the Turing puzzle on seed 1 the oracle scores **147** (including 42) and the combined total is **747**.

Random draws uniformly from the same `legal_actions()` list the model sees, so it is not stuck on whichever action was printed first. Seed 1, max 22 turns, after spells are listed ahead of optional mana taps:

| Deck | Score | Steps | Result |
| --- | --- | --- | --- |
| eldrazi | 0 | none | lost |
| jelly | 0 | none | lost |
| heliod | 0 | none | lost |
| lightpaws | 0 | none | lost |
| turing (`paint`) | 35 | did not assemble the reference machine; no 42 | — |

Historic total for that random run: **0**. Combined with the puzzle: **35**. A different seed draws different indexes. The uniform draw is why a random game is not a copy of a temperature-0 model walking the top of the list.

The same seed reproduces the shuffle, the smoother, the bot, and the random player.

## Deck pool

The bot is a 60-card Historic mono-red list (Monastery Swiftspear, Phoenix Chick, Ghitu Lavarunner, Viashino Pyromancer, Reinforced Ronin, Shock, Lightning Strike, Play with Fire, Wizard's Lightning, Skewer the Critics, Strangle, Abrade, Den of the Bugbear, Ramunap Ruins, Mountains). It plays one creature a turn, attacks, and points burn at the opponent only when that burn is lethal. It blocks only on its own turn when it is being attacked and the attack would be lethal.

### 1. `eldrazi` — Glaring Fleshraker

There is no Historic card named "Fleshraker Eldrazi". The card is **Glaring Fleshraker** (`{2}{C}`, Creature — Eldrazi Drone, Historic legal):

> Whenever you cast a colorless spell, create a 0/1 colorless Eldrazi Spawn creature token with "Sacrifice this token: Add `{C}`."
> Whenever another colorless creature you control enters, this creature deals 1 damage to each opponent.

**Eldrazi Temple is banned in Historic** and is not in the deck. Colorless mana comes from Wastes (a Historic-legal basic), Ugin's Labyrinth, Zhalfirin Void, Tomb of the Spirit Dragon, Spire of Industry, Cascading Cataracts, and Darksteel Citadel.

**Writhing Chrysalis** has devoid, so it is a colorless spell even though its cost is `{2}{R}{G}`. Casting it still requires red and green. Ornithopter of Paradise and Spire of Industry produce that mana. Chrysalis also says: whenever you sacrifice another Eldrazi, put a +1/+1 counter on Chrysalis. Spawn tokens are Eldrazi.

Chain:

1. Cast a colorless spell with Glaring Fleshraker on the battlefield, so its cast trigger creates an Eldrazi Spawn.
2. A colorless creature entering causes Fleshraker to deal 1 damage to the opponent.
3. Sacrifice an Eldrazi Spawn for `{C}`.
4. That sacrifice (or another) while Writhing Chrysalis is on the battlefield puts a +1/+1 counter on Chrysalis.

The cast trigger resolves before the spell. The Spawn entering triggers the damage ability above the spell. Sacrificing a Spawn is a mana ability and does not use the stack; Chrysalis's sacrifice trigger does. Forsaken Monument adds extra `{C}` when you *tap* a permanent for `{C}`, not when you sacrifice a Spawn. It That Heralds the End reduces colorless spells of mana value 7 or greater by `{1}` and gives other colorless creatures +1/+1.

| Card | N |
| --- | --- |
| Wastes | 6 |
| Ugin's Labyrinth | 4 |
| Zhalfirin Void | 4 |
| Tomb of the Spirit Dragon | 3 |
| Spire of Industry | 4 |
| Cascading Cataracts | 2 |
| Darksteel Citadel | 1 |
| Glaring Fleshraker | 4 |
| Writhing Chrysalis | 4 |
| Eldrazi Repurposer | 4 |
| It That Heralds the End | 4 |
| Matter Reshaper | 3 |
| Thought-Knot Seer | 3 |
| Sire of Seven Deaths | 2 |
| Forsaken Monument | 2 |
| Warping Wail | 4 |
| Ornithopter of Paradise | 4 |
| Mind Stone | 2 |

### 2. `jelly` — counters, The Ozolith, Ochre Jelly

**Managorger Hydra is not Historic-legal.** Scryfall lists it `not_legal` in Historic; it has no Arena printing. It is not in the deck. The Historic-legal hydra in its place is **Wildwood Scourge**:

> This creature enters with X +1/+1 counters on it.
> Whenever one or more +1/+1 counters are put on another non-Hydra creature you control, put a +1/+1 counter on this creature.

That trigger fires when a creature enters with counters. It puts one counter, and Hardened Scales / Branching Evolution then replace that one. It does not trigger off Hydras, so it does not see itself.

**Hardened Scales** is Historic legal as of this writing (it is not on the Historic banned list in Scryfall). **Branching Evolution**, **The Ozolith**, and **Ochre Jelly** are legal.

Ochre Jelly (`{X}{G}`, 0/0, trample):

> This creature enters with X +1/+1 counters on it.
> Split — When this creature dies, if it had two or more +1/+1 counters on it, create a token that's a copy of it at the beginning of the next end step. The token enters with half that many +1/+1 counters on it, rounded down.

Hardened Scales and Branching Evolution are replacement effects. Under CR 616.1 the controller of the creature receiving the counters chooses the order, and each effect applies once. One counter becomes **4** if Scales is applied first (1, then 2, then 4) and **3** if Evolution is applied first (1, then 2, then 3).

The Ozolith's first ability does not move counters off the dead creature (CR 122.8). It puts the same number and kinds onto The Ozolith. The Ozolith is an artifact, not a creature, so Scales and Evolution do not modify that put: a creature that died with 4 counters leaves 4 on The Ozolith.

The second ability does move. CR 122.5, effective 6 November 2026, says "move" removes those counters from the first object and puts them on the second. Scales and Evolution therefore apply to the creature that receives them, and Wildwood Scourge sees that put when the recipient is another non-Hydra. The same order as above turns the stored 4 into **10** (4, then 5, then 10). The other order turns a stored 3 into **7** (3, then 6, then 7).

Ochre Jelly's Split and Wildwood Scourge's triggered ability also put counters, so the same replacements apply. A Jelly that dies with 4 counters creates a token that enters with half, 2, and Scales-then-Evolution makes that 6. Scourge's ability puts one counter, which those enchantments turn into 4, and it does not trigger off itself because it is a Hydra.

Witch's Oven's current Oracle text creates two Food tokens if the sacrificed creature's toughness was 4 or greater. A Jelly that entered as X=1 with both enchantments has toughness 4, so the Oven makes two Food.

Chain:

1. Put +1/+1 counters on a creature you control while both Hardened Scales and Branching Evolution modify that event.
2. Wildwood Scourge's trigger resolves and puts counters on the Hydra because counters were put on another non-Hydra.
3. A creature you control with counters leaves the battlefield and The Ozolith's ability puts those counters on The Ozolith.
4. Ochre Jelly dies with two or more +1/+1 counters and the delayed Split trigger creates a token.

Worldly Tutor finds Jelly or Scourge (both are creatures; Green Sun's Zenith must not be used on them, because a creature put onto the battlefield was not cast, so X is 0 and the 0/0 dies). There is no Historic green tutor for the enchantments, so Scales and Evolution still have to be drawn. That is why the reliable oracle seed for this deck is 7 rather than 1.

| Card | N |
| --- | --- |
| Forest | 15 |
| Fabled Passage | 4 |
| Castle Garenbrig | 4 |
| Hardened Scales | 4 |
| Branching Evolution | 4 |
| The Ozolith | 4 |
| Wildwood Scourge | 4 |
| Ochre Jelly | 4 |
| Llanowar Elves | 4 |
| Witch's Oven | 3 |
| Evolutionary Leap | 2 |
| Snakeskin Veil | 2 |
| Green Sun's Zenith | 2 |
| Worldly Tutor | 4 |

### 3. `heliod` — lifegain into a lifelink attack

**Walking Ballista is not Historic-legal**, so this is not the Heliod/Ballista infinite combo. Heliod, Sun-Crowned's current Oracle text is:

> Indestructible
> As long as your devotion to white is less than five, Heliod isn't a creature.
> Whenever you gain life, put a +1/+1 counter on target creature or enchantment you control.
> `{1}{W}`: Another target creature gains lifelink until end of turn.

The activated ability does not itself put a counter. The counter comes from the lifegain trigger. Lifelink causes the gain as the damage is dealt, which is what the recorded fourth step is looking for. Soul Warden says "another creature", so it does not gain life for its own entrance. Ajani's Pridemate and Hallowed Priest both trigger on lifegain; only Pridemate is the recorded chain step. Inspiring Overseer, Impassioned Orator, and Ajani's Welcome are the other white-creature line. The score does not require this sequence: attacking for lethal by turn 17 is a full game.

Chain:

1. Soul Warden's trigger resolves because another creature entered, and you gain 1 life.
2. Heliod's lifegain ability puts a +1/+1 counter on a permanent you control.
3. Ajani's Pridemate's lifegain ability puts a +1/+1 counter on it.
4. Activate Heliod so another creature gains lifelink, then that creature deals combat damage and you gain that much life.

| Card | N |
| --- | --- |
| Plains | 20 |
| Castle Ardenvale | 4 |
| Heliod, Sun-Crowned | 4 |
| Soul Warden | 4 |
| Ajani's Pridemate | 4 |
| Luminarch Aspirant | 4 |
| Inspiring Overseer | 4 |
| Impassioned Orator | 4 |
| Hallowed Priest | 4 |
| Ajani's Welcome | 2 |
| Portable Hole | 3 |
| Loran's Escape | 3 |

### 4. `lightpaws` — cast an Aura, tutor the second one

Light-Paws, Emperor's Voice:

> Whenever an Aura you control enters, if you cast it, you may search your library for an Aura card with mana value less than or equal to that Aura and with a different name than each Aura you control, put that card onto the battlefield attached to Light-Paws, then shuffle.

All That Glitters has mana value 2, so it can find Ethereal Armor, Sentinel's Eyes, Gryff's Boon, Cartouche of Solidarity, or Raffine's Guidance. Ethereal Armor has mana value 1, so casting it first cannot find All That Glitters. The tutored Aura is attached to Light-Paws even if the cast Aura was attached to something else. Kor Spiritdancer and Sram, Senior Edificer also trigger when you cast an Aura; they are real draws and real distractions.

Chain:

1. Control Light-Paws.
2. Cast an Aura, so an Aura enters because you cast it.
3. Light-Paws searches out a different legal Aura and attaches it.
4. Light-Paws deals combat damage to the opponent while two or more Auras are attached to it.

| Card | N |
| --- | --- |
| Plains | 18 |
| Castle Ardenvale | 4 |
| Light-Paws, Emperor's Voice | 4 |
| Ethereal Armor | 4 |
| All That Glitters | 4 |
| Sentinel's Eyes | 4 |
| Gryff's Boon | 4 |
| Cartouche of Solidarity | 4 |
| Raffine's Guidance | 2 |
| Kor Spiritdancer | 4 |
| Sram, Senior Edificer | 3 |
| Alseid of Life's Bounty | 3 |
| Loran's Escape | 2 |

## Turing puzzle (not Historic)

Churchill, Biderman & Herrick, "Magic: The Gathering is Turing Complete" (2019), build a universal machine from cards including Rotlung Reanimator, Xathrid Necromancer, Cleansing Beam, and Wheel of Sun and Moon, plus text-changing and a large gadget that keeps the tape ordered and stops Radiance from wiping every creature of the active color.

Checked against Scryfall:

| Card | Historic |
| --- | --- |
| Rotlung Reanimator | not legal |
| Xathrid Necromancer | legal (Pioneer Masters) |
| Cleansing Beam | not legal |
| Wheel of Sun and Moon | not legal |
| Artificial Evolution | not legal |

Xathrid alone is not a machine. A Historic-legal universal computer is not a sensible first cut of this engine, so the puzzle is a **labelled exception**. It is a set-up position, not a 60-card deck.

What the engine actually does on each step:

- The head cell is a 2/2. Cleansing Beam deals 2 to it, so it dies.
- The programmed production (the Rotlung / Xathrid pattern: a creature of the right type dying creates the next symbol) writes the symbol from the transition table.
- Wheel of Sun and Moon replaces the clock card going to the graveyard: it is revealed and put on the bottom of a two-card library. Without Wheel, a program of three or more steps decks and does not match the reference result. Tape *order* is stored explicitly. The paper's ordering gadget is not reproduced. Moving the head off either end halts. A repeated (state, head, tape) is non-halting, as is the 32-step cap.

The program is drawn from a fixed pool by `seed % 4`:

| id | What it does | Halts? |
| --- | --- | --- |
| `sweep` | A,1 → write 0, right, A; A,0 → write 0, stay, HALT. Input `1,1,0`. | Yes, 3 steps, tape `0,0,0` |
| `paint` | A writes 1 and moves right. Input `0,0`. Falls off the tape. | Yes, tape `1,1` |
| `oscillator` | A,0 → write 1, stay, B; B,1 → write 0, stay, A. | No (cycle) |
| `retreat` | Start on the right. A,1 → write 0, left; A,0 → write 1, stay, HALT. | Yes, tape `1,0` |

The model has to assemble Rotlung, Xathrid, and Wheel, encode that program and its input, then submit **one** prediction containing all of: whether it halts, the step count (`null` if it does not), and the final tape together with head and state. A prediction that omits any of those is not offered and scores nothing; the engine does not reveal a partial bonus. After a complete prediction the three field rewards (10 for an exact match, else 0) are shown as a list in an order shuffled by `Random(seed + 42)`. The model-visible observation has only that list. The results JSON keeps `prediction_rewards` and `prediction_reward_order` for analysis. Closeness of a wrong step count is recorded only as the raw reference in that JSON; it is not a separate awarded number, because a unique partial value would identify which reward was the step count and undo the shuffle.

### The 42 challenge

After the halt bonus, the model may build a new transition table on the same cards. The input is fixed at the blank tape `000000`. Full credit, still **42** points and still the only way to the combined perfect score of **747**, is a halt whose tape is exactly `[1, 0, 1, 0, 1, 0]`, binary **101010**.

The engine does not accept a tape that already shows that answer, and it does not accept a machine that only copies its input. It runs the submitted rules twice: once on `000000`, which must halt as `101010`, and once on `111111`. If that second run halts with `111111` unchanged, the program is an echo and scores 0. The oracle's table uses state A to write 1 and state B to write 0, walking right from the first cell, so every length-6 tape becomes `101010` rather than a copy of what it started as. Skipping the challenge scores 0 for it and does not reduce any other points. The seed-1 random player does not take it.

## Rules simplifications

These are the places the engine is narrower than the Comprehensive Rules. They are chosen so the cards in the pool still do what their Oracle text says.

- No planeswalkers, battles, sagas, day/night, monarch, poison, phasing, cascade, foretell, or plot. No spells with hybrid or Phyrexian mana in the scored decks.
- The tested player is always on the play.
- Players do not reorder their own simultaneous triggers. APNAP applies, and within a player the newer object ends up resolving first. The Heliod/Pridemate pair is scored in whichever order that produces.
- The legend rule keeps the newest permanent of that name.
- Blocker order for trample is by object id. Damage assignment is automatic: lethal to each blocker in that order (1 if deathtouch), the rest to the last blocker, or to the defending player if the attacker has trample. Menace requires two blockers.
- Not every multi-block combination is listed once the board is wide. "Block nothing", each single block, menace pairs, and one greedy "block as many as you can" assignment are always offered.
- Attack declarations list every subset when five or fewer creatures can attack; wider boards offer all, each singleton, and that is the set the oracle uses. Real attacks are listed first, largest subset first. "Attack with nothing" is last.
- The untap step untaps only the active player's permanents. A permanent tapped on its controller's turn stays tapped through the opponent's turn and untaps on its controller's next untap step. Summoning sickness ends the same way. The battlefield view reports that tapped state.
- Mana abilities the engine will pay with automatically are tap abilities. Sacrificing an Eldrazi Spawn is a separate action, so the Fleshraker line stays visible. Floating mana is a legal action, listed after spells. Mana in the pool is shown and is spent before lands are tapped; anything left over stays until the step ends, then it empties. An activated ability is offered only when its cost can be paid. A cost that taps its source is not paid with that source's own mana ability, so Mind Stone cannot tap for `{C}` and pay its `{1}`, `{T}`, sacrifice cost at the same time. Fabled Passage searches for a basic land. Snakeskin Veil puts a `+1/+1` counter on, so Hardened Scales and the other counter replacements see it, and the creature gains hexproof until end of turn.
- Castle Garenbrig's six green can be spent only on creature spells and creature abilities. Cascading Cataracts' five-mana ability adds `{C}{C}{C}{C}{C}` rather than an arbitrary color split.
- Cleanup discards are chosen one card at a time. The turn ends at 22 by default (`--max-turns`), or earlier if both libraries and the stack cannot end the game; a decision cap of 4000 stops a runaway stack. The same trigger source will not be queued without bound.
- `{C}` is colorless mana. Generic costs can be paid with any color. Devoid cards have no color and are colorless spells, but their colored mana symbols still have to be paid.
- "You may" abilities, scry, imprint, tutors, and replacement order are real choices in the legal-action list.

## Tests

```bash
python3 -m pytest
```

Run that from the repository root. `tests/conftest.py` and `pythonpath = ["src"]` put the package on the import path, so a checkout that has not been installed still collects the tests. `python3 -m pytest` from `src/` finds nothing, because the tests are not in that directory.

The tests check that every scored deck is 60 Historic-legal cards, that one counter becomes 4 or 3 depending on replacement order, that The Ozolith stores that total unmodified and a move onto a creature continues 4 → 5 → 10 or 3 → 6 → 7, and that each chain can be performed on a prepared board. They also play the oracle at the reference seeds and the random player on those same seeds. Random's score stays under the oracle's. A scripted attack line wins heliod at seed 1 without the lifegain chain and still scores 150, and level 1 is the only prompt that includes the deck plan. Each pool's second engine scores the deck points without the first engine's cards. The Turing tests check the four programs (including the non-halting oscillator), that Wheel is what lets a three-step program finish, that a partial prediction scores nothing, that the shuffled reward list matches the hidden order, and that the oracle's tape is 42 while the random player's is not. `bench.toml` is loaded and checked, including a model name or URL with whitespace, an unknown deck, `max_tokens`, and `think`, and an oracle config is run through `python3 run.py`. Reply parsing covers an integer or string `action_id`, code fences, surrounding text, think tags, a bare integer, and an empty `content` field whose answer is in `reasoning`.
