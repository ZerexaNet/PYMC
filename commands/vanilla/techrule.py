# ============================================================
# PyMC - /techrule: 开关生电特性 (world/tech_rules.py)
# ============================================================

from commands.framework import Command, CommandContext, SUCCESS, FAILURE


def _fmt(value) -> str:
    return str(value).lower() if isinstance(value, bool) else str(value)


def register(manager):
    from world.tech_rules import RULES, rules_for

    async def _execute(ctx: CommandContext) -> int:
        rules = rules_for(ctx.server)
        tokens = ctx.arguments.get("_raw_tokens", [])
        args = tokens[1:] if len(tokens) > 1 else []

        if not args:
            await ctx.reply("[PyMC] 生电特性 (默认值即原版行为)：")
            for name, rule in RULES.items():
                value = rules[name]
                mark = "" if value == rule.default else " (已修改)"
                await ctx.reply(f"  {name} = {_fmt(value)}{mark} - {rule.description}")
            return SUCCESS

        name = next((n for n in RULES if n.lower() == args[0].lower()), None)
        if name is None:
            await ctx.reply(f"[PyMC] 未知特性: {args[0]}，可用: {', '.join(RULES)}")
            return FAILURE
        rule = RULES[name]
        if len(args) == 1:
            await ctx.reply(f"[PyMC] {name} = {_fmt(rules[name])} (原版默认 {_fmt(rule.default)}) - {rule.description}")
            return SUCCESS

        raw = rule.default if args[1].lower() == "default" else args[1]
        try:
            value = rules.set(name, raw)
        except ValueError as e:
            await ctx.reply(f"[PyMC] {e}")
            return FAILURE
        config = getattr(ctx.server, "config", None)
        path = getattr(ctx.server, "config_path", None)
        if isinstance(config, dict) and path:
            from config import save_config
            save_config(config, path)
        engine = getattr(ctx.server, "redstone_engine", None)
        kind = "C++" if engine is not None and hasattr(engine, "lib") else "Python"
        await ctx.success(f"生电特性 {name} 已设置为 {_fmt(value)} (红石引擎: {kind}，已写入 {rule.config_key})")
        return SUCCESS

    def _suggest(ctx: CommandContext) -> list[str]:
        tokens = (getattr(ctx, "input_string", "") or "").split()
        name = next((n for n in RULES if len(tokens) >= 2 and n.lower() == tokens[1].lower()), None)
        if name is None:
            return list(RULES)
        rule = RULES[name]
        values = ["true", "false", "default"] if isinstance(rule.default, bool) else [str(rule.default), "-1", "default"]
        return values if len(tokens) >= 3 else values + [name]

    cmd = Command(
        name="techrule",
        description="开关生电特性 (准连接、0t 活塞、活塞复制、连锁更新上限)",
        usage="techrule [特性] [值|default]",
        permission="command.gamerule",
    )
    cmd._execute_func = _execute
    cmd.suggest(_suggest)
    manager.register(cmd)
