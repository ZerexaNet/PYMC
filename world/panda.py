"""Pandas: their genes, how they sit down to eat bamboo, roll, lie on the back and sneeze (vanilla 1.21.1 Panda)."""

from __future__ import annotations

import math
import random
from dataclasses import dataclass
from functools import cache

from . import wolf
from .mob_equipment import MAIN, item, set_item

GENES = ("normal", "lazy", "worried", "playful", "brown", "weak", "aggressive")
RECESSIVE = ("brown", "weak")
WEAK_HEALTH, LAZY_SPEED = 10.0, 0.07000000029802322
WANTED = ("minecraft:bamboo", "minecraft:cake")
# speed modifiers count twice: world/horse.py
MELEE, AVOID, TO_FOOD = 1.2 * 1.2, 2.0 * 2.0, 1.2 * 1.2
UNHAPPY_TICKS, COMPLAINS_AGAIN, SNEEZE_TICKS, ROLL_TICKS = 32, 600, 20, 32
_SNEEZES, _ROLLS, _SITS, _ON_BACK = 2, 4, 8, 16
_rng = random.Random()


@dataclass(slots=True)
class Panda:
    """What only pandas have: MobEntity.panda. The counters are ticks, 0: no"""
    main: str = "normal"
    hidden: str = "normal"
    sitting: bool = False
    on_back: bool = False
    eating: int = 0
    sneezing: int = 0
    rolling: int = 0
    unhappy: int = 0
    roll_way: tuple = (0.0, 0.0)
    complains_at: int = 0                           # the next time there is no bamboo
    lies_at: int = 0
    rests: bool = False                             # PandaSitGoal runs: it goes to food and eats
    rests_at: int = 0
    wants: object = None                            # the item it goes to
    got_bamboo: bool = False                        # both: it calms down
    did_bite: bool = False

    @property
    def kind(self) -> str:
        """Gene.getVariantFromGenes"""
        return self.main if self.main not in RECESSIVE or self.main == self.hidden else "normal"


# ---------------------------------------------------------------- genes

def random_gene(rng=_rng) -> str:
    roll = rng.randrange(16)
    return {0: "lazy", 1: "worried", 2: "playful", 4: "aggressive"}.get(
        roll, "weak" if roll < 9 else "brown" if roll < 11 else "normal")


def _apply_genes(mob) -> None:
    """Panda.setAttributes"""
    if mob.panda.kind == "weak":
        mob.attributes.set_base("generic.max_health", WEAK_HEALTH)
    if mob.panda.kind == "lazy":
        mob.attributes.set_base("generic.movement_speed", LAZY_SPEED)


def finalize_spawn(mob, rng) -> None:
    mob.panda.main, mob.panda.hidden = random_gene(rng), random_gene(rng)
    _apply_genes(mob)


def inherit(child, mob, partner) -> None:
    """Panda.setGeneFromParents"""
    first, second = (mob, partner) if _rng.randrange(2) else (partner, mob)
    genes = [_rng.choice((parent.panda.main, parent.panda.hidden)) for parent in (first, second)]
    child.panda.main, child.panda.hidden = (random_gene() if _rng.randrange(32) == 0 else gene for gene in genes)
    _apply_genes(child)


# ---------------------------------------------------------------- what it does by itself

def _sound(mob, server, name: str, volume: float = 1.0, pitch: float = 1.0) -> None:
    from .animals import _queue
    _queue(server, ("sound", mob, "entity.panda." + name, volume, pitch))


def scared(mob, server) -> bool:
    return mob.panda.kind == "worried" and getattr(server, "weather", "clear") == "thunder"


def can_act(mob, server) -> bool:
    """Panda.canPerformAction"""
    panda = mob.panda
    return not (panda.on_back or panda.eating or panda.rolling or panda.sitting or scared(mob, server))


def sit_down(mob) -> None:
    """Panda.tryToSit"""
    if not mob.in_water:
        mob.nav.stop()
        mob.panda.sitting = True


def feed(mob, stack, server, keeps: bool) -> None:
    """Panda.mobInteract with bamboo that it only eats. ``keeps``: it drops what it held"""
    from .fox import _put
    sit_down(mob)
    mob.panda.eating = 1
    old = item(mob, MAIN)
    if old is not None and keeps:
        _put(mob, server, old, 10)
    set_item(mob, MAIN, stack)


def hurt(mob, server, attacker) -> None:
    """Panda.hurt and PandaHurtByTargetGoal: only aggressive ones help"""
    mob.panda.sitting = False
    if attacker is None:
        mob.panic_ticks = 40
    else:
        wolf.fight_back(mob, server, attacker, lambda other: other.panda.kind == "aggressive")


def _tick(mob, server) -> None:
    """Panda.tick"""
    panda = mob.panda
    if panda.kind == "worried":
        if scared(mob, server) and not mob.in_water:
            panda.sitting, panda.eating = True, 0
        elif not panda.eating:
            panda.sitting = False
    if mob.prey is None:
        panda.got_bamboo = panda.did_bite = False
    if panda.unhappy > 0:
        if panda.unhappy in (29, 14):
            _sound(mob, server, "cant_breed")
        panda.unhappy -= 1
    if panda.sneezing:
        if panda.sneezing == 1:
            _sound(mob, server, "pre_sneeze")
        panda.sneezing += 1
        if panda.sneezing > SNEEZE_TICKS + 1:
            panda.sneezing = 0
            _sneezed(mob, server)
    if panda.rolling:
        _roll(mob)
    _eat(mob, server)


def _sneezed(mob, server) -> None:
    """Panda.afterSneeze: the adults around jump, and very rarely there is a slime ball"""
    from .animals import _drop
    from .fleeing import mobs_by_type
    from .mob_physics import JUMP
    _sound(mob, server, "sneeze")
    for other in mobs_by_type(server).get("panda", ()):
        if (other.age >= 0 and other.on_ground and not other.in_water and can_act(other, server)
                and abs(other.x - mob.x) <= 11.0 and abs(other.z - mob.z) <= 11.0 and abs(other.y - mob.y) <= 11.0):
            other.vy, other.on_ground, other.support = JUMP, False, None
    if (getattr(server, "gamerules", None) or {}).get("doMobLoot", True) and not _rng.randrange(700):
        _drop(server, mob, "minecraft:slime_ball")


def _roll(mob) -> None:
    """Panda.handleRoll: three hops ahead"""
    panda = mob.panda
    if panda.rolling > ROLL_TICKS:
        panda.rolling = 0
        mob.vx = mob.vz = 0.0
        return
    if panda.rolling == 1:
        yaw, far = math.radians(mob.yaw), 0.1 if mob.age < 0 else 0.2
        panda.roll_way = -math.sin(yaw) * far, math.cos(yaw) * far
    stops = panda.rolling in (7, 15, 23)
    mob.vx, mob.vz = (0.0, 0.0) if stops else panda.roll_way
    if panda.rolling == 1 or (stops and mob.on_ground):
        mob.vy, mob.on_ground, mob.support = 0.27 + 0.08, False, None         # mob_physics.move takes the gravity off first
    panda.rolling += 1


def _eat(mob, server) -> None:
    """Panda.handleEating"""
    panda, held = mob.panda, item(mob, MAIN)
    if held is None or not panda.sitting:
        panda.eating = 0
    elif not panda.eating and not scared(mob, server) and not _rng.randrange(80):
        panda.eating = 1
    if not panda.eating:
        return
    if panda.eating % 5 == 0:
        _sound(mob, server, "eat", 0.5 + 0.5 * _rng.randrange(2), (_rng.random() - _rng.random()) * 0.2 + 1.0)
    if panda.eating > 80 and not _rng.randrange(20):
        if panda.eating > 100 and held.item_id in WANTED:
            from .vibrations import post
            set_item(mob, MAIN, None)
            post(server, "eat", (mob.x, mob.y, mob.z), mob)
            panda.sitting = False
        panda.eating = 0
        return
    panda.eating += 1


def _take(mob, server) -> None:
    """Mob.aiStep and Panda.pickUpItem: the whole stack"""
    from .animals import _queue
    from .fox import _items_near, _within
    from .mob_physics import width_of
    if item(mob, MAIN) is not None or not (getattr(server, "gamerules", None) or {}).get("mobGriefing", True):
        return
    for entity in _items_near(mob, server):
        stack = entity.item_stack()
        if stack.item_id in WANTED and _within(mob, entity, 1.125 + width_of(mob) / 2, 0.25, 0.0):
            server.entity_manager.remove_entity(entity.entity_id)
            _queue(server, ("fox", mob, "taken", entity.entity_id))             # the same picture as for a fox
            set_item(mob, MAIN, stack)
            mob.drop_chances[MAIN] = 2.0
            return


# ---------------------------------------------------------------- goals

def goals(mob, server) -> bool:
    _take(mob, server)
    _act(mob, server)
    _tick(mob, server)
    return True


def _act(mob, server) -> None:
    panda, every_second = mob.panda, (mob.age_ticks + mob.entity_id) % 2 == 0
    if every_second:
        _lie_or_sneeze(mob, server)
    if mob.prey is not None and (panda.got_bamboo or panda.did_bite):
        wolf._forget(mob)
    if panda.rests and every_second and not _goes_on(mob):
        _get_up(mob, server)
    if can_act(mob, server):
        if not _decide(mob, server, every_second):
            mob._tick_passive_ai(server)
            return
    else:                                           # PandaMoveControl: it stays where it is
        if panda.rests and not mob.panic_ticks and mob.calm_down <= 0 and _is_tempted(mob, server):
            _get_up(mob, server)
        mob.calm_down = max(0, mob.calm_down - 1)
        mob.nav.stop()
        if not panda.rolling and mob.on_ground:
            mob.vx = mob.vz = 0.0
        if panda.sitting:
            mob.pitch = 0.0
    mob.target_x = mob.target_y = mob.target_z = None


def _decide(mob, server, starts: bool) -> bool:
    from . import animals
    from .fleeing import avoid
    from .parrot import _look_around
    speed = float(mob.profile["speed"])
    if (((mob.panic_ticks or mob.panic_to) and animals._panic(mob, server)) or _breed(mob, server) or _fight(mob, server, speed)
            or animals._tempt(mob, server)
            or (mob.panda.kind == "worried" and avoid(mob, server, _enemy, speed * AVOID, speed * AVOID))):
        if mob.panda.rests:
            _get_up(mob, server)
        mob.look_time = 0
        return True
    if _rest(mob, server, speed, starts):
        if mob.panda.wants is None and not mob.panda.sitting:
            _look_around(mob, server)
        return True
    if starts and mob.look_time <= 0 and _rolls(mob, server):
        mob.nav.stop()
        mob.panda.rolling = 1
        return True
    return mob.age < 0 and animals._follow_parent(mob, server)


def _is_tempted(mob, server) -> bool:
    from .animals import _tempter
    return _tempter(mob, server) is not None


def _lie_or_sneeze(mob, server) -> None:
    """PandaLieOnBackGoal and PandaSneezeGoal: they run next to the others"""
    panda = mob.panda
    lazy = panda.kind == "lazy"
    if panda.on_back:
        if mob.in_water or (not lazy and not _rng.randrange(300)) or not _rng.randrange(1000):
            panda.on_back, panda.lies_at = False, mob.age_ticks + 200
    elif lazy and mob.age_ticks > panda.lies_at and can_act(mob, server) and not _rng.randrange(200):
        panda.on_back = True
    if mob.age < 0 and not panda.sneezing and can_act(mob, server) and (
            (panda.kind == "weak" and not _rng.randrange(250)) or not _rng.randrange(3000)):
        panda.sneezing = 1


@cache
def _bamboo() -> frozenset[int]:
    from .chunk_io import STATE_ID_TO_BLOCK
    return frozenset(state for state, (name, _) in STATE_ID_TO_BLOCK.items() if name == "minecraft:bamboo")


def _near_bamboo(mob, server) -> bool:
    x, y, z = math.floor(mob.x), math.floor(mob.y), math.floor(mob.z)
    get, bamboo = server.get_block_at, _bamboo()
    return any(get(x + dx, y + dy, z + dz) in bamboo for dy in range(3) for dx in range(-7, 8) for dz in range(-7, 8))


def _breed(mob, server) -> bool:
    """PandaBreedGoal: not without bamboo"""
    from . import animals
    panda = mob.panda
    if mob.in_love <= 0:
        return False
    if mob.partner is None:
        if panda.unhappy or (mob.age_ticks + mob.entity_id) % 10 or animals._nearest_mate(mob, server) is None:
            return False
        if not _near_bamboo(mob, server):
            if panda.complains_at <= mob.age_ticks:
                panda.unhappy, panda.complains_at = UNHAPPY_TICKS, mob.age_ticks + COMPLAINS_AGAIN
                player = mob._nearest_player(server, 8.0)
                if player is not None:
                    mob.look_time = _rng.randint(40, 79)
                    mob._look_at(player.x, player.y, player.z)
            return False
    return animals._breed(mob, server)


def _fight(mob, server, speed: float) -> bool:
    """MeleeAttackGoal; all but the aggressive ones bite once"""
    from .animals import _queue
    from .pathfinding import walk
    enemy = mob.prey
    if enemy is None or not wolf.keeps_enemy(mob, server):
        return False
    if not walk(mob, server, enemy.x, enemy.y, enemy.z, speed * MELEE):
        mob._look_at(enemy.x, enemy.y, enemy.z)
    if mob.attack_cooldown <= 0 and wolf.can_reach(mob, enemy, server):
        mob.attack_cooldown = 20
        mob.panda.did_bite = mob.panda.kind != "aggressive"
        _queue(server, ("bite", mob, enemy))
        _sound(mob, server, "bite")
    return True


def _enemy(mob, server):
    """PandaAvoidGoal: worried ones keep away from players and monsters"""
    from .enderman import _attackable
    from .fleeing import mobs_by_type, nearest_seen
    from .spawning import HOSTILE
    mobs = mobs_by_type(server)
    return (nearest_seen(mob, [p for p in server.get_online_players() if _attackable(p)], 8.0, server, 3.0)
            or nearest_seen(mob, [m for kind in HOSTILE if kind not in ("slime", "ocelot") for m in mobs.get(kind, ())],
                            4.0, server, 3.0))


def _rolls(mob, server) -> bool:
    """PandaRollGoal: babies and playful ones, most of all at an edge"""
    playful = mob.panda.kind == "playful"
    if not (mob.age < 0 or playful) or not mob.on_ground:
        return False
    yaw = math.radians(mob.yaw)
    dx, dz = (int(math.copysign(1, v)) if abs(v) > 0.5 else 0 for v in (-math.sin(yaw), math.cos(yaw)))
    return (server.get_block_at(math.floor(mob.x) + dx, math.floor(mob.y) - 1, math.floor(mob.z) + dz) == 0
            or (playful and not _rng.randrange(30)) or not _rng.randrange(250))


# ---------------------------------------------------------------- bamboo: PandaSitGoal

def _food_near(mob, server, reach: float):
    from .fox import _items_near, _within
    return next((entity for entity in _items_near(mob, server)
                 if _within(mob, entity, reach + 0.775, reach + 0.25, reach) and entity.item_stack().item_id in WANTED), None)


def _rest(mob, server, speed: float, starts: bool) -> bool:
    from .pathfinding import walk
    panda, held = mob.panda, item(mob, MAIN)
    if not panda.rests:
        if (not starts or panda.rests_at > mob.age_ticks or mob.age < 0 or mob.in_water or panda.unhappy
                or (held is None and _food_near(mob, server, 6.0) is None)):
            return False
        panda.rests = True
        mob.nav.stop()
        panda.wants = _food_near(mob, server, 8.0) if held is None else None
    if held is not None:
        panda.wants = None
        sit_down(mob)
    elif panda.wants is not None:
        found = panda.wants
        if (server.entity_manager.get_entity(found.entity_id) is found
                and walk(mob, server, found.x, found.y, found.z, speed * TO_FOOD)):
            return True
        panda.wants = None
    mob.vx = mob.vz = 0.0
    return True


def _goes_on(mob) -> bool:
    return not mob.in_water and (mob.panda.kind == "lazy" or _rng.randrange(300) != 0) and _rng.randrange(1000) != 0


def _get_up(mob, server) -> None:
    """PandaSitGoal.stop: it drops the rest"""
    from .fox import _put
    panda, held = mob.panda, item(mob, MAIN)
    panda.rests, panda.wants, panda.sitting = False, None, False
    if held is not None:
        set_item(mob, MAIN, None)
        _put(mob, server, held, 10)
        panda.eating = 0
        panda.rests_at = mob.age_ticks + (_rng.randrange(50 if panda.kind == "lazy" else 150) + 10) * 20


# ---------------------------------------------------------------- clients and NBT

def own_data(mob) -> tuple:
    """The clients count by themselves: they get the start and the end of each counter"""
    panda = mob.panda
    flags = ((_SNEEZES if panda.sneezing else 0) | (_ROLLS if panda.rolling else 0) | (_SITS if panda.sitting else 0)
             | (_ON_BACK if panda.on_back else 0))
    return ((17, "int", UNHAPPY_TICKS if panda.unhappy else 0), (18, "int", 0), (19, "int", 1 if panda.eating else 0),
            (20, "byte", GENES.index(panda.main)), (21, "byte", GENES.index(panda.hidden)), (22, "byte", flags))


def save(mob, tag: dict) -> None:
    tag.update(MainGene=mob.panda.main, HiddenGene=mob.panda.hidden)


def load(mob, tag: dict) -> None:
    mob.panda.main, mob.panda.hidden = (tag.get(key) if tag.get(key) in GENES else "normal" for key in ("MainGene", "HiddenGene"))
