# ============================================================
# PyMC - /data Command
# Read/modify NBT data of blocks, entities, and storage
# ============================================================

import json
import logging
import math

from commands.framework import Command, CommandContext, SUCCESS, FAILURE
from commands.selector import resolve_selector

logger = logging.getLogger("PyMC.数据")


def register(manager):
    async def _execute(ctx: CommandContext) -> int:
        pass

        tokens = ctx.arguments.get("_raw_tokens", [])
        args = tokens[1:] if len(tokens) > 1 else []

        if not args:
            await ctx.reply("[PyMC] 用法: data <get|merge|modify|remove> <block|entity|storage> <目标> [路径] [缩放]")
            return FAILURE

        action = args[0].lower()
        if action not in ("get", "merge", "modify", "remove"):
            await ctx.reply(f"[PyMC] 未知操作: {action}")
            return FAILURE

        if len(args) < 2:
            await ctx.reply(f"[PyMC] 用法: data {action} <block|entity|storage> <目标>")
            return FAILURE

        target_type = args[1].lower()

        if target_type == "entity":
            return await _entity_data(ctx, action)

        # === data get ===
        if action == "get":
            if target_type == "block":
                if len(args) < 5:
                    await ctx.reply("[PyMC] 用法: data get block <x> <y> <z> [路径]")
                    return FAILURE
                try:
                    from commands.arguments import parse_coordinate, resolve_coordinate
                    bx, by, bz = 0.0, 100.0, 0.0
                    if ctx.sender and hasattr(ctx.sender, 'x'):
                        bx, by, bz = ctx.sender.x, ctx.sender.y, ctx.sender.z
                    x = int(resolve_coordinate(parse_coordinate(args[2]), bx))
                    y = int(resolve_coordinate(parse_coordinate(args[3]), by))
                    z = int(resolve_coordinate(parse_coordinate(args[4]), bz))
                except (ValueError, IndexError):
                    await ctx.reply("[PyMC] 坐标格式无效")
                    return FAILURE

                block_id = ctx.server.get_block_at(x, y, z)
                if block_id is None:
                    await ctx.reply(f"[PyMC] 位置 ({x}, {y}, {z}) 无方块数据")
                    return FAILURE

                from world.chunk_io import STATE_ID_TO_BLOCK_NAME
                block_name = STATE_ID_TO_BLOCK_NAME.get(block_id, f"unknown({block_id})")
                data = {"block": block_name, "state_id": block_id, "x": x, "y": y, "z": z}

                path = args[5] if len(args) >= 6 else None
                if path:
                    data = _traverse_path(data, path)

                result = json.dumps(data, ensure_ascii=False, indent=2) if isinstance(data, dict) else str(data)
                await ctx.reply(f"[PyMC] 方块数据: {result}")
                return SUCCESS

            elif target_type == "storage":
                if len(args) < 3:
                    await ctx.reply("[PyMC] 用法: data get storage <名称> [路径]")
                    return FAILURE
                # Storage is not fully implemented, return empty
                await ctx.reply(f"[PyMC] 存储 {args[2]} 无数据 (存储系统暂未实现)")
                return SUCCESS

        await ctx.reply(f"[PyMC] data {action} {target_type} 暂未实现")
        return FAILURE

    def _suggest(ctx: CommandContext) -> list[str]:
        tokens = ctx.input_string.split()
        if len(tokens) == 2:
            return ["get", "merge", "modify", "remove"]
        if len(tokens) == 3:
            return ["block", "entity", "storage"]
        return []

    cmd = Command(
        name="data",
        description="读取或修改 NBT 数据",
        usage="data <get|merge|modify|remove> <block|entity|storage> <目标> [路径]",
        permission="command.data",
    )
    cmd._execute_func = _execute
    cmd._suggest_func = _suggest
    manager.register(cmd)


async def _entity_data(ctx: CommandContext, action: str) -> int:
    """DataCommands with EntityDataAccessor: vanilla NBT, messages and results."""
    from commands.vanilla.essentials import _entity_name, _is_player
    from protocol.text import translate
    from world.entity_nbt import load_mob, save
    from world.snbt import (NbtPath, SnbtError, copy, is_number, merge, number, parse_compound, parse, same,
                            split_arguments, to_component)

    found, rest = split_arguments(ctx.input_string, 4)          # data <action> entity <target>
    if len(found) < 4:
        return await ctx.fail(translate("command.unknown.argument"))
    targets = resolve_selector(ctx.server, ctx.sender, found[3])
    if len(targets) != 1:
        return await ctx.fail(translate("argument.entity.toomany" if targets
                                        else "argument.entity.notfound.entity"))
    entity, name = targets[0], _entity_name(targets[0])
    data = save(entity)
    try:
        if action == "get":
            if not rest:
                await ctx.success(translate("commands.data.entity.query", name, to_component(data)), False)
                return SUCCESS
            path = NbtPath(rest)
            values = path.get(data)
            if len(values) > 1:
                return await ctx.fail(translate("commands.data.get.multiple"))
            value = values[0]
            if path.rest:
                try:
                    scale = float(path.rest)
                except ValueError:
                    return await ctx.fail(translate("parsing.double.invalid", path.rest))
                if not is_number(value):
                    return await ctx.fail(translate("commands.data.get.invalid", path.text))
                result = math.floor(number(value) * scale)
                await ctx.success(translate("commands.data.entity.get", path.text, name, f"{scale:.2f}", result), False)
                return result
            await ctx.success(translate("commands.data.entity.query", name, to_component(value)), False)
            return math.floor(number(value)) if is_number(value) else len(getattr(value, "values", value)) \
                if not isinstance(value, dict) else len(value)

        new = copy(data)
        if action == "merge":
            merge(new, parse_compound(rest))
            changed = not same(new, data)
        else:
            path = NbtPath(rest)
            if action == "remove":
                changed = path.remove(new)
            else:
                words, value = split_arguments(path.rest, 2)
                if words != ["set", "value"]:
                    await ctx.reply("[PyMC] data modify 目前只支持: data modify entity <目标> <路径> set value <值>")
                    return FAILURE
                changed = path.set(new, parse(value))
    except SnbtError as e:
        return await ctx.fail(e.component)
    if not changed:
        return await ctx.fail(translate("commands.data.merge.failed"))
    if _is_player(entity):
        return await ctx.fail(translate("commands.data.entity.invalid"))
    if entity.kind != "mob":
        await ctx.reply("[PyMC] 目前只能修改生物的数据")
        return FAILURE
    new["UUID"] = data["UUID"]                                  # EntityDataAccessor.setData keeps it
    try:
        load_mob(entity, new)
    except (ValueError, OverflowError):
        load_mob(entity, data)
        return await ctx.fail(translate("commands.data.merge.failed"))
    await ctx.success(translate("commands.data.entity.modified", name))
    return SUCCESS


def _traverse_path(data: dict, path: str):
    """Traverse a dot-separated path into a data dict."""
    parts = path.replace(".", " ").replace("[", " ").replace("]", " ").split()
    current = data
    for part in parts:
        if isinstance(current, dict):
            current = current.get(part, None)
        elif isinstance(current, list):
            try:
                current = current[int(part)]
            except (ValueError, IndexError):
                return None
        else:
            return None
        if current is None:
            return None
    return current
