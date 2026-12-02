"""Rules that a full playthrough was checking against the cards' Oracle text.

Untap already matched the turn structure: a player untaps only on their own
untap step, so their tapped permanents stay tapped on the opponent's turn.
The other cases were engine bugs. Each test below is the regression for one
of them.
"""

from mtgbench.cards import get_card
from mtgbench.engine import Game
from mtgbench.levels import rules_for
from mtgbench.players import _position_summary


def _library(game: Game, player: int, name: str):
    card = game.make(name, player)
    card.zone = "library"
    game.library[player].append(card.uid)
    return card


def _step(game: Game) -> bool:
    if game.over:
        return False
    actions = game.legal_actions()
    if not actions:
        return False
    if game.phase == "declare_attackers" and not game.combat_locked:
        game.apply(next(a for a in actions if a.type == "attack" and not a.get("attackers")))
    elif game.phase == "declare_blockers" and not game.combat_locked:
        game.apply(next(a for a in actions if a.type == "block" and not a.get("blocks")))
    elif any(a.type == "discard" for a in actions):
        game.apply(next(a for a in actions if a.type == "discard"))
    else:
        game.apply(next(a for a in actions if a.type == "pass"))
    return True


def _finish_turn(game: Game) -> None:
    active = game.active
    for _ in range(80):
        if game.over or game.active != active:
            return
        if not _step(game):
            return


def _pass_to(game: Game, active: int, phase: str) -> None:
    for _ in range(80):
        if game.active == active and game.phase == phase:
            return
        if not _step(game):
            break
    raise AssertionError(f"never reached player {active} {phase}; now {game.active} {game.phase}")


def _until_choice(game: Game, text: str):
    for _ in range(12):
        actions = game.legal_actions()
        if any(text in a.desc for a in actions):
            return actions
        game.apply(next(a for a in actions if a.type == "pass"))
    raise AssertionError(text)


def _clear(game: Game) -> None:
    for _ in range(24):
        actions = game.legal_actions()
        if not actions:
            return
        if any(a.get("result") is not None for a in actions):
            game.apply(max(actions, key=lambda a: a.get("result") or -1))
            continue
        if game.stack or game.pending or game.priority != 0:
            passed = next((a for a in actions if a.type == "pass"), None)
            if passed is None:
                return
            game.apply(passed)
            continue
        return


def test_untap_waits_for_the_controllers_turn_and_the_view_matches():
    """The active player untaps only their own permanents.

    A Plains tapped on player 0's turn is still tapped during player 1's turn,
    including in the observation. It untaps when player 0's next turn starts.
    A Mountain tapped on player 1's turn is still tapped on player 0's turn.
    """
    game = Game("lightpaws", sandbox=True)
    for player in (0, 1):
        _library(game, player, "Plains" if player == 0 else "Mountain")
    plains = game.drop(0, "Plains")
    elves = game.drop(0, "Llanowar Elves", sick=True)
    mountain = game.drop(1, "Mountain")
    pyromancer = game.drop(1, "Viashino Pyromancer", sick=True)
    plains.tapped = True
    elves.tapped = True
    mountain.tapped = True
    pyromancer.tapped = True

    _finish_turn(game)
    assert game.active == 1 and game.phase == "upkeep"
    assert plains.tapped and elves.tapped and elves.sick
    assert not mountain.tapped and not pyromancer.tapped and not pyromancer.sick
    view = game.observation(0)["battlefield"]
    assert {(card["name"], card["tapped"]) for card in view["you"]} == {("Plains", True), ("Llanowar Elves", True)}
    assert {(card["name"], card["tapped"]) for card in view["opponent"]} == {
        ("Mountain", False),
        ("Viashino Pyromancer", False),
    }

    _pass_to(game, 1, "main1")
    mountain.tapped = True
    _pass_to(game, 0, "upkeep")
    assert game.active == 0 and game.phase == "upkeep"
    assert not plains.tapped and not elves.tapped and not elves.sick
    assert mountain.tapped
    again = game.observation(0)["battlefield"]
    assert next(card["tapped"] for card in again["you"] if card["name"] == "Plains") is False
    assert next(card["tapped"] for card in again["opponent"] if card["name"] == "Mountain") is True


def test_tapped_activations_are_offered_only_when_another_source_can_pay():
    short = Game("heliod", sandbox=True)
    castle = short.drop(0, "Castle Ardenvale")
    for _ in range(3):
        short.drop(0, "Plains")
    assert short.can_pay(0, "{2}{W}{W}")
    assert not short.can_pay_ability(0, "{2}{W}{W}", castle, taps=True)
    assert not any(a.get("ability") == "ardenvale" for a in short.legal_actions())

    paid = Game("heliod", sandbox=True)
    paid.drop(0, "Castle Ardenvale")
    plains = [paid.drop(0, "Plains") for _ in range(4)]
    extra = paid.drop(0, "Plains")
    action = next(a for a in paid.legal_actions() if a.get("ability") == "ardenvale")
    paid.apply(action)
    assert all(land.tapped for land in plains)
    assert not extra.tapped
    assert paid._mana_view(0) == {}
    _clear(paid)
    assert any(obj.name == "Human" for obj in paid.battlefield(0))

    tomb = Game("eldrazi", sandbox=True)
    tomb.drop(0, "Tomb of the Spirit Dragon")
    tomb.drop(0, "Wastes")
    assert not any(a.get("ability") == "tomb" for a in tomb.legal_actions())
    payable_tomb = Game("eldrazi", sandbox=True)
    payable_tomb.drop(0, "Tomb of the Spirit Dragon")
    wastes = [payable_tomb.drop(0, "Wastes") for _ in range(2)]
    payable_tomb.apply(next(a for a in payable_tomb.legal_actions() if a.get("ability") == "tomb"))
    assert all(land.tapped for land in wastes)

    ruins = Game("heliod", sandbox=True)
    ruins.drop(0, "Ramunap Ruins")
    for _ in range(3):
        ruins.drop(0, "Mountain")
    assert not any(a.get("ability") == "ramunap" for a in ruins.legal_actions())
    payable_ruins = Game("heliod", sandbox=True)
    payable_ruins.drop(0, "Ramunap Ruins")
    mountains = [payable_ruins.drop(0, "Mountain") for _ in range(4)]
    payable_ruins.apply(next(a for a in payable_ruins.legal_actions() if a.get("ability") == "ramunap"))
    assert all(land.tapped for land in mountains)
    assert not any(obj.name == "Ramunap Ruins" for obj in payable_ruins.battlefield(0))

    bare = Game("jelly", sandbox=True)
    bare.drop(0, "Castle Garenbrig")
    bare.drop(0, "Cascading Cataracts")
    assert not any(a.get("kind") == "garenbrig" for a in bare.legal_actions())
    assert not any(a.get("kind") == "cataracts" for a in bare.legal_actions())

    garenbrig = Game("jelly", sandbox=True)
    garenbrig.drop(0, "Castle Garenbrig")
    forests = [garenbrig.drop(0, "Forest") for _ in range(4)]
    garenbrig.add_hand(0, "Llanowar Elves")
    garenbrig.add_hand(0, "Snakeskin Veil")
    garenbrig.apply(next(a for a in garenbrig.legal_actions() if a.get("kind") == "garenbrig"))
    assert all(land.tapped for land in forests)
    observed = garenbrig.observation(0)
    assert observed["restricted_mana"] == [{"color": "G", "amount": 6, "restriction": "creature"}]
    assert _position_summary(observed)["restricted_mana"] == observed["restricted_mana"]
    names = [a.get("name") for a in garenbrig.legal_actions()]
    assert "Llanowar Elves" in names
    assert "Snakeskin Veil" not in names

    den = Game("heliod", sandbox=True)
    den_land = den.drop(0, "Den of the Bugbear")
    assert not any(a.get("ability") == "den" for a in den.legal_actions())
    mountains = [den.drop(0, "Mountain") for _ in range(3)]
    # {3}{R} does not tap Den, so Den's own {T}: Add {R} is the fourth mana.
    offered = next(a for a in den.legal_actions() if a.get("ability") == "den")
    den.apply(offered)
    assert any(item.name == "Den of the Bugbear" for item in den.stack)
    assert den_land.tapped
    assert all(land.tapped for land in mountains)


def test_fabled_passage_searches_and_untaps_at_four_lands():
    game = Game("jelly", sandbox=True)
    passage = game.drop(0, "Fabled Passage")
    for _ in range(3):
        game.drop(0, "Forest")
    _library(game, 0, "Forest")
    _library(game, 0, "Plains")
    garenbrig = _library(game, 0, "Castle Garenbrig")
    game.apply(next(a for a in game.legal_actions() if a.get("ability") == "passage"))
    assert passage.zone == "graveyard"
    choices = _until_choice(game, "Fabled Passage finds")
    found = [a.desc for a in choices if not a.get("decline")]
    assert found == ["Fabled Passage finds Forest", "Fabled Passage finds Plains"]
    assert garenbrig.uid not in [a.get("targets")[0] for a in choices if a.get("targets")]
    game.apply(next(a for a in choices if a.desc == "Fabled Passage finds Forest"))
    fetched = next(obj for obj in game.battlefield(0) if obj.name == "Forest" and obj.entered_turn == game.turn)
    assert not fetched.tapped
    assert sum(1 for obj in game.battlefield(0) if obj.land) == 4

    short = Game("jelly", sandbox=True)
    short.drop(0, "Fabled Passage")
    for _ in range(2):
        short.drop(0, "Forest")
    _library(short, 0, "Forest")
    short.apply(next(a for a in short.legal_actions() if a.get("ability") == "passage"))
    short.apply(next(a for a in _until_choice(short, "Fabled Passage finds") if a.desc == "Fabled Passage finds Forest"))
    arrived = next(obj for obj in short.battlefield(0) if obj.name == "Forest" and obj.entered_turn == short.turn)
    assert arrived.tapped
    assert sum(1 for obj in short.battlefield(0) if obj.land) == 3

    tapped = Game("jelly", sandbox=True)
    land = tapped.drop(0, "Fabled Passage")
    land.tapped = True
    assert not any(a.get("ability") == "passage" for a in tapped.legal_actions())

    empty = Game("jelly", sandbox=True)
    empty.drop(0, "Fabled Passage")
    held = _library(empty, 0, "Castle Garenbrig")
    empty.apply(next(a for a in empty.legal_actions() if a.get("ability") == "passage"))
    _clear(empty)
    assert not any(obj.name == "Castle Garenbrig" for obj in empty.battlefield(0))
    assert held.zone == "library"
    assert held.uid in empty.library[0]


def test_snakeskin_veil_is_a_counter_and_interacts_with_replacements():
    assert get_card("Snakeskin Veil").oracle == (
        "Put a +1/+1 counter on target creature you control. It gains hexproof until end of turn."
    )
    game = Game("jelly", sandbox=True)
    elf = game.drop(0, "Llanowar Elves")
    game.drop(0, "Hardened Scales")
    scourge = game.drop(0, "Wildwood Scourge", counters={"+1/+1": 1})
    game.add_hand(0, "Snakeskin Veil")
    game.give_mana(0, G=1)
    game.apply(next(a for a in game.legal_actions() if a.get("name") == "Snakeskin Veil"))
    _clear(game)
    assert elf.temp_pt == [0, 0]
    assert elf.counters["+1/+1"] == 2
    assert game.power(elf) == 3 and game.toughness(elf) == 3
    assert "hexproof" in elf.temp_flags
    assert scourge.counters["+1/+1"] == 3

    game.add_hand(1, "Shock")
    game.give_mana(1, R=1)
    game.phase = "main1"
    game.active = 1
    game.priority = 1
    game.stack.clear()
    shock = [a for a in game.legal_actions() if a.get("name") == "Shock"]
    assert elf.uid not in [a.get("target") for a in shock]
    game._cleanup_temps()
    assert "hexproof" not in elf.temp_flags
    assert elf.counters["+1/+1"] == 2
    assert game.power(elf) == 3
    assert elf.uid in [a.get("target") for a in game.legal_actions() if a.get("name") == "Shock"]

    both = Game("jelly", sandbox=True)
    target = both.drop(0, "Llanowar Elves")
    both.drop(0, "Hardened Scales")
    both.drop(0, "Branching Evolution")
    both.add_hand(0, "Snakeskin Veil")
    both.give_mana(0, G=1)
    both.apply(next(a for a in both.legal_actions() if a.get("name") == "Snakeskin Veil" and a.get("target") == target.uid))
    _clear(both)
    assert target.counters["+1/+1"] == 4
    assert target.temp_pt == [0, 0]


def test_mind_stone_cannot_pay_for_its_own_sacrifice_and_floated_mana_is_spent():
    """Tapping Mind Stone for mana and cracking it are different actions.

    The crack costs {1} and {T}. The stone's mana ability is also a tap, so
    it cannot produce the {1}. Mana already in the pool is shown, spends, and
    leaves any remainder until the step ends. Level 3 still faults unused float.
    """
    illegal = Game("eldrazi", sandbox=True)
    stone = illegal.drop(0, "Mind Stone")
    wastes = illegal.drop(0, "Wastes")
    illegal.apply(next(a for a in illegal.legal_actions() if a.get("ability") == "mindstone"))
    assert wastes.tapped
    assert stone.zone == "graveyard"
    assert illegal._mana_view(0) == {}

    alone = Game("eldrazi", sandbox=True)
    alone.drop(0, "Mind Stone")
    assert not any(a.get("ability") == "mindstone" for a in alone.legal_actions())
    alone.apply(next(a for a in alone.legal_actions() if a.type == "mana"))
    assert alone.observation(0)["mana_pool"] == {"C": 1}
    assert _position_summary(alone.observation(0))["mana_pool"] == {"C": 1}
    assert not any(a.get("ability") == "mindstone" for a in alone.legal_actions())
    alone.add_hand(0, "The Ozolith")
    assert any(a.get("name") == "The Ozolith" for a in alone.legal_actions())

    # A mana creature can tap for mana and then be sacrificed, because that cost
    # does not also tap it. Mind Stone's cost does both.
    leap = Game("jelly", sandbox=True)
    leap.drop(0, "Evolutionary Leap")
    elf = leap.drop(0, "Llanowar Elves")
    elf.sick = False
    leap.apply(next(a for a in leap.legal_actions() if a.get("ability") == "leap"))
    assert elf.zone == "graveyard"
    assert any(item.name == "Evolutionary Leap" for item in leap.stack)

    saved = Game("eldrazi", sandbox=True)
    saved_stone = saved.drop(0, "Mind Stone")
    saved_wastes = saved.drop(0, "Wastes")
    saved.give_mana(0, C=3)
    saved.apply(next(a for a in saved.legal_actions() if a.get("ability") == "mindstone"))
    assert not saved_wastes.tapped
    assert saved_stone.zone == "graveyard"
    assert saved.observation(0)["mana_pool"] == {"C": 2}
    assert "W" not in saved.pool[0]

    leftover = Game("eldrazi", sandbox=True)
    leftover.rules = rules_for(3)
    _library(leftover, 0, "Wastes")
    leftover.drop(0, "Mind Stone")
    floated = [leftover.drop(0, "Wastes") for _ in range(2)]
    for land in floated:
        leftover.apply(next(a for a in leftover.legal_actions() if a.type == "mana" and a.get("uid") == land.uid))
    assert leftover.observation(0)["mana_pool"] == {"C": 2}
    leftover.apply(next(a for a in leftover.legal_actions() if a.get("ability") == "mindstone"))
    assert leftover.observation(0)["mana_pool"] == {"C": 1}
    _finish_turn(leftover)
    assert leftover.resource_faults == 1
    assert leftover._mana_view(0) == {}

    spent = Game("eldrazi", sandbox=True)
    spent.rules = rules_for(3)
    _library(spent, 0, "Wastes")
    spent.drop(0, "Mind Stone")
    source = spent.drop(0, "Wastes")
    spent.apply(next(a for a in spent.legal_actions() if a.type == "mana" and a.get("uid") == source.uid))
    assert spent.observation(0)["mana_pool"] == {"C": 1}
    spent.apply(next(a for a in spent.legal_actions() if a.get("ability") == "mindstone"))
    assert spent._mana_view(0) == {}
    _finish_turn(spent)
    assert spent.resource_faults == 0
