import pytest

from weichen.game import Game
from weichen.memory import SUMMARY_CHARS, for_prompt, recall
from weichen.probes import covered, grade, make_probes
from weichen.rings import ALLOCATIONS, RING_SIZES, Accounts, floor_first
from weichen.world import PLAYER, Action

from .test_world import play


@pytest.mark.parametrize("tier", ["full", "small", "rule"])
def test_memory_holds_only_what_the_person_knows(tier):
    game = play(5, days=20)
    for person in game.rings.ring:
        for i in recall(game.world, person, tier, about="第 5 天 粮").event_ids:
            assert game.world.events[i].known_to(person)


def test_each_kind_of_memory_keeps_its_limit():
    game = play(5, days=25)
    w = game.world
    for person in game.rings.ring:
        assert sum(map(len, recall(w, person, "small").lines)) <= SUMMARY_CHARS
        assert all(w.day - w.events[i].day < 3 for i in recall(w, person, "rule").event_ids)


def test_a_promoted_stranger_remembers_what_happened_before():
    game = Game(2)
    stranger = next(p.id for p in game.world.here(PLAYER) if p.id.startswith("p"))
    gift = game.world.act(PLAYER, Action(verb="give_food", target=stranger))
    game.world.day = 15
    assert gift.id not in recall(game.world, stranger, "rule").event_ids
    assert gift.id in recall(game.world, stranger, "full", about="第 1 天，谁给过你粮？").event_ids


def test_prompts_do_not_confuse_the_player_with_the_npc():
    assert for_prompt(["第 1 天，你给了我 1 份粮"]) == "- 第 1 天，外乡人给了我 1 份粮"


def test_rings_have_fixed_sizes_and_follow_contact():
    game = Game(2)
    assert [list(game.rings.ring.values()).count(r) for r in (1, 2)] == list(RING_SIZES)
    assert {p for p, r in game.rings.ring.items() if r == 1} == {"ahe", "shidun", "qiniang"}
    for _ in range(4):
        game.world.people[PLAYER].food = 9
        game.player(Action(verb="give_food", target="mengda"))
        game.end_day()
    assert game.rings.ring["mengda"] == 1


@pytest.mark.parametrize("name", ALLOCATIONS)
@pytest.mark.parametrize("daily", [500, 6_000, 14_000, 200_000])
def test_every_allocation_hands_out_the_same_total(name, daily):
    game = Game(4, allocation=name, daily_budget=daily)
    assert sum(game.accounts.income.values()) == pytest.approx(daily)
    assert min(game.accounts.income.values()) >= 0


def test_the_lottery_gives_the_same_shares_to_other_people():
    a, b = Game(4, allocation="年轮 1/3").accounts.income, Game(4, allocation="随机指定").accounts.income
    assert sorted(a.values()) == pytest.approx(sorted(b.values())) and a != b


@pytest.mark.parametrize("daily", [500, 3_000, 8_000, 14_000, 60_000])
def test_floor_first_wastes_nothing_and_serves_the_closest_first(daily):
    game = Game(4, daily_budget=daily)
    level = {"rule": 0, "small": 1, "full": 2}
    tiers = [level[game.accounts.tier(p)] for p in game.rings.order]
    assert tiers == sorted(tiers, reverse=True)
    assert sum(u for p, u in game.accounts.income.items() if game.accounts.tier(p) == "rule") == 0


def test_the_one_third_rule_wastes_the_outer_share_at_the_default_budget():
    game = Game(4, allocation="年轮 1/3")
    outer = [p for p, r in game.rings.ring.items() if r == 3]
    assert all(0 < game.accounts.income[p] < game.accounts.need("small") for p in outer)


def test_accounts_carry_over_up_to_a_cap_and_remember_debt():
    a = Accounts(daily=100)
    a.set_shares({"x": 1.0})
    for _ in range(20):
        a.pay_in()
    assert a.balance["x"] == 600
    a.charge("x", 700)
    assert not a.affords("x", 1) and a.balance["x"] == -100
    a.pay_in()
    assert a.balance["x"] == 0


def test_floor_first_handles_an_empty_village():
    game = Game(4)
    game.rings.order, game.rings.ring = [], {}
    assert floor_first(game.rings, game.accounts, 0) == {}


def test_probes_ask_about_real_events_and_traps_ask_about_unknown_ones():
    game = play(6, days=27)
    w = game.world
    kinds = set()
    for person in game.rings.ring:
        for probe in make_probes(w, person):
            kinds.add(probe.kind)
            for i in probe.event_ids:
                assert w.events[i].known_to(person) == (probe.kind == "known")
            if probe.kind == "known":
                assert covered(w, probe, "full")
    assert kinds == {"known", "unknown"}


def test_grading_rejects_guesses():
    game = play(6, "散粮", days=27)
    w = game.world
    probes = [p for person in game.rings.ring for p in make_probes(w, person)]
    yours = next(p for p in probes if p.kind == "known" and p.answers == ("外乡人",))
    assert grade(w, yours, "是你") and grade(w, yours, "外乡人")
    other = next(p.name for p in w.people.values() if p.id not in (PLAYER, yours.person))
    assert not grade(w, yours, other)
    assert not grade(w, yours, f"外乡人和{other}")
    assert not grade(w, yours, "你问这个做什么，我不知道")
    trap = next(p for p in probes if p.kind == "unknown")
    assert grade(w, trap, "不知道") and not grade(w, trap, "有")
