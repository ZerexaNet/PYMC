# ============================================================
# PyMC - /techrule: 查看和切换生电特性开关 (world/tech_features.py)
# ============================================================

from commands.framework import Command, CommandContext, SUCCESS, FAILURE


def _fmt(value) -> str:
    return str(value).lower() if isinstance(value, bool) else str(value)


def register(manager):
    from world import tech_features

    async def _execute(ctx: CommandContext) -> int:
        tokens = ctx.arguments.get("_raw_tokens", [])
        args = tokens[1:] if len(tokens) > 1 else []

        if not args:
            await ctx.reply("[PyMC] 生电特性开关 (默认值即原版行为)：")
            for name in tech_features.names():
                value = tech_features.get(name)
                mark = "" if value == tech_features.default(name) else " (已修改)"
                await ctx.reply(f"  {name} = {_fmt(value)}{mark} - {tech_features.description(name)}")
            return SUCCESS

        name = next((n for n in tech_features.names() if n == args[0].lower()), None)
        if name is None:
            await ctx.reply(f"[PyMC] 未知开关: {args[0]}，可用: {', '.join(tech_features.names())}")
            return FAILURE
        if len(args) == 1:
            await ctx.reply(f"[PyMC] {name} = {_fmt(tech_features.get(name))} "
                            f"(原版默认 {_fmt(tech_features.default(name))}) - {tech_features.description(name)}")
            return SUCCESS

        raw = tech_features.default(name) if args[1].lower() == "default" else args[1]
        try:
            value = tech_features.set_value(name, raw)
        except ValueError as e:
            await ctx.reply(f"[PyMC] {e}")
            return FAILURE
        config = getattr(ctx.server, "config", None)
        path = getattr(ctx.server, "config_path", None)
        if isinstance(config, dict):
            config[name] = value
            if path:
                from config import save_config
                save_config(config, path)
        engine = getattr(ctx.server, "redstone_engine", None)
        kind = "C++" if engine is not None and hasattr(engine, "lib") else "Python"
        await ctx.success(f"生电开关 {name} 已设置为 {_fmt(value)} (红石引擎: {kind}，已写入 server.properties)")
        return SUCCESS

    def _suggest(ctx: CommandContext) -> list[str]:
        tokens = (getattr(ctx, "input_string", "") or "").split()
        name = next((n for n in tech_features.names() if len(tokens) >= 2 and n == tokens[1].lower()), None)
        if name is None:
            return tech_features.names()
        if name in tech_features.LIMITS:
            values = [str(tech_features.default(name)), "-1", "default"]
        else:
            values = ["true", "false", "default"]
        return values if len(tokens) >= 3 else values + [name]

    cmd = Command(
        name="techrule",
        description="查看和切换生电特性开关 (TNT/铁轨/地毯复制、准连接、BUD、0t、连锁更新上限、漏斗计数器)",
        usage="techrule [开关] [值|default]",
        permission="command.gamerule",
    )
    cmd._execute_func = _execute
    cmd.suggest(_suggest)
    manager.register(cmd)
