"""Llamas and trader llamas (vanilla 1.21.1 Llama, TraderLlama): what differs from the other horses.

Taming, food, the chest and the carpet: world/horse.py. What they spit: world/spit.py. PyMC has no leads, so they form
no caravans, and no wandering traders.
"""

from __future__ import annotations

import random
from dataclasses import dataclass

KINDS = ("llama", "trader_llama")
MAX_STRENGTH, MAX_TEMPER, COATS = 5, 30, 4
# handleEating: health, seconds a baby grows, temper
FOOD = {"minecraft:wheat": (2.0, 10, 3), "minecraft:hay_block": (10.0, 90, 6)}
LOVE_FOOD = ("minecraft:hay_block",)
SPIT_RANGE, SPIT_INTERVAL = 20.0, 40                # RangedAttackGoal
WOLF_RANGE = 10.0                                   # LlamaAttackWolfGoal: a quarter of the follow range
TRADER_STAYS = 47999
_rng = random.Random()


@dataclass
class Llama:
    strength: int = 1
    spat: bool = False                              # didSpit
    again: object = None                            # who hit it while it was about to spit
    seen: int = 0                                   # ticks it sees the enemy
    wait: int = -1                                  # until it spits
    stays: int = TRADER_STAYS                       # DespawnDelay of a trader llama


def clamp_strength(value: int) -> int:
    return max(1, min(MAX_STRENGTH, value))


def finalize_spawn(mob, rng, group: dict) -> None:
    """Llama.finalizeSpawn: a herd shares the colour"""
    mob.llama.strength = 1 + rng.randrange(5 if rng.random() < 0.04 else 3)
    mob.coat = group.setdefault("llama", rng.randrange(COATS))


def inherit(child, mob, partner) -> None:
    """Llama.getBreedOffspring"""
    strength = _rng.randrange(max(mob.llama.strength, partner.llama.strength)) + 1
    child.llama.strength = clamp_strength(strength + (_rng.random() < 0.03))
    child.coat = _rng.choice((mob.coat, partner.coat))


def tick(mob) -> None:
    """TraderLlama.maybeDespawn"""
    if mob.mob_type == "trader_llama" and not mob.tame and mob.passenger is None:
        mob.llama.stays -= 1
        if mob.llama.stays <= 0:
            mob.alive = False


# ---------------------------------------------------------------- fights

def hurt(mob, server, attacker) -> None:
    """LlamaHurtByTargetGoal, and PanicGoal when there is nobody to spit at"""
    from .wolf import HURT, attack, may_attack
    mob.panic_ticks = 40
    if attacker is None or not may_attack(mob, attacker, server):
        return
    if mob.prey_why == HURT:
        mob.llama.again = attacker
    else:
        attack(mob, attacker, HURT)


def _find_wolf(mob, server) -> None:
    """LlamaAttackWolfGoal"""
    from .fleeing import mobs_by_type, nearest_seen
    from .wolf import HUNGRY, attack
    if mob.prey is not None or (mob.age_ticks + mob.entity_id) % 2 or _rng.randrange(8):
        return
    wild = [other for other in mobs_by_type(server).get("wolf", ()) if not other.tame]
    found = nearest_seen(mob, wild, WOLF_RANGE, server) if wild else None
    if found is not None:
        attack(mob, found, HUNGRY)


def _keeps_enemy(mob, server) -> bool:
    from .wolf import HUNGRY, HURT, _forget, attack, keeps_enemy, may_attack
    llama = mob.llama
    if mob.prey_why == HURT and llama.spat and (mob.age_ticks + mob.entity_id) % 2 == 0:
        llama.spat = False                          # one spit per hit
        again, llama.again = llama.again, None
        _forget(mob)
        if again is not None and may_attack(mob, again, server):
            attack(mob, again, HURT)
    return mob.prey is not None and keeps_enemy(mob, server, reach={HUNGRY: WOLF_RANGE})


def _fight(mob, server) -> bool:
    """RangedAttackGoal"""
    from .hunting import sees
    from .pathfinding import walk
    from .spit import spit_at
    from .horse import factor
    llama = mob.llama
    if mob.prey is None or not _keeps_enemy(mob, server):
        llama.seen, llama.wait = 0, -1
        return False
    enemy = mob.prey
    visible = sees(mob, enemy, server)
    llama.seen = llama.seen + 1 if visible else 0
    if llama.seen >= 5 and mob.distance_squared_to(enemy.x, enemy.y, enemy.z) <= SPIT_RANGE ** 2:
        mob.nav.stop()
        mob.vx = mob.vz = 0.0
    else:
        walk(mob, server, enemy.x, enemy.y, enemy.z, float(mob.profile["speed"]) * factor(1.25))
    mob._look_at(enemy.x, enemy.y, enemy.z)
    llama.wait -= 1
    if llama.wait == 0 and visible:
        spit_at(mob, enemy, server)
        llama.spat = True
    if llama.wait < 0 or (llama.wait == 0 and visible):
        llama.wait = SPIT_INTERVAL
    return True


def goals(mob, server) -> bool:
    from . import animals, horse
    trader = mob.mob_type == "trader_llama"
    panics = mob.panic_ticks or mob.panic_to
    if mob.passenger is not None and not mob.tame and not (trader and panics):
        horse._run_around(mob, server)
        return True
    if trader and panics and animals._panic(mob, server):           # runs first and spits afterwards
        mob.target_x = mob.target_y = mob.target_z = None
        return True
    _find_wolf(mob, server)
    if mob.panic_to is None and _fight(mob, server):
        mob.panic_ticks = max(0, mob.panic_ticks - 1)
        mob.target_x = mob.target_y = mob.target_z = None
        return True
    if not animals.goals(mob, server):
        mob._tick_passive_ai(server)
    return True
