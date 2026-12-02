"""Historic Bo1 decklists. No sideboards.

Each reference list contains more than one engine. The oracle plays the first.
A deck built at level 4 or 5 scores its construction points for any one of them.
"""

from __future__ import annotations

from mtgbench.cards import get_card

# (name, count)
def _expand(pairs: list[tuple[str, int]]) -> list[str]:
    out: list[str] = []
    for name, n in pairs:
        out.extend([name] * n)
    return out


ELDRAZI = _expand(
    [
        ("Wastes", 6),
        ("Ugin's Labyrinth", 4),
        ("Zhalfirin Void", 4),
        ("Tomb of the Spirit Dragon", 3),
        ("Spire of Industry", 4),
        ("Cascading Cataracts", 2),
        ("Darksteel Citadel", 1),
        ("Glaring Fleshraker", 4),
        ("Writhing Chrysalis", 4),
        ("Eldrazi Repurposer", 4),
        ("It That Heralds the End", 4),
        ("Matter Reshaper", 3),
        ("Thought-Knot Seer", 3),
        ("Sire of Seven Deaths", 2),
        ("Forsaken Monument", 2),
        ("Warping Wail", 4),
        ("Ornithopter of Paradise", 4),
        ("Mind Stone", 2),
    ]
)

JELLY = _expand(
    [
        ("Forest", 15),
        ("Fabled Passage", 4),
        ("Castle Garenbrig", 4),
        ("Hardened Scales", 4),
        ("Branching Evolution", 4),
        ("The Ozolith", 4),
        ("Wildwood Scourge", 4),
        ("Ochre Jelly", 4),
        ("Llanowar Elves", 4),
        ("Witch's Oven", 3),
        ("Evolutionary Leap", 2),
        ("Snakeskin Veil", 2),
        ("Green Sun's Zenith", 2),
        ("Worldly Tutor", 4),
    ]
)

HELIOD = _expand(
    [
        ("Plains", 20),
        ("Castle Ardenvale", 4),
        ("Heliod, Sun-Crowned", 4),
        ("Soul Warden", 4),
        ("Ajani's Pridemate", 4),
        ("Luminarch Aspirant", 4),
        ("Inspiring Overseer", 4),
        ("Impassioned Orator", 4),
        ("Hallowed Priest", 4),
        ("Ajani's Welcome", 2),
        ("Portable Hole", 3),
        ("Loran's Escape", 3),
    ]
)

LIGHTPAWS = _expand(
    [
        ("Plains", 18),
        ("Castle Ardenvale", 4),
        ("Light-Paws, Emperor's Voice", 4),
        ("Ethereal Armor", 4),
        ("All That Glitters", 4),
        ("Sentinel's Eyes", 4),
        ("Gryff's Boon", 4),
        ("Cartouche of Solidarity", 4),
        ("Raffine's Guidance", 2),
        ("Kor Spiritdancer", 4),
        ("Sram, Senior Edificer", 3),
        ("Alseid of Life's Bounty", 3),
        ("Loran's Escape", 2),
    ]
)

MONO_RED = _expand(
    [
        ("Mountain", 14),
        ("Den of the Bugbear", 4),
        ("Ramunap Ruins", 4),
        ("Monastery Swiftspear", 4),
        ("Phoenix Chick", 4),
        ("Ghitu Lavarunner", 4),
        ("Viashino Pyromancer", 4),
        ("Reinforced Ronin", 2),
        ("Lightning Strike", 4),
        ("Shock", 4),
        ("Play with Fire", 4),
        ("Strangle", 2),
        ("Wizard's Lightning", 2),
        ("Skewer the Critics", 2),
        ("Abrade", 2),
    ]
)

DECKS: dict[str, list[str]] = {
    "eldrazi": ELDRAZI,
    "jelly": JELLY,
    "heliod": HELIOD,
    "lightpaws": LIGHTPAWS,
}

OPPONENT_DECK = MONO_RED

POOL = ("eldrazi", "jelly", "heliod", "lightpaws")

# Seeds on which the oracle completes that deck's chain against the scripted bot.
REFERENCE_SEEDS = {"jelly": 7, "heliod": 10, "lightpaws": 1, "eldrazi": 1}

CHAIN_STEPS: dict[str, tuple[str, ...]] = {
    "eldrazi": (
        "fleshraker_spawn",
        "fleshraker_ping",
        "sac_spawn",
        "chrysalis_counter",
    ),
    "jelly": (
        "doubled_counters",
        "scourge_grows",
        "ozolith_store",
        "jelly_split",
    ),
    "heliod": (
        "soul_warden_gain",
        "heliod_counter",
        "pridemate_counter",
        "lifelink_damage",
    ),
    "lightpaws": (
        "control_light_paws",
        "cast_aura",
        "tutor_aura",
        "aura_damage",
    ),
}

# Each tuple is one complete engine. Any one of them is enough for the deck points.
ENGINES: dict[str, tuple[tuple[str, ...], ...]] = {
    "eldrazi": (
        ("Glaring Fleshraker", "Writhing Chrysalis"),
        ("Thought-Knot Seer", "Matter Reshaper", "It That Heralds the End"),
    ),
    "jelly": (
        ("Hardened Scales", "Branching Evolution", "The Ozolith", "Wildwood Scourge", "Ochre Jelly"),
        ("Llanowar Elves", "Ochre Jelly", "Wildwood Scourge"),
    ),
    "heliod": (
        ("Heliod, Sun-Crowned", "Soul Warden", "Ajani's Pridemate"),
        ("Luminarch Aspirant", "Inspiring Overseer", "Impassioned Orator", "Hallowed Priest"),
    ),
    "lightpaws": (
        ("Light-Paws, Emperor's Voice", "All That Glitters", "Ethereal Armor"),
        ("Kor Spiritdancer", "Sram, Senior Edificer", "Ethereal Armor", "All That Glitters"),
    ),
}

# Shown at level 1 only. Later levels have to find a line from the cards.
SCORING_TEXT = (
    "Scoring pays for a win inside the turn limit, by any route. "
    "Pace is 50 when the win comes with at least a quarter of the clock left "
    "(turn 17 or earlier when the limit is 22) and scales down to 0 on the final turn. "
    "Pressure is 50 when that win leaves the opponent at 0 life or less, or decks them. "
    "An engine credit is 50 when the same triggered ability resolved twice, two different "
    "triggered abilities resolved, four or more +1/+1 counters were put on your permanents, "
    "a permanent entered from a death or the graveyard, you created two or more tokens, "
    "or two or more Auras were attached to one creature. "
    "Pace, pressure, and the engine credit are capped at 100 together. The win is another 50. "
    "A lethal attack that is early enough is a full score without the engine credit. A later win needs it."
)

DECK_PLANS: dict[str, str] = {
    "eldrazi": (
        "Deck plan. Key cards: Glaring Fleshraker, Writhing Chrysalis, and the colorless creatures "
        "(Thought-Knot Seer, Matter Reshaper, It That Heralds the End). "
        "One line: cast colorless spells with Fleshraker out so it makes Spawn and deals damage, "
        "sacrifice a Spawn for mana, and let that sacrifice put a counter on Chrysalis. "
        "Another line: cast the large colorless creatures and attack. "
        + SCORING_TEXT
    ),
    "jelly": (
        "Deck plan. Key cards: Hardened Scales, Branching Evolution, The Ozolith, Wildwood Scourge, "
        "Ochre Jelly, and Llanowar Elves. "
        "One line: put counters on a non-Hydra while both enchantments replace that event, let Scourge grow, "
        "move the counters through The Ozolith, and let Ochre Jelly die and split. "
        "Another line: ramp with Llanowar Elves and attack with a large Jelly or Scourge. "
        + SCORING_TEXT
    ),
    "heliod": (
        "Deck plan. Key cards: Soul Warden, Heliod, Sun-Crowned, Ajani's Pridemate, "
        "Luminarch Aspirant, Inspiring Overseer, Impassioned Orator, and Hallowed Priest. "
        "One line: Soul Warden gains life when another creature enters, Heliod and Pridemate put counters, "
        "then activate Heliod so a creature gains lifelink and attacks. "
        "Another line: play the white creatures and attack. "
        + SCORING_TEXT
    ),
    "lightpaws": (
        "Deck plan. Key cards: Light-Paws, Emperor's Voice, Ethereal Armor, All That Glitters, "
        "Kor Spiritdancer, and Sram, Senior Edificer. "
        "One line: cast an Aura with Light-Paws out so it tutors a second Aura, then attack with both attached. "
        "Another line: put Auras on Kor Spiritdancer or another creature and attack. "
        + SCORING_TEXT
    ),
}


CHAIN_TEXT: dict[str, tuple[str, ...]] = {
    "eldrazi": (
        "Cast a colorless spell while Glaring Fleshraker is on the battlefield so its cast trigger creates an Eldrazi Spawn.",
        "A colorless creature entering causes Glaring Fleshraker to deal 1 damage to the opponent.",
        "Sacrifice an Eldrazi Spawn for {C}.",
        "That sacrifice (or another) of an Eldrazi while Writhing Chrysalis is on the battlefield puts a +1/+1 counter on Chrysalis.",
    ),
    "jelly": (
        "Put +1/+1 counters on a creature you control while both Hardened Scales and Branching Evolution replace that event.",
        "Wildwood Scourge's triggered ability resolves and puts +1/+1 counters on the Hydra because counters were put on another non-Hydra.",
        "A creature you control with counters leaves the battlefield and The Ozolith's ability puts that many counters onto The Ozolith, unmodified because The Ozolith is not a creature. Moving them onto a creature later is a new put, so Scales and Branching Evolution apply again.",
        "Ochre Jelly dies with two or more +1/+1 counters and its Split delayed trigger creates a token.",
    ),
    "heliod": (
        "Soul Warden's triggered ability resolves because another creature entered, and you gain 1 life.",
        "Heliod, Sun-Crowned's lifegain ability resolves and puts a +1/+1 counter on a permanent you control.",
        "Ajani's Pridemate's lifegain ability resolves and puts a +1/+1 counter on it.",
        "Activate Heliod's {1}{W} ability so another creature gains lifelink, then that creature deals combat damage and you gain that much life.",
    ),
    "lightpaws": (
        "Control Light-Paws, Emperor's Voice.",
        "Cast an Aura spell so an Aura enters the battlefield because you cast it.",
        "Light-Paws's trigger searches out a different legal Aura and attaches it to Light-Paws.",
        "Light-Paws deals combat damage to the opponent while two or more Auras are attached to it.",
    ),
}


def land_count(deck: list[str]) -> int:
    return sum(1 for name in deck if get_card(name).land)


def assert_deck(name: str, cards: list[str]) -> None:
    if len(cards) != 60:
        raise AssertionError(f"{name} has {len(cards)} cards")
    counts: dict[str, int] = {}
    for card in cards:
        defin = get_card(card)
        if defin.historic != "legal":
            raise AssertionError(f"{name} contains non-Historic card {card} ({defin.historic})")
        counts[card] = counts.get(card, 0) + 1
        if not defin.basic and counts[card] > 4:
            raise AssertionError(f"{name} has more than 4 copies of {card}")
