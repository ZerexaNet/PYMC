"""
原版 1.21.1 药水/状态效果系统（MobEffect / MobEffectInstance）。

- 效果注册表：``EFFECTS`` 按 1.21.1 ``minecraft:mob_effect`` 注册顺序排列，
  下标即协议中的效果 id（Entity Effect 包）。
- ``EffectInstance``：等级（amplifier，0 = I 级）、剩余时长（tick，
  -1 = 无限）、环境/粒子/图标标志，以及被更高等级效果压住时保留的
  hidden 效果（原版叠加规则）。
- ``EffectContainer``：挂在实体/玩家上的一组效果。施加规则与原版一致：
  同效果高等级覆盖（旧的转为 hidden 保留）、低等级不覆盖（存为 hidden，
  当前效果结束后恢复）、同等级时长更长则刷新时长。
- 每 tick 结算周期效果：生命恢复、凋零、中毒（不致死）、饱和、饥饿；
  瞬间治疗/瞬间伤害在施加时立即结算（亡灵生物反转）。
- 属性修正以数据形式提供（``attribute_modifiers``），供移动/战斗计算查询：
  速度、缓慢、急迫、挖掘疲劳、力量、虚弱、跳跃提升、生命提升、
  伤害吸收、幸运、霉运、击退抗性（龟甲）等。
- ``potion_effects(name)``：酿造药水名（healing / long_swiftness /
  strong_poison / turtle_master ...）到效果列表的映射，时长与等级为原版数值。

结算对象是鸭子类型：需要 ``health`` / ``max_health`` 属性，可选
``food`` / ``saturation`` / ``absorption`` / ``undead``。
"""

from __future__ import annotations

from dataclasses import dataclass, field

# 1.21.1 minecraft:mob_effect 注册顺序（下标 = 协议 id）
EFFECTS = (
    "speed", "slowness", "haste", "mining_fatigue", "strength",
    "instant_health", "instant_damage", "jump_boost", "nausea",
    "regeneration", "resistance", "fire_resistance", "water_breathing",
    "invisibility", "blindness", "night_vision", "hunger", "weakness",
    "poison", "wither", "health_boost", "absorption", "saturation",
    "glowing", "levitation", "luck", "unluck", "slow_falling",
    "conduit_power", "dolphins_grace", "bad_omen", "hero_of_the_village",
    "darkness", "trial_omen", "raid_omen", "wind_charged", "weaving",
    "oozing", "infested",
)
EFFECT_IDS = {name: i for i, name in enumerate(EFFECTS)}
# MobEffect.getColor，顺序同 EFFECTS
EFFECT_COLOURS = dict(zip(EFFECTS, (
    3402751, 9154528, 14270531, 4866583, 16762624, 16262179, 11101546, 16646020, 5578058, 13458603,
    9520880, 16750848, 10017472, 16185078, 2039587, 12779366, 5797459, 4738376, 8889187, 7561558,
    16284963, 2445989, 16262179, 9740385, 13565951, 5882118, 12624973, 15978425, 1950417, 8954814,
    745784, 4521796, 2696993, 1484454, 14565464, 12438015, 7891290, 10092451, 9214860,
)))

INSTANT = {"instant_health", "instant_damage", "saturation"}

# 属性修正（每级）：属性 -> (运算, 每级增量)。运算与原版一致：
# add_value / add_multiplied_base / add_multiplied_total。
ATTRIBUTE_MODIFIERS = {
    "speed": {"movement_speed": ("add_multiplied_total", 0.20)},
    "slowness": {"movement_speed": ("add_multiplied_total", -0.15)},
    "haste": {"attack_speed": ("add_multiplied_total", 0.10)},
    "mining_fatigue": {"attack_speed": ("add_multiplied_total", -0.10)},
    "strength": {"attack_damage": ("add_value", 3.0)},
    "weakness": {"attack_damage": ("add_value", -4.0)},
    "jump_boost": {"jump_strength": ("add_value", 0.1)},
    "health_boost": {"max_health": ("add_value", 4.0)},
    "absorption": {"max_absorption": ("add_value", 4.0)},
    "luck": {"luck": ("add_value", 1.0)},
    "unluck": {"luck": ("add_value", -1.0)},
}


def effect_id(name: str) -> int | None:
    return EFFECT_IDS.get(name.split(":", 1)[-1])


@dataclass
class EffectInstance:
    effect: str
    amplifier: int = 0
    duration: int = 0            # 剩余 tick，-1 = 无限
    ambient: bool = False
    show_particles: bool = True
    show_icon: bool = True
    hidden: "EffectInstance | None" = None

    @property
    def infinite(self) -> bool:
        return self.duration < 0

    def copy(self) -> "EffectInstance":
        return EffectInstance(self.effect, self.amplifier, self.duration,
                              self.ambient, self.show_particles, self.show_icon,
                              self.hidden.copy() if self.hidden else None)


class EffectContainer:
    """一个实体身上的全部效果（原版 LivingEntity.activeEffects）。"""

    def __init__(self):
        self._effects: dict[str, EffectInstance] = {}

    def __contains__(self, effect: str) -> bool:
        return effect in self._effects

    def __len__(self) -> int:
        return len(self._effects)

    def get(self, effect: str) -> EffectInstance | None:
        return self._effects.get(effect)

    def all(self) -> list[EffectInstance]:
        return list(self._effects.values())

    def add(self, instance: EffectInstance, target=None) -> bool:
        """
        按原版规则施加效果，返回是否改变了当前生效效果。
        瞬间效果立即结算（需要 target），不进入容器。
        """
        if instance.effect in INSTANT:
            if target is not None:
                apply_instant(instance, target)
            return True
        current = self._effects.get(instance.effect)
        if current is None:
            self._effects[instance.effect] = instance
            changed = True
        else:
            changed = self._merge(current, instance)
        if instance.effect == "absorption" and target is not None:      # AbsorptionMobEffect.onEffectStarted
            target.absorption = max(getattr(target, "absorption", 0.0), 4.0 * (instance.amplifier + 1))
        return changed

    def _merge(self, current: EffectInstance, new: EffectInstance) -> bool:
        """MobEffectInstance.update：返回当前生效效果是否被替换/刷新。"""
        if new.amplifier > current.amplifier:
            # 高等级覆盖；旧效果作为 hidden 保留（其 hidden 链一并保留）
            old = current.copy()
            old.hidden = current.hidden
            current.amplifier = new.amplifier
            current.duration = new.duration
            current.ambient = new.ambient
            current.show_particles = new.show_particles
            current.show_icon = new.show_icon
            # 新效果自带的 hidden 与旧效果合并（取更强/更久者保留在链中）
            current.hidden = old
            if new.hidden is not None:
                self._merge_hidden(current, new.hidden)
            return True
        if new.amplifier == current.amplifier:
            if new.infinite or (not current.infinite and new.duration > current.duration):
                current.duration = new.duration
                current.ambient = new.ambient
                current.show_particles = new.show_particles
                current.show_icon = new.show_icon
                return True
            return False
        # 低等级：存为 hidden，当前效果结束后恢复
        return self._merge_hidden(current, new)

    def _merge_hidden(self, current: EffectInstance, new: EffectInstance) -> bool:
        if current.hidden is None:
            current.hidden = new.copy()
            return False
        return self._merge(current.hidden, new)

    def remove(self, effect: str) -> bool:
        return self._effects.pop(effect, None) is not None

    def clear(self) -> list[str]:
        removed = list(self._effects)
        self._effects.clear()
        return removed

    def tick(self, target) -> list[str]:
        """
        推进一 tick：结算周期效果、递减时长、过期后恢复 hidden。
        返回本 tick 结束（且无 hidden 恢复）的效果名。
        """
        ended = []
        for effect, inst in list(self._effects.items()):
            if not _tick_effect(inst, target):
                del self._effects[effect]
                ended.append(effect)
                continue
            if inst.infinite:
                continue
            inst.duration -= 1
            if inst.duration > 0:
                continue
            if inst.hidden is not None:
                hidden = inst.hidden
                inst.amplifier = hidden.amplifier
                inst.duration = hidden.duration
                inst.ambient = hidden.ambient
                inst.show_particles = hidden.show_particles
                inst.show_icon = hidden.show_icon
                inst.hidden = hidden.hidden
            else:
                del self._effects[effect]
                ended.append(effect)
        return ended

    def attribute_modifiers(self) -> dict[str, list[tuple[str, float]]]:
        """当前生效效果的属性修正：属性 -> [(运算, 总量), ...]。"""
        out: dict[str, list[tuple[str, float]]] = {}
        for inst in self._effects.values():
            for attr, (op, per_level) in ATTRIBUTE_MODIFIERS.get(inst.effect, {}).items():
                out.setdefault(attr, []).append((op, per_level * (inst.amplifier + 1)))
        return out

    def modifier_total(self, attribute: str, base: float) -> float:
        """按原版顺序把修正作用到基础值上。"""
        mods = self.attribute_modifiers().get(attribute, [])
        value = base
        for op, amount in mods:
            if op == "add_value":
                value += amount
        multiplied_base = value
        for op, amount in mods:
            if op == "add_multiplied_base":
                value += multiplied_base * amount
        for op, amount in mods:
            if op == "add_multiplied_total":
                value *= 1.0 + amount
        return value


def apply_instant(instance: EffectInstance, target) -> None:
    """瞬间治疗/伤害/饱和：施加时立即结算，亡灵生物治疗与伤害反转。"""
    level = instance.amplifier + 1
    undead = bool(getattr(target, "undead", False))
    if instance.effect == "saturation":
        if hasattr(target, "food"):
            target.food = min(20, target.food + level)
            target.saturation = min(getattr(target, "saturation", 0.0) + level * 2.0,
                                    float(target.food))
        return
    amount = float(4 << instance.amplifier)   # 4 * 2^amplifier
    healing = (instance.effect == "instant_health") != undead
    if healing:
        target.health = min(getattr(target, "max_health", 20.0), target.health + amount)
    else:
        _damage(target, amount)


def _damage(target, amount: float) -> None:
    absorption = getattr(target, "absorption", 0.0)
    if absorption > 0:
        absorbed = min(absorption, amount)
        target.absorption = absorption - absorbed
        amount -= absorbed
    target.health = max(0.0, target.health - amount)


def _tick_effect(inst: EffectInstance, target) -> bool:
    """周期结算（原版 MobEffect.applyEffectTick 的触发间隔）。返回 False 时效果立即结束。"""
    amp = inst.amplifier
    duration = inst.duration
    if inst.effect == "regeneration":
        interval = max(1, 50 >> amp)
        if duration % interval == 0 and target.health < getattr(target, "max_health", 20.0):
            target.health = min(getattr(target, "max_health", 20.0), target.health + 1.0)
    elif inst.effect == "wither":
        interval = max(1, 40 >> amp)
        if duration % interval == 0:
            _damage(target, 1.0)
    elif inst.effect == "poison":
        interval = max(1, 25 >> amp)
        if duration % interval == 0 and target.health > 1.0:
            if getattr(target, "absorption", 0.0) > 0:
                _damage(target, 1.0)
            else:
                target.health = max(1.0, target.health - 1.0)   # 中毒不致死
    elif inst.effect == "hunger":
        if hasattr(target, "food") and hasattr(target, "gamemode"):       # HungerMobEffect
            from .food import add_exhaustion
            add_exhaustion(target, 0.005 * (amp + 1))
    elif inst.effect == "absorption":
        return getattr(target, "absorption", 0.0) > 0      # 吸收心打光后效果随之结束
    return True


# --------------------------------------------------------------------------
# 酿造药水 -> 效果（原版 Potions 注册表数值，时长单位 tick）
# --------------------------------------------------------------------------

def _e(effect, seconds, amplifier=0):
    return (effect, amplifier, int(seconds * 20))


_POTION_EFFECTS = {
    "water": [], "mundane": [], "thick": [], "awkward": [],
    "night_vision": [_e("night_vision", 180)],
    "long_night_vision": [_e("night_vision", 480)],
    "invisibility": [_e("invisibility", 180)],
    "long_invisibility": [_e("invisibility", 480)],
    "leaping": [_e("jump_boost", 180)],
    "long_leaping": [_e("jump_boost", 480)],
    "strong_leaping": [_e("jump_boost", 90, 1)],
    "fire_resistance": [_e("fire_resistance", 180)],
    "long_fire_resistance": [_e("fire_resistance", 480)],
    "swiftness": [_e("speed", 180)],
    "long_swiftness": [_e("speed", 480)],
    "strong_swiftness": [_e("speed", 90, 1)],
    "slowness": [_e("slowness", 90)],
    "long_slowness": [_e("slowness", 240)],
    "strong_slowness": [_e("slowness", 20, 3)],
    "turtle_master": [_e("slowness", 20, 3), _e("resistance", 20, 2)],
    "long_turtle_master": [_e("slowness", 40, 3), _e("resistance", 40, 2)],
    "strong_turtle_master": [_e("slowness", 20, 5), _e("resistance", 20, 3)],
    "water_breathing": [_e("water_breathing", 180)],
    "long_water_breathing": [_e("water_breathing", 480)],
    "healing": [_e("instant_health", 0)],
    "strong_healing": [_e("instant_health", 0, 1)],
    "harming": [_e("instant_damage", 0)],
    "strong_harming": [_e("instant_damage", 0, 1)],
    "poison": [_e("poison", 45)],
    "long_poison": [_e("poison", 90)],
    "strong_poison": [_e("poison", 21, 1)],
    "regeneration": [_e("regeneration", 45)],
    "long_regeneration": [_e("regeneration", 90)],
    "strong_regeneration": [_e("regeneration", 22, 1)],
    "strength": [_e("strength", 180)],
    "long_strength": [_e("strength", 480)],
    "strong_strength": [_e("strength", 90, 1)],
    "weakness": [_e("weakness", 90)],
    "long_weakness": [_e("weakness", 240)],
    "luck": [_e("luck", 300)],
    "slow_falling": [_e("slow_falling", 90)],
    "long_slow_falling": [_e("slow_falling", 240)],
    "wind_charged": [_e("wind_charged", 180)],
    "weaving": [_e("weaving", 180)],
    "oozing": [_e("oozing", 180)],
    "infested": [_e("infested", 180)],
}


def potion_effects(name: str, scale: float = 1.0) -> list[EffectInstance]:
    """
    药水名 -> 效果实例列表。scale 为时长缩放：喷溅按距离（原版最高 1.0，
    越远越短）、滞留为 0.25。瞬间效果不受缩放影响。
    """
    short = name.split(":", 1)[-1]
    out = []
    for effect, amplifier, duration in _POTION_EFFECTS.get(short, []):
        if effect not in INSTANT and scale != 1.0:
            duration = max(1, int(duration * scale))
        out.append(EffectInstance(effect, amplifier, duration))
    return out
