# ============================================================
# PyMC - /counter: 漏斗计数器 (Carpet CounterCommand, 开关 hopper-counter)
#   /counter                       所有有物品的计数器
#   /counter reset                 重置全部
#   /counter <颜色>                一个计数器 (游戏刻计时)
#   /counter <颜色> realtime       一个计数器 (现实时间计时)
#   /counter <颜色> reset          重置一个
# ============================================================

from commands.framework import Command, CommandContext, SUCCESS, FAILURE


def register(manager):
    from world import hopper_counter, tech_features

    async def _execute(ctx: CommandContext) -> int:
        if not tech_features.enabled("hopper-counter"):
            await ctx.reply("[PyMC] 漏斗计数器未开启，请先执行 /techrule hopper-counter true")
            return FAILURE
        tokens = ctx.arguments.get("_raw_tokens", [])
        args = [t.lower() for t in tokens[1:]]
        server = ctx.server
        if not args:
            for line in hopper_counter.format_all(server, False):
                await ctx.reply(line)
            return SUCCESS
        if args == ["reset"]:
            hopper_counter.reset_all(server, False)
            await ctx.reply("Restarted all counters")
            return SUCCESS
        color = args[0]
        if color not in hopper_counter.COUNTERS or len(args) > 2 or (len(args) == 2 and args[1] not in ("reset", "realtime")):
            await ctx.reply("[PyMC] 用法: /counter [reset | <颜色> [reset|realtime]]，颜色: "
                            + ", ".join(hopper_counter.DYES))
            return FAILURE
        counter = hopper_counter.COUNTERS[color]
        if len(args) == 2 and args[1] == "reset":
            counter.reset(hopper_counter.game_time(server))
            await ctx.reply(f"Restarted {color} counter")
            return SUCCESS
        for line in counter.format(hopper_counter.game_time(server), realtime=len(args) == 2):
            await ctx.reply(line)
        return SUCCESS

    def _suggest(ctx: CommandContext) -> list[str]:
        tokens = (getattr(ctx, "input_string", "") or "").split()
        if len(tokens) >= 2 and tokens[1].lower() in hopper_counter.COUNTERS:
            return ["reset", "realtime"]
        return ["reset", *hopper_counter.DYES]

    cmd = Command(
        name="counter",
        description="漏斗计数器 (Carpet): 查看/重置指向羊毛的漏斗计数, 需开启 hopper-counter",
        usage="counter [reset | <颜色> [reset|realtime]]",
        permission="command.counter",
    )
    cmd._execute_func = _execute
    cmd.suggest(_suggest)
    manager.register(cmd)
