import math
import random
import time
import uuid
from dataclasses import dataclass, field

from . import (animals, cat, enderman, flying, fox, goat, horse, hunting, llama, mob_equipment, mob_physics, monsters, panda, parrot, pathfinding,
               polar_bear, rabbit, skeleton, slime, wolf)
from .blocks import AIR, WATER, LAVA, FIRE, SOUL_FIRE, POWDER_SNOW, POWDER_SNOW_CAULDRON


PASSABLE_BLOCKS = {AIR, WATER, LAVA, FIRE, SOUL_FIRE, POWDER_SNOW, POWDER_SNOW_CAULDRON}

MOB_PROFILES = {
    "pig": {
        "category": "passive",
        "health": 10.0,
        "speed": 0.055,
        "wander_interval": 120,
        "look_range": 8.0,
        "height": 0.9,
        "drops": [("minecraft:porkchop", 1, 3)],
        "xp": (1, 3),
    },
    "cow": {
        "category": "passive",
        "health": 10.0,
        "speed": 0.055,
        "wander_interval": 120,
        "look_range": 8.0,
        "height": 1.4,
        "drops": [("minecraft:beef", 1, 3), ("minecraft:leather", 0, 2)],
        "xp": (1, 3),
    },
    "sheep": {
        "category": "passive",
        "health": 8.0,
        "speed": 0.055,
        "wander_interval": 120,
        "look_range": 8.0,
        "height": 1.3,
        "drops": [("minecraft:mutton", 1, 2), ("minecraft:white_wool", 1, 1)],
        "xp": (1, 3),
    },
    "chicken": {
        "category": "passive",
        "health": 4.0,
        "speed": 0.055,
        "wander_interval": 120,
        "look_range": 8.0,
        "height": 0.7,
        "drops": [("minecraft:feather", 0, 2), ("minecraft:chicken", 1, 1)],
        "xp": (1, 3),
    },
    "zombie": {
        "category": "hostile",
        "health": 20.0,
        "speed": 0.075,
        "follow_range": 35.0,
        "attack_damage": 3.0,
        "attack_range": 1.7,
        "attack_interval": 20,
        "height": 1.95,
        "drops": [("minecraft:rotten_flesh", 0, 2)],
        "xp": (5, 5),
    },
    "skeleton": {
        "category": "hostile",
        "health": 20.0,
        "speed": 0.07,
        "follow_range": 16.0,
        "attack_damage": 2.0,                      # hand to hand; with a bow: world/skeleton.py
        "attack_range": 1.7,
        "attack_interval": 20,
        "height": 1.99,
        "drops": [("minecraft:bone", 0, 2), ("minecraft:arrow", 0, 2)],
        "xp": (5, 5),
    },
    "creeper": {
        "category": "hostile",
        "health": 20.0,
        "speed": 0.078,
        "follow_range": 25.0,
        "attack_damage": 8.0,
        "attack_range": 2.4,
        "attack_interval": 35,
        "height": 1.7,
        "drops": [("minecraft:gunpowder", 0, 2)],
        "xp": (5, 5),
    },
    "spider": {
        "category": "hostile",
        "health": 16.0,
        "speed": 0.105,
        "follow_range": 24.0,
        "attack_damage": 2.0,
        "attack_range": 1.9,
        "attack_interval": 20,
        "height": 0.9,
        "drops": [("minecraft:string", 0, 2), ("minecraft:spider_eye", 0, 1)],
        "xp": (5, 5),
    },
}
MOB_PROFILES["slime"] = {                          # the size changes most of it: slime.profile
    "category": "hostile", "health": 20.0, "follow_range": 16.0, "attack_damage": 1.0, "attack_range": 0.0,
    "attack_interval": 10, "height": 0.52, "drops": [("minecraft:slime_ball", 0, 2)], "xp": (1, 1)}
MOB_PROFILES["enderman"] = {
    "category": "hostile", "health": 40.0, "speed": 0.098, "follow_range": 64.0, "attack_damage": 7.0,
    "attack_range": 1.7, "attack_interval": 20, "height": 2.9, "wander_interval": 120, "neutral": True,
    "drops": [("minecraft:ender_pearl", 0, 1)], "xp": (5, 5)}
MOB_PROFILES["rabbit"] = {                         # world/rabbit.py: the speed of a slow hop
    "category": "passive", "health": 3.0, "speed": 0.07, "wander_interval": 120, "look_range": 10.0, "height": 0.5,
    "drops": [("minecraft:rabbit_hide", 0, 1), ("minecraft:rabbit", 0, 1)], "xp": (1, 3)}
MOB_PROFILES["wolf"] = {
    "category": "passive", "health": 8.0, "speed": 0.19, "wander_interval": 120, "look_range": 8.0, "height": 0.85,
    "follow_range": 16.0, "attack_damage": 4.0, "drops": [], "xp": (1, 3)}
MOB_PROFILES["mooshroom"] = MOB_PROFILES["cow"]
MOB_PROFILES["polar_bear"] = {
    "category": "passive", "health": 30.0, "speed": 0.135, "stroll": 0.5, "wander_interval": 120, "look_range": 6.0,
    "height": 1.4, "follow_range": 20.0, "attack_damage": 6.0,
    "drops": [("minecraft:cod", 0, 2)], "xp": (1, 3)}
MOB_PROFILES["goat"] = {
    "category": "passive", "health": 10.0, "speed": 0.0863, "wander_interval": 60, "look_range": 6.0, "height": 1.3,
    "attack_damage": 2.0, "drops": [], "xp": (1, 3)}
MOB_PROFILES["fox"] = {
    "category": "passive", "health": 10.0, "speed": 0.194, "wander_interval": 120, "look_range": 24.0, "height": 0.7,
    "follow_range": 32.0, "attack_damage": 2.0, "drops": [], "xp": (1, 3)}
MOB_PROFILES["cat"] = {
    "category": "passive", "health": 10.0, "speed": 0.194, "stroll": 0.64, "wander_interval": 120, "look_range": 10.0,
    "height": 0.7, "follow_range": 16.0, "attack_damage": 3.0, "drops": [("minecraft:string", 0, 2)], "xp": (1, 3)}
MOB_PROFILES["ocelot"] = MOB_PROFILES["cat"] | {"drops": []}
MOB_PROFILES["parrot"] = {                         # the speed is only the unit of world/flying.py
    "category": "passive", "health": 6.0, "speed": 0.1, "flying_speed": 0.4, "wander_interval": 120, "look_range": 8.0,
    "height": 0.9, "follow_range": 16.0, "attack_damage": 3.0, "drops": [("minecraft:feather", 1, 2)], "xp": (1, 3)}
MOB_PROFILES["panda"] = {
    "category": "passive", "health": 20.0, "speed": 0.0486, "wander_interval": 120, "look_range": 6.0, "height": 1.25,
    "follow_range": 16.0, "attack_damage": 6.0, "drops": [("minecraft:bamboo", 1, 1)], "xp": (1, 3)}
MOB_PROFILES["horse"] = {                          # world/horse.py: its speed counts twice, like in vanilla
    "category": "passive", "health": 53.0, "speed": 0.108, "stroll": 0.49, "wander_interval": 120, "look_range": 6.0,
    "height": 1.6, "drops": [("minecraft:leather", 0, 2)], "xp": (1, 3)}
MOB_PROFILES["donkey"] = MOB_PROFILES["horse"] | {"speed": 0.065, "height": 1.5}
MOB_PROFILES["mule"] = MOB_PROFILES["horse"] | {"speed": 0.065}
MOB_PROFILES["llama"] = MOB_PROFILES["trader_llama"] = MOB_PROFILES["donkey"] | {
    "height": 1.87, "follow_range": 40.0}
MOB_PROFILES["husk"] = MOB_PROFILES["zombie_villager"] = MOB_PROFILES["zombie"]
MOB_PROFILES["stray"] = MOB_PROFILES["skeleton"]
MOB_PROFILES["bogged"] = MOB_PROFILES["skeleton"] | {"health": 16.0}


_OWN_AI = ({"slime": slime.goals, "enderman": enderman.goals, "creeper": hunting.goals, "spider": hunting.goals,
            "rabbit": rabbit.goals, "wolf": wolf.goals, "polar_bear": polar_bear.goals,
            "goat": goat.goals, "fox": fox.goals}
           | dict.fromkeys(horse.KINDS, horse.goals) | dict.fromkeys(llama.KINDS, llama.goals)
           | dict.fromkeys(cat.KINDS, cat.goals) | {"parrot": parrot.goals, "panda": panda.goals}
           | dict.fromkeys(monsters.ZOMBIES, hunting.goals) | dict.fromkeys(monsters.SKELETONS, skeleton.goals))


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _passable_states() -> frozenset:
    global _PASSABLE_CACHE
    try:
        return _PASSABLE_CACHE
    except NameError:
        pass
    try:
        from .block_shapes import no_collision_states
        _PASSABLE_CACHE = no_collision_states() | frozenset(PASSABLE_BLOCKS)
    except Exception:
        _PASSABLE_CACHE = frozenset(PASSABLE_BLOCKS)
    return _PASSABLE_CACHE


def _is_passable(block_id: int | None) -> bool:
    """No collision box: air, fluids, grass, flowers, torches, ... (from blocks.json)."""
    return block_id is not None and block_id in _passable_states()


def _is_solid(block_id: int | None) -> bool:
    return block_id is None or block_id not in _passable_states()


@dataclass
class Entity:
    entity_id: int
    kind: str
    x: float
    y: float
    z: float
    yaw: float = 0.0
    pitch: float = 0.0
    uuid_value: uuid.UUID = field(default_factory=uuid.uuid4)
    vx: float = 0.0
    vy: float = 0.0
    vz: float = 0.0
    on_ground: bool = False
    alive: bool = True
    age_ticks: int = 0
    persistent: bool = False
    custom_name: str | None = None
    metadata: dict = field(default_factory=dict)

    def tick(self, server):
        self.age_ticks += 1

    def distance_squared_to(self, x: float, y: float, z: float) -> float:
        dx = self.x - x
        dy = self.y - y
        dz = self.z - z
        return dx * dx + dy * dy + dz * dz

@dataclass
class ItemEntity(Entity):
    item_name: str = "minecraft:stone"
    count: int = 1
    pickup_delay: int = 20

    def __init__(self, entity_id: int, x: float, y: float, z: float,
                 item_name: str = "minecraft:stone", count: int = 1, stack=None):
        super().__init__(entity_id=entity_id, kind="item", x=x, y=y, z=z)
        self.item_name = item_name
        self.count = count
        self.pickup_delay = 20
        self.metadata = {"item_name": item_name, "count": count}
        # components of the dropped item (damage, enchantments, contents...); count lives in .count
        self.stack = stack.copy() if stack is not None and not stack.is_empty else None

    def item_stack(self):
        """The ItemStack this entity holds, with its current count."""
        from .inventory import ItemStack
        count = max(1, int(self.metadata.get("count", self.count)))
        if self.stack is not None:
            out = self.stack.copy()
            out.count = count
            return out
        return ItemStack(self.metadata.get("item_name", self.item_name), count)

    def tick(self, server):
        super().tick(server)
        if self.pickup_delay > 0:
            self.pickup_delay -= 1

        # 基础重力与阻尼。
        self.vy = _clamp(self.vy - 0.04, -3.92, 3.92)
        self.x += self.vx
        self.y += self.vy
        self.z += self.vz
        self.vx *= 0.98
        self.vy *= 0.98
        self.vz *= 0.98

        # 粗略地面碰撞。
        foot_x = math.floor(self.x)
        foot_y = math.floor(self.y - 0.1)
        foot_z = math.floor(self.z)
        block_below = server.get_block_at(foot_x, foot_y, foot_z)
        if block_below not in (None, 0, 80):
            self.on_ground = True
            self.vy = 0.0
            self.y = foot_y + 1.0
            self.vx *= 0.6
            self.vz *= 0.6
        else:
            self.on_ground = False

        # 超时自动清理。
        if self.age_ticks >= 6000 and not self.persistent:
            self.alive = False


@dataclass
class MobEntity(Entity):
    mob_type: str = "pig"
    health: float = 10.0
    max_health: float = 10.0
    ai_enabled: bool = True
    wander_cooldown: int = 0
    attack_cooldown: int = 0
    target_username: str | None = None
    aggressive_ticks: int = 0
    look_time: int = 0
    target_x: float | None = None
    target_y: float | None = None
    target_z: float | None = None

    def __init__(self, entity_id: int, x: float, y: float, z: float,
                 mob_type: str = "pig"):
        super().__init__(entity_id=entity_id, kind="mob", x=x, y=y, z=z)
        self.mob_type = mob_type
        self.profile = MOB_PROFILES.get(mob_type, MOB_PROFILES["pig"])
        self.health = float(self.profile["health"])
        self.max_health = self.health
        self.ai_enabled = True
        self.wander_cooldown = 0
        self.attack_cooldown = 0
        self.target_username = None
        self.aggressive_ticks = 0
        self.look_time = 0
        self.target_x = None
        self.target_y = None
        self.target_z = None
        from .attributes import AttributeMap
        self.attributes_version = 0
        self.attributes = AttributeMap(mob_type, self._attributes_changed)
        self.kept_nbt: dict = {}                    # world/entity_nbt.py: saved, but without an effect here
        self.absorption = 0.0
        self.invulnerable_ticks = 0
        self.last_hurt = 0.0
        self.death_time = 0
        self.invulnerable = self.silent = self.no_gravity = self.glowing = self.custom_name_visible = False
        self.sheared, self.color = False, "white"
        self.animal = animals.SPECIES.get(mob_type)             # None for other mobs
        self.age = self.forced_age = self.in_love = 0
        self.love_cause: uuid.UUID | None = None
        self.partner = self.parent = None           # what BreedGoal and FollowParentGoal walk to
        self.love_time = self.calm_down = self.eat_ticks = 0
        self.tempted = False                        # or the player that tempts it
        self.egg_time = random.randrange(6000) + 6000
        self.undead = mob_type in monsters.UNDEAD
        self.baby_zombie = False
        self.fire_ticks = -1
        self.panic_ticks, self.panic_to = 0, None   # animals: x, z and the ticks it may take
        self.size, self.jump_delay, self.airborne = 1, 0, False         # slimes
        self.creepy = self.stared = False           # endermen
        self.stared_at: str | None = None
        self.stare_ticks = self.far_ticks = self.target_since = 0
        self.speed_factor = 1.0                     # its speed compared with the profile's
        self.equipment: list = [None] * mob_equipment.SLOTS
        self.item_components: list[dict] = [{} for _ in self.equipment]
        self.drop_chances = [mob_equipment.DROP_CHANCE] * mob_equipment.SLOTS
        self.equipment_version = self.sent_equipment = 0
        self.arrow_count = self.arrow_time = 0      # arrows that stick in it
        self.aiming, self.draw_ticks = False, None  # skeletons
        self.remembers = hunting.FORGET_TICKS       # a target out of sight
        self.see_time, self.shot_wait, self.strafe_time = 0, -1, -1
        self.strafe_left = self.strafe_back = False
        self.nav = pathfinding.Navigation()
        self.flees_from = self.flees_to = None      # world/fleeing.py
        # rabbits and wolves: what the fur looks like
        self.coat = {"rabbit": "brown", "wolf": "pale", "horse": 0, "mooshroom": "red", "fox": "red", "llama": 0, "cat": "black", "parrot": 0,
                     "trader_llama": 0}.get(mob_type)
        self.hop_speed = self.hop_power = 0.0
        self.hop_wait, self.raid_wait, self.raid_ticks = 0, random.randrange(400), 0
        self.more_carrots, self.field = 0, None
        self.tame, self.owner = False, None         # the owner's UUID
        self.sitting = self.sits = False            # told to, does so
        self.collar, self.interested, self.wet, self.follows = "red", False, False, False
        self.anger_ticks, self.angry_at = 0, None
        self.prey, self.prey_why = None, 99         # a player or a mob
        self.stew = None                            # mooshrooms: the effect in the next bowl
        self.standing, self.warned = False, 0       # polar bears
        self.goat = goat.Goat() if mob_type == "goat" else None
        self.fox = fox.Fox() if mob_type == "fox" else None
        # horses; the counters are ticks, 0: no
        self.saddlebags = horse.Saddlebags(mob_type) if mob_type in horse.KINDS else None
        self.cat = cat.Cat() if mob_type in cat.KINDS else None
        self.llama = llama.Llama() if mob_type in llama.KINDS else None
        self.panda = panda.Panda() if mob_type == "panda" else None
        self.flight = flying.Flight() if mob_type in flying.KINDS else None
        self.passenger = None                       # a player: world/riding.py
        self.throws_off, self.fallen, self.last_fall = False, 0.0, 0.0
        self.ridden = -1, 0.0                       # tick, how far its rider moved it in that tick
        self.temper, self.bred, self.worn, self.crazy_to = 0, False, (None, None), None
        self.grazing = self.rearing = self.mouth_open = 0
        self.next_rear = -400
        self.in_water = self.hit_wall = False
        self.support = None                         # the block it stands on: mob_physics.move
        self.strolling = False                      # the native AI walks it to target_x, target_z
        self._rng = random.Random((entity_id << 16) ^ int(x * 31) ^ int(z * 131))
        self.metadata = {
            "mob_type": mob_type,
            "category": self.profile.get("category", "passive"),
            "health": self.health,
            "max_health": self.max_health,
            "aggressive": False,
        }

    @property
    def baby(self) -> bool:
        """LivingEntity.isBaby"""
        return self.age < 0 or self.baby_zombie

    @property
    def steered(self) -> bool:
        """LivingEntity.getControllingPassenger: the client of the rider moves it"""
        return self.passenger is not None and horse.saddled(self)

    def set_health(self, health: float) -> None:
        """LivingEntity.setHealth"""
        self.health = max(0.0, min(self.max_health, float(health)))
        self.metadata["health"] = self.health

    def _attributes_changed(self) -> None:
        """LivingEntity.onAttributeUpdated, and the values the AI uses."""
        values = self.attributes
        self.attributes_version += 1
        self.max_health = values.value("generic.max_health")
        self.metadata["max_health"] = self.max_health
        if self.health > self.max_health:
            self.set_health(self.max_health)
        self.absorption = min(self.absorption, values.value("generic.max_absorption"))
        self.refresh_profile()

    def own_data(self) -> tuple:
        """Entity data only this kind has: (index, serializer, value)"""
        if self.mob_type == "rabbit":
            return ((17, "int", rabbit.COATS[self.coat]),)
        if self.mob_type == "wolf":
            return ((17, "byte", (1 if self.sits else 0) | (4 if self.tame else 0)), (18, "uuid", self.owner),
                    (19, "bool", self.interested), (20, "dye", self.collar), (21, "int", self.anger_ticks),
                    (22, "wolf_variant", self.coat))
        if self.mob_type == "mooshroom":
            return ((17, "string", self.coat),)
        if self.mob_type == "polar_bear":
            return ((17, "bool", self.standing),)
        if self.goat is not None:
            return goat.own_data(self)
        if self.fox is not None:
            return fox.own_data(self)
        if self.panda is not None:
            return panda.own_data(self)
        if self.cat is not None:
            return cat.own_data(self)
        if self.mob_type == "parrot":
            return ((17, "byte", (1 if self.sits else 0) | (4 if self.tame else 0)), (18, "uuid", self.owner), (19, "int", self.coat))
        if self.llama is not None:
            return ((17, "byte", horse.flags(self)), (18, "bool", horse.chested(self)),
                    (19, "int", self.llama.strength), (20, "int", self.coat))
        if self.saddlebags is not None:
            return ((17, "byte", horse.flags(self)),
                    (18, "int", self.coat) if self.mob_type == "horse" else (18, "bool", horse.chested(self)))
        return ()

    def refresh_profile(self) -> None:
        """The values the AI and the physics use: from the attributes and the age."""
        values = self.attributes
        base = MOB_PROFILES.get(self.mob_type, MOB_PROFILES["pig"])
        self.profile = dict(base)
        if "speed" in base:                         # PyMC's own unit: scaled by the attribute
            name = "generic.movement_speed"
            self.speed_factor = values.value(name) / values.default(name) * (1.5 if self.baby_zombie else 1.0)
            if self.saddlebags is not None or self.panda is not None:
                self.speed_factor **= 2
            self.profile["speed"] = base["speed"] * self.speed_factor
        for key, name in (("follow_range", "generic.follow_range"), ("attack_damage", "generic.attack_damage"),
                          ("flying_speed", "generic.flying_speed")):
            if key in base and name in values.instances:
                self.profile[key] = values.value(name)
        if self.baby and "height" in base:          # LivingEntity.getAgeScale
            self.profile["height"] = base["height"] * 0.5
        if self.goat is not None and self.goat.flying:
            self.profile["width"], self.profile["height"] = goat.flying_size(self)
        if self.baby_zombie:                        # Zombie.getBaseExperienceReward
            self.profile["xp"] = tuple(int(xp * 2.5) for xp in base["xp"])
        if self.mob_type == "slime":
            self.profile.update(slime.profile(self))

    def tick(self, server, native_ai=None):
        if not self.tick_begin(server):
            return
        decided = self.tick_goals(server) or (native_ai is not None and native_ai.tick_mob(self, server))
        self.tick_finish(server, decided)

    def tick_goals(self, server) -> bool:
        """Breeding, tempting, ...: True when one of them moved the mob and no other AI may run."""
        if self.mob_type in _OWN_AI:
            return _OWN_AI[self.mob_type](self, server)
        return self.animal is not None and animals.goals(self, server)

    def tick_begin(self, server) -> bool:
        """Everything before the AI decision. Returns False when this tick ends here."""
        super().tick(server)
        if getattr(self, "invulnerable_ticks", 0) > 0:
            self.invulnerable_ticks -= 1
            if self.invulnerable_ticks == 0:
                self.last_hurt = 0.0
        if self.health <= 0:                        # LivingEntity.tickDeath
            self.death_time += 1
            if self.death_time >= 20:
                self.alive = False
            return False
        if self.animal is not None:
            animals.tick(self, server)
        if self.arrow_count > 0:
            monsters.tick_arrows(self)
        if self.fire_ticks > 0 or self.mob_type in monsters.SUN_SENSITIVE:
            monsters.tick(self, server)
        if not self.ai_enabled:
            return False
        if self.attack_cooldown > 0:
            self.attack_cooldown -= 1
        return True

    def tick_finish(self, server, decided: bool):
        """The AI (unless a goal or the native AI already decided) and the physics of this tick."""
        if not decided:
            self._tick_passive_ai(server)
        elif self.strolling:                        # the native AI knows no blocks
            pathfinding.stroll(self, server)
        self.strolling = False
        if not self.steered:
            (mob_physics if self.flight is None else flying).move(self, server)
        self.metadata["health"] = self.health
        self.metadata["aggressive"] = self.aggressive_ticks > 0

    def _find_chase_target(self, server):
        nearest = None
        follow_range = float(self.profile.get("follow_range", 16.0))
        nearest_distance = follow_range * follow_range
        for player in server.get_online_players():
            if player.gamemode in {"creative", "spectator"}:
                continue
            distance = self.distance_squared_to(player.x, player.y, player.z)
            if distance < nearest_distance:
                nearest = player
                nearest_distance = distance
        return nearest

    def _tick_passive_ai(self, server):
        if self.look_time > 0:
            self.look_time -= 1
            player = self._nearest_player(server, float(self.profile.get("look_range", 8.0)))
            if player is not None:
                self._look_at(player.x, player.y, player.z)
                self.vx *= 0.75
                self.vz *= 0.75
                return

        if self._rng.random() < 0.02:
            player = self._nearest_player(server, float(self.profile.get("look_range", 8.0)))
            if player is not None:
                self.look_time = 40 + self._rng.randint(0, 39)
                self._look_at(player.x, player.y, player.z)
                return

        self._tick_wander(server)

    def _tick_wander(self, server):
        """A random walk now and then: picks the place, pathfinding.stroll goes there"""
        if self.target_x is None:
            if self.wander_cooldown > 0:
                self.wander_cooldown -= 1
                self.vx *= 0.85
                self.vz *= 0.85
                return
            angle = self._rng.random() * math.tau
            radius = 4.0 + self._rng.random() * 6.0
            self.target_x = self.x + math.cos(angle) * radius
            self.target_y = self.y
            self.target_z = self.z + math.sin(angle) * radius
            interval = int(self.profile.get("wander_interval", 120))
            self.wander_cooldown = max(20, interval // 2 + self._rng.randint(0, interval))
        pathfinding.stroll(self, server)

    def push_to(self, x: float, z: float) -> None:
        """Straight on, whatever is in the way"""
        dx, dz = x - self.x, z - self.z
        distance = math.hypot(dx, dz)
        if distance > 1.0e-4:
            speed = float(self.profile.get("speed", 0.05))
            self.vx, self.vz = dx / distance * speed, dz / distance * speed
            self.yaw = math.degrees(math.atan2(-dx, dz))

    def _nearest_player(self, server, radius: float):
        nearest = None
        nearest_distance = radius * radius
        for player in server.get_online_players():
            distance = self.distance_squared_to(player.x, player.y, player.z)
            if distance < nearest_distance:
                nearest = player
                nearest_distance = distance
        return nearest

    def _look_at(self, x: float, y: float, z: float):
        dx = x - self.x
        dy = y - self.y
        dz = z - self.z
        horizontal = max(0.001, math.sqrt(dx * dx + dz * dz))
        self.yaw = math.degrees(math.atan2(-dx, dz))
        self.pitch = _clamp(-math.degrees(math.atan2(dy, horizontal)), -90.0, 90.0)


@dataclass
class TntEntity(Entity):
    """
    Primed TNT (net.minecraft.world.entity.item.PrimedTnt): falls, slides and
    can be pushed; explodes with power 4 when the fuse (80 ticks) runs out.
    """

    fuse: int = 80

    def __init__(self, entity_id: int, x: float, y: float, z: float, fuse: int = 80,
                 random_push: bool = True):
        super().__init__(entity_id=entity_id, kind="tnt", x=x, y=y, z=z)
        self.fuse = int(fuse)
        self.metadata = {"mob_type": "tnt", "fuse": self.fuse}
        if random_push:
            angle = random.random() * math.tau
            self.vx = -math.sin(angle) * 0.02
            self.vy = 0.2
            self.vz = -math.cos(angle) * 0.02

    def tick(self, server):
        super().tick(server)
        self.vy -= 0.04                      # applyGravity
        self._move(server)
        self.vx *= 0.98
        self.vy *= 0.98
        self.vz *= 0.98
        if self.on_ground:
            self.vx *= 0.7
            self.vz *= 0.7
            self.vy *= -0.5
        self.fuse -= 1
        self.metadata["fuse"] = self.fuse
        if self.fuse <= 0:
            self.alive = False
            queue = getattr(server, "queue_explosion", None)
            if queue is not None:
                queue(self.x, self.y + 0.0625, self.z, 4.0, self)

    # axis-separated movement of the 0.98 x 0.98 box (Entity.move, simplified)
    def _box_free(self, server, x: float, y: float, z: float) -> bool:
        half = 0.49
        x0, x1, z0, z1 = math.floor(x - half), math.floor(x + half), math.floor(z - half), math.floor(z + half)
        y0, y1 = math.floor(y), math.floor(y + 0.98)
        passable, get_block = _passable_states(), server.get_block_at
        for bx in range(x0, x1 + 1):
            for bz in range(z0, z1 + 1):
                for by in range(y0, y1 + 1):
                    if get_block(bx, by, bz) not in passable:
                        return False
        return True

    def _move(self, server):
        if self._box_free(server, self.x, self.y + self.vy, self.z):
            self.y += self.vy
            self.on_ground = False
        else:
            if self.vy < 0:
                self.y = math.floor(self.y + self.vy) + 1.0 if self._box_free(
                    server, self.x, math.floor(self.y + self.vy) + 1.0, self.z) else self.y
                self.on_ground = True
            self.vy = 0.0 if self.vy > 0 else self.vy
        if self._box_free(server, self.x + self.vx, self.y, self.z):
            self.x += self.vx
        else:
            self.vx = 0.0
        if self._box_free(server, self.x, self.y, self.z + self.vz):
            self.z += self.vz
        else:
            self.vz = 0.0


@dataclass
class LightningBoltEntity(Entity):
    """闪电实体: 雷暴天气时生成, 数 tick 后自动消失。"""

    lifetime_ticks: int = 4

    def __init__(self, entity_id: int, x: float, y: float, z: float):
        super().__init__(entity_id=entity_id, kind="lightning_bolt", x=x, y=y, z=z)
        self.lifetime_ticks = 4

    def tick(self, server):
        super().tick(server)
        self.lifetime_ticks -= 1
        if self.lifetime_ticks <= 0:
            self.alive = False


@dataclass
class ExperienceOrbEntity(Entity):
    count: int = 1

    def __init__(self, entity_id: int, x: float, y: float, z: float, count: int = 1):
        super().__init__(entity_id=entity_id, kind="orb", x=x, y=y, z=z)
        self.count = count
        self.metadata = {"count": count}

    def tick(self, server):
        super().tick(server)
        self.vy = _clamp(self.vy - 0.03, -3.92, 3.92)
        self.x += self.vx
        self.y += self.vy
        self.z += self.vz
        self.vx *= 0.98
        self.vy *= 0.98
        self.vz *= 0.98

        foot_x = math.floor(self.x)
        foot_y = math.floor(self.y - 0.1)
        foot_z = math.floor(self.z)
        block_below = server.get_block_at(foot_x, foot_y, foot_z)
        if block_below not in (None, 0, 80):
            self.on_ground = True
            self.vy = 0.0
            self.y = foot_y + 0.2
            self.vx *= 0.7
            self.vz *= 0.7
        else:
            self.on_ground = False

        if self.age_ticks >= 6000 and not self.persistent:
            self.alive = False


class EntityManager:
    def __init__(self, server):
        self.server = server
        self.entities: dict[int, Entity] = {}
        self._by_kind: dict[str, dict[int, Entity]] = {}   # kind -> id -> entity (index for of_kind)
        self.tick_stamp = 0                                 # increases every tick (per-tick caches)
        self.spawned_at: dict[int, float] = {}
        self.removed_ids: list[int] = []
        self.mob_events: list[tuple] = []                   # world/animals.py run_events
        self.native_ai = None
        try:
            from .ai_native import NativeMobAiEngine
            self.native_ai = NativeMobAiEngine()
        except Exception:
            self.native_ai = None

    def create_item(self, x: float, y: float, z: float,
                    item_name: str = "minecraft:stone", count: int = 1, stack=None) -> ItemEntity:
        """An item entity; stack (optional) gives the item's components (count still comes from count)."""
        entity = ItemEntity(self.server.get_next_entity_id(), x, y, z, item_name, count, stack)
        self.add_entity(entity)
        return entity

    def create_mob(self, x: float, y: float, z: float, mob_type: str = "pig") -> MobEntity:
        entity = MobEntity(self.server.get_next_entity_id(), x, y, z, mob_type)
        self.add_entity(entity)
        return entity

    def create_experience_orb(self, x: float, y: float, z: float, count: int = 1) -> ExperienceOrbEntity:
        entity = ExperienceOrbEntity(self.server.get_next_entity_id(), x, y, z, count)
        self.add_entity(entity)
        return entity

    def create_tnt(self, x: float, y: float, z: float, fuse: int = 80,
                   random_push: bool = True) -> TntEntity:
        entity = TntEntity(self.server.get_next_entity_id(), x, y, z, fuse, random_push)
        self.add_entity(entity)
        pending = getattr(self.server, "_pending_entity_spawns", None)
        if pending is not None:
            pending.append(entity.entity_id)
        return entity

    def create_lightning(self, x: float, y: float, z: float) -> LightningBoltEntity:
        entity = LightningBoltEntity(self.server.get_next_entity_id(), x, y, z)
        self.add_entity(entity)
        return entity

    def add_entity(self, entity: Entity):
        self.entities[entity.entity_id] = entity
        self._by_kind.setdefault(entity.kind, {})[entity.entity_id] = entity
        self.spawned_at[entity.entity_id] = time.time()

    def remove_entity(self, entity_id: int) -> Entity | None:
        self.spawned_at.pop(entity_id, None)
        entity = self.entities.pop(entity_id, None)
        if entity is not None:
            self.removed_ids.append(entity_id)
            bucket = self._by_kind.get(entity.kind)
            if bucket is not None:
                bucket.pop(entity_id, None)
        return entity

    def of_kind(self, kind: str) -> list[Entity]:
        """Living entities of one kind, without scanning every entity."""
        return [entity for entity in self._by_kind.get(kind, {}).values() if entity.alive]

    def get_entity(self, entity_id: int) -> Entity | None:
        return self.entities.get(entity_id)

    def list_entities(self) -> list[Entity]:
        return [entity for entity in self.entities.values() if entity.alive]

    def count_by_kind(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for entity in self.list_entities():
            counts[entity.kind] = counts.get(entity.kind, 0) + 1
        return counts

    def count_mobs(self) -> int:
        return sum(1 for entity in self.list_entities() if entity.kind == "mob")

    def tick(self):
        self.tick_stamp += 1
        to_remove: list[int] = []
        mobs_for_native: list = []
        finishing: list = []
        for entity in tuple(self.entities.values()):        # eggs, newborns: they tick from the next tick on
            if not entity.alive:
                to_remove.append(entity.entity_id)
                continue
            if isinstance(entity, MobEntity) and self.native_ai is not None:
                if entity.tick_begin(self.server):
                    if entity.tick_goals(self.server):
                        entity.tick_finish(self.server, True)
                        continue
                    mobs_for_native.append(entity)
                    finishing.append(entity)
                if not entity.alive:
                    to_remove.append(entity.entity_id)
                continue
            if isinstance(entity, MobEntity):
                entity.tick(self.server, self.native_ai)
            else:
                entity.tick(self.server)
            if not entity.alive:
                to_remove.append(entity.entity_id)

        # every mob's AI in one native round trip, then each mob's remaining steps
        if mobs_for_native:
            done = self.native_ai.tick_batch(mobs_for_native, self.server)   # ids of mobs it decided for
            for entity in finishing:
                entity.tick_finish(self.server, id(entity) in done)
                if not entity.alive:
                    to_remove.append(entity.entity_id)

        from .vibrations import entities_moved
        entities_moved(self.server, self.entities.values())

        for entity_id in to_remove:
            self.remove_entity(entity_id)

    def shutdown(self):
        if self.native_ai is not None:
            self.native_ai.shutdown()
            self.native_ai = None

    def consume_removed_ids(self) -> list[int]:
        removed = list(dict.fromkeys(self.removed_ids))
        self.removed_ids.clear()
        return removed
