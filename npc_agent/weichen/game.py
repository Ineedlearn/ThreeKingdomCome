"""One playthrough: the player acts, everyone else acts, the day ends."""
from __future__ import annotations

from .llm import Model
from .memory import line, recall
from .minds import Minds, Thought
from .rings import ALLOCATIONS, DEFAULT, THINK_EVERY, Accounts, Rings
from .scenario import DAYS, new_world
from .world import PLAYER, Action, Event, IllegalAction

DAILY_BUDGET = 14_000.0
ACTIONS_PER_DAY = 3
DEEDS = ("give_food", "care", "steal", "invite", "leave_party", "talk", "ask_food")  # what passes between two people


class Game:
    def __init__(self, seed: int, allocation: str = DEFAULT, model: Model | None = None, daily_budget: float = DAILY_BUDGET, big_weight: float = 3.0):
        self.seed = seed
        self.world = new_world(seed)
        self.rings = Rings(self.world)
        self.accounts = Accounts(daily_budget, big_weight)
        self.minds = Minds(self.world, self.accounts, model)
        self.trace: list[Thought] = []
        self.actions_left = ACTIONS_PER_DAY
        self._met_today: set[str] = set()
        self.allocate(allocation)
        for _ in range(THINK_EVERY):  # enough saved for one thought on the first day
            self.accounts.pay_in()

    def allocate(self, allocation: str) -> None:
        """Share future income another way. Balances already paid out stay where they are."""
        self.allocation = allocation
        self.accounts.set_shares(ALLOCATIONS[allocation](self.rings, self.accounts, self.seed))

    @property
    def over(self) -> bool:
        return self.world.day > DAYS or not self.world.people[PLAYER].alive

    # ---- the player ----
    def player(self, action: Action) -> Event:
        self._check_turn()
        event = self.world.act(PLAYER, action)
        self.actions_left -= 1
        return event

    def talk(self, person: str, text: str) -> Thought:
        """Starting a conversation takes one action; going on with it that day is free."""
        if person not in self._met_today:
            self.player(Action(verb="talk", target=person))
            self._met_today.add(person)
        elif self.over or person not in {p.id for p in self.world.here(PLAYER)}:
            raise IllegalAction("这个人不在这里")
        thought = self.minds.answer(person, self.rings.ring[person], text)
        self.trace.append(thought)
        return thought

    def _check_turn(self) -> None:
        if self.over:
            raise IllegalAction("这一局已经结束")
        if not self.actions_left:
            raise IllegalAction("今天的事已经做够了，先过完这一天")

    # ---- everyone else ----
    def end_day(self) -> list[Thought]:
        if self.over:
            raise IllegalAction("这一局已经结束")
        # A fixed order, so no allocation gains from who moves first.
        today = [self.minds.act(p, self.rings.ring[p]) for p in sorted(self.rings.ring) if self.world.people[p].alive]
        self.trace += today
        self.world.end_day()
        self.rings.update(self.world)
        self.allocate(self.allocation)
        self.accounts.pay_in()
        self.actions_left = ACTIONS_PER_DAY
        self._met_today.clear()
        return today

    # ---- the end ----
    def epilogue(self) -> dict:
        """What became of the people you dealt with, and what each of them still remembers of you."""
        w = self.world
        met = {p for e in w.events if e.kind in DEEDS and PLAYER in (e.actor, e.target) for p in (e.actor, e.target)} - {PLAYER}
        died = {e.actor: e.day for e in w.events if e.kind == "death"}
        people = []
        for p in sorted(met, key=lambda p: (-self.rings.score[p], p))[:8]:
            deeds: list[Event] = []
            if p not in died:
                recalled = (w.events[i] for i in recall(w, p, self.accounts.tier(p), about="你").event_ids)
                deeds = sorted((e for e in recalled if e.kind in DEEDS and {e.actor, e.target} == {p, PLAYER}), key=lambda e: (-e.importance, -e.id))[:2]
            people.append({"name": w.name(p), "died": died.get(p), "remembers": [line(e, p, w) for e in sorted(deeds, key=lambda e: e.id)]})
        others = [p for p in w.people.values() if p.id != PLAYER]
        return {"village": len(others), "survived": sum(p.alive for p in others), "people": people}
