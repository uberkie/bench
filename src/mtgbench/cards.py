"""Card definitions. Oracle text matches Scryfall as of the benchmark's construction.

Behaviors are implemented in the engine and keyed by card name. Tokens created
by those cards live here too.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class CardDef:
    name: str
    cost: str
    mv: int
    types: frozenset[str]
    subtypes: frozenset[str]
    supertypes: frozenset[str]
    oracle: str
    power: int | None
    toughness: int | None
    keywords: frozenset[str]
    colors: frozenset[str]
    historic: str  # legal, not_legal, banned
    land: bool = False
    basic: bool = False


def _c(
    name,
    cost,
    mv,
    types,
    subtypes,
    oracle,
    power=None,
    toughness=None,
    keywords=(),
    colors=(),
    historic="legal",
    supertypes=(),
    land=False,
    basic=False,
):
    return CardDef(
        name=name,
        cost=cost,
        mv=mv,
        types=frozenset(types),
        subtypes=frozenset(subtypes),
        supertypes=frozenset(supertypes),
        oracle=oracle,
        power=power,
        toughness=toughness,
        keywords=frozenset(keywords),
        colors=frozenset(colors),
        historic=historic,
        land=land,
        basic=basic,
    )


def _land(name, oracle, subtypes=(), supertypes=(), basic=False, historic="legal"):
    return _c(
        name,
        "",
        0,
        ["Land"],
        list(subtypes),
        oracle,
        historic=historic,
        supertypes=list(supertypes),
        land=True,
        basic=basic,
    )


CARDS: dict[str, CardDef] = {}


def _add(card: CardDef) -> None:
    CARDS[card.name] = card


# --- basics and lands -------------------------------------------------------

_add(_land("Forest", "{T}: Add {G}.", subtypes=["Forest"], supertypes=["Basic"], basic=True))
_add(_land("Plains", "{T}: Add {W}.", subtypes=["Plains"], supertypes=["Basic"], basic=True))
_add(_land("Mountain", "{T}: Add {R}.", subtypes=["Mountain"], supertypes=["Basic"], basic=True))
_add(_land("Wastes", "{T}: Add {C}.", supertypes=["Basic"], basic=True))
_add(
    _land(
        "Darksteel Citadel",
        "Indestructible\n{T}: Add {C}.",
        supertypes=["Artifact"],  # artifact land; types also include Artifact via engine
    )
)
# Darksteel is an artifact land. Fix types below after insert.
_add(
    _land(
        "Zhalfirin Void",
        "When this land enters, scry 1.\n{T}: Add {C}.",
    )
)
_add(
    _land(
        "Tomb of the Spirit Dragon",
        "{T}: Add {C}.\n{2}, {T}: You gain 1 life for each colorless creature you control.",
    )
)
_add(
    _land(
        "Cascading Cataracts",
        "Indestructible\n{T}: Add {C}.\n{5}, {T}: Add five mana in any combination of colors.",
    )
)
_add(
    _land(
        "Spire of Industry",
        "{T}: Add {C}.\n{T}, Pay 1 life: Add one mana of any color. Activate only if you control an artifact.",
    )
)
_add(
    _land(
        "Ugin's Labyrinth",
        "Imprint — When this land enters, you may exile a colorless card with mana value 7 or greater from your hand.\n"
        "{T}: Add {C}. If a card is exiled with this land, add {C}{C} instead.\n"
        "{T}: Return the exiled card to its owner's hand.",
    )
)
_add(
    _land(
        "Fabled Passage",
        "{T}, Sacrifice this land: Search your library for a basic land card, put it onto the battlefield tapped, then shuffle. "
        "Then if you control four or more lands, untap that land.",
    )
)
_add(
    _land(
        "Castle Garenbrig",
        "This land enters tapped unless you control a Forest.\n"
        "{T}: Add {G}.\n"
        "{2}{G}{G}, {T}: Add six {G}. Spend this mana only to cast creature spells or activate abilities of creatures.",
    )
)
_add(
    _land(
        "Castle Ardenvale",
        "This land enters tapped unless you control a Plains.\n"
        "{T}: Add {W}.\n"
        "{2}{W}{W}, {T}: Create a 1/1 white Human creature token.",
    )
)
_add(
    _land(
        "Den of the Bugbear",
        "If you control two or more other lands, this land enters tapped.\n"
        "{T}: Add {R}.\n"
        "{3}{R}: Until end of turn, this land becomes a 3/2 red Goblin creature with "
        '"Whenever this creature attacks, create a 1/1 red Goblin creature token that\'s tapped and attacking." '
        "It's still a land.",
    )
)
_add(
    _land(
        "Ramunap Ruins",
        "{T}: Add {C}.\n{T}, Pay 1 life: Add {R}.\n"
        "{2}{R}{R}, {T}, Sacrifice a Desert: This land deals 2 damage to each opponent.",
        subtypes=["Desert"],
    )
)

# Darksteel Citadel is an artifact land.
_ds = CARDS["Darksteel Citadel"]
CARDS["Darksteel Citadel"] = CardDef(
    name=_ds.name,
    cost=_ds.cost,
    mv=0,
    types=frozenset(["Land", "Artifact"]),
    subtypes=_ds.subtypes,
    supertypes=frozenset(),
    oracle=_ds.oracle,
    power=None,
    toughness=None,
    keywords=frozenset(["Indestructible"]),
    colors=frozenset(),
    historic="legal",
    land=True,
    basic=False,
)

# --- Eldrazi deck ------------------------------------------------------------

_add(
    _c(
        "Glaring Fleshraker",
        "{2}{C}",
        3,
        ["Creature"],
        ["Eldrazi", "Drone"],
        "Whenever you cast a colorless spell, create a 0/1 colorless Eldrazi Spawn creature token with "
        '"Sacrifice this token: Add {C}."\n'
        "Whenever another colorless creature you control enters, this creature deals 1 damage to each opponent.",
        2,
        2,
    )
)
_add(
    _c(
        "Writhing Chrysalis",
        "{2}{R}{G}",
        4,
        ["Creature"],
        ["Eldrazi", "Drone"],
        "Devoid (This card has no color.)\n"
        'When you cast this spell, create two 0/1 colorless Eldrazi Spawn creature tokens with "Sacrifice this token: Add {C}."\n'
        "Reach\n"
        "Whenever you sacrifice another Eldrazi, put a +1/+1 counter on this creature.",
        2,
        3,
        keywords=["Reach", "Devoid"],
        colors=(),  # devoid
    )
)
_add(
    _c(
        "Eldrazi Repurposer",
        "{2}{G}",
        3,
        ["Creature"],
        ["Eldrazi", "Drone"],
        "Devoid (This card has no color.)\n"
        'When you cast this spell and when this creature dies, create a 0/1 colorless Eldrazi Spawn creature token with "Sacrifice this token: Add {C}."',
        3,
        3,
        keywords=["Devoid"],
        colors=(),
    )
)
_add(
    _c(
        "It That Heralds the End",
        "{1}{C}",
        2,
        ["Creature"],
        ["Eldrazi", "Drone"],
        "Colorless spells you cast with mana value 7 or greater cost {1} less to cast.\n"
        "Other colorless creatures you control get +1/+1.",
        2,
        2,
    )
)
_add(
    _c(
        "Matter Reshaper",
        "{2}{C}",
        3,
        ["Creature"],
        ["Eldrazi"],
        "When this creature dies, reveal the top card of your library. You may put that card onto the battlefield if it's a permanent card with mana value 3 or less. Otherwise, put that card into your hand.",
        3,
        2,
    )
)
_add(
    _c(
        "Thought-Knot Seer",
        "{3}{C}",
        4,
        ["Creature"],
        ["Eldrazi"],
        "When this creature enters, target opponent reveals their hand. You choose a nonland card from it and exile that card.\n"
        "When this creature leaves the battlefield, target opponent draws a card.",
        4,
        4,
    )
)
_add(
    _c(
        "Sire of Seven Deaths",
        "{7}",
        7,
        ["Creature"],
        ["Eldrazi"],
        "Reach, first strike\nVigilance, menace\nTrample, lifelink\nWard—Pay 7 life.",
        7,
        7,
        keywords=["Reach", "First strike", "Vigilance", "Menace", "Trample", "Lifelink", "Ward"],
    )
)
_add(
    _c(
        "Forsaken Monument",
        "{5}",
        5,
        ["Artifact"],
        [],
        "Colorless creatures you control get +2/+2.\n"
        "Whenever you tap a permanent for {C}, add an additional {C}.\n"
        "Whenever you cast a colorless spell, you gain 2 life.",
        supertypes=["Legendary"],
    )
)
_add(
    _c(
        "Warping Wail",
        "{1}{C}",
        2,
        ["Instant"],
        [],
        "Choose one —\n"
        "• Exile target creature with power or toughness 1 or less.\n"
        "• Counter target sorcery spell.\n"
        '• Create a 1/1 colorless Eldrazi Scion creature token. It has "Sacrifice this token: Add {C}."',
    )
)
_add(
    _c(
        "Ornithopter of Paradise",
        "{2}",
        2,
        ["Artifact", "Creature"],
        ["Thopter"],
        "Flying\n{T}: Add one mana of any color.",
        0,
        2,
        keywords=["Flying"],
    )
)
_add(
    _c(
        "Mind Stone",
        "{2}",
        2,
        ["Artifact"],
        [],
        "{T}: Add {C}.\n{1}, {T}, Sacrifice this artifact: Draw a card.",
    )
)

# --- Counters deck -----------------------------------------------------------

_add(
    _c(
        "Ochre Jelly",
        "{X}{G}",
        1,
        ["Creature"],
        ["Ooze"],
        "Trample\n"
        "This creature enters with X +1/+1 counters on it.\n"
        "Split — When this creature dies, if it had two or more +1/+1 counters on it, create a token that's a copy of it at the beginning of the next end step. The token enters with half that many +1/+1 counters on it, rounded down.",
        0,
        0,
        keywords=["Trample"],
        colors=["G"],
    )
)
_add(
    _c(
        "Hardened Scales",
        "{G}",
        1,
        ["Enchantment"],
        [],
        "If one or more +1/+1 counters would be put on a creature you control, that many plus one +1/+1 counters are put on it instead.",
        colors=["G"],
    )
)
_add(
    _c(
        "Branching Evolution",
        "{2}{G}",
        3,
        ["Enchantment"],
        [],
        "If one or more +1/+1 counters would be put on a creature you control, twice that many +1/+1 counters are put on that creature instead.",
        colors=["G"],
    )
)
_add(
    _c(
        "The Ozolith",
        "{1}",
        1,
        ["Artifact"],
        [],
        "Whenever a creature you control leaves the battlefield, if it had counters on it, put those counters on The Ozolith.\n"
        "At the beginning of combat on your turn, if The Ozolith has counters on it, you may move all counters from The Ozolith onto target creature.",
        supertypes=["Legendary"],
    )
)
_add(
    _c(
        "Wildwood Scourge",
        "{X}{G}",
        1,
        ["Creature"],
        ["Hydra"],
        "This creature enters with X +1/+1 counters on it.\n"
        "Whenever one or more +1/+1 counters are put on another non-Hydra creature you control, put a +1/+1 counter on this creature.",
        0,
        0,
        colors=["G"],
    )
)
_add(
    _c(
        "Llanowar Elves",
        "{G}",
        1,
        ["Creature"],
        ["Elf", "Druid"],
        "{T}: Add {G}.",
        1,
        1,
        colors=["G"],
    )
)
_add(
    _c(
        "Elvish Mystic",
        "{G}",
        1,
        ["Creature"],
        ["Elf", "Druid"],
        "{T}: Add {G}.",
        1,
        1,
        colors=["G"],
    )
)
_add(
    _c(
        "Servant of the Scale",
        "{G}",
        1,
        ["Creature"],
        ["Human", "Soldier"],
        "This creature enters with a +1/+1 counter on it.\n"
        "When this creature dies, put X +1/+1 counters on target creature you control, where X is the number of +1/+1 counters on this creature.",
        0,
        0,
        colors=["G"],
    )
)
_add(
    _c(
        "Witch's Oven",
        "{1}",
        1,
        ["Artifact"],
        [],
        '{T}, Sacrifice a creature: Create a Food token. If the sacrificed creature\'s toughness was 4 or greater, create two Food tokens instead. '
        '(They\'re artifacts with "{2}, {T}, Sacrifice this token: You gain 3 life.")',
    )
)
_add(
    _c(
        "Evolutionary Leap",
        "{1}{G}",
        2,
        ["Enchantment"],
        [],
        "{G}, Sacrifice a creature: Reveal cards from the top of your library until you reveal a creature card. Put that card into your hand and the rest on the bottom of your library in a random order.",
        colors=["G"],
    )
)
_add(
    _c(
        "Snakeskin Veil",
        "{G}",
        1,
        ["Instant"],
        [],
        "Put a +1/+1 counter on target creature you control. It gains hexproof until end of turn.",
        colors=["G"],
    )
)
_add(
    _c(
        "Green Sun's Zenith",
        "{X}{G}",
        1,
        ["Sorcery"],
        [],
        "Search your library for a green creature card with mana value X or less, put it onto the battlefield, then shuffle. Shuffle Green Sun's Zenith into its owner's library.",
        colors=["G"],
    )
)
_add(
    _c(
        "Worldly Tutor",
        "{G}",
        1,
        ["Instant"],
        [],
        "Search your library for a creature card, reveal it, then shuffle and put the card on top.",
        colors=["G"],
    )
)

# Not played. Recorded so the legality report can name the card the owner asked for.
_add(
    _c(
        "Managorger Hydra",
        "{2}{G}",
        3,
        ["Creature"],
        ["Hydra"],
        "Trample\nWhenever a player casts a spell, put a +1/+1 counter on this creature.",
        1,
        1,
        keywords=["Trample"],
        colors=["G"],
        historic="not_legal",
    )
)

# --- Heliod deck -------------------------------------------------------------

_add(
    _c(
        "Heliod, Sun-Crowned",
        "{2}{W}",
        3,
        ["Enchantment", "Creature"],
        ["God"],
        "Indestructible\n"
        "As long as your devotion to white is less than five, Heliod isn't a creature.\n"
        "Whenever you gain life, put a +1/+1 counter on target creature or enchantment you control.\n"
        "{1}{W}: Another target creature gains lifelink until end of turn.",
        5,
        5,
        keywords=["Indestructible"],
        colors=["W"],
        supertypes=["Legendary"],
    )
)
_add(
    _c(
        "Soul Warden",
        "{W}",
        1,
        ["Creature"],
        ["Human", "Cleric"],
        "Whenever another creature enters, you gain 1 life.",
        1,
        1,
        colors=["W"],
    )
)
_add(
    _c(
        "Ajani's Pridemate",
        "{1}{W}",
        2,
        ["Creature"],
        ["Cat", "Soldier"],
        "Whenever you gain life, put a +1/+1 counter on this creature.",
        2,
        2,
        colors=["W"],
    )
)
_add(
    _c(
        "Luminarch Aspirant",
        "{1}{W}",
        2,
        ["Creature"],
        ["Human", "Cleric"],
        "At the beginning of combat on your turn, put a +1/+1 counter on target creature you control.",
        1,
        1,
        colors=["W"],
    )
)
_add(
    _c(
        "Inspiring Overseer",
        "{2}{W}",
        3,
        ["Creature"],
        ["Angel", "Cleric"],
        "Flying\nWhen this creature enters, you gain 1 life and draw a card.",
        2,
        1,
        keywords=["Flying"],
        colors=["W"],
    )
)
_add(
    _c(
        "Impassioned Orator",
        "{1}{W}",
        2,
        ["Creature"],
        ["Human", "Cleric"],
        "Whenever another creature you control enters, you gain 1 life.",
        2,
        2,
        colors=["W"],
    )
)
_add(
    _c(
        "Hallowed Priest",
        "{1}{W}",
        2,
        ["Creature"],
        ["Human", "Cleric"],
        "Whenever you gain life, put a +1/+1 counter on this creature.",
        1,
        1,
        colors=["W"],
    )
)
_add(
    _c(
        "Ajani's Welcome",
        "{W}",
        1,
        ["Enchantment"],
        [],
        "Whenever a creature you control enters, you gain 1 life.",
        colors=["W"],
    )
)
_add(
    _c(
        "Portable Hole",
        "{W}",
        1,
        ["Artifact"],
        [],
        "When this artifact enters, exile target nonland permanent an opponent controls with mana value 2 or less until this artifact leaves the battlefield.",
        colors=["W"],
    )
)
_add(
    _c(
        "Loran's Escape",
        "{W}",
        1,
        ["Instant"],
        [],
        "Target artifact or creature gains hexproof and indestructible until end of turn. Scry 1.",
        colors=["W"],
    )
)

# Walking Ballista is not on Arena / not Historic-legal. Not in any deck.
_add(
    _c(
        "Walking Ballista",
        "{X}{X}",
        0,
        ["Artifact", "Creature"],
        ["Construct"],
        "This creature enters with X +1/+1 counters on it.\n"
        "Remove a +1/+1 counter from this creature: It deals 1 damage to any target.",
        0,
        0,
        historic="not_legal",
    )
)

# --- Light-Paws deck ---------------------------------------------------------

_add(
    _c(
        "Light-Paws, Emperor's Voice",
        "{1}{W}",
        2,
        ["Creature"],
        ["Fox", "Advisor"],
        "Whenever an Aura you control enters, if you cast it, you may search your library for an Aura card with mana value less than or equal to that Aura and with a different name than each Aura you control, put that card onto the battlefield attached to Light-Paws, then shuffle.",
        2,
        2,
        colors=["W"],
        supertypes=["Legendary"],
    )
)
_add(
    _c(
        "Ethereal Armor",
        "{W}",
        1,
        ["Enchantment"],
        ["Aura"],
        "Enchant creature\nEnchanted creature gets +1/+1 for each enchantment you control and has first strike.",
        colors=["W"],
    )
)
_add(
    _c(
        "All That Glitters",
        "{1}{W}",
        2,
        ["Enchantment"],
        ["Aura"],
        "Enchant creature\nEnchanted creature gets +1/+1 for each artifact and/or enchantment you control.",
        colors=["W"],
    )
)
_add(
    _c(
        "Sentinel's Eyes",
        "{W}",
        1,
        ["Enchantment"],
        ["Aura"],
        "Enchant creature\nEnchanted creature gets +1/+1 and has vigilance.\n"
        "Escape—{W}, Exile two other cards from your graveyard.",
        colors=["W"],
        keywords=["Escape"],
    )
)
_add(
    _c(
        "Gryff's Boon",
        "{W}",
        1,
        ["Enchantment"],
        ["Aura"],
        "Enchant creature\nEnchanted creature gets +1/+0 and has flying.\n"
        "{3}{W}: Return this card from your graveyard to the battlefield attached to target creature. Activate only as a sorcery.",
        colors=["W"],
    )
)
_add(
    _c(
        "Cartouche of Solidarity",
        "{W}",
        1,
        ["Enchantment"],
        ["Aura", "Cartouche"],
        "Enchant creature you control\n"
        "When this Aura enters, create a 1/1 white Warrior creature token with vigilance.\n"
        "Enchanted creature gets +1/+1 and has first strike.",
        colors=["W"],
    )
)
_add(
    _c(
        "Raffine's Guidance",
        "{W}",
        1,
        ["Enchantment"],
        ["Aura"],
        "Enchant creature\nEnchanted creature gets +1/+1.\n"
        "You may cast this card from your graveyard by paying {2}{W} rather than paying its mana cost.",
        colors=["W"],
    )
)
_add(
    _c(
        "Kor Spiritdancer",
        "{1}{W}",
        2,
        ["Creature"],
        ["Kor", "Wizard"],
        "This creature gets +2/+2 for each Aura attached to it.\nWhenever you cast an Aura spell, you may draw a card.",
        0,
        2,
        colors=["W"],
    )
)
_add(
    _c(
        "Sram, Senior Edificer",
        "{1}{W}",
        2,
        ["Creature"],
        ["Dwarf", "Advisor"],
        "Whenever you cast an Aura, Equipment, or Vehicle spell, draw a card.",
        2,
        2,
        colors=["W"],
        supertypes=["Legendary"],
    )
)
_add(
    _c(
        "Alseid of Life's Bounty",
        "{W}",
        1,
        ["Enchantment", "Creature"],
        ["Nymph"],
        "Lifelink\n{1}, Sacrifice this creature: Target creature or enchantment you control gains protection from the color of your choice until end of turn.",
        1,
        1,
        keywords=["Lifelink"],
        colors=["W"],
    )
)

# --- Red aggro opponent ------------------------------------------------------

_add(
    _c(
        "Monastery Swiftspear",
        "{R}",
        1,
        ["Creature"],
        ["Human", "Monk"],
        "Haste\nProwess",
        1,
        2,
        keywords=["Haste", "Prowess"],
        colors=["R"],
    )
)
_add(
    _c(
        "Phoenix Chick",
        "{R}",
        1,
        ["Creature"],
        ["Phoenix"],
        "Flying, haste\nThis creature can't block.\n"
        "Whenever you attack with three or more creatures, you may pay {R}{R}. If you do, return this card from your graveyard to the battlefield tapped and attacking with a +1/+1 counter on it.",
        1,
        1,
        keywords=["Flying", "Haste"],
        colors=["R"],
    )
)
_add(
    _c(
        "Ghitu Lavarunner",
        "{R}",
        1,
        ["Creature"],
        ["Human", "Wizard"],
        "As long as there are two or more instant and/or sorcery cards in your graveyard, this creature gets +1/+0 and has haste.",
        1,
        2,
        colors=["R"],
    )
)
_add(
    _c(
        "Viashino Pyromancer",
        "{1}{R}",
        2,
        ["Creature"],
        ["Lizard", "Wizard"],
        "When this creature enters, it deals 2 damage to target player or planeswalker.",
        2,
        1,
        colors=["R"],
    )
)
_add(
    _c(
        "Reinforced Ronin",
        "{R}",
        1,
        ["Artifact", "Creature"],
        ["Human", "Samurai"],
        "Haste\nAt the beginning of your end step, return this creature to its owner's hand.\n"
        "Channel — {1}{R}, Discard this card: Draw a card.",
        2,
        2,
        keywords=["Haste"],
        colors=["R"],
    )
)
_add(_c("Lightning Strike", "{1}{R}", 2, ["Instant"], [], "Lightning Strike deals 3 damage to any target.", colors=["R"]))
_add(_c("Shock", "{R}", 1, ["Instant"], [], "Shock deals 2 damage to any target.", colors=["R"]))
_add(
    _c(
        "Play with Fire",
        "{R}",
        1,
        ["Instant"],
        [],
        "Play with Fire deals 2 damage to any target. If a player is dealt damage this way, scry 1.",
        colors=["R"],
    )
)
_add(
    _c(
        "Strangle",
        "{R}",
        1,
        ["Sorcery"],
        [],
        "Strangle deals 3 damage to target creature or planeswalker.",
        colors=["R"],
    )
)
_add(
    _c(
        "Wizard's Lightning",
        "{2}{R}",
        3,
        ["Instant"],
        [],
        "This spell costs {2} less to cast if you control a Wizard.\nWizard's Lightning deals 3 damage to any target.",
        colors=["R"],
    )
)
_add(
    _c(
        "Skewer the Critics",
        "{2}{R}",
        3,
        ["Sorcery"],
        [],
        "Spectacle {R}\nSkewer the Critics deals 3 damage to any target.",
        colors=["R"],
        keywords=["Spectacle"],
    )
)
_add(
    _c(
        "Abrade",
        "{1}{R}",
        2,
        ["Instant"],
        [],
        "Choose one —\n• Abrade deals 3 damage to target creature.\n• Destroy target artifact.",
        colors=["R"],
    )
)

# --- Tokens ------------------------------------------------------------------

_add(
    _c(
        "Eldrazi Spawn",
        "",
        0,
        ["Creature"],
        ["Eldrazi", "Spawn"],
        'Sacrifice this token: Add {C}.',
        0,
        1,
    )
)
_add(
    _c(
        "Eldrazi Scion",
        "",
        0,
        ["Creature"],
        ["Eldrazi", "Scion"],
        'Sacrifice this token: Add {C}.',
        1,
        1,
    )
)
_add(
    _c(
        "Food",
        "",
        0,
        ["Artifact"],
        ["Food"],
        "{2}, {T}, Sacrifice this artifact: You gain 3 life.",
    )
)
_add(_c("Human", "", 0, ["Creature"], ["Human"], "", 1, 1, colors=["W"]))
_add(_c("Warrior", "", 0, ["Creature"], ["Warrior"], "Vigilance", 1, 1, keywords=["Vigilance"], colors=["W"]))
_add(_c("Goblin", "", 0, ["Creature"], ["Goblin"], "", 1, 1, colors=["R"]))

# --- Turing-machine exception cards (not a Historic deck) -------------------

_add(
    _c(
        "Rotlung Reanimator",
        "{2}{B}",
        3,
        ["Creature"],
        ["Zombie", "Cleric"],
        "Whenever this creature or another Cleric dies, create a 2/2 black Zombie creature token.",
        2,
        2,
        colors=["B"],
        historic="not_legal",
    )
)
_add(
    _c(
        "Xathrid Necromancer",
        "{2}{B}",
        3,
        ["Creature"],
        ["Human", "Wizard"],
        "Whenever this creature or another Human creature you control dies, create a tapped 2/2 black Zombie creature token.",
        2,
        2,
        colors=["B"],
        historic="legal",
    )
)
_add(
    _c(
        "Cleansing Beam",
        "{4}{R}",
        5,
        ["Instant"],
        [],
        "Radiance — Cleansing Beam deals 2 damage to target creature and each other creature that shares a color with it.",
        colors=["R"],
        historic="not_legal",
        keywords=["Radiance"],
    )
)
_add(
    _c(
        "Wheel of Sun and Moon",
        "{G/W}{G/W}",
        2,
        ["Enchantment"],
        ["Aura"],
        "Enchant player\n"
        "If a card would be put into enchanted player's graveyard from anywhere, instead that card is revealed and put on the bottom of that player's library.",
        colors=["G", "W"],
        historic="not_legal",
    )
)
_add(
    _c(
        "Artificial Evolution",
        "{U}",
        1,
        ["Instant"],
        [],
        "Change the text of target spell or permanent by replacing all instances of one creature type with another. "
        "The new creature type can't be Wall. (This effect lasts indefinitely.)",
        colors=["U"],
        historic="not_legal",
    )
)
_add(_c("Zombie", "", 0, ["Creature"], ["Zombie"], "", 2, 2, colors=["B"]))
_add(_c("Tape Cell", "", 0, ["Creature"], ["Cleric"], "A puzzle tape cell. Symbol and state are creature types.", 2, 2))


def get_card(name: str) -> CardDef:
    if name not in CARDS:
        raise KeyError(name)
    return CARDS[name]


def is_colorless_card(card: CardDef) -> bool:
    return not card.colors


def is_land_name(name: str) -> bool:
    return "Land" in get_card(name).types


PERMANENT_TYPES = frozenset({"Creature", "Land", "Artifact", "Enchantment", "Planeswalker", "Battle"})


def is_permanent_card(card: CardDef) -> bool:
    return bool(card.types & PERMANENT_TYPES)
