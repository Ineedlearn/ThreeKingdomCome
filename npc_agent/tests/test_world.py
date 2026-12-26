import pytest

from weichen.game import Game
from weichen.minds import rule_action
from weichen.scenario import SCRIPTS, new_world, play_script
from weichen.world import PLAYER, Action, IllegalAction


def play(seed: int, script: str = "散粮", days: int = 30, **kw) -> Game:
    game = Game(seed, **kw)
    while game.world.day <= days and not game.over:
        play_script(game.world, SCRIPTS[script])
        game.end_day()
    return game


def history(game: Game) -> list:
    return [(e.day, e.text, sorted(e.witnesses), sorted(e.heard.items())) for e in game.world.events]


def test_same_seed_same_story():
    assert history(play(7)) == history(play(7))
    assert history(play(7)) != history(play(8))


@pytest.mark.parametrize("script", SCRIPTS)
def test_a_month_keeps_the_books_straight(script):
    game = play(3, script)
    dead: dict[str, int] = {}
    for e in game.world.events:
        assert e.actor not in dead, f"{e.text}：死者还在行动"
        if e.kind == "death":
            dead[e.actor] = e.day
    for p in game.world.people.values():
        assert p.food >= 0 and 0 <= p.health <= 100 and 0 <= p.stamina <= 10
        assert p.alive == (p.id not in dead)
    alive = sum(p.alive for p in game.world.people.values())
    assert alive >= 25, "规则行动应该能让大多数人活下来"


def test_a_refused_action_changes_nothing():
    w = new_world(1)
    before = [(p.food, p.stamina, dict(p.trust)) for p in w.people.values()], len(w.events)
    for actor, action in [
        (PLAYER, Action(verb="give_food", target="ahe", amount=9)),
        (PLAYER, Action(verb="give_food", target="laoqiu")),  # at the ferry
        (PLAYER, Action(verb="give_food", target="nobody")),
        (PLAYER, Action(verb="invite", target="mengda")),
        (PLAYER, Action(verb="care", target="ahe")),
        ("ahe", Action(verb="steal", target="mengda")),
        ("ahe", Action(verb="tell", target="mengda", event_id=999)),
    ]:
        with pytest.raises(IllegalAction):
            w.act(actor, action)
    assert before == ([(p.food, p.stamina, dict(p.trust)) for p in w.people.values()], len(w.events))


def test_nobody_can_pass_on_what_they_do_not_know():
    w = new_world(1)
    w.log("give_food", "laoqiu", "p01", "渡口的私事", 4, place="ferry")
    secret = w.events[-1]
    secret.witnesses = {"laoqiu", "p01"}
    with pytest.raises(IllegalAction):
        w.act("ahe", Action(verb="tell", target="mengda", event_id=secret.id))


def test_telling_spreads_knowledge_with_its_source():
    w = new_world(1)
    e = w.act(PLAYER, Action(verb="give_food", target="ahe"))
    e.witnesses = {PLAYER, "ahe"}
    assert not e.known_to("mengda")
    w.act("ahe", Action(verb="tell", target="mengda", event_id=e.id))
    assert e.known_to("mengda") and e.heard["mengda"] == (1, "ahe")


def test_another_persons_death_does_not_end_the_game():
    game = Game(1)
    w = game.world
    w.people["ahe"].food, w.people["ahe"].health = 0, 1
    w.end_day()
    assert not w.people["ahe"].alive and w.people[PLAYER].alive and not game.over


def test_the_ending_shows_only_what_each_person_can_still_recall():
    rich, poor = (play(3, "散粮", allocation=a).epilogue() for a in ("保底加码", "只给最近 3 人"))
    assert rich["survived"] == poor["survived"] and [p["name"] for p in rich["people"]] == [p["name"] for p in poor["people"]]
    alive = [p for p in rich["people"] if not p["died"]]
    assert alive and all(p["remembers"] for p in alive)
    assert all("你" in line for p in alive for line in p["remembers"])
    assert sum(map(bool, (p["remembers"] for p in poor["people"]))) < len(alive)
    for p in rich["people"]:
        assert not (p["died"] and p["remembers"])


def test_rules_always_pick_a_legal_move():
    game = Game(11)
    for _ in range(30):
        for p in sorted(game.rings.ring):
            if game.world.people[p].alive:
                game.world.act(p, rule_action(game.world, p))  # raises if illegal
        game.world.end_day()


def test_the_player_has_three_actions_a_day_and_free_follow_ups():
    game = Game(1)
    game.talk("ahe", "你好")
    game.talk("ahe", "再问一句")
    assert game.actions_left == 2
    game.player(Action(verb="forage"))
    game.player(Action(verb="rest"))
    with pytest.raises(IllegalAction):
        game.player(Action(verb="rest"))
    game.talk("ahe", "还能接着聊")
    game.end_day()
    assert game.actions_left == 3
