# ============================================================
# PyMC - Player Commands
# tp, gamemode, give, clear, kill, xp, effect, enchant
# ============================================================

from commands.framework import Command, CommandContext, SUCCESS, FAILURE
from commands.selector import resolve_selector


def register(manager):
    """Register all player-related commands."""

    # --- /tp ---
    # --- /gamemode ---
    # --- /give ---
    # --- /clear ---
    # --- /kill ---
    # --- /xp ---
    # --- /effect ---
    from commands.arguments import parse_effect_name, EFFECT_NAMES

    async def _effect(ctx: CommandContext) -> int:
        """effect give <targets> <effect> [<seconds>|infinite] [<amplifier>] [<hideParticles>]
        effect clear [<targets>] [<effect>]   (vanilla syntax)"""
        from network.connection import Connection
        from world import effects

        tokens = ctx.arguments.get("_raw_tokens", [])
        args = tokens[1:] if len(tokens) > 1 else []
        if not args or args[0].lower() not in ("give", "clear"):
            await ctx.reply("[PyMC] 用法: effect give <目标> <效果> [秒数|infinite] [等级] [隐藏粒子] | effect clear [目标] [效果]")
            return FAILURE
        sub = args[0].lower()

        if sub == "give":
            if len(args) < 3:
                await ctx.reply("[PyMC] 用法: effect give <目标> <效果> [秒数|infinite] [等级] [隐藏粒子]")
                return FAILURE
            try:
                name = parse_effect_name(args[2]).removeprefix("minecraft:")
            except ValueError as e:
                await ctx.reply(f"[PyMC] {e}")
                return FAILURE
            duration = 30 * 20                         # vanilla default: 30 seconds
            if len(args) >= 4:
                if args[3].lower() == "infinite":
                    duration = effects.INFINITE
                else:
                    try:
                        seconds = int(args[3])
                    except ValueError:
                        await ctx.reply("[PyMC] 持续时间必须是 1-1000000 的整数或 infinite")
                        return FAILURE
                    if not 1 <= seconds <= 1000000:
                        await ctx.reply("[PyMC] 持续时间必须是 1-1000000 的整数或 infinite")
                        return FAILURE
                    duration = seconds * 20
            amplifier = 0
            if len(args) >= 5:
                try:
                    amplifier = int(args[4])
                except ValueError:
                    amplifier = -1
                if not 0 <= amplifier <= 255:
                    await ctx.reply("[PyMC] 等级必须是 0-255 的整数")
                    return FAILURE
            hide_particles = len(args) >= 6 and args[5].lower() in ("true", "1")
            if name in effects.INSTANT and duration != effects.INFINITE:
                duration = 1

            players = [t for t in resolve_selector(ctx.server, ctx.sender, args[1]) if isinstance(t, Connection)]
            if not players:
                await ctx.reply(f"[PyMC] 未找到目标: {args[1]}")
                return FAILURE
            applied = 0
            for player in players:
                if await effects.give(player, name, duration, amplifier, ctx.server,
                                      particles=not hide_particles):
                    applied += 1
            if not applied:
                await ctx.reply("[PyMC] 无法应用效果 (目标已有更强的效果)")
                return FAILURE
            names = ", ".join(p.username for p in players)
            await ctx.reply(f"[PyMC] 已给予 {names} {name} 效果 (等级 {amplifier + 1})")
            return SUCCESS

        # clear
        target = args[1] if len(args) >= 2 else "@s"
        players = [t for t in resolve_selector(ctx.server, ctx.sender, target) if isinstance(t, Connection)]
        if not players:
            await ctx.reply(f"[PyMC] 未找到目标: {target}")
            return FAILURE
        name = None
        if len(args) >= 3:
            try:
                name = parse_effect_name(args[2]).removeprefix("minecraft:")
            except ValueError as e:
                await ctx.reply(f"[PyMC] {e}")
                return FAILURE
        cleared = 0
        for player in players:
            cleared += int(await effects.remove(player, name)) if name else await effects.clear(player)
        if not cleared:
            await ctx.reply("[PyMC] 目标没有可移除的效果")
            return FAILURE
        await ctx.reply(f"[PyMC] 已移除 {cleared} 个效果")
        return SUCCESS

    def _effect_suggest(ctx: CommandContext) -> list[str]:
        tokens = ctx.input_string.split()
        if len(tokens) == 2:
            return ["give", "clear"]
        if len(tokens) >= 3 and tokens[1] == "give":
            if len(tokens) == 3:
                return ["@a", "@p", "@s"]
            if len(tokens) == 4:
                return list(EFFECT_NAMES.keys())
        return []

    cmd_effect = Command(
        name="effect",
        description="给予或清除状态效果",
        usage="effect give <目标> <效果> [秒数] [放大器] | effect clear <目标> [效果]",
        permission="command.effect",
        category="player",
    )
    cmd_effect._execute_func = _effect
    cmd_effect._suggest_func = _effect_suggest
    manager.register(cmd_effect)

    # --- /enchant ---
    from commands.arguments import parse_enchantment_name, ENCHANTMENT_NAMES

    async def _enchant(ctx: CommandContext) -> int:
        from network.connection import Connection

        tokens = ctx.arguments.get("_raw_tokens", [])
        args = tokens[1:] if len(tokens) > 1 else []

        if not args:
            await ctx.reply("[PyMC] 用法: enchant <目标> <附魔> [等级]")
            return FAILURE

        target = ctx.sender
        target_spec = args[0]

        if ctx.sender is None or (len(args) >= 2 and not _is_number(args[1]) and args[1].lower() not in ENCHANTMENT_NAMES):
            targets = resolve_selector(ctx.server, ctx.sender, target_spec)
            players = [t for t in targets if isinstance(t, Connection)]
            if players:
                target = players[0]
            elif ctx.sender is None:
                await ctx.reply(f"[PyMC] 未找到目标: {target_spec}")
                return FAILURE

        enchant_idx = 1 if target != ctx.sender else 0
        if enchant_idx >= len(args):
            await ctx.reply("[PyMC] 用法: enchant <目标> <附魔> [等级]")
            return FAILURE

        try:
            enchant_name = parse_enchantment_name(args[enchant_idx])
        except ValueError as e:
            await ctx.reply(f"[PyMC] {e}")
            return FAILURE

        level = 1
        if len(args) > enchant_idx + 1:
            try:
                level = int(args[enchant_idx + 1])
                level = max(1, min(255, level))
            except ValueError:
                await ctx.reply("[PyMC] 等级格式无效")
                return FAILURE

        if target is None:
            await ctx.reply("[PyMC] 未找到目标")
            return FAILURE

        if hasattr(target, 'inventory_obj') and target.inventory_obj is not None:
            slot = target.selected_hotbar_slot
            item = target.inventory_obj.get_item_in_slot(slot)
            if item is not None:
                if "enchantments" not in item:
                    item["enchantments"] = {}
                item["enchantments"][enchant_name] = level
                await ctx.reply(f"[PyMC] 已附魔 {target.username} 手持物品: {enchant_name} {level}")
                return SUCCESS
            else:
                await ctx.reply(f"[PyMC] {target.username} 手中没有物品")
                return FAILURE

        await ctx.reply(f"[PyMC] 已附魔 {target.username}: {enchant_name} {level}")
        return SUCCESS

    def _enchant_suggest(ctx: CommandContext) -> list[str]:
        tokens = ctx.input_string.split()
        if len(tokens) >= 3:
            partial = tokens[-1] if tokens[-1] else ""
            return [e for e in ENCHANTMENT_NAMES if e.startswith(partial)]
        return []

    cmd_enchant = Command(
        name="enchant",
        description="给手持物品添加附魔",
        usage="enchant <目标> <附魔> [等级]",
        permission="command.enchant",
        category="player",
    )
    cmd_enchant._execute_func = _enchant
    cmd_enchant._suggest_func = _enchant_suggest
    manager.register(cmd_enchant)


    # --- /damage ---

def _is_number(s: str) -> bool:
    try:
        float(s)
        return True
    except ValueError:
        return False


