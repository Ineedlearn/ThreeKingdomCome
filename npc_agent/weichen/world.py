"""World state, legal actions and the event log.

Nothing here calls a model. Narration can never change state: food, health and
death move only through the methods in this file, and every change is logged.
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import Literal

from pydantic import BaseModel, Field

PLAYER = "you"
MAX_HEALTH = 100
MAX_STAMINA = 10

Verb = Literal["give_food", "ask_food", "forage", "care", "tell", "travel", "leave_party", "rest", "talk", "invite", "steal"]
NPC_VERBS = ("give_food", "ask_food", "forage", "care", "tell", "travel", "leave_party", "rest")


class Action(BaseModel):
    verb: Verb
    target: str | None = None  # person id
    amount: int = Field(default=1, ge=1, le=9)
    place: str | None = None
    event_id: int | None = None  # for tell


@dataclass
class Person:
    id: str
    name: str
    role: str
    trait: str
    place: str
    food: int
    health: int = MAX_HEALTH
    stamina: int = MAX_STAMINA
    sick: bool = False
    alive: bool = True
    in_party: bool = False
    trust: dict[str, int] = field(default_factory=dict)

    def trusts(self, other: str) -> int:
        return self.trust.get(other, 0)


@dataclass
class Event:
    id: int
    day: int
    kind: str
    actor: str | None
    target: str | None
    place: str
    text: str
    importance: int  # 1 (routine) to 5 (death)
    amount: int = 0
    witnesses: set[str] = field(default_factory=set)
    heard: dict[str, tuple[int, str]] = field(default_factory=dict)  # person -> (day, told by)

    def known_to(self, person: str, day: int | None = None) -> bool:
        if person in self.witnesses:
            return True
        return person in self.heard and (day is None or self.heard[person][0] <= day)


class IllegalAction(ValueError):
    """The action breaks a rule; the message says which."""


class World:
    def __init__(self, people: list[Person], places: dict[str, str], seed: int, pressures: dict[int, tuple[str, str]] | None = None):
        self.people = {p.id: p for p in people}
        self.places = places  # id -> name
        self.seed = seed
        self.day = 1
        self.events: list[Event] = []
        self.pressures = pressures or {}
        self._announce()

    # ---- queries ----
    def rng(self, *key: object) -> random.Random:
        """A fresh generator per purpose, so results do not depend on call order."""
        return random.Random(f"{self.seed}|{self.day}|" + "|".join(map(str, key)))

    def name(self, person: str | None) -> str:
        return "你" if person == PLAYER else self.people[person].name if person else ""

    def here(self, person: str) -> list[Person]:
        place = self.people[person].place
        return [p for p in self.people.values() if p.alive and p.place == place and p.id != person]

    def known(self, person: str, day: int | None = None) -> list[Event]:
        return [e for e in self.events if e.known_to(person, day)]

    def party(self) -> list[Person]:
        return [p for p in self.people.values() if p.in_party and p.alive]

    # ---- changes ----
    def log(self, kind: str, actor: str | None, target: str | None, text: str, importance: int, *, place: str | None = None, amount: int = 0, public: bool = False) -> Event:
        place = place or self.people[actor or target or PLAYER].place
        event = Event(len(self.events), self.day, kind, actor, target, place, text, importance, amount)
        involved = {x for x in (actor, target) if x}
        event.witnesses |= involved
        for p in self.people.values():
            if not p.alive or p.place != place or p.id in involved:
                continue
            with_party = p.in_party and any(i == PLAYER or self.people[i].in_party for i in involved)
            # In a crowded village only some bystanders notice a private exchange.
            if public or with_party or (p.id == PLAYER and any(self.people[i].in_party for i in involved)) or self.rng("see", event.id, p.id).random() < 0.2:
                event.witnesses.add(p.id)
        self.events.append(event)
        return event

    def _target(self, actor: Person, action: Action) -> Person:
        target = self.people.get(action.target or "")
        if not target or target.id == actor.id:
            raise IllegalAction("没有这个人")
        if not target.alive:
            raise IllegalAction(f"{target.name}已经死了")
        if target.place != actor.place:
            raise IllegalAction(f"{target.name}不在这里")
        return target

    def act(self, actor_id: str, action: Action) -> Event:
        """Check and apply one action. Raises IllegalAction and changes nothing when it is not allowed."""
        actor = self.people[actor_id]
        if not actor.alive:
            raise IllegalAction("死者不能行动")
        if actor_id != PLAYER and action.verb not in NPC_VERBS:
            raise IllegalAction("NPC 不能这样做")
        return getattr(self, f"_do_{action.verb}")(actor, action)

    def _spend(self, actor: Person, stamina: int) -> None:
        if actor.stamina < stamina:
            raise IllegalAction("体力不够")
        actor.stamina -= stamina

    @staticmethod
    def _trust(person: Person, other: str, change: int) -> None:
        person.trust[other] = max(-10, min(10, person.trusts(other) + change))

    def _do_give_food(self, a: Person, x: Action) -> Event:
        t = self._target(a, x)
        if a.food < x.amount:
            raise IllegalAction("粮食不够")
        a.food -= x.amount
        t.food += x.amount
        self._trust(t, a.id, 2 if x.amount == 1 else 3)
        return self.log("give_food", a.id, t.id, f"{self.name(a.id)}给了{self.name(t.id)} {x.amount} 份粮", 4, amount=x.amount)

    def _do_ask_food(self, a: Person, x: Action) -> Event:
        t = self._target(a, x)
        return self.log("ask_food", a.id, t.id, f"{self.name(a.id)}向{self.name(t.id)}讨粮", 2)

    def _do_forage(self, a: Person, x: Action) -> Event:
        self._spend(a, 2)
        found = self.rng("forage", a.id, a.stamina).choices([0, 1, 2, 3], [40, 30, 20, 10])[0]
        a.food += found
        return self.log("forage", a.id, None, f"{self.name(a.id)}外出找粮，找到 {found} 份", 1, amount=found)

    def _do_care(self, a: Person, x: Action) -> Event:
        t = self._target(a, x)
        if not t.sick and t.health >= MAX_HEALTH:
            raise IllegalAction(f"{t.name}不需要照顾")
        self._spend(a, 2)
        t.health = min(MAX_HEALTH, t.health + 15)
        cured = t.sick and self.rng("cure", a.id, t.id).random() < 0.5
        if cured:
            t.sick = False
        self._trust(t, a.id, 3)
        return self.log("care", a.id, t.id, f"{self.name(a.id)}照顾了{self.name(t.id)}{'，病好了' if cured else ''}", 4)

    def _do_tell(self, a: Person, x: Action) -> Event:
        t = self._target(a, x)
        if x.event_id is None or not 0 <= x.event_id < len(self.events) or not self.events[x.event_id].known_to(a.id):
            raise IllegalAction("不能转述自己不知道的事")
        told = self.events[x.event_id]
        if not told.known_to(t.id):
            told.heard[t.id] = (self.day, a.id)
        event = self.log("tell", a.id, t.id, f"{self.name(a.id)}告诉{self.name(t.id)}：第 {told.day} 天，{told.text}", 1)
        # Bystanders notice the chat, not its content.
        event.witnesses = {a.id, t.id}
        return event

    def _do_travel(self, a: Person, x: Action) -> Event:
        if x.place not in self.places:
            raise IllegalAction("没有这个地方")
        if x.place == a.place:
            raise IllegalAction("已经在这里了")
        if a.in_party:
            raise IllegalAction("同行时跟随队伍，不能单独走")
        self._spend(a, 3)
        movers = [a] + (self.party() if a.id == PLAYER else [])
        event = self.log("travel", a.id, None, f"{self.name(a.id)}动身去{self.places[x.place]}", 2)
        for p in movers:
            p.place = x.place
            event.witnesses.add(p.id)
        return event

    def _do_leave_party(self, a: Person, x: Action) -> Event:
        if not a.in_party:
            raise IllegalAction("不在队伍里")
        a.in_party = False
        return self.log("leave_party", a.id, PLAYER, f"{a.name}离开了你的队伍", 5)

    def _do_rest(self, a: Person, x: Action) -> Event:
        a.stamina = min(MAX_STAMINA, a.stamina + 5)
        return self.log("rest", a.id, None, f"{self.name(a.id)}歇了一阵", 1)

    def _do_talk(self, a: Person, x: Action) -> Event:
        t = self._target(a, x)
        return self.log("talk", a.id, t.id, f"{self.name(a.id)}和{self.name(t.id)}说了会儿话", 2)

    def _do_invite(self, a: Person, x: Action) -> Event:
        t = self._target(a, x)
        if t.in_party:
            raise IllegalAction(f"{t.name}已经在队伍里")
        if len(self.party()) >= 3:
            raise IllegalAction("最多带 3 个伙伴")
        if t.trusts(PLAYER) < 4:
            raise IllegalAction(f"{t.name}还不够信任你")
        t.in_party = True
        return self.log("invite", a.id, t.id, f"{t.name}答应与你同行", 5)

    def _do_steal(self, a: Person, x: Action) -> Event:
        t = self._target(a, x)
        if not t.food:
            raise IllegalAction(f"{t.name}没有粮食")
        t.food -= 1
        a.food += 1
        self._trust(t, a.id, -6)
        return self.log("steal", a.id, t.id, f"{self.name(a.id)}偷了{self.name(t.id)} 1 份粮，被发现了", 5, amount=1)

    # ---- time ----
    def _announce(self) -> None:
        if self.day in self.pressures:
            place, text = self.pressures[self.day]
            self.log("news", None, None, text, 3, place=place, public=True)

    def end_day(self) -> None:
        for p in list(self.people.values()):
            if not p.alive:
                continue
            if p.food:
                p.food -= 1
                p.health = min(MAX_HEALTH, p.health + 3)
            else:
                p.health -= 12
            if p.sick:
                p.health -= 8
                if self.rng("recover", p.id).random() < 0.15:
                    p.sick = False
            elif self.rng("ill", p.id).random() < 0.02:
                p.sick = True
                self.log("ill", p.id, None, f"{self.name(p.id)}病倒了", 3)
            p.stamina = min(MAX_STAMINA, p.stamina + 2)
            if p.health <= 0:
                self.log("death", p.id, None, f"{self.name(p.id)}死了", 5, public=True)
                p.health, p.alive, p.in_party = 0, False, False
        self.day += 1
        self._announce()
