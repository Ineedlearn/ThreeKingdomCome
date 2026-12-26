"""Who is close to the player, how the daily budget is shared out, and which mind that buys.

Costs are counted in units: tokens × the price weight of the model used. Every
allocation gets the same daily total, so conditions can be compared fairly.
"""
from __future__ import annotations

import random
from collections.abc import Callable
from dataclasses import dataclass, field

from .memory import Tier
from .world import PLAYER, Event, World

RING_SIZES = (3, 8)  # near, middle; everyone else is far
CLOSENESS = {"give_food": 3.0, "care": 4.0, "talk": 1.0, "invite": 6.0, "steal": 4.0, "ask_food": 0.5, "tell": 0.5, "leave_party": 2.0}
DECAY = 0.95
SWAP_MARGIN = 1.2  # an outsider must be 20% closer than an insider to take the place


class Rings:
    """Closeness is how much two people have to do with each other, good or bad. Trust is separate."""

    def __init__(self, world: World):
        self.score = {p: 3.0 if world.people[p].trusts(PLAYER) >= 3 else 0.0 for p in world.people if p != PLAYER}
        self.ring: dict[str, int] = {}
        self._seen = 0
        self._assign(world)

    def update(self, world: World) -> None:
        """Call once a day, after everyone has acted."""
        for p in self.score:
            self.score[p] *= DECAY
        for e in world.events[self._seen:]:
            self._add(e)
        self._seen = len(world.events)
        for p in world.party():
            self.score[p.id] += 0.5
        self._assign(world)

    def _add(self, e: Event) -> None:
        other = e.target if e.actor == PLAYER else e.actor if e.target == PLAYER else None
        if other in self.score:
            self.score[other] += CLOSENESS.get(e.kind, 0.0)

    def _assign(self, world: World) -> None:
        def rank(p: str) -> tuple[float, str]:
            score, current = self.score[p], self.ring.get(p, len(RING_SIZES) + 1)
            # Holding an inner place counts for something; this stops daily flip-flops.
            return (-score * SWAP_MARGIN ** (len(RING_SIZES) + 1 - current), p)

        alive = sorted((p for p in self.score if world.people[p].alive), key=rank)
        self.order = alive  # closest first
        self.ring = {}
        start = 0
        for ring, size in enumerate((*RING_SIZES, len(alive)), start=1):
            for p in alive[start : start + size]:
                self.ring[p] = ring
            start += size


# ---- what a budget buys ----
SIZE: dict[Tier, str] = {"full": "big", "small": "small"}
# Tokens in a typical call, an estimate until `experiment model` has measured them.
# Decides which mind an NPC's income can sustain.
TYPICAL: dict[Tier, int] = {"full": 1100, "small": 600}
THINK_EVERY = 3  # a mind is sustainable if it can be paid for at least every third day


@dataclass
class Accounts:
    """One account per NPC. Unspent units carry over, up to `cap` days' worth."""

    daily: float
    big_weight: float = 3.0  # price of a big-model token, in small-model tokens
    cap: float = 6.0
    balance: dict[str, float] = field(default_factory=dict)
    income: dict[str, float] = field(default_factory=dict)
    granted: float = 0.0
    spent: float = 0.0

    def cost(self, tier: Tier, tokens: float) -> float:
        return tokens * (self.big_weight if SIZE[tier] == "big" else 1.0)

    def need(self, tier: Tier) -> float:
        """Daily income that keeps this mind running. Plain rules cost nothing."""
        return 0.0 if tier == "rule" else self.cost(tier, TYPICAL[tier]) / THINK_EVERY

    def tier(self, person: str) -> Tier:
        """The best mind this NPC's income can sustain. Independent of today's balance."""
        income = self.income.get(person, 0.0) + 1e-6
        return "full" if income >= self.need("full") else "small" if income >= self.need("small") else "rule"

    def set_shares(self, shares: Shares) -> None:
        total = sum(shares.values()) or 1.0
        self.income = {p: self.daily * s / total for p, s in shares.items()}

    def pay_in(self) -> None:
        self.granted += sum(self.income.values())
        for p, units in self.income.items():
            self.balance[p] = min(self.balance.get(p, 0.0) + units, max(units, self.cap * units))

    def affords(self, person: str, units: float, advance_days: float = 0.0) -> bool:
        return self.balance.get(person, 0.0) + advance_days * self.income.get(person, 0.0) >= units

    def charge(self, person: str, units: float) -> None:
        """Real usage can exceed the estimate; the account then goes negative and must recover first."""
        self.balance[person] = self.balance.get(person, 0.0) - units
        self.spent += units


# ---- allocations: person -> relative share of the daily budget ----
Shares = dict[str, float]
Allocation = Callable[[Rings, Accounts, int], Shares]


def equal(rings: Rings, accounts: Accounts, seed: int) -> Shares:
    return {p: 1.0 for p in rings.ring}


def geometric(ratio: float) -> Allocation:
    return lambda rings, accounts, seed: {p: ratio ** -(r - 1) for p, r in rings.ring.items()}


def linear(rings: Rings, accounts: Accounts, seed: int) -> Shares:
    return {p: float(len(RING_SIZES) + 2 - r) for p, r in rings.ring.items()}


def nearest_only(rings: Rings, accounts: Accounts, seed: int) -> Shares:
    return {p: 1.0 if r == 1 else 0.0 for p, r in rings.ring.items()}


def shuffled(rings: Rings, accounts: Accounts, seed: int) -> Shares:
    """Same unequal shares as the 1/3 rule, given to people picked by a fixed lottery."""
    lottery = sorted(rings.score)
    random.Random(f"lottery|{seed}").shuffle(lottery)
    shares = sorted(geometric(3)(rings, accounts, seed).values(), reverse=True)
    return dict(zip([p for p in lottery if p in rings.ring], shares, strict=True))


def floor_first(rings: Rings, accounts: Accounts, seed: int) -> Shares:
    """Closest first: buy everyone a small mind, then upgrade to full minds while money lasts.

    A share too small to buy anything is wasted, so no one is given one.
    """
    shares = dict.fromkeys(rings.ring, 0.0)
    left, have = accounts.daily, 0.0
    for tier in ("small", "full"):
        step = accounts.need(tier) - have
        for p in rings.order:
            if left < step:
                break
            shares[p] += step
            left -= step
        have = accounts.need(tier)
    funded = [p for p in rings.order if shares[p]]
    for p in funded:
        shares[p] += left / len(funded)
    return shares


ALLOCATIONS: dict[str, Allocation] = {
    "平均": equal,
    "年轮 1/3": geometric(3),
    "线性递减": linear,
    "只给最近 3 人": nearest_only,
    "随机指定": shuffled,
    "保底加码": floor_first,
}
DEFAULT = "保底加码"
