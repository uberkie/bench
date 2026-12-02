"""Historic Bo1 decklists. No sideboards. Each non-bot deck is built around one chain."""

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
