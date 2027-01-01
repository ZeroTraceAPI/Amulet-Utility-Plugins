"""Advanced Block Replacer applies grouped block changes to an Amulet selection."""

import ast  # Reads Python-style settings values without executing code.
import ctypes  # Provides Windows API access for tooltips and window behavior.
import json  # Reads and writes local settings and related JSON data.
import os  # Locates local files, identifies Windows and supports safe file replacement.
import re  # Recognizes and repairs common settings formatting errors.
import tempfile  # Creates temporary files for safe settings and data writes.
import weakref  # Keeps references to windows and controls without preventing Python from releasing them.
from copy import deepcopy  # Keeps saved rule lists separate from the list being edited.
from datetime import datetime  # Adds timestamps to reports and report filenames.
from fnmatch import translate as translate_pattern  # Converts a name pattern into a check Python can reuse.
from pathlib import Path  # Handles paths to settings, reports and local resources.
from time import perf_counter  # Measures elapsed time for interface behavior and operation reports.

import numpy  # Groups matching block IDs and locates their positions in chunk arrays.
import wx  # Provides the plugin windows, controls, drawing and event bindings.

try:
    from wx import stc  # Lets the report use the plugin's scrollbars while text stays selectable.
except ImportError:
    stc = None

try:
    from PIL import Image, ImageDraw, ImageFont  # Loads or creates artwork, draws interface graphics and renders text.
except Exception:
    Image = None
    ImageDraw = None
    ImageFont = None

# Block describes a Minecraft block. PropertyDataTypes lists the kinds of numbers and text its properties can hold.
from amulet.api.block import Block, PropertyDataTypes
# Connects the plugin to Amulet block selections.
from amulet_map_editor.programs.edit.api.behaviour import BlockSelectionBehaviour
# Provides Amulet's base operation panel.
from amulet_map_editor.programs.edit.api.operations import DefaultOperationUI
# Tells Amulet to roll back a failed edit without printing a traceback. Silent stops stay silent.
from amulet_map_editor.programs.edit.api.operations.errors import BaseSilentException, OperationError
from amulet_nbt import CompoundTag, ListTag, StringTag  # Reads stored data and creates empty lists and text.
from amulet_nbt import SNBTParseError, from_snbt  # Reads typed property values and identifies unreadable entries.
from amulet.api.selection import SelectionGroup  # Separates overlapping selections.
from amulet.api.errors import ChunkDoesNotExist  # Identifies areas that have not been generated.
from amulet_map_editor.api.wx.ui.version_select import EVT_VERSION_CHANGE  # Updates the block list for the selected edition.
from amulet_map_editor.api.wx.ui.block_select import BlockDefine  # Amulet's block and property picker.
# Reports changes to the selected name or namespace before Amulet rebuilds the property fields.
from amulet_map_editor.api.wx.ui.base_select import EVT_ITEM_CHANGE
# Reports edits to a hand-typed property so its value can be shown beside the field.
from amulet_map_editor.api.wx.ui.block_select.properties import EVT_PROPERTIES_CHANGE
from amulet_map_editor.api.wx.ui.widget_size_changed import EVT_WIDGET_SIZE_CHANGED  # Resizes property lists.
from amulet_map_editor.programs.edit.api.events import EVT_INPUT_PRESS  # Receives a click in the world.
from amulet_map_editor.programs.edit.api.key_config import ACT_BOX_CLICK  # Uses the editor's selection key.
from amulet_map_editor.api.opengl.camera import Projection  # Distinguishes the overhead view from the 3D view.


def _new_rule():
    """A blank row is skipped. Only a replacement needs a destination block."""
    return {"find": [], "to": None, "enabled": True, "keep": False, "exclude": False}


def _label(spec):
    """Shows a readable block name and its properties. Custom names and patterns keep their full spelling."""
    if not spec:
        return "Choose replacement"
    name = spec["name"].replace("_", " ").title()
    if spec["namespace"] != "minecraft" or "*" in spec["name"]:
        name = spec["namespace"] + ":" + spec["name"]
    props = ", ".join(f"{k}={v}" for k, v in spec["properties"].items())
    return f"{name}  [{props}]" if props else name


def _check_block_name(namespace, name, source):
    """Checks both fields and returns True for a valid name pattern."""
    if not name.strip() or not namespace.strip():
        raise ValueError("Select a block name and namespace.")
    if ":" in namespace or ":" in name:
        raise ValueError("Leave out the colon. For ordinary Stone, leave Namespace set to minecraft "
                         "and type only stone in Block name.")
    if "*" not in namespace and "*" not in name:
        return False
    if not source:
        raise ValueError("Choose one replacement block. A star in a name is only for Find or Except.")
    if any(ch.isspace() for ch in namespace + name):
        raise ValueError("Remove spaces from the pattern. For example, use oak_* for names starting with oak_.")
    return True


def _name_pattern(text):
    """A star matches zero or more characters within one part of a block name."""
    # Python also treats question marks and brackets as patterns. Here they
    # stand for themselves so only a star can widen the search.
    literal = text.replace("[", "[[]").replace("?", "[?]")
    return re.compile(translate_pattern(literal)).match


_CLEAR_ACTIONS = {"items": "Clear items only", "text": "Clear sign text only", "command": "Clear commands only"}
_DATA_LABELS = {"items": "Containers", "text": "Signs", "command": "Command blocks", "other": "Other stored data",
                "lists": "Other blocks with item lists"}
_PROTECTION_LABELS = {"items": {"filled": "With items", "empty": "Without items"},
                      "text": {"filled": "With text", "empty": "Blank"},
                      "command": {"filled": "With a command", "empty": "Without a command"}}
_CONTAINERS = {"chest", "trapped_chest", "barrel", "shulker_box", "hopper", "dropper", "dispenser",
               "furnace", "blast_furnace", "smoker", "brewing_stand"}
_SIGNS = {"sign", "wall_sign", "hanging_sign", "wall_hanging_sign"}


def _stored_options(rule):
    # Older rules have no stored data options. An invalid choice must never turn protection off silently.
    options = rule.get("stored", {})
    if isinstance(options, dict):
        if "clear" in options:
            if (len(options) == 1 and isinstance(options["clear"], str) and options["clear"] in _CLEAR_ACTIONS
                    and rule["to"] is None and not rule["keep"]):
                return options
        elif all(key in _DATA_LABELS and (value == "all" or key in _PROTECTION_LABELS and value in ("filled", "empty"))
                 for key, value in options.items()):
            return options
    raise ValueError("Check the Stored data settings for this rule.")


def _action_label(rule, *, for_report=False):
    options = rule.get("stored", {})
    if "clear" in options:
        return _CLEAR_ACTIONS[options["clear"]]
    label = "Replace blocks" if for_report else _label(rule["to"])
    if options:
        protected = ", ".join(_DATA_LABELS[key] if value == "all" else
                              f"{_DATA_LABELS[key]} ({_PROTECTION_LABELS[key][value]})" for key, value in options.items())
        label += "  |  Protected: " + protected
    return label


def _stored_kind(block):
    # Amulet groups lit and unlit furnaces under one name. A custom block with a similar name may store different data.
    if block.namespace == "universal_minecraft":
        if block.base_name in _CONTAINERS:
            return "items"
        if block.base_name in _SIGNS:
            return "text"
        if block.base_name == "command_block":
            return "command"
    return "other"


def _sign_fields(tags):
    # The two faces can store plain text or a list of formatted lines. Some older signs have only a front face.
    fields = []
    for key in ("front_text", "back_text"):
        if key not in tags:
            continue
        face = tags[key]
        if not isinstance(face, CompoundTag):
            return None
        if any(k in face for k in ("messages", "filtered_messages", "Text", "FilteredText", "filtered_text")):
            return None
        known = False
        if "bedrock_string" in face:
            value = face["bedrock_string"]
            if not isinstance(value, StringTag):
                return None
            fields.append((key, "bedrock_string", bool(str(value).strip("\r\n")), StringTag("")))
            known = True
        if "java_json" in face:
            lines = face["java_json"]
            if not isinstance(lines, ListTag) or len(lines) not in (4, 5) or not all(isinstance(x, StringTag) for x in lines):
                return None
            # A fifth entry can be a leading empty placeholder. Preserve it when clearing the four lines.
            if len(lines) == 5 and str(lines[0]):
                return None
            filled = False
            for line in list(lines)[-4:]:
                try:
                    value = json.loads(str(line) or '""')
                except (ValueError, RecursionError):
                    return None
                if not isinstance(value, (str, list, dict)):
                    return None
                if value not in ("", [], {"text": ""}):
                    filled = True
            blank = [StringTag("")] if len(lines) == 5 else []
            fields.append((key, "java_json", filled, ListTag(blank + [StringTag('""') for _ in range(4)])))
            known = True
        if not known:
            return None
    return fields or None


def _stored_content(block, record, kind, clear, linked=False):
    # Unknown or incomplete records are left alone. A new record keeps the original available for Undo.
    expected = block.base_name
    if kind == "text":
        expected = "hanging_sign" if "hanging" in expected else "sign"
    if record.namespace != "universal_minecraft" or record.base_name != expected:
        return None
    root = record.nbt.tag
    if not isinstance(root, CompoundTag) or not isinstance(root.get("utags"), CompoundTag):
        return None
    tags = root["utags"]
    if kind == "items":
        # Only a verified pair can use both inventories. Raw pairing fields can indicate an unresolved link.
        if (not linked and block.base_name in ("chest", "trapped_chest")
                and str(block.properties.get("connection")) != "none"):
            return None
        if any(k in data for data in (root, tags) for k in ("pairx", "pairz", "pairlead", "LootTable", "loot_table")):
            return None
        items = tags.get("Items")
        if "Items" in root or not isinstance(items, ListTag):
            return None
        for item in items:
            if not isinstance(item, CompoundTag):
                return None
            name = item.get("Name", item.get("id"))
            count = item.get("Count", item.get("count"))
            if not isinstance(name, StringTag) or not str(name) or str(name) == "minecraft:air":
                return None
            if count is not None and (type(getattr(count, "py_data", None)) is not int or count.py_data < 1):
                return None
        filled = bool(len(items))
    elif kind == "command":
        command = tags.get("Command")
        if "Command" in root or not isinstance(command, StringTag):
            return None
        filled = bool(str(command))
    else:
        if any(key in root for key in ("FrontText", "BackText", "Text", "Text1", "FilteredText1", "front_text", "back_text")):
            return None
        fields = _sign_fields(tags)
        if not fields:
            return None
        filled = any(entry[2] for entry in fields)
    if not clear or not filled:
        return filled
    updated = record.new_at_location(*record.location)
    data = updated.nbt.tag["utags"]
    if kind == "items":
        data["Items"] = ListTag()
    elif kind == "command":
        data["Command"] = StringTag("")
    else:
        for face, key, _, blank in fields:
            data[face][key] = blank
    return updated


def _validate_rules(rules):
    """Checks the shape of imported settings before they replace the visible list."""
    if not isinstance(rules, list) or not rules:
        raise ValueError("Expected a list of replacement rules.")
    for i, row in enumerate(rules, 1):
        if not (isinstance(row, dict) and isinstance(row.get("find"), list)
                and "to" in row and isinstance(row.get("enabled"), bool)
                and isinstance(row.get("keep"), bool)
                and isinstance(row.get("exclude", False), bool)):
            raise ValueError(f"Invalid settings for rule {i}.")
        _stored_options(row)
        for item in row["find"] + ([] if row["to"] is None else [row["to"]]):
            if not (isinstance(item, dict)
                    and all(isinstance(item.get(k), str) and item[k].strip()
                            for k in ("namespace", "name", "platform"))
                    and isinstance(item.get("version"), list) and len(item["version"]) == 3
                    and all(type(x) is int for x in item["version"])
                    and isinstance(item.get("force"), bool)
                    and isinstance(item.get("properties"), dict)
                    and all(isinstance(k, str) and isinstance(v, str)
                            for k, v in item["properties"].items())):
                raise ValueError(f"Invalid block in rule {i}.")
            _check_block_name(item["namespace"], item["name"], item is not row["to"])


def _translator(manager, spec):
    """Checks that Amulet returned the requested game version. A different version
    might use different names or properties for the same block.
    """
    version = manager.get_version(spec["platform"], tuple(spec["version"]))
    if tuple(version.version_number) != tuple(spec["version"]):
        raise ValueError("Choose the block again using an available game version.")
    return version.block


def _target(manager, spec):
    """Converts the chosen destination to Amulet's shared block format."""
    _check_block_name(spec["namespace"], spec["name"], False)
    translator = _translator(manager, spec)
    props = {key: from_snbt(value) for key, value in spec["properties"].items()}
    block = Block(spec["namespace"], spec["name"], props)
    result, entity, _ = translator.to_universal(block, None, spec["force"])
    if not isinstance(result, Block):
        raise ValueError("The destination must translate to a block.")
    return result, entity


def _find_summary(rule):
    """Shows the same meaning in the rule list and the finished report."""
    names = ", ".join(_label(item) for item in rule["find"]) or "Choose blocks"
    if rule.get("exclude"):
        return "Everything except " + names if rule["find"] else "Choose blocks to leave out"
    return names


def _compile_rules(manager, rules):
    """Groups searches by game version and name. Each rule has one replacement or one kind of content to clear."""
    groups = {}
    replacements = {}
    exclusions = []
    for index, rule in enumerate(rules):
        if not rule["enabled"]:
            continue
        try:
            clear = _stored_options(rule).get("clear")
            if not (rule["find"] or rule["to"] or clear):
                continue
            if rule.get("exclude") and not rule["find"]:
                raise ValueError("Choose at least one block to leave out.")
            if clear:
                if not rule["find"]:
                    raise ValueError("Choose the blocks whose contents you want to clear.")
                replacements[index] = None, clear, False
            else:
                if not rule["find"] or not rule["to"]:
                    raise ValueError("Choose both the original and replacement blocks.")
                target, entity = _target(manager, rule["to"])
                replacements[index] = target, entity, rule["keep"]
            if rule.get("exclude"):
                exclusions.append(index)
            for spec in rule["find"]:
                key = spec["platform"], tuple(spec["version"]), spec["force"]
                if key not in groups:
                    groups[key] = _translator(manager, spec), {}, set(), []
                _, by_name, exceptions, patterns = groups[key]
                if rule.get("exclude"):
                    exceptions.add(index)
                # Only a bare star skips a check. A quoted star is a text value to match.
                # Compare the values inside the tags. The number 1 matches a byte
                # with the same value, while the text "1" stays distinct.
                checks = {}
                for key_name, text in spec["properties"].items():
                    if text != "*":
                        value = from_snbt(text)
                        if not isinstance(value, PropertyDataTypes):
                            raise ValueError(f"Choose a single value for {key_name}.")
                        checks[key_name] = value.py_data
                namespace, name = spec["namespace"], spec["name"]
                # Exact names keep their fast lookup. Patterns are prepared once
                # and can also match names missing from the picker's list.
                if _check_block_name(namespace, name, True):
                    patterns.append((_name_pattern(namespace), _name_pattern(name), index, checks))
                else:
                    by_name.setdefault((namespace, name), []).append((index, checks))
        except Exception as exc:
            raise ValueError(f"Rule {index + 1}: {exc}") from exc
    if not groups:
        raise ValueError("Choose blocks for at least one enabled rule.")
    return groups, replacements, exclusions


_PLACEMENT_KEYS = ("facing", "half", "shape", "axis", "rotation", "hinge", "slab_type", "vertical_half")
# Amulet uses "type" for slab placement. On another block it can mean something
# unrelated, so these extra details apply only to the families listed here.
_FAMILY_KEYS = {
    "slab": ("type",),
    "door": ("open", "powered"),
    "trapdoor": ("open", "powered"),
    "fence_gate": ("open", "powered", "in_wall"),
    "fence": ("north", "east", "south", "west"),
    "wall": ("north", "east", "south", "west", "up"),
    "leaves": ("persistent", "distance", "check_decay"),
}
_RAILS = ("rail", "powered_rail", "detector_rail", "activator_rail")
_SHARED_RAIL_SHAPES = ("north_south", "east_west", "ascending_north", "ascending_south",
                       "ascending_east", "ascending_west")


def _keep_placement(block, target):
    """Keeps compatible details while leaving the chosen material and other settings alone."""
    family = target.base_name
    universal = block.namespace == target.namespace == "universal_minecraft"
    if block.namespaced_name == target.namespaced_name:
        keys = _PLACEMENT_KEYS
        if universal:
            keys += _FAMILY_KEYS.get(family, ())
    elif (universal and block.base_name in _RAILS and family in _RAILS
          and str(block.properties.get("shape")) in _SHARED_RAIL_SHAPES):
        # Straight and sloping track fits every rail. A bend only fits an ordinary rail.
        keys = ("shape",)
    else:
        return target
    props = dict(target.properties)
    for key in keys:
        if key in props and key in block.properties:
            props[key] = block.properties[key]
    layers = target.extra_blocks
    # Water can share a space with stairs and some other blocks. Keep just one
    # water layer when changing material. A double slab fills the whole space.
    if (universal and family in ("stairs", "slab", "fence", "wall", "trapdoor")
            and not layers and len(block.extra_blocks) == 1
            and block.extra_blocks[0].namespaced_name == "universal_minecraft:water"
            and (family != "slab" or str(props.get("type")) in ("top", "bottom"))):
        layers = block.extra_blocks
    return Block(target.namespace, family, props, layers)


def _match(block, compiled):
    """Checks the original block once per game version and uses the first matching rule."""
    groups, replacements, exclusions = compiled
    winner = None
    skipped = set()
    for (_, _, force), (translator, by_name, exceptions, patterns) in groups.items():
        source = translator.from_universal(block.base_block, None, force)[0]
        if not isinstance(source, Block):
            # A failed translation cannot tell us whether this block should be left alone.
            skipped.update(exceptions)
            continue
        props = source.properties
        entries = by_name.get((source.namespace, source.base_name), ())
        if patterns:
            # An earlier pattern can win over an exact name and vice versa.
            # A fresh list keeps this block's matches out of the next lookup.
            entries = list(entries)
            entries.extend((index, checks) for namespace, name, index, checks in patterns
                           if namespace(source.namespace) and name(source.base_name))
            entries.sort(key=lambda entry: entry[0])
        for index, checks in entries:
            if winner is not None and winner <= index:
                break
            if all(k in props and props[k].py_data == v for k, v in checks.items()):
                if index in exceptions:
                    skipped.add(index)
                elif replacements[index][0] is not None or replacements[index][1] == _stored_kind(block):
                    winner = index
                    break
    # One matching exception rules out that whole rule, even if the other entries
    # use a different game edition. Other rules still get their turn.
    for index in exclusions:
        if winner is not None and winner <= index:
            break
        if index not in skipped and (replacements[index][0] is not None or replacements[index][1] == _stored_kind(block)):
            winner = index
            break
    if winner is None:
        return None
    target, entity, keep = replacements[winner]
    if keep:
        target = _keep_placement(block, target)
    return winner, target, entity


def _checked_selection(selection, bounds):
    """Checks every nonempty box before a rule can change any part of the selection."""
    selected = SelectionGroup(box for box in selection.selection_boxes if box.volume)
    if not selected.selection_boxes:
        raise ValueError("Select an area in Amulet first.")
    # A world has one build area. A structure can have several, with gaps between them.
    # Comparing boxes avoids visiting individual blocks or loading chunks.
    areas = bounds.selection_boxes
    if len(areas) == 1:
        fits = all(areas[0].contains_box(box) for box in selected.selection_boxes)
    else:
        fits = selected.is_subset(bounds)
    if not fits:
        # The upper edge sits one block above the highest usable level.
        minimum, maximum = bounds.bounds
        raise ValueError(
            "The selection extends outside this dimension's build limits. "
            f"Valid Y levels: {minimum[1]} to {maximum[1] - 1}. "
            "Adjust the selection and try again. No world changes were made."
        )
    return selected


def _regions(selection, size):
    """Each selected position belongs to just one region, including where boxes overlap."""
    chunks = {}
    for coords, box in selection.chunk_boxes(size):
        parts = chunks.setdefault(coords, [])
        # Only the part outside earlier boxes is new. This also prevents a swap
        # from running twice and reversing itself where selections overlap.
        remaining = SelectionGroup(box)
        for previous in parts:
            if box.intersects(previous):
                remaining = remaining.subtract(previous)
        parts.extend(remaining.selection_boxes)
    return chunks


_CHEST_OFFSETS = {"north": (1, 0), "east": (0, 1), "south": (-1, 0), "west": (0, -1)}


def _chest_partner(point, block):
    # Left and right are relative to the direction the chest faces. Adjacent single chests have no partner.
    side = str(block.properties.get("connection"))
    offset = _CHEST_OFFSETS.get(str(block.properties.get("facing")))
    if side not in ("left", "right") or offset is None:
        return None
    x, y, z = point
    dx, dz = offset
    if side == "right":
        dx, dz = -dx, -dz
    return x + dx, y, z + dz


def _copper_side(world, dimension, point, block):
    # Bedrock Edition can expose a link on just one side. A neighbor must point back to this exact position.
    # The check can read across the selection edge, but only selected matches enter the list of edits.
    facing = block.properties.get("facing")
    offset = _CHEST_OFFSETS.get(str(facing))
    if offset is None:
        return None
    x, y, z = point
    found = None
    for sign, side in ((1, "left"), (-1, "right")):
        neighbor = x + sign * offset[0], y, z + sign * offset[1]
        try:
            other = world.get_block(*neighbor, dimension)
        except ChunkDoesNotExist:
            continue
        if other.namespaced_name != block.namespaced_name or _chest_partner(neighbor, other) != point:
            continue
        if (found or other.properties.get("facing") != facing
                or other.properties.get("material") != block.properties.get("material")):
            return None
        found = side
    if not found:
        return block
    # This temporary side is only for checking the pair. Clearing items leaves the actual block in place.
    return Block(block.namespace, block.base_name, {**block.properties, "connection": StringTag(found)}, block.extra_blocks)


def _has_item_list(record):
    # Unfamiliar blocks may use a list for something other than storage. Protect it without editing its contents.
    root = record.nbt.tag
    if not isinstance(root, CompoundTag):
        return False
    return any(isinstance(data.get(key), ListTag) for data in (root, root.get("utags"))
               if isinstance(data, CompoundTag) for key in ("Items", "items"))


def _linked_chests(world, dimension, pending, counts, skipped, chunk_count):
    # Both positions must come from the original selection. They may belong to different boxes or chunks.
    size = world.sub_chunk_size
    unchanged = discarded = 0
    total = len(pending)
    checkpoint = total - 512
    while pending:
        # Large groups of chests can take time. Progress updates happen between pairs so a pair stays together.
        if len(pending) <= checkpoint:
            yield 1 - len(pending) / (total * chunk_count), f"Checking double chests ({len(pending):,} blocks left)"
            checkpoint = len(pending) - 512
        point, (block, index, target, entity, mode) = pending.popitem()
        partner = _chest_partner(point, block)
        other = pending.get(partner)
        paired = (other is not None and block.namespaced_name == other[0].namespaced_name
                  and block.properties.get("material") == other[0].properties.get("material")
                  and block.properties.get("facing") == other[0].properties.get("facing")
                  and _chest_partner(partner, other[0]) == point)
        positions = [(point, block, target, entity)]
        if partner is None and mode and (mode == "all" or str(block.properties.get("connection")) != "none"):
            skipped[index] += 1
            continue
        if partner is not None and (mode or (paired and other[4])):
            # A second rule cannot remove the unprotected half of a protected chest.
            if not paired or index != other[1] or mode == "all":
                skipped[index] += 1
                if paired:
                    skipped[other[1]] += 1
                    del pending[partner]
                continue
            del pending[partner]
            positions.append((partner, other[0], other[2], other[3]))
            # A destination set to one specific half cannot form a new double chest.
            if (target is not None and target.base_name in ("chest", "trapped_chest")
                    and str(target.properties.get("connection", "none")) != "none"):
                skipped[index] += 2
                continue

        # Read and validate both inventories before changing either one. Only changed halves count in the report.
        edits = []
        has_items = False
        for pos, old, replacement, template in positions:
            x, y, z = pos
            chunk = world.get_chunk(x // size, z // size, dimension)
            record = chunk.block_entities.get(pos)
            content = None
            if mode:
                if record is None:
                    break
                content = _stored_content(old, record, "items", mode == "clear", linked=True)
                if content is None:
                    break
                has_items = has_items or content is True
            edits.append((pos, old, replacement, template, chunk, record, content))
        if len(edits) != len(positions) or (
                mode in ("filled", "empty") and has_items == (mode == "filled")):
            skipped[index] += len(positions)
            continue
        for pos, old, replacement, template, chunk, record, content in edits:
            if replacement == old or (mode == "clear" and content is False):
                unchanged += 1
                continue
            if mode == "clear":
                chunk.block_entities[pos] = content
            else:
                x, y, z = pos
                chunk.blocks[x % size, y, z % size] = chunk.block_palette.get_add_block(replacement)
                retain = (record is not None and old.namespaced_name == replacement.namespaced_name
                          and (template is None or template.namespaced_name == record.namespaced_name))
                if not retain:
                    if record is not None:
                        del chunk.block_entities[pos]
                        discarded += 1
                    if template is not None:
                        chunk.block_entities[pos] = template.new_at_location(*pos)
            counts[index] += 1
            chunk.changed = True
    return unchanged, discarded


def _replace(world, dimension, selection, rules, compiled=None, skipped=None):
    """Matches each distinct block once, then checks stored contents at individual positions.
    """
    selection = _checked_selection(selection, world.bounds(dimension))
    if compiled is None:
        compiled = _compile_rules(world.translation_manager, rules)
    size = world.sub_chunk_size
    chunks = _regions(selection, size)
    counts = [0] * len(rules)
    if skipped is None:
        skipped = [0] * len(rules)
    unchanged = missing = scanned = discarded = 0
    cache = {}
    pending = {}
    settings = (rules[i].get("stored", {}) for i in compiled[1])
    check_chests = any("items" in options or options.get("clear") == "items" for options in settings)
    for step, ((cx, cz), boxes) in enumerate(chunks.items()):
        yield step / len(chunks), f"Chunk {step + 1} of {len(chunks)}"
        try:
            chunk = world.get_chunk(cx, cz, dimension)
        except ChunkDoesNotExist:
            missing += 1
            continue
        # The chunk stores numbers that refer to blocks in its palette. The cache
        # uses the block itself because a number can mean something else in another chunk.
        palette = chunk.block_palette
        for box in boxes:
            region = box.chunk_slice(cx, cz, size)
            original = numpy.asarray(chunk.blocks[region])
            scanned += original.size
            # Common palettes fit in a small table. Counting their numbers avoids sorting
            # all positions. Widely separated numbers use a compact list instead.
            if not original.size:
                continue
            dense = int(original.max()) < original.size
            if dense:
                histogram = numpy.bincount(original.ravel())
                ids = numpy.flatnonzero(histogram)
                totals = histogram[ids]
            else:
                ids, inverse, totals = numpy.unique(original, return_inverse=True, return_counts=True)
            mapped = ids.copy()
            edits = {}
            guarded = {}
            for pos, code in enumerate(ids):
                old = palette[int(code)]
                if old not in cache:
                    cache[old] = _match(old, compiled)
                match = cache[old]
                if match is None:
                    continue
                index, target, entity = match
                total = int(totals[pos])
                # The two halves may have different winning rules. Keep their original matches until both are known.
                if (check_chests and old.namespace == "universal_minecraft"
                        and old.base_name in ("chest", "trapped_chest")
                        and (str(old.properties.get("connection")) in ("left", "right")
                             or (old.base_name == "chest" and str(old.properties.get("material")).endswith("copper")
                                 and str(old.properties.get("connection")) == "none"
                                 and world.level_wrapper.platform == "bedrock"))):
                    mode = "clear" if target is None else rules[index].get("stored", {}).get("items")
                    for offset in numpy.argwhere(original == code):
                        point = tuple(map(int, box.min + offset))
                        side = old
                        if str(old.properties.get("connection")) == "none":
                            side = _copper_side(world, dimension, point, old)
                            if side is None and mode:
                                skipped[index] += 1
                                continue
                        pending[point] = (side or old, index, target, entity, mode)
                    continue
                if target == old:
                    unchanged += total
                    continue
                # Two identical chest blocks can hold different items. Start with every protected
                # position skipped, then allow only the individual records that pass the check.
                options = rules[index].get("stored", {})
                mode = None
                if options:
                    kind = _stored_kind(old)
                    mode = "clear" if target is None else options.get(kind)
                    if mode and kind != "other":
                        skipped[index] += total
                        if mode != "all":
                            guarded[int(code)] = (index, old, target, entity, kind, mode)
                        continue
                    if kind == "other" and options.get("lists") and not mode:
                        mode = "lists"
                counts[index] += total
                edits[int(code)] = (old, target, entity, index, mode)
                mapped[pos] = palette.get_add_block(target)
            if not edits and not guarded:
                continue

            origin = tuple(map(int, box.min))
            retained = set()
            remove = []
            records = {}
            overrides = {}
            for point in chunk.block_entities.keys():
                if point not in box:
                    continue
                # Stored data uses world coordinates. Array offsets start at the corner of this box.
                local = tuple(a - b for a, b in zip(point, origin))
                code = int(original[local])
                if code in guarded:
                    index, old, target, entity, kind, mode = guarded[code]
                    content = _stored_content(old, chunk.block_entities[point], kind, mode == "clear")
                    if content is None:
                        continue
                    if mode == "clear":
                        skipped[index] -= 1
                        if content is False:
                            unchanged += 1
                        else:
                            records[point] = content
                            counts[index] += 1
                        continue
                    if content == (mode == "filled"):
                        continue
                    skipped[index] -= 1
                    counts[index] += 1
                    overrides[local] = palette.get_add_block(target)
                elif code in edits:
                    old, target, entity, index, protect_other = edits[code]
                    if protect_other == "all" or (protect_other == "lists" and _has_item_list(chunk.block_entities[point])):
                        overrides[local] = code
                        retained.add(point)
                        counts[index] -= 1
                        skipped[index] += 1
                        continue
                else:
                    continue
                if old.namespaced_name == target.namespaced_name and (
                        entity is None or entity.namespaced_name == chunk.block_entities[point].namespaced_name):
                    retained.add(point)
                else:
                    remove.append(point)
                    if code in guarded and entity is not None:
                        records[point] = entity.new_at_location(*point)

            # Data-only edits leave the block array alone. Bulk replacements keep the fast palette lookup.
            if edits or overrides:
                if dense:
                    lookup = numpy.empty(len(histogram), dtype=original.dtype)
                    lookup[ids] = mapped
                    output = lookup[original]
                else:
                    output = mapped[inverse].reshape(original.shape)
                for local, value in overrides.items():
                    output[local] = value
                if not overrides or not numpy.array_equal(output, original):
                    chunk.blocks[region] = output
                    chunk.changed = True
                else:
                    edits.clear()
            if remove or records:
                discarded += len(remove)
                for point in remove:
                    del chunk.block_entities[point]
                for point, record in records.items():
                    chunk.block_entities[point] = record
                chunk.changed = True
            # New containers need their own inventory at each position. Existing records that still fit stay in place.
            for code, (_, _, entity, _, _) in edits.items():
                if entity is not None:
                    for offset in numpy.argwhere(original == code):
                        point = tuple(a + int(b) for a, b in zip(origin, offset))
                        if point not in retained:
                            chunk.block_entities[point] = entity.new_at_location(*point)
    if pending:
        same, removed = yield from _linked_chests(world, dimension, pending, counts, skipped, len(chunks))
        unchanged += same
        discarded += removed
    return counts, scanned, unchanged, missing, discarded


# =========================
# CUSTOM UI FOUNDATION
# =========================
# These wxPython controls use Amulet's events and window handling while
# drawing their own appearance. Dark Mode UI leaves their colors alone.
CUSTOM_UI_NAME_PREFIX = "AmuletUtilityCustomUI"


def _diagnostic_error(exc):
    """Reports the error category and last plugin line without copying paths, file contents or exception text."""
    category = "Unexpected error"
    for kind in (PermissionError, FileNotFoundError, FileExistsError, TimeoutError, OSError,
                 UnicodeError, ValueError, TypeError, KeyError, IndexError, AttributeError,
                 ImportError, MemoryError, ArithmeticError, AssertionError, RuntimeError):
        if isinstance(exc, kind):
            category = kind.__name__
            break
    trace = exc.__traceback__
    line = None
    while trace is not None:
        if trace.tb_frame.f_globals is globals():
            line = trace.tb_lineno
        trace = trace.tb_next
    return f"{category} (plugin line {line})" if line else category

CUSTOM_UI_THEME_OWNED_ATTR = "_amulet_utility_theme_owned"

# Advanced Block Replacer.config stores the last normal window size. It does not store the position, so the
# plugin opens beside Amulet's left edge each session.
FLOATING_DEFAULT_SIZE = (480, 720)
FLOATING_MIN_SIZE = (440, 580)
MANAGE_DIALOG_DEFAULT_SIZE = (470, 370)
MANAGE_DIALOG_MIN_SIZE = (340, 230)

THEME = {
    "window": wx.Colour(13, 17, 32),
    "surface": wx.Colour(23, 29, 51),
    "surface_alt": wx.Colour(19, 25, 44),
    "surface_hover": wx.Colour(37, 47, 81),
    "surface_pressed": wx.Colour(48, 61, 128),
    "border": wx.Colour(65, 77, 118),
    "border_soft": wx.Colour(48, 58, 96),
    "text": wx.Colour(243, 245, 255),
    "muted": wx.Colour(178, 190, 226),
    "accent": wx.Colour(72, 88, 202),
    "accent_hover": wx.Colour(89, 105, 217),
    "accent_pressed": wx.Colour(53, 69, 170),
    "disabled": wx.Colour(75, 86, 120),
    "console_bg": wx.Colour(5, 8, 11),
    "console_text": wx.Colour(83, 224, 126),
}

# Tooltips use the same outline color as active controls. Windows scales the border
# width below. The backup window uses the thin outline of a rounded panel.
TOOLTIP_BORDER_COLOUR = THEME["accent_hover"]
TOOLTIP_BORDER_WIDTH = 2
CONSOLE_HINT_WIDTH = 260
CONTROL_HINT_WIDTH = 300

# Shared spacing values keep the interface compact without crowding controls.
UI_CARD_MARGIN = 5
UI_CARD_PADDING = 6
UI_CONTROL_GAP = 4
UI_FOOTER_MARGIN = 6
UI_SCROLLBAR_WIDTH = 12

# The floating window can grow wider than the controls. A display-scaled width limit keeps
# extra space outside the settings column instead of stretching cards.
UI_MAIN_CONTENT_MAX_WIDTH = 588

# Compact checkbox geometry keeps labels readable without making cards tall.
# The 18-pixel box leaves three pixels of vertical breathing room, and
# the label begins eight pixels after the box.
UI_CHECKBOX_HEIGHT = 24
UI_CHECKBOX_BOX_SIZE = 18
UI_CHECKBOX_LEFT_PADDING = 2
UI_CHECKBOX_LABEL_GAP = 8
UI_CHECKBOX_RIGHT_PADDING = 12
UI_CHECKBOX_TEXT_VERTICAL_PADDING = 6


def _mark_custom_ui_owned(window, semantic_name=None):
    """Marks a wx window as having its own theme so Dark Mode UI leaves it and its children alone."""
    try:
        setattr(window, CUSTOM_UI_THEME_OWNED_ATTR, True)
    except Exception:
        pass
    try:
        name = semantic_name or f"{CUSTOM_UI_NAME_PREFIX}:Control"
        window.SetName(name)
    except Exception:
        pass
    return window


def _style_title_bar(window, background, text):
    """Matches this window's native title bar to its panel while keeping the usual window buttons."""
    if os.name != "nt":
        return

    class HighContrast(ctypes.Structure):
        _fields_ = [
            ("size", ctypes.c_uint32),
            ("flags", ctypes.c_uint32),
            ("scheme", ctypes.c_void_p),
        ]

    try:
        system_parameters = ctypes.WinDLL("user32").SystemParametersInfoW
        system_parameters.argtypes = [ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32]
        system_parameters.restype = ctypes.c_int
        set_attribute = ctypes.WinDLL("dwmapi").DwmSetWindowAttribute
        set_attribute.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32]
        set_attribute.restype = ctypes.c_int32
    except (AttributeError, OSError):
        return

    window_ref = weakref.ref(window)
    spi_get_high_contrast = 0x0042
    high_contrast_on = 0x00000001
    immersive_dark_mode = 20
    caption_color = 35
    text_color = 36
    system_color = 0xFFFFFFFF

    def update_colors(event=None):
        if event is not None:
            event.Skip()
        target = window_ref()
        try:
            if target is None or target.IsBeingDeleted():
                return
            handle = target.GetHandle()
            if not handle:
                return

            def set_value(attribute, value):
                data = ctypes.c_uint32(value)
                return set_attribute(handle, attribute, ctypes.byref(data), ctypes.sizeof(data)) == 0

            # Windows controls both colors when high contrast is on or cannot be checked.
            contrast = HighContrast()
            contrast.size = ctypes.sizeof(contrast)
            known = system_parameters(spi_get_high_contrast, contrast.size, ctypes.byref(contrast), 0)
            if not known or contrast.flags & high_contrast_on:
                set_value(caption_color, system_color)
                set_value(text_color, system_color)
                set_value(immersive_dark_mode, 0)
                return

            # Windows can still use its dark style if custom colors are unavailable.
            set_value(immersive_dark_mode, 1)
            if set_value(caption_color, background.GetRGB()):
                if not set_value(text_color, text.GetRGB()):
                    # Avoids leaving dark lettering on a dark background.
                    set_value(caption_color, system_color)
        except (AttributeError, OSError, RuntimeError, ctypes.ArgumentError):
            return

    window.Bind(wx.EVT_SYS_COLOUR_CHANGED, update_colors)
    update_colors()


def _try_apply_dark_native_theme(window):
    """Asks Windows to darken a control's built-in scrollbars.

    This leaves the rest of Amulet unchanged. If the theme is unavailable, the control keeps
    its usual colors.
    """
    if os.name != "nt":
        return False
    try:
        handle = int(window.GetHandle())
        if not handle:
            return False
        set_window_theme = ctypes.windll.uxtheme.SetWindowTheme
        set_window_theme.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_wchar_p]
        set_window_theme.restype = ctypes.c_int
        result = set_window_theme(
            ctypes.c_void_p(handle),
            "DarkMode_Explorer",
            None,
        )
        if result == 0:
            try:
                window.Refresh(True)
            except Exception:
                pass
            return True
    except Exception:
        pass
    return False


def _dip(window, value):
    """Scales a size for the display or returns the original size if scaling is unavailable."""
    try:
        return int(window.FromDIP(value))
    except Exception:
        return int(value)


def _work_area(window, point=None):
    """Uses the screen containing the given point, then the window's screen, then the main screen."""
    index = wx.Display.GetFromPoint(point) if point is not None else wx.NOT_FOUND
    if index == wx.NOT_FOUND:
        index = wx.Display.GetFromWindow(window)
    return wx.Display(0 if index == wx.NOT_FOUND else index).GetClientArea()


def _initial_size(window, dimensions):
    """Scales the starting size once. Saved sizes already include the display scale."""
    area = _work_area(window)
    return min(area.width, _dip(window, dimensions[0])), min(area.height, _dip(window, dimensions[1]))


def _parent_background(window):
    """Returns a valid parent background for clearing a custom-painted control."""
    try:
        parent = window.GetParent()
        color = parent.GetBackgroundColour() if parent is not None else None
        if color is not None and color.IsOk():
            return color
    except Exception:
        pass
    return THEME["window"]


def _graphics_text_size(graphics_context, text):
    """Reads the text width and height whether wx returns two measurements or four."""
    try:
        extent = graphics_context.GetTextExtent(str(text))
        return float(extent[0]), float(extent[1])
    except Exception:
        return 0.0, 0.0


def _emit_command_event(window, event_binder):
    """Sends the same notification as a standard wx control when the user makes a choice."""
    try:
        event = wx.CommandEvent(event_binder.typeId, window.GetId())
        event.SetEventObject(window)
        window.GetEventHandler().ProcessEvent(event)
    except Exception:
        pass


def _send_selection(control, kind, index, label):
    """Tells the list or dropdown which row was chosen and what text it shows."""
    change = wx.CommandEvent(kind.typeId, control.GetId())
    change.SetEventObject(control)
    change.SetInt(index)
    change.SetString(label)
    control.GetEventHandler().ProcessEvent(change)


def _make_text(parent, label, point_size=None, bold=False, muted=False):
    """Creates a text label whose colors are managed by the plugin."""
    control = wx.StaticText(parent, label=label)
    _mark_custom_ui_owned(control)
    try:
        font = control.GetFont()
        if point_size is not None:
            font.SetPointSize(point_size)
        if bold:
            font.SetWeight(wx.FONTWEIGHT_BOLD)
        control.SetFont(font)
    except Exception:
        pass
    try:
        control.SetForegroundColour(
            THEME["muted"] if muted else THEME["text"]
        )
        control.SetBackgroundColour(parent.GetBackgroundColour())
    except Exception:
        pass
    return control


def _wrap_static_text_lines(device_context, text, maximum_width):
    """Wraps plain descriptive text to the measured width of its control."""
    maximum_width = max(1, int(maximum_width))
    wrapped_lines = []

    for paragraph in str(text).splitlines() or [""]:
        words = paragraph.split()
        if not words:
            wrapped_lines.append("")
            continue

        current_line = words[0]
        for word in words[1:]:
            candidate = f"{current_line} {word}"
            try:
                candidate_width = device_context.GetTextExtent(candidate)[0]
            except Exception:
                candidate_width = maximum_width + 1

            if candidate_width <= maximum_width:
                current_line = candidate
            else:
                wrapped_lines.append(current_line)
                current_line = word

        wrapped_lines.append(current_line)

    return wrapped_lines or [""]


def _refresh_wrapped_text_layout(control_reference):
    """Updates the layout and scrollbar after a label wraps.

    A hidden control can still leave a gap if its old size is remembered. Recalculating the
    sizes of the surrounding panels lets them fit the visible text.
    """
    try:
        control = control_reference()
    except Exception:
        control = control_reference

    if control is None:
        return

    try:
        parent = control.GetParent()
    except Exception:
        parent = None

    current = control
    for _depth in range(12):
        if current is None:
            break
        try:
            current.InvalidateBestSize()
        except Exception:
            pass
        try:
            current = current.GetParent()
        except Exception:
            break

    try:
        if parent is not None:
            parent.Layout()
    except Exception:
        pass

    ancestor = parent
    for _depth in range(12):
        if ancestor is None:
            break

        sync_layout = getattr(ancestor, "_modern_sync_layout", None)
        if callable(sync_layout):
            try:
                sync_layout()
            except Exception:
                pass
            break

        try:
            ancestor = ancestor.GetParent()
        except Exception:
            break


def _make_wrapped_text(
    parent,
    label,
    point_size=None,
    bold=False,
    muted=False,
):
    """Creates a label that wraps to fit the available width. Its height follows the text, and
    repeated requests to update the layout are combined.
    """
    container = wx.Panel(
        parent,
        style=wx.BORDER_NONE | wx.CLIP_CHILDREN,
    )
    _mark_custom_ui_owned(container)
    try:
        container.SetBackgroundColour(parent.GetBackgroundColour())
    except Exception:
        pass

    text_control = _make_text(
        container,
        label,
        point_size=point_size,
        bold=bold,
        muted=muted,
    )
    try:
        text_control.SetWindowStyleFlag(
            text_control.GetWindowStyleFlag()
            | wx.ST_NO_AUTORESIZE
        )
    except Exception:
        pass

    container_sizer = wx.BoxSizer(wx.VERTICAL)
    container_sizer.Add(text_control, 0, wx.EXPAND)
    container.SetSizer(container_sizer)

    text_state = {"source": str(label)}
    layout_state = {
        "signature": None,
        "parent_layout_pending": False,
    }

    try:
        container_reference = weakref.ref(container)
        text_reference = weakref.ref(text_control)
    except Exception:
        container_reference = lambda: container
        text_reference = lambda: text_control

    def measure_line_height(control, device_context):
        try:
            measured_height = int(
                device_context.GetTextExtent("Ag")[1]
            )
        except Exception:
            measured_height = 0
        try:
            character_height = int(control.GetCharHeight())
        except Exception:
            character_height = 0
        return max(
            _dip(control, 12),
            measured_height,
            character_height,
        )

    def queue_parent_layout():
        """Schedules one layout update after the text wraps. Combining requests keeps the same
        panel from being rearranged repeatedly.
        """
        if layout_state["parent_layout_pending"]:
            return
        layout_state["parent_layout_pending"] = True

        def perform_parent_layout():
            layout_state["parent_layout_pending"] = False
            _refresh_wrapped_text_layout(container_reference)

        try:
            wx.CallAfter(perform_parent_layout)
        except Exception:
            perform_parent_layout()

    def apply_wrap(width=None):
        """Wraps text once a usable width is available and updates the parent layout only when needed."""
        wrapped_container = container_reference()
        wrapped_control = text_reference()
        if wrapped_container is None or wrapped_control is None:
            return

        try:
            client_width = int(
                width
                if width is not None
                else wrapped_container.GetClientSize().width
            )
        except Exception:
            client_width = 0

        # EVT_SIZE wraps the text when the control receives its width. Repeated CallAfter
        # retries before then could keep the interface too busy to finish opening.
        if client_width <= _dip(wrapped_container, 40):
            return

        available_width = max(
            _dip(wrapped_container, 80),
            client_width - _dip(wrapped_container, 2),
        )

        try:
            device_context = wx.ClientDC(wrapped_control)
            device_context.SetFont(wrapped_control.GetFont())
            lines = _wrap_static_text_lines(
                device_context,
                text_state["source"],
                available_width,
            )
            rendered_text = "\n".join(lines)
            line_height = measure_line_height(
                wrapped_control,
                device_context,
            )
            line_gap = _dip(wrapped_control, 1)
            required_height = (
                len(lines) * line_height
                + max(0, len(lines) - 1) * line_gap
                + _dip(wrapped_control, 1)
            )
        except Exception:
            return

        layout_signature = (
            available_width,
            rendered_text,
            required_height,
        )
        if layout_state["signature"] == layout_signature:
            return

        # The current text and size are recorded before SetMinSize or Layout can trigger
        # another size event.
        layout_state["signature"] = layout_signature

        try:
            if wrapped_control.GetLabel() != rendered_text:
                wx.StaticText.SetLabel(
                    wrapped_control,
                    rendered_text,
                )
        except Exception:
            pass

        height_changed = False

        try:
            text_minimum = wrapped_control.GetMinSize()
            if int(text_minimum.height) != required_height:
                wrapped_control.SetMinSize(
                    (-1, required_height)
                )
                height_changed = True
        except Exception:
            pass

        try:
            container_minimum = wrapped_container.GetMinSize()
            if (
                int(container_minimum.width) != 1
                or int(container_minimum.height) != required_height
            ):
                wrapped_container.SetMinSize(
                    (1, required_height)
                )
                height_changed = True
        except Exception:
            pass

        if height_changed:
            try:
                wrapped_container.Layout()
            except Exception:
                pass
            queue_parent_layout()

    def on_size(event):
        try:
            apply_wrap(event.GetSize().width)
        except Exception:
            pass
        event.Skip()

    try:
        initial_context = wx.ClientDC(text_control)
        initial_context.SetFont(text_control.GetFont())
        initial_height = measure_line_height(
            text_control,
            initial_context,
        ) + _dip(text_control, 1)
    except Exception:
        initial_height = _dip(container, 16)

    text_control.SetMinSize((-1, initial_height))
    container.SetMinSize((1, initial_height))
    container.Bind(wx.EVT_SIZE, on_size)

    # Stores the text and its update function so changing descriptions can wrap to the
    # available width.
    container._responsive_text_state = text_state
    container._responsive_text_control = text_control
    container._responsive_layout_state = layout_state
    container._responsive_wrap_callback = apply_wrap

    # A delayed update handles controls that already have a usable width. Otherwise, EVT_SIZE
    # wraps them when their width becomes available.
    try:
        wx.CallAfter(apply_wrap)
    except Exception:
        pass

    return container


# -------------------------
# CORE PAINTED CONTROLS
# -------------------------
def _rounded_bands(width, height, radius):
    """Groups rows with matching corners so the painted border and the window outline line up."""
    radius = max(1, min(int(radius), width // 2, height // 2))
    start = 0
    row = 0
    inset = None
    while row < height:
        edge = min(row, height - 1 - row)
        if edge < radius:
            vertical = radius - (edge + 0.5)
            remaining = max(0.0, radius * radius - vertical * vertical)
            padding = min(radius, int(max(0.0, radius - remaining ** 0.5) + 0.999))
            next_row = row + 1
        else:
            # The straight middle has no cutouts, so it can be drawn all at once.
            padding = 0
            next_row = height - radius
        if padding != inset:
            if inset is not None:
                yield inset, start, width - 2 * inset, row - start
            start = row
            inset = padding
        row = next_row
    if inset is not None:
        yield inset, start, width - 2 * inset, height - start


def _draw_rounded_scanline_bands(dc, x, y, width, height, radius):
    """Draws each visible strip of the rounded panel at its own position."""
    for left, top, span, depth in _rounded_bands(width, height, radius):
        if span > 0:
            dc.DrawRectangle(x + left, y + top, span, depth)


def _watch_enabled_appearance(window, apply_visual_state=None):
    """Keeps a custom control's appearance in step with its enabled state.

    A dialog or parent window can temporarily disable its controls without calling
    their Enable methods. The control checks its effective state when the event
    queue becomes idle and before painting. Only a change in that state requires
    its appearance to be updated. Controls with separate labels can also update
    those labels through their existing appearance method.
    """
    window._enabled_appearance = window.IsEnabled()

    def synchronize(event):
        event.Skip()
        if window.IsBeingDeleted():
            return
        painting = event.GetEventType() == wx.EVT_PAINT.typeId
        enabled = window.IsEnabled()
        if enabled == window._enabled_appearance:
            return
        if not painting and not window.IsShownOnScreen():
            return
        window._enabled_appearance = enabled
        if apply_visual_state is not None:
            apply_visual_state()
        elif not painting:
            window.Refresh(False)

    window.SetExtraStyle(window.GetExtraStyle() | wx.WS_EX_PROCESS_IDLE)
    window.Bind(wx.EVT_IDLE, synchronize)
    window.Bind(wx.EVT_PAINT, synchronize)


def _paint_cached_control(window, draw, appearance):
    """Reuses the last rendered control image while its appearance stays unchanged.

    The saved image is compared with the control's size, display scaling, surrounding
    background and current appearance. A change to any of these values requires a new
    image. Only the most recent image is kept for each control, and large controls or
    failed image creation fall back to drawing directly.
    """
    dc = wx.AutoBufferedPaintDC(window)
    size = window.GetClientSize()
    try:
        scale = float(window.GetContentScaleFactor())
        dpi = float(window.GetDPIScaleFactor())
        key = (size.width, size.height, scale, dpi,
               tuple(_parent_background(window).Get()), appearance())
        cached = getattr(window, "_render_cache", None)
        if cached is not None and cached[0] == key:
            dc.DrawBitmap(cached[1], 0, 0, False)
            return
        window._render_cache = None
        if size.width > 1 and size.height > 1 and size.width * size.height * max(1.0, scale) ** 2 <= 1048576:
            bitmap = wx.Bitmap()
            # The Windows control size already includes display scaling.
            # An opaque bitmap avoids unnecessary transparency processing.
            if os.name == "nt":
                created = bitmap.Create(size.width, size.height, 24)
                if created:
                    bitmap.SetScaleFactor(dpi)
            else:
                created = bitmap.Create(size.width, size.height, dc)
            if created and bitmap.IsOk() and bitmap.GetLogicalSize() == size:
                memory = wx.MemoryDC(bitmap)
                try:
                    rendered = memory.IsOk() and draw(memory, size)
                finally:
                    memory.SelectObject(wx.NullBitmap)
                if rendered:
                    dc.DrawBitmap(bitmap, 0, 0, False)
                    window._render_cache = (key, bitmap)
                    return
    except Exception:
        window._render_cache = None
    # The original drawing method remains available if an image cannot be reused.
    draw(dc, size)


class RoundedPanel(wx.Panel):
    """A softly rounded self-painted container used for cards and status rows."""

    def __init__(
        self,
        parent,
        background=None,
        border=None,
        radius=12,
        clear_background=None,
    ):
        super().__init__(
            parent,
            style=(
                wx.BORDER_NONE
                | wx.FULL_REPAINT_ON_RESIZE
                | wx.CLIP_CHILDREN
            ),
        )
        _mark_custom_ui_owned(self)
        self._fill = background or THEME["surface"]
        self._border = border or THEME["border_soft"]
        self._radius = radius
        # A popup supplies its own background color so its rounded edges do not blend
        # with the window behind it.
        self._clear_background = clear_background
        self.SetBackgroundColour(self._fill)
        self.SetBackgroundStyle(wx.BG_STYLE_PAINT)
        self.Bind(wx.EVT_PAINT, self._on_paint)
        self.Bind(wx.EVT_SIZE, lambda event: (self.Refresh(False), event.Skip()))

    def _on_paint(self, _event):
        """Draws the panel and its rounded border when the window needs repainting."""
        if self._clear_background is not None:
            dc = wx.AutoBufferedPaintDC(self)
            self._draw_control(dc, self.GetClientSize())
        else:
            _paint_cached_control(self, self._draw_control, self._paint_key)

    def _paint_key(self):
        return (self._radius, max(1, _dip(self, self._radius)),
                tuple(self._fill.Get()), tuple(self._border.Get()))

    def _draw_control(self, dc, size):
        """Draws the control into the supplied drawing area."""
        clear_colour = self._clear_background or _parent_background(self)
        dc.SetBackground(wx.Brush(clear_colour))
        dc.Clear()
        if size.width <= 1 or size.height <= 1:
            return False

        radius = max(1, _dip(self, self._radius))
        if self._clear_background is not None:
            # The drawn border follows the window shape. Each edge pixel uses the border
            # or fill color without partial transparency.
            width = int(size.width)
            height = int(size.height)

            dc.SetPen(wx.Pen(self._border, 1))
            dc.SetBrush(wx.Brush(self._border))
            _draw_rounded_scanline_bands(dc, 0, 0, width, height, radius)

            border_width = 1
            inner_x = border_width
            inner_y = border_width
            inner_width = max(1, width - border_width * 2)
            inner_height = max(1, height - border_width * 2)
            inner_radius = max(1, radius - border_width)

            dc.SetPen(wx.Pen(self._fill, 1))
            dc.SetBrush(wx.Brush(self._fill))
            _draw_rounded_scanline_bands(
                dc, inner_x, inner_y, inner_width, inner_height, inner_radius,
            )
            return True

        # Cards inside the window use smoothed borders that blend with the background beneath them.
        gc = wx.GraphicsContext.Create(dc)
        if gc is None:
            return False
        gc.SetPen(wx.Pen(self._border, 1))
        gc.SetBrush(wx.Brush(self._fill))
        inset = 0.5
        gc.DrawRoundedRectangle(
            inset,
            inset,
            max(1, size.width - 1),
            max(1, size.height - 1),
            radius,
        )
        return True


class _PaintedControl(wx.Control):
    """Shares drawing and keyboard focus behavior across controls that draw their own appearance."""

    def __init__(self, parent):
        super().__init__(parent, style=wx.BORDER_NONE | wx.WANTS_CHARS | wx.FULL_REPAINT_ON_RESIZE)
        _mark_custom_ui_owned(self)
        self._hovered = False

    def _bind_control_events(self):
        # Each control handles clicks and dragging separately. All need to redraw when
        # the keyboard focus moves or the control changes size.
        self.Bind(wx.EVT_PAINT, self._on_paint)
        self.Bind(wx.EVT_ENTER_WINDOW, self._on_enter)
        self.Bind(wx.EVT_LEAVE_WINDOW, self._on_leave)
        self.Bind(wx.EVT_KEY_DOWN, self._on_key_down)
        for event in (wx.EVT_SET_FOCUS, wx.EVT_KILL_FOCUS, wx.EVT_SIZE):
            self.Bind(event, self._refresh_on_event)

    def _refresh_on_event(self, event):
        self.Refresh(False)
        event.Skip()

    def _on_enter(self, event):
        self._hovered = True
        self._refresh_on_event(event)

    def _on_paint(self, _event):
        # Each control describes what affects its appearance so an unchanged drawing can be reused.
        _paint_cached_control(self, self._draw_control, self._paint_key)


class _LabeledControl(_PaintedControl):
    """Keeps the displayed text and its next drawing in sync."""

    def __init__(self, parent, label):
        super().__init__(parent)
        self._label = str(label)

    def SetLabel(self, label):
        self._label = str(label)
        self.Refresh(False)

    def GetLabel(self):
        return self._label


class ModernButton(_LabeledControl):
    """Rounded push button that emits the ordinary wx.EVT_BUTTON event."""

    def __init__(
        self,
        parent,
        label,
        primary=False,
        compact=False,
        content_alignment="center",
        trailing_chevron=False,
    ):
        super().__init__(parent, label)
        self._primary = bool(primary)
        self._pressed = False
        # A busy button ignores clicks until the operation finishes. Keeping its window enabled
        # lets the plugin restore its appearance afterward.
        self._busy = False
        # Availability is separate from temporary work. A button can stay unavailable even after
        # an operation finishes.
        self._available = True
        self._protect_from_external_disable = False
        self._compact = bool(compact)
        self._content_alignment = str(content_alignment)
        self._trailing_chevron = bool(trailing_chevron)
        self.SetBackgroundStyle(wx.BG_STYLE_PAINT)
        self.SetCursor(wx.Cursor(wx.CURSOR_HAND))
        self.SetMinSize((-1, _dip(self, 34 if compact else 40)))
        self._bind_control_events()
        self.Bind(wx.EVT_LEFT_DOWN, self._on_left_down)
        self.Bind(wx.EVT_LEFT_UP, self._on_left_up)

    def DoGetBestClientSize(self):
        """Provides wxPython with this control's preferred size."""
        dc = wx.ClientDC(self)
        dc.SetFont(self.GetFont())
        width, height = dc.GetTextExtent(self._label)
        return wx.Size(width + _dip(self, 34), max(height + _dip(self, 16), _dip(self, 34 if self._compact else 40)))

    def ProtectFromExternalDisable(self, protect=True):
        """Lets the plugin keep control of a button when Amulet tries to disable it."""
        self._protect_from_external_disable = bool(protect)
        try:
            wx.Control.Enable(self, True)
        except Exception:
            pass
        self._update_cursor()
        self.Refresh(False)

    def SetAvailable(self, available=True):
        """Controls whether the button accepts input while keeping the window itself enabled."""
        self._available = bool(available)
        if not self._available:
            self._pressed = False
        try:
            wx.Control.Enable(self, True)
        except Exception:
            try:
                super().Enable(True)
            except Exception:
                pass
        self._update_cursor()
        self.Refresh(False)
        return self._available

    def IsAvailable(self):
        """Returns whether the plugin currently allows this button to be used."""
        return bool(self._available)

    def Enable(self, enable=True):
        """Updates whether the button accepts input unless the plugin manages that choice itself."""
        # Amulet can temporarily disable the button that started an operation. Protected buttons
        # let the plugin decide when they can be used again.
        if self._protect_from_external_disable and not bool(enable):
            try:
                wx.Control.Enable(self, True)
            except Exception:
                pass
            self._update_cursor()
            self.Refresh(False)
            return True
        return self.SetAvailable(enable)

    def SetBusy(self, busy=True):
        """Changes the button's appearance and blocks input while work is in progress."""
        self._busy = bool(busy)
        if not self._busy:
            self._pressed = False
        try:
            wx.Control.Enable(self, True)
        except Exception:
            pass
        self._update_cursor()
        self.Refresh(False)

    def IsBusy(self):
        """Returns whether the button is showing that work is in progress."""
        return bool(self._busy)

    def _update_cursor(self):
        interactive = self._available and not self._busy
        try:
            self.SetCursor(
                wx.Cursor(wx.CURSOR_HAND if interactive else wx.CURSOR_ARROW)
            )
        except Exception:
            pass

    def _colors(self):
        enabled = self._available
        if not enabled or self._busy:
            return THEME["surface_alt"], THEME["disabled"], THEME["border_soft"]
        if self._primary:
            if self._pressed:
                fill = THEME["accent_pressed"]
            elif self._hovered:
                fill = THEME["accent_hover"]
            else:
                fill = THEME["accent"]
            return fill, THEME["text"], fill
        if self._pressed:
            fill = THEME["surface_pressed"]
        elif self._hovered:
            fill = THEME["surface_hover"]
        else:
            fill = THEME["surface_alt"]
        return fill, THEME["text"], THEME["border"]

    def _paint_key(self):
        return (self.GetFont().GetNativeFontInfoDesc(), self._label,
                self._content_alignment, self._trailing_chevron,
                tuple(tuple(c.Get()) for c in self._colors()),
                tuple(THEME["accent_hover"].Get()),
                self.HasFocus() and self.IsAvailable() and not self.IsBusy())

    def _draw_control(self, dc, size):
        """Draws the control into the supplied drawing area."""
        dc.SetBackground(wx.Brush(_parent_background(self)))
        dc.Clear()
        if size.width <= 1 or size.height <= 1:
            return False
        fill, text_color, border = self._colors()
        gc = wx.GraphicsContext.Create(dc)
        if gc is None:
            return False
        gc.SetPen(wx.Pen(border, 1))
        gc.SetBrush(wx.Brush(fill))
        gc.DrawRoundedRectangle(0.5, 0.5, max(1, size.width - 1), max(1, size.height - 1), _dip(self, 9))
        gc.SetFont(self.GetFont(), text_color)
        label = self._label
        if self._trailing_chevron and label:
            # The full value remains available in the menu when the field is narrow.
            dc.SetFont(self.GetFont())
            label = wx.Control.Ellipsize(label, dc, wx.ELLIPSIZE_END, max(1, size.width - _dip(self, 41)))
        text_width, text_height = _graphics_text_size(gc, label)
        if self._content_alignment == "left":
            text_x = _dip(self, 12)
        else:
            text_x = (size.width - text_width) / 2
        gc.DrawText(
            label,
            text_x,
            (size.height - text_height) / 2,
        )

        if self._trailing_chevron:
            arrow_x = size.width - _dip(self, 18) if self._label else size.width / 2
            arrow_y = size.height / 2
            gc.SetPen(wx.Pen(text_color, 2))
            gc.StrokeLine(
                arrow_x - _dip(self, 4),
                arrow_y - _dip(self, 2),
                arrow_x,
                arrow_y + _dip(self, 2),
            )
            gc.StrokeLine(
                arrow_x,
                arrow_y + _dip(self, 2),
                arrow_x + _dip(self, 4),
                arrow_y - _dip(self, 2),
            )

        if self.HasFocus() and self._available and not self._busy:
            gc.SetPen(wx.Pen(THEME["accent_hover"], 1))
            gc.SetBrush(wx.TRANSPARENT_BRUSH)
            gc.DrawRoundedRectangle(2.5, 2.5, max(1, size.width - 5), max(1, size.height - 5), _dip(self, 7))
        return True

    def _on_leave(self, event):
        self._hovered = False
        if not self.HasCapture():
            self._pressed = False
        self.Refresh(False)
        event.Skip()

    def _on_left_down(self, event):
        if not self._available or self._busy:
            return
        self.SetFocus()
        self._pressed = True
        try:
            self.CaptureMouse()
        except Exception:
            pass
        self.Refresh(False)

    def _on_left_up(self, event):
        if not self._available or self._busy:
            return
        was_pressed = self._pressed
        self._pressed = False
        try:
            if self.HasCapture():
                self.ReleaseMouse()
        except Exception:
            pass
        self.Refresh(False)
        if was_pressed and self.GetClientRect().Contains(event.GetPosition()):
            _emit_command_event(self, wx.EVT_BUTTON)

    def _on_key_down(self, event):
        if self._available and not self._busy and event.GetKeyCode() in (wx.WXK_SPACE, wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            _emit_command_event(self, wx.EVT_BUTTON)
            return
        event.Skip()


class ModernCheckBox(_LabeledControl):
    """Self-painted check box with the standard wx.CheckBox value API."""

    def __init__(self, parent, label, value=False):
        super().__init__(parent, label)
        self._value = bool(value)
        self.SetBackgroundStyle(wx.BG_STYLE_PAINT)
        self.SetCursor(wx.Cursor(wx.CURSOR_HAND))
        self.SetMinSize((-1, _dip(self, UI_CHECKBOX_HEIGHT)))
        self._bind_control_events()
        self.Bind(wx.EVT_LEFT_UP, self._on_activate)
        _watch_enabled_appearance(self)

    def GetValue(self):
        """Returns whether the box is checked."""
        return bool(self._value)

    def SetValue(self, value):
        """Checks or clears the box without sending a click notification."""
        self._value = bool(value)
        self.Refresh(False)

    def DoGetBestClientSize(self):
        """Provides wxPython with this control's preferred size."""
        dc = wx.ClientDC(self)
        dc.SetFont(self.GetFont())
        width, height = dc.GetTextExtent(self._label)
        width_overhead = (
            _dip(self, UI_CHECKBOX_LEFT_PADDING)
            + _dip(self, UI_CHECKBOX_BOX_SIZE)
            + _dip(self, UI_CHECKBOX_LABEL_GAP)
            + _dip(self, UI_CHECKBOX_RIGHT_PADDING)
        )
        return wx.Size(
            width + width_overhead,
            max(
                height + _dip(self, UI_CHECKBOX_TEXT_VERTICAL_PADDING),
                _dip(self, UI_CHECKBOX_HEIGHT),
            ),
        )

    def Enable(self, enable=True):
        """Updates whether the checkbox can be used and changes its appearance and pointer."""
        result = super().Enable(enable)
        self.SetCursor(wx.Cursor(wx.CURSOR_HAND if enable else wx.CURSOR_ARROW))
        self.Refresh(False)
        return result

    def _paint_key(self):
        return (self.GetFont().GetNativeFontInfoDesc(), self._label,
                self._value, self._hovered, self.IsEnabled(), self.HasFocus(),
                tuple(tuple(THEME[k].Get()) for k in
                      ("accent", "surface_alt", "surface_hover", "accent_hover", "border", "text", "disabled")))

    def _draw_control(self, dc, size):
        """Draws the control into the supplied drawing area."""
        dc.SetBackground(wx.Brush(_parent_background(self)))
        dc.Clear()
        box_size = _dip(self, UI_CHECKBOX_BOX_SIZE)
        box_x = _dip(self, UI_CHECKBOX_LEFT_PADDING)
        box_y = max(0, (size.height - box_size) / 2)
        enabled = self.IsEnabled()
        fill = THEME["accent"] if self._value and enabled else THEME["surface_alt"]
        if self._hovered and enabled and not self._value:
            fill = THEME["surface_hover"]
        border = THEME["accent_hover"] if self.HasFocus() and enabled else THEME["border"]
        text_color = THEME["text"] if enabled else THEME["disabled"]
        gc = wx.GraphicsContext.Create(dc)
        if gc is None:
            return False
        gc.SetPen(wx.Pen(border, 1))
        gc.SetBrush(wx.Brush(fill))
        gc.DrawRoundedRectangle(box_x + 0.5, box_y + 0.5, box_size - 1, box_size - 1, _dip(self, 4))
        if self._value:
            gc.SetPen(wx.Pen(THEME["text"], max(2, _dip(self, 2))))
            gc.StrokeLine(box_x + box_size * 0.25, box_y + box_size * 0.52, box_x + box_size * 0.43, box_y + box_size * 0.70)
            gc.StrokeLine(box_x + box_size * 0.43, box_y + box_size * 0.70, box_x + box_size * 0.76, box_y + box_size * 0.31)
        gc.SetFont(self.GetFont(), text_color)
        _tw, th = _graphics_text_size(gc, self._label)
        gc.DrawText(
            self._label,
            box_x
            + box_size
            + _dip(self, UI_CHECKBOX_LABEL_GAP),
            (size.height - th) / 2,
        )
        return True

    def _on_leave(self, event):
        self._hovered = False
        self.Refresh(False)
        event.Skip()

    def _toggle(self):
        if not self.IsEnabled():
            return
        self._value = not self._value
        self.Refresh(False)
        _emit_command_event(self, wx.EVT_CHECKBOX)

    def _on_activate(self, _event):
        self.SetFocus()
        self._toggle()

    def _on_key_down(self, event):
        if event.GetKeyCode() in (wx.WXK_SPACE, wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            self._toggle()
            return
        event.Skip()


class ModernScrollViewport(wx.Panel):
    """Provides the scroll area used by Advanced Block Replacer.

    The content panel moves vertically inside a fixed viewing area, avoiding mismatched scroll
    ranges and drawing problems with native wx scrolling.
    """

    def __init__(self, parent, background=None):
        super().__init__(
            parent,
            style=wx.BORDER_NONE | wx.CLIP_CHILDREN | wx.FULL_REPAINT_ON_RESIZE,
        )
        _mark_custom_ui_owned(self)
        self._background = background or THEME["window"]
        self.SetBackgroundColour(self._background)
        try:
            self.SetDoubleBuffered(True)
        except Exception:
            pass

        self._content = wx.Panel(
            self,
            style=wx.BORDER_NONE | wx.CLIP_CHILDREN,
        )
        _mark_custom_ui_owned(self._content)
        self._content.SetBackgroundColour(self._background)
        self._content_sizer = None
        self._offset = 0.0
        self._content_height = 1

        self.Bind(wx.EVT_SIZE, self._on_size)

    def GetContentWindow(self):
        """Returns the panel containing the scrollable controls."""
        return self._content

    def SetContentSizer(self, sizer):
        """Sets the layout that arranges the controls inside the scrolling panel."""
        self._content_sizer = sizer
        self._content.SetSizer(sizer)
        self._modern_sync_layout()

    def _modern_sync_layout(self):
        """Recalculates the layout and keeps the scroll position within the available content."""
        try:
            client = self.GetClientSize()
            width = max(1, int(client.width))
            viewport_height = max(1, int(client.height))
        except Exception:
            return

        sizer = self._content_sizer
        if sizer is None:
            content_height = viewport_height
        else:
            try:
                # Expanding controls receive their final width before the minimum content
                # height is calculated.
                current_height = max(1, int(self._content.GetSize().height))
                self._content.SetSize((width, current_height))
                self._content.Layout()
                minimum = sizer.CalcMin()
                content_height = max(viewport_height, int(minimum.height))
            except Exception:
                content_height = viewport_height

        self._content_height = max(1, content_height)
        try:
            self._content.SetSize((width, self._content_height))
            self._content.Layout()
        except Exception:
            pass

        maximum = max(0.0, float(self._content_height - viewport_height))
        self._offset = max(0.0, min(float(self._offset), maximum))
        try:
            self._content.SetPosition((0, -int(round(self._offset))))
        except Exception:
            pass
        try:
            self.Refresh(False)
        except Exception:
            pass

    def _modern_scroll_metrics(self):
        try:
            viewport = max(1, int(self.GetClientSize().height))
        except Exception:
            viewport = 1
        content = max(viewport, int(self._content_height))
        maximum = max(0.0, float(content - viewport))
        offset = max(0.0, min(float(self._offset), maximum))
        return offset, float(viewport), float(content), maximum, 1

    def _modern_scroll_to_pixel(self, offset, refresh=True):
        """Moves the content only when the requested position changes by a visible pixel."""
        _old, _viewport, _content, maximum, _ppu = self._modern_scroll_metrics()
        offset = max(0.0, min(float(offset), maximum))
        pixel = int(round(offset))
        if pixel == int(round(self._offset)):
            return False
        try:
            self._content.SetPosition((0, -pixel))
        except Exception:
            return False
        self._offset = offset
        if refresh:
            try:
                self.Refresh(False)
            except Exception:
                pass
        return True

    def ScrollChildIntoView(self, child, margin=4):
        """Scrolls just enough to bring a control into view."""
        if child is None:
            return
        try:
            content_screen = self._content.ClientToScreen((0, 0))
            child_screen = child.ClientToScreen((0, 0))
            child_top = float(child_screen.y - content_screen.y)
            child_bottom = child_top + float(child.GetSize().height)
            viewport_height = float(max(1, self.GetClientSize().height))
            margin = float(max(0, _dip(self, margin)))
        except Exception:
            return

        offset, _viewport, _content, maximum, _ppu = self._modern_scroll_metrics()
        target = offset
        if child_top - margin < offset:
            target = child_top - margin
        elif child_bottom + margin > offset + viewport_height:
            target = child_bottom + margin - viewport_height
        self._modern_scroll_to_pixel(max(0.0, min(target, maximum)))

    def _on_size(self, event):
        try:
            event.Skip()
        except Exception:
            pass
        try:
            wx.CallAfter(self._modern_sync_layout)
        except Exception:
            self._modern_sync_layout()


class ModernScrollBar(wx.Control):
    """Draws the scrollbars for tall panels and long block names.

    The viewport moves the content, while this control draws the track and draggable thumb,
    handles wheel input and avoids unnecessary full-content repaints during dragging.
    """

    def __init__(self, parent, target, on_scrolled=None, horizontal=False):
        super().__init__(
            parent,
            style=wx.BORDER_NONE | wx.FULL_REPAINT_ON_RESIZE,
        )
        _mark_custom_ui_owned(self)
        self._horizontal = horizontal
        self._target_ref = weakref.ref(target)
        self._on_scrolled = on_scrolled
        self._hovered = False
        self._dragging = False
        self._drag_offset = 0.0
        self._drag_pointer_position = None
        self._drag_timer = wx.Timer(self)
        self._wheel_remainder = 0.0
        self._wheel_pixels = float(_dip(target, 36))
        self.SetBackgroundStyle(wx.BG_STYLE_PAINT)
        thickness = _dip(self, UI_SCROLLBAR_WIDTH)
        dimensions = (-1, thickness) if horizontal else (thickness, -1)
        self.SetMinSize(dimensions)
        self.SetMaxSize(dimensions)
        self.SetCursor(wx.Cursor(wx.CURSOR_HAND))

        self.Bind(wx.EVT_PAINT, self._on_paint)
        self.Bind(wx.EVT_ENTER_WINDOW, self._on_enter)
        self.Bind(wx.EVT_LEAVE_WINDOW, self._on_leave)
        self.Bind(wx.EVT_LEFT_DOWN, self._on_left_down)
        self.Bind(wx.EVT_MOTION, self._on_motion)
        self.Bind(wx.EVT_LEFT_UP, self._on_left_up)
        self.Bind(wx.EVT_TIMER, self._on_drag_timer, self._drag_timer)
        self.Bind(wx.EVT_MOUSE_CAPTURE_LOST, self._on_capture_lost)
        self.Bind(
            wx.EVT_SIZE,
            lambda event: (self.Refresh(False), event.Skip()),
        )

        self._wheel_bound_windows = weakref.WeakSet()
        if not horizontal and not isinstance(target, _BlockList):
            self._bind_wheel_tree(target)
            target.Bind(wx.EVT_SIZE, self._on_target_size)

    def _target(self):
        try:
            return self._target_ref()
        except Exception:
            return None

    def _bind_wheel_tree(self, root):
        """Lets the mouse wheel scroll the panel even when the pointer is over a control inside it."""
        pending = [root]
        seen = set()
        while pending:
            window = pending.pop()
            if window is None or id(window) in seen:
                continue
            seen.add(id(window))
            try:
                already_bound = window in self._wheel_bound_windows
            except Exception:
                already_bound = True
            if not already_bound:
                try:
                    self._wheel_bound_windows.add(window)
                    window.Bind(wx.EVT_MOUSEWHEEL, self._on_target_mousewheel)
                except Exception:
                    pass
            try:
                pending.extend(window.GetChildren())
            except Exception:
                pass

    def _metrics(self):
        target = self._target()
        if target is None:
            return 0.0, 1.0, 1.0, 0.0, 1
        try:
            return target._modern_scroll_metrics()
        except Exception:
            return 0.0, 1.0, 1.0, 0.0, 1

    def _thumb_geometry(self):
        """Calculates the size and position of the scrollbar handle from the visible and total
        content sizes. A minimum length keeps the handle easy to grab.
        """
        size = self.GetClientSize()
        track_start = float(_dip(self, 3))
        track_length = max(1.0, float(size.width if self._horizontal else size.height) - track_start * 2.0)
        offset, viewport, content, maximum, _pixels_per_unit = self._metrics()
        if maximum <= 0.0 or content <= viewport:
            return track_start, track_length, track_start, track_length, maximum
        min_thumb = float(_dip(self, 30))
        thumb_length = max(min_thumb, track_length * (viewport / content))
        thumb_length = min(track_length, thumb_length)
        movable = max(1.0, track_length - thumb_length)
        thumb_start = track_start + movable * (offset / maximum)
        return track_start, track_length, thumb_start, thumb_length, maximum

    def _scroll_to_pixel(self, offset):
        """Repaints the scrollbar only when its content has actually moved."""
        target = self._target()
        if target is None:
            return False
        try:
            moved = target._modern_scroll_to_pixel(
                offset,
                refresh=not self._dragging,
            )
        except Exception:
            return False
        if moved:
            self.Refresh(False)
        return moved

    def _notify_scrolled(self):
        callback = self._on_scrolled
        if callback is None:
            return
        try:
            callback()
        except TypeError:
            try:
                callback(None)
            except Exception:
                pass
        except Exception:
            pass

    def sync(self):
        """Updates the content layout, mouse wheel handling and scrollbar thumb size."""
        target = self._target()
        if target is None:
            return
        try:
            target._modern_sync_layout()
        except Exception:
            pass
        if not self._horizontal:
            self._bind_wheel_tree(target)
        try:
            self.Refresh(False)
        except Exception:
            pass

    def _on_paint(self, _event):
        dc = wx.AutoBufferedPaintDC(self)
        dc.SetBackground(wx.Brush(_parent_background(self)))
        dc.Clear()
        size = self.GetClientSize()
        if size.width <= 1 or size.height <= 1:
            return

        track_start, track_length, thumb_start, thumb_length, maximum = (
            self._thumb_geometry()
        )
        gc = wx.GraphicsContext.Create(dc)
        if gc is None:
            return

        # The same drawing fits both directions when the long edge follows the scroll direction.
        if self._horizontal:
            gc.ConcatTransform(gc.CreateMatrix(0, 1, 1, 0, 0, 0))
        thickness = size.height if self._horizontal else size.width
        gc.SetPen(wx.TRANSPARENT_PEN)
        self._draw_segment(gc, thickness, track_start, track_length, 5, THEME["surface_alt"])
        if maximum <= 0.0:
            return

        thumb_width = 7 if self._hovered or self._dragging else 6
        thumb_color = (
            THEME["accent_hover"]
            if self._dragging
            else THEME["accent"]
            if self._hovered
            else THEME["border"]
        )
        self._draw_segment(gc, thickness, thumb_start, thumb_length, thumb_width, thumb_color)

    def _draw_segment(self, gc, thickness, start, length, width, color):
        """Centers the track or the movable part of the scrollbar and rounds both ends."""
        width = float(_dip(self, width))
        gc.SetBrush(wx.Brush(color))
        gc.DrawRoundedRectangle((thickness - width) / 2.0, start, width, length, width / 2.0)

    def _on_enter(self, event):
        self._hovered = True
        self.Refresh(False)
        event.Skip()

    def _on_leave(self, event):
        self._hovered = False
        if not self._dragging:
            self.Refresh(False)
        event.Skip()

    def _event_position(self, event):
        """Reads the pointer along the direction this scrollbar moves."""
        return float(event.GetX() if self._horizontal else event.GetY())

    def _on_left_down(self, event):
        _track_start, _track_length, thumb_start, thumb_length, maximum = (
            self._thumb_geometry()
        )
        if maximum <= 0.0:
            return

        pointer_position = self._event_position(event)
        self._drag_pointer_position = pointer_position
        self._dragging = True
        if thumb_start <= pointer_position <= thumb_start + thumb_length:
            self._drag_offset = pointer_position - thumb_start
        else:
            self._drag_offset = thumb_length / 2.0
            self._drag_to(pointer_position)

        try:
            self.CaptureMouse()
        except Exception:
            pass
        try:
            # Windows can combine rapid pointer events. Reading the pointer at regular
            # intervals keeps the scrollbar responsive during fast dragging.
            self._drag_timer.Start(8)
        except Exception:
            pass
        self.Refresh(False)

    def _drag_to(self, pointer_position):
        track_start, track_length, _thumb_start, thumb_length, maximum = (
            self._thumb_geometry()
        )
        if maximum <= 0.0:
            return
        movable = max(1.0, track_length - thumb_length)
        desired_top = max(
            track_start,
            min(float(pointer_position) - self._drag_offset, track_start + movable),
        )
        ratio = (desired_top - track_start) / movable
        self._scroll_to_pixel(ratio * maximum)

    def _on_motion(self, event):
        if self._dragging and event.Dragging() and event.LeftIsDown():
            self._drag_pointer_position = self._event_position(event)
            return
        event.Skip()

    def _on_drag_timer(self, _event):
        if not self._dragging:
            try:
                self._drag_timer.Stop()
            except Exception:
                pass
            return

        try:
            mouse_state = wx.GetMouseState()
            if not mouse_state.LeftIsDown():
                self._finish_drag()
                self._notify_scrolled()
                return
        except Exception:
            pass

        try:
            point = self.ScreenToClient(wx.GetMousePosition())
            self._drag_pointer_position = float(point.x if self._horizontal else point.y)
        except Exception:
            pass
        if self._drag_pointer_position is not None:
            self._drag_to(self._drag_pointer_position)

    def _finish_drag(self):
        """Ends scrollbar dragging, releases mouse capture and repaints the visible content.
        This keeps the full redraw separate from the frequent drag updates.
        """
        self._dragging = False
        self._drag_pointer_position = None
        try:
            self._drag_timer.Stop()
        except Exception:
            pass
        try:
            if self.HasCapture():
                self.ReleaseMouse()
        except Exception:
            pass

        # Repaints the complete viewport once after dragging rather than during
        # every intermediate pointer sample.
        target = self._target()
        if target is not None:
            try:
                target.Refresh(False)
            except Exception:
                pass
        self.Refresh(False)

    def _on_left_up(self, event):
        was_dragging = self._dragging
        if was_dragging:
            self._drag_pointer_position = self._event_position(event)
            self._drag_to(self._drag_pointer_position)
        self._finish_drag()
        if was_dragging:
            self._notify_scrolled()

    def _on_capture_lost(self, _event):
        self._finish_drag()

    def _on_target_mousewheel(self, event):
        field = event.GetEventObject()
        if isinstance(field, _RowScrollBar):
            field = field._target()
        if event.ShiftDown() or event.GetWheelAxis() == wx.MOUSE_WHEEL_HORIZONTAL:
            if isinstance(field, _BlockList) and field.scrollbar.IsShown():
                direction = 1 if event.GetWheelAxis() == wx.MOUSE_WHEEL_HORIZONTAL else -1
                field.pan(direction * event.GetWheelRotation() / (event.GetWheelDelta() or 120))
                return
        elif isinstance(field, _BlockList) and field.vertical.IsShown() and field.wheel(event):
            return
        target = self._target()
        if target is None:
            event.Skip()
            return
        try:
            rotation = float(event.GetWheelRotation())
            delta = float(event.GetWheelDelta() or 120)
            lines = max(1, int(event.GetLinesPerAction() or 3))
        except Exception:
            event.Skip()
            return

        self._wheel_remainder += rotation / delta
        whole_steps = int(self._wheel_remainder)
        if whole_steps == 0:
            return
        self._wheel_remainder -= whole_steps

        offset, _viewport, _content, maximum, _pixels_per_unit = self._metrics()
        if maximum <= 0.0:
            event.Skip()
            return
        wheel_pixels = max(float(_dip(target, 24)), self._wheel_pixels)
        if self._scroll_to_pixel(
            offset - whole_steps * lines * wheel_pixels / 3.0
        ):
            self._notify_scrolled()

    def _on_target_size(self, event):
        try:
            event.Skip()
        except Exception:
            pass
        try:
            wx.CallAfter(self.sync)
        except Exception:
            self.sync()


# -------------------------
# DIALOGS
# -------------------------
class _RowScrollBar(ModernScrollBar):
    """Moves through a list one whole row at a time."""

    def _metrics(self):
        field = self._target()
        if not field:
            return 0, 1, 1, 0, 1
        count = len(field._labels)
        visible = field.visible_rows()
        return field.GetVisibleRowsBegin(), visible, count, max(0, count - visible), 1

    def _scroll_to_pixel(self, offset):
        field = self._target()
        return field.scroll_rows(round(offset)) if field else False


class _BlockList(wx.Control):
    """Keeps each block on one line and lets long descriptions slide under the field edges."""

    def __init__(self, parent, height=None, *, rows=None):
        self._labels = []
        self._offset = 0
        self._width = 0
        panel = wx.Panel(parent, style=wx.BORDER_NONE)
        _mark_custom_ui_owned(panel)
        panel.SetBackgroundColour(THEME["window"])
        super().__init__(panel, style=wx.BORDER_SIMPLE | wx.WANTS_CHARS)
        self._first = 0
        self._selected = wx.NOT_FOUND
        self._row_height = self.GetCharHeight() + _dip(self, 3)
        self._wheel_steps = 0.0
        # The block and rule lists fit full rows even when long names need a horizontal scrollbar.
        minimum = (_dip(parent, height) if rows is None else
                   rows * self._row_height + _dip(parent, UI_SCROLLBAR_WIDTH + 4))
        panel.SetMinSize((_dip(parent, 140), minimum))
        self.SetBackgroundStyle(wx.BG_STYLE_PAINT)
        _mark_custom_ui_owned(self)
        self.SetBackgroundColour(THEME["window"])
        self.SetForegroundColour(THEME["text"])
        self.SetMinSize((1, 1))
        self.scrollbar = ModernScrollBar(panel, self, horizontal=True)
        self.scrollbar.Hide()
        self.vertical = _RowScrollBar(panel, self)
        self.vertical.Hide()
        row = wx.BoxSizer(wx.HORIZONTAL)
        row.Add(self, 1, wx.EXPAND)
        row.Add(self.vertical, 0, wx.EXPAND)
        layout = wx.BoxSizer(wx.VERTICAL)
        layout.Add(row, 1, wx.EXPAND)
        layout.Add(self.scrollbar, 0, wx.EXPAND)
        panel.SetSizer(layout)
        panel.Bind(wx.EVT_SIZE, self._resized)
        self.Bind(wx.EVT_PAINT, self._paint)
        self.Bind(wx.EVT_LEFT_DOWN, self._click)
        self.Bind(wx.EVT_LEFT_DCLICK, self._click)
        self.Bind(wx.EVT_KEY_DOWN, self._key)

    def _resized(self, event):
        # The list may still have its starting width until the panel lays out its children.
        event.Skip()
        wx.CallAfter(self._modern_sync_layout)

    def Set(self, labels):
        """Measures text when the list changes so dragging only redraws the visible rows."""
        if labels == self._labels:
            self._modern_sync_layout()
            return
        self._labels = list(labels)
        self._offset = 0
        self._width = max(map(self._text_width, labels)) + _dip(self, 10) if labels else 0
        if self._selected >= len(labels):
            self._selected = wx.NOT_FOUND
        self._modern_sync_layout()
        self.Refresh(False)

    def _text_width(self, text):
        return self.GetTextExtent(text).width

    def visible_rows(self):
        return max(1, self.GetClientSize().height // self._row_height)

    def GetVisibleRowsBegin(self):
        return self._first

    def scroll_rows(self, first):
        first = max(0, min(first, len(self._labels) - self.visible_rows()))
        if self._first == first:
            return False
        self._first = first
        self.vertical.Refresh(False)
        self.Refresh(False)
        return True

    def wheel(self, event):
        self._wheel_steps += event.GetWheelRotation() / (event.GetWheelDelta() or 120)
        steps = int(self._wheel_steps)
        self._wheel_steps -= steps
        return not steps or self.scroll_rows(self._first - steps * max(1, event.GetLinesPerAction()))

    def _paint(self, event):
        dc = wx.AutoBufferedPaintDC(self)
        dc.SetBackground(wx.Brush(self.GetBackgroundColour()))
        dc.Clear()
        dc.SetFont(self.GetFont())
        dc.SetTextForeground(THEME["text"])
        dc.SetPen(wx.TRANSPARENT_PEN)
        dc.SetBrush(wx.Brush(THEME["accent"]))
        for i in range(self._first, min(len(self._labels), self._first + self.visible_rows())):
            y = (i - self._first) * self._row_height
            if i == self._selected:
                dc.DrawRectangle(0, y, self.GetClientSize().width, self._row_height)
            dc.DrawText(self._labels[i], _dip(self, 4) - self._offset, y + _dip(self, 1))

    def GetSelection(self):
        return self._selected

    def SetSelection(self, index):
        self._selected = index
        if index < self._first:
            self.scroll_rows(index)
        elif index >= self._first + self.visible_rows():
            self.scroll_rows(index - self.visible_rows() + 1)
        self.Refresh(False)

    def _choose(self, index, edit=False):
        if not 0 <= index < len(self._labels):
            return
        self.SetSelection(index)
        kind = wx.EVT_LISTBOX_DCLICK if edit else wx.EVT_LISTBOX
        _send_selection(self, kind, index, self._labels[index])

    def _click(self, event):
        self.SetFocus()
        row = event.GetY() // self._row_height
        if 0 <= row < self.visible_rows():
            self._choose(self._first + row, event.LeftDClick())

    def _modern_scroll_metrics(self):
        visible = max(1, self.GetClientSize().width)
        return self._offset, visible, self._width, max(0, self._width - visible), 1

    def _modern_sync_layout(self):
        if not self or not self.scrollbar or self.IsBeingDeleted():
            return
        panel = self.GetParent()
        # Either scrollbar can reduce the space available for the other.
        width, height = panel.GetClientSize()
        width -= self.Size.width - self.ClientSize.width
        height -= self.Size.height - self.ClientSize.height
        thickness = _dip(self, UI_SCROLLBAR_WIDTH)
        horizontal = self._width > width
        vertical = len(self._labels) * self._row_height > height - (thickness if horizontal else 0)
        horizontal = self._width > width - (thickness if vertical else 0)
        self.vertical.Show(vertical)
        self.scrollbar.Show(horizontal)
        panel.Layout()
        self.scroll_rows(self._first)
        self.vertical.Refresh(False)
        self._modern_scroll_to_pixel(self._offset)
        self.scrollbar.Refresh(False)

    def _modern_scroll_to_pixel(self, offset, refresh=True):
        position = max(0, min(round(offset), self._modern_scroll_metrics()[3]))
        if position == self._offset:
            return False
        self._offset = position
        self.Refresh(False)
        return True

    def pan(self, steps):
        self.scrollbar._scroll_to_pixel(self._offset + steps * _dip(self, 44))

    def _key(self, event):
        key = event.GetKeyCode()
        moves = {wx.WXK_UP: -1, wx.WXK_DOWN: 1,
                 wx.WXK_PAGEUP: -self.visible_rows(), wx.WXK_PAGEDOWN: self.visible_rows(),
                 wx.WXK_HOME: -len(self._labels), wx.WXK_END: len(self._labels)}
        if key in moves:
            self._choose(max(0, min(len(self._labels) - 1, self._selected + moves[key])))
        elif key in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            self._choose(self._selected, True)
        elif key in (wx.WXK_LEFT, wx.WXK_RIGHT) and self.scrollbar.IsShown():
            self.pan(1 if key == wx.WXK_RIGHT else -1)
        else:
            event.Skip()


def _picker_key(picker):
    """Identifies the block whose properties belong in the picker."""
    return (picker.platform, tuple(picker.version_number), picker.force_blockstate,
            picker.namespace, picker.block_name)


def _manual_value(text, source):
    """A bare star in Find skips this comparison. A quoted star is ordinary text."""
    text = text.strip()
    if source and text == "*":
        return "*"
    # A property holds one value. Extra text after a valid number or closing quote
    # must not be silently dropped when the rule is saved.
    if not re.fullmatch(r"""[-+.A-Za-z0-9_]+|"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'""", text):
        return None
    try:
        value = from_snbt(text)
        # A number outside its storage range can come back as a different number.
        # For example, a byte can hold only the numbers from -128 through 127.
        number = re.fullmatch(r"([+-]?[0-9]+)[bBsSlL]?", text)
        if number and value.py_int != int(number.group(1)):
            return None
    except (SNBTParseError, ValueError, OverflowError):
        return None
    return value.to_snbt() if isinstance(value, PropertyDataTypes) else None


def _manual_feedback(manual, source):
    """Shows how each typed value will be read, including values from a saved rule."""
    for _, field in manual._properties.values():
        row = field.GetContainingSizer()
        label = next((item.GetWindow() for item in row.GetChildren()
                      if item.IsWindow() and isinstance(item.GetWindow(), wx.StaticText)), None)
        if label is None:
            continue
        value = _manual_value(field.GetValue(), source)
        if value is None:
            label.SetLabel("Invalid value")
            label.SetForegroundColour(THEME["window"])
            label.SetBackgroundColour(wx.Colour(255, 200, 200))
        else:
            label.SetLabel("Any value" if value == "*" else value)
            label.SetForegroundColour(THEME["text"])
            label.SetBackgroundColour(THEME["surface"])
    manual.Layout()


def _picker_item(picker, source):
    """Checks every visible property before saving a Find entry or its replacement."""
    key = _picker_key(picker)
    platform, version, force, namespace, name = key
    _check_block_name(namespace, name, source)
    fields = picker._property_picker
    if fields.version_block != key:
        raise ValueError("The block list is still changing. Check the selected block and try again.")
    if fields._manual_enabled:
        # The finished list can omit invalid values or combine repeated names. Reading the
        # fields first keeps an unfinished condition from matching more blocks than intended.
        properties = {}
        for number, (name_field, value_field) in enumerate(fields._manual._properties.values(), 1):
            prop = name_field.GetValue()
            if not prop.strip():
                raise ValueError(f"Enter a property name in row {number} or remove that row.")
            if prop in properties:
                raise ValueError(f"Row {number} repeats a property name. Each name can appear only once.")
            value = _manual_value(value_field.GetValue(), source)
            if value is None:
                hint = " Use * to match any value." if source else ""
                raise ValueError(f"Check row {number}. Enter one whole number within range or put text in double quotes.{hint}")
            properties[prop] = value
    else:
        properties = dict(picker.str_properties)
    return dict(name=name, namespace=namespace, platform=platform, version=list(version),
                force=force, properties=properties)


def _picker_search_bitmap(field):
    """Places the magnifying glass slightly lower while keeping the search text in place."""
    side = max(12, field.GetCharHeight())
    bitmap = wx.Bitmap.FromRGBA(side, side, 0, 0, 0, 0)
    dc = wx.MemoryDC(bitmap)
    gc = wx.GraphicsContext.Create(dc)
    gc.SetPen(wx.Pen(THEME["text"], max(1, round(side / 11))))
    gc.SetBrush(wx.TRANSPARENT_BRUSH)
    offset = min(2, max(1, _dip(field, 1)))
    gc.DrawEllipse(side * 0.13, side * 0.13 + offset, side * 0.51, side * 0.51)
    gc.StrokeLine(side * 0.57, side * 0.57 + offset, side * 0.83, side * 0.83 + offset)
    del gc
    dc.SelectObject(wx.NullBitmap)
    return bitmap


class _PickerNames(_BlockList):
    """Shows Amulet's search results with the same scrollbars as the rule lists."""

    def __init__(self, selector):
        self._widths = {}
        original = selector._list_box
        super().__init__(selector, 100)
        original.GetContainingSizer().Replace(original, self.GetParent())
        self.Set(original.GetStrings())
        self.SetSelection(original.GetSelection())
        selector._list_box = self
        original.Destroy()
        self.Bind(wx.EVT_LISTBOX, lambda event: selector._post_item_change())

        def search_changed(event):
            # A partial search can keep the current result. A complete name takes priority,
            # even when an earlier choice such as red_sandstone also contains "stone".
            text = event.GetString()
            if text in selector._names and text != self.GetString(self.GetSelection()):
                self._selected = wx.NOT_FOUND
            event.Skip()

        selector._search.Bind(wx.EVT_TEXT, search_changed)

    def _text_width(self, text):
        # A shorter search often shows the same names again. Each name only needs measuring once.
        if text.startswith('"'):
            return super()._text_width(text)
        if text not in self._widths:
            self._widths[text] = super()._text_width(text)
        return self._widths[text]

    def SetItems(self, names):
        # The search picks the best match after it has finished filtering the names.
        self._selected = wx.NOT_FOUND
        self.Set(names)

    def GetItems(self):
        return self._labels

    def GetString(self, index):
        return self._labels[index] if 0 <= index < len(self._labels) else ""


class _PanelBar(ModernScrollBar):
    """Supports sideways scrolling with Shift and the wheel or a touchpad."""

    def _on_target_mousewheel(self, event):
        # The block list scrolls independently of the surrounding fields.
        field = event.GetEventObject()
        sideways = event.GetWheelAxis() == wx.MOUSE_WHEEL_HORIZONTAL
        if sideways or event.ShiftDown():
            if isinstance(field, _RowScrollBar):
                field = field._target()
            if isinstance(field, _BlockList) and field.scrollbar.IsShown():
                super()._on_target_mousewheel(event)
                return
            bar = self._target().horizontal
            steps = event.GetWheelRotation() / (event.GetWheelDelta() or 120)
            bar._scroll_to_pixel(bar._metrics()[0] + steps * _dip(bar, 44) * (1 if sideways else -1))
            return
        super()._on_target_mousewheel(event)


class _PickerBar(_PanelBar):
    """Moves the whole picker when its fields need more room than the window has."""

    def _metrics(self):
        view = self._target()
        if not view or not view.picker:
            return 0, 1, 1, 0, 1
        axis = 0 if self._horizontal else 1
        visible = view.clip.GetClientSize()[axis]
        total = view.picker.GetSize()[axis]
        return -view.picker.GetPosition()[axis], visible, total, max(0, total - visible), 1

    def _scroll_to_pixel(self, offset):
        current, _, _, maximum, _ = self._metrics()
        offset = max(0, min(maximum, round(offset)))
        if current == offset:
            return False
        picker = self._target().picker
        x, y = picker.GetPosition()
        x, y = (-offset, y) if self._horizontal else (x, -offset)
        picker.SetSize(x, y, picker.Size.width, picker.Size.height, wx.SIZE_ALLOW_MINUS_ONE)
        self.Refresh(False)
        return True


def _scroll_area(panel, wide, tall):
    """Fits both scrollbars around the visible part of a panel."""
    width, height = panel.GetClientSize()
    # Space taken by one bar can make the other one necessary too.
    bar = _dip(panel, UI_SCROLLBAR_WIDTH)
    vertical = tall > height - (bar if wide > width else 0)
    width = max(1, width - (bar if vertical else 0))
    horizontal = wide > width
    height = max(1, height - (bar if horizontal else 0))
    panel.horizontal.SetSize(0, height, width, bar)
    panel.vertical.SetSize(width, 0, bar, height)
    panel.horizontal.Show(horizontal)
    panel.vertical.Show(vertical)
    panel.vertical.Refresh(False)
    panel.horizontal.Refresh(False)
    return width, height


class _PickerViewport(wx.Panel):
    """Keeps the action buttons in view while the block and property fields scroll."""

    def __init__(self, parent):
        super().__init__(parent, style=wx.BORDER_NONE | wx.CLIP_CHILDREN | wx.TAB_TRAVERSAL)
        self.SetBackgroundColour(THEME["surface"])
        self.picker = None
        _mark_custom_ui_owned(self)
        self.clip = wx.Panel(self, style=wx.BORDER_NONE | wx.CLIP_CHILDREN | wx.TAB_TRAVERSAL)
        self.clip.SetBackgroundColour(THEME["surface"])
        _mark_custom_ui_owned(self.clip)
        self.horizontal = _PickerBar(self, self, horizontal=True)
        self.vertical = _PickerBar(self, self)
        self.clip.Bind(wx.EVT_CHILD_FOCUS, self._show_field)

    def _show_field(self, event):
        """Keeps the focused field and the search results within reach in a small window."""
        event.Skip()
        field = event.GetWindow()
        if not self.picker or not field or field is self.picker or field is self.clip:
            return
        selector = self.picker._picker
        search = selector._search
        if field is search or search.IsDescendant(field):
            field = selector._list_box.GetParent()
        x, y = self.picker.ScreenToClient(field.ClientToScreen((0, 0)))
        for bar, start, length in ((self.horizontal, x, field.Size.width), (self.vertical, y, field.Size.height)):
            offset, visible, _, _, _ = bar._metrics()
            if start < offset or start + length > offset + visible:
                end = start + length
                bar._scroll_to_pixel(start if start < offset or length >= visible else end - visible)

    def _modern_sync_layout(self):
        if not self or not self.picker or self.IsBeingDeleted():
            return
        picker = self.picker
        need = picker.GetSizer().CalcMin()
        wide = need.width + picker.Size.width - picker.ClientSize.width
        tall = need.height + picker.Size.height - picker.ClientSize.height
        width, height = _scroll_area(self, wide, tall)
        self.clip.SetSize(0, 0, width, height)
        # A wider window or shorter property list can bring the far edge back into view.
        x, y = picker.GetPosition()
        wide = max(width, wide)
        tall = max(height, tall)
        picker.SetSize(max(width - wide, x), max(height - tall, y), wide, tall, wx.SIZE_ALLOW_MINUS_ONE)
        picker.Layout()


class _ReportBar(_PanelBar):
    """Scrolls through the report without changing the text selected for copying."""

    def _metrics(self):
        view = self._target()
        if not view or not view.text:
            return 0, 1, 1, 0, 1
        text = view.text
        if self._horizontal:
            offset, total, visible = text.GetXOffset(), text.GetScrollWidth(), text.ClientSize.width
        else:
            line = text.TextHeight(0)
            offset = text.GetFirstVisibleLine() * line
            total, visible = text.GetLineCount() * line, text.LinesOnScreen() * line
        return offset, visible, total, max(0, total - visible), 1

    def _scroll_to_pixel(self, offset):
        current, _, _, maximum, _ = self._metrics()
        offset = max(0, min(maximum, round(offset)))
        if current == offset:
            return False
        text = self._target().text
        if self._horizontal:
            text.SetXOffset(offset)
        else:
            text.SetFirstVisibleLine(round(offset / text.TextHeight(0)))
        self.Refresh(False)
        return True


class _ReportView(wx.Panel):
    """Keeps report lines readable at full length and lets the reader copy any part."""

    def __init__(self, parent, font):
        super().__init__(parent, style=wx.BORDER_NONE | wx.CLIP_CHILDREN)
        _mark_custom_ui_owned(self)
        self.SetBackgroundColour(THEME["console_bg"])
        self.text = text = stc.StyledTextCtrl(self, style=wx.BORDER_NONE)
        text.StyleSetFont(stc.STC_STYLE_DEFAULT, font)
        text.StyleSetBackground(stc.STC_STYLE_DEFAULT, THEME["console_bg"])
        text.StyleSetForeground(stc.STC_STYLE_DEFAULT, THEME["console_text"])
        text.StyleClearAll()
        text.SetSelBackground(True, THEME["accent"])
        text.SetSelForeground(True, THEME["text"])
        text.SetCaretForeground(THEME["text"])
        text.SetMarginWidth(1, 0)
        text.SetUseHorizontalScrollBar(False)
        text.SetUseVerticalScrollBar(False)
        text.SetScrollWidth(1)
        text.SetUndoCollection(False)
        text.SetReadOnly(True)
        self.horizontal = _ReportBar(self, self, horizontal=True)
        self.vertical = _ReportBar(self, self)
        text.Bind(stc.EVT_STC_UPDATEUI, self._moved)

    def _moved(self, event):
        # Arrow keys and selection by dragging can also move the report.
        if event.GetUpdated() & (stc.STC_UPDATE_V_SCROLL | stc.STC_UPDATE_H_SCROLL):
            self.horizontal.Refresh(False)
            self.vertical.Refresh(False)
        event.Skip()

    def _modern_sync_layout(self):
        if not self or not self.text or self.IsBeingDeleted():
            return
        text = self.text
        width, height = _scroll_area(self, text.GetScrollWidth(), text.GetLineCount() * text.TextHeight(0))
        text.SetSize(0, 0, width, height)
        text.SetXOffset(min(text.GetXOffset(), max(0, text.GetScrollWidth() - width)))

    def write(self, message):
        """Follows new lines as they arrive. An empty message starts a fresh report."""
        text = self.text
        text.SetReadOnly(False)
        try:
            if message:
                text.AppendText(message)
                width = max(text.TextWidth(stc.STC_STYLE_DEFAULT, line) for line in message.splitlines())
                text.SetScrollWidth(max(text.GetScrollWidth(), width + _dip(self, 10)))
            else:
                text.ClearAll()
                text.SetScrollWidth(1)
        finally:
            text.SetReadOnly(True)
        self._modern_sync_layout()
        text.SetFirstVisibleLine(max(0, text.GetLineCount() - text.LinesOnScreen()))


class ModernChoiceOption(ModernButton):
    """Displays one selectable row in a settings list or block menu."""

    def __init__(self, parent, label, selected=False, row_height=34):
        super().__init__(
            parent,
            label,
            primary=False,
            compact=True,
            content_alignment="left",
        )
        self._selected = bool(selected)
        self.SetMinSize((-1, _dip(self, row_height)))
        _watch_enabled_appearance(self)

    def SetSelected(self, selected):
        self._selected = bool(selected)
        self.Refresh(False)

    def _colors(self):
        if not self.IsEnabled():
            return (
                THEME["surface_alt"],
                THEME["disabled"],
                THEME["border_soft"],
            )
        if self._pressed:
            return (
                THEME["accent_pressed"],
                THEME["text"],
                THEME["accent_pressed"],
            )
        if self._hovered:
            return (
                THEME["surface_hover"],
                THEME["text"],
                THEME["accent_hover"],
            )
        if self._selected:
            return (
                THEME["surface_pressed"],
                THEME["text"],
                THEME["accent"],
            )
        return (
            THEME["surface_alt"],
            THEME["text"],
            THEME["border_soft"],
        )


class _PickerMenu(wx.PopupTransientWindow):
    """Shows a scrollable list of choices above the block picker."""

    def __init__(self, field, choices, selected):
        super().__init__(field, wx.BORDER_NONE | wx.PU_CONTAINS_CONTROLS | wx.FRAME_SHAPED)
        _mark_custom_ui_owned(self)
        self._field = weakref.ref(field)
        self._closed = False
        self._buttons = []
        self.SetBackgroundColour(THEME["surface"])
        self._radius = 10
        shell = RoundedPanel(self, background=THEME["surface"], border=THEME["border"],
                             radius=self._radius, clear_background=THEME["surface"])
        outer = wx.BoxSizer(wx.VERTICAL)
        outer.Add(shell, 1, wx.EXPAND)
        self.SetSizer(outer)
        self._scroll = ModernScrollViewport(shell, background=THEME["surface"])
        content = self._scroll.GetContentWindow()
        rows = wx.BoxSizer(wx.VERTICAL)
        self._scroll.SetContentSizer(rows)
        for index, label in enumerate(choices):
            button = ModernChoiceOption(content, label, selected=index == selected, row_height=32)
            button.Bind(wx.EVT_BUTTON, lambda event, i=index: self._choose(i))
            rows.Add(button, 0, wx.EXPAND | wx.BOTTOM, _dip(content, 2))
            self._buttons.append(button)
        bar = ModernScrollBar(shell, self._scroll)
        layout = wx.BoxSizer(wx.HORIZONTAL)
        layout.Add(self._scroll, 1, wx.EXPAND | wx.ALL, _dip(shell, 6))
        layout.Add(bar, 0, wx.EXPAND | wx.TOP | wx.BOTTOM | wx.RIGHT, _dip(shell, 6))
        shell.SetSizer(layout)
        self.Bind(wx.EVT_CHAR_HOOK, self._key)

        # Longer lists open above the field when there is more space there.
        rect = field.GetScreenRect()
        area = _work_area(field)
        width = min(area.width, max(rect.width, _dip(field, 190), rows.GetMinSize().width + _dip(field, 42)))
        above = rect.top - area.top
        below = area.bottom - rect.bottom
        height = min(rows.GetMinSize().height + _dip(field, 16), int(area.height * 0.55),
                     max(_dip(field, 68), max(above, below) - _dip(field, 6)))
        x = max(area.x, min(rect.x, area.right - width))
        gap = _dip(field, 3)
        y = rect.bottom + gap if height + gap <= below or below >= above else rect.top - height - gap
        self.SetSize(x, max(area.top, min(y, area.bottom - height)), width, height)
        self.Layout()
        bar.sync()
        self._index = max(0, selected)

    def open(self):
        # The window follows the border so the picker stays visible through all four corners.
        shaped = _apply_rounded_window_shape(self, self._radius)
        self.Popup(self._buttons[self._index])
        if not shaped:
            _apply_rounded_window_shape(self, self._radius)
        self._focus(self._index)

    def _focus(self, index):
        self._index = min(len(self._buttons) - 1, max(0, index))
        row = self._buttons[self._index]
        row.SetFocus()
        self._scroll.ScrollChildIntoView(row)

    def _key(self, event):
        key = event.GetKeyCode()
        if key == wx.WXK_ESCAPE:
            self.dismiss(True)
        elif key == wx.WXK_TAB:
            self.dismiss(True)
            event.Skip()
        elif key in (wx.WXK_UP, wx.WXK_DOWN, wx.WXK_HOME, wx.WXK_END):
            self._focus({wx.WXK_UP: self._index - 1, wx.WXK_DOWN: self._index + 1,
                         wx.WXK_HOME: 0, wx.WXK_END: len(self._buttons) - 1}[key])
        elif key in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER, wx.WXK_SPACE):
            self._choose(self._index)
        else:
            event.Skip()

    def OnDismiss(self):
        self._close(already_hidden=True)

    def _choose(self, index):
        field = self._field()
        if self._close(restore_focus=True) and field:
            field.select(index)

    def dismiss(self, restore_focus=False):
        self._close(restore_focus=restore_focus)

    def _close(self, already_hidden=False, restore_focus=False):
        # Hiding a menu or returning focus can trigger another close request
        # before the first one finishes. Only the first request owns the menu.
        if self._closed or not self or self.IsBeingDeleted():
            return False
        self._closed = True
        field = self._field()
        if field and field.menu is self:
            field.menu = None
            if already_hidden and field.button and field.button.GetScreenRect().Contains(wx.GetMousePosition()):
                field._closing_click = True
        if not already_hidden:
            self.Dismiss()
        if restore_focus and field and field.button:
            field.button.SetFocus()
        self.Destroy()
        return True


def _style_picker_entry(field):
    """Gives search, namespace and property fields the same colors while keeping their natural height."""
    _try_apply_dark_native_theme(field)
    field.SetBackgroundColour(THEME["window"])
    field.SetForegroundColour(THEME["text"])


class _PickerChoice(wx.Panel):
    """Shows the current choices for a game edition, version, block format, namespace or property."""

    def __init__(self, native, host, hint):
        super().__init__(native.GetParent(), style=wx.BORDER_NONE)
        _mark_custom_ui_owned(self)
        self.SetBackgroundColour(THEME["surface"])
        self.native = native
        self.menu = None
        self._closing_click = False
        self.entry = None
        # Amulet still reads the original field. Keeping it inside this row also
        # removes both controls together when a new block has different properties.
        sizer = native.GetContainingSizer()
        sizer.Replace(native, self)
        native.Hide()
        native.Reparent(self)
        layout = wx.BoxSizer(wx.HORIZONTAL)
        if isinstance(native, wx.ComboBox):
            # A custom namespace can be typed even when it is missing from the list.
            self.entry = wx.TextCtrl(self, value=native.GetValue())
            _style_picker_entry(self.entry)
            self.entry.Bind(wx.EVT_TEXT, self._typed)
            layout.Add(self.entry, 1, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, _dip(self, 3))
        self.button = ModernButton(self, "", compact=True, content_alignment="left", trailing_chevron=True)
        if self.entry:
            # The arrow sits beside the namespace and follows the height of the text field.
            height = self.entry.GetBestSize().height
            self.button.SetMinSize((max(height, _dip(self, 22)), height))
        else:
            self.button.SetMinSize((_dip(self, 115), _dip(self, 34)))
        self.button.Bind(wx.EVT_LEFT_DOWN, self._press)
        self.button.Bind(wx.EVT_IDLE, self._clear_click)
        self.button.Bind(wx.EVT_BUTTON, self._open)
        self.button.Bind(wx.EVT_KEY_DOWN, self._key)
        layout.Add(self.button, 0 if self.entry else 1, wx.ALIGN_CENTER_VERTICAL if self.entry else wx.EXPAND)
        self.SetSizer(layout)
        self.Bind(wx.EVT_WINDOW_DESTROY, self._destroy)
        self.sync()
        host._set_control_tooltip(self.button, hint)
        if self.entry:
            host._set_control_tooltip(self.entry, hint)

    def sync(self):
        """Reflects changes made by Amulet when the edition, version or block changes."""
        if self.entry:
            if self.entry.GetValue() != self.native.GetValue():
                self.entry.ChangeValue(self.native.GetValue())
        else:
            self.button.SetLabel(self.native.GetStringSelection())
        self.button.Enable(self.native.IsThisEnabled() and bool(self.native.GetCount()))

    def _destroy(self, event):
        if event.GetEventObject() is self and self.menu:
            self.menu.dismiss()
        event.Skip()

    def _key(self, event):
        if event.GetKeyCode() in (wx.WXK_UP, wx.WXK_DOWN, wx.WXK_F4):
            self._open(event)
        else:
            event.Skip()

    def _press(self, event):
        # A click on the open field can dismiss the menu before the same
        # press reaches the button. That press should only close the list.
        if self.menu:
            self.menu.dismiss()
        elif self._closing_click:
            self._closing_click = False
        else:
            event.Skip()

    def _clear_click(self, event):
        # Some systems consume the entire click when the list closes.
        if self._closing_click and not wx.GetMouseState().LeftIsDown():
            self._closing_click = False
        event.Skip()

    def _open(self, event):
        if self.menu:
            self.menu.dismiss()
        elif self.native.IsThisEnabled() and self.native.GetCount():
            self.menu = _PickerMenu(self, self.native.GetStrings(), self.native.GetSelection())
            self.menu.open()

    def _typed(self, event):
        self.native.SetValue(self.entry.GetValue())

    def select(self, index):
        """Sends the same selection to Amulet as a click on the original field."""
        if self.entry:
            self.entry.SetValue(self.native.GetString(index))
            return
        self.native.SetSelection(index)
        _send_selection(self.native, wx.EVT_CHOICE, index, self.native.GetStringSelection())
        if self:
            self.sync()


def _dialog_host(dialog):
    """Finds the plugin that handles pointer help for this dialog."""
    parent = dialog.GetParent()
    return parent._host_ref() if isinstance(parent, AdvancedBlockReplacerWindow) else parent


def _dialog_help(dialog, control, text):
    host = _dialog_host(dialog)
    if host and hasattr(host, "_set_control_tooltip"):
        host._set_control_tooltip(control, text)


def _show_modal(dialog):
    """Brings the dialog above the floating plugin window once it is ready for input."""
    def raise_dialog():
        if dialog and dialog.IsModal():
            dialog.Raise()
            # Opening the window can move focus to the first button. Make sure Enter
            # still declines a confirmation when No is the intended default.
            decline = getattr(dialog, "_decline_button", None)
            if decline:
                decline.SetFocus()
                return
            focus = wx.Window.FindFocus()
            if not focus or wx.GetTopLevelParent(focus) is not dialog:
                dialog.SetFocus()

    wx.CallAfter(raise_dialog)
    return dialog.ShowModal()


class DarkMessageDialog(wx.Dialog):
    """Shows alerts and confirmations in Advanced Block Replacer's colors."""

    def __init__(self, parent, message, caption, style=wx.OK | wx.CENTRE):
        dialog_style = wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER
        super().__init__(parent, title=str(caption), style=dialog_style)
        _mark_custom_ui_owned(
            self,
            f"{CUSTOM_UI_NAME_PREFIX}:AdvancedBlockReplacerDialog",
        )
        self._message_style = int(style)
        self.SetBackgroundColour(THEME["window"])
        _style_title_bar(self, THEME["window"], THEME["text"])
        self.SetMinSize((_dip(self, 390), _dip(self, 190)))

        root = wx.Panel(self, style=wx.BORDER_NONE | wx.CLIP_CHILDREN)
        _mark_custom_ui_owned(root)
        root.SetBackgroundColour(THEME["window"])
        outer = wx.BoxSizer(wx.VERTICAL)

        title = _make_text(root, str(caption), point_size=13, bold=True)
        outer.Add(title, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, _dip(root, 18))

        message_text = _make_text(root, str(message), muted=False)
        message_text.Wrap(_dip(root, 470))
        outer.Add(
            message_text,
            1,
            wx.EXPAND | wx.ALL,
            _dip(root, 18),
        )

        button_row = wx.BoxSizer(wx.HORIZONTAL)
        button_row.AddStretchSpacer(1)

        buttons = []
        if style & wx.YES_NO:
            buttons = [
                ("Yes", wx.ID_YES, not bool(style & wx.NO_DEFAULT)),
                ("No", wx.ID_NO, bool(style & wx.NO_DEFAULT)),
            ]
        elif style & wx.OK and style & wx.CANCEL:
            buttons = [
                ("OK", wx.ID_OK, True),
                ("Cancel", wx.ID_CANCEL, False),
            ]
        elif style & wx.CANCEL and not style & wx.OK:
            buttons = [("Cancel", wx.ID_CANCEL, True)]
        else:
            buttons = [("OK", wx.ID_OK, True)]

        default_button = None
        for label, result_id, is_default in buttons:
            button = ModernButton(
                root,
                label,
                primary=is_default,
                compact=True,
            )
            _dialog_help(self, button, {
                wx.ID_YES: "Continues with the action shown above.",
                wx.ID_NO: "Cancels this action.",
                wx.ID_CANCEL: "Returns without making changes.",
                wx.ID_OK: "Closes this message." if len(buttons) == 1 else "Continues with this action.",
            }[result_id])
            button.SetMinSize((_dip(root, 92), _dip(root, 36)))
            button.Bind(
                wx.EVT_BUTTON,
                lambda _event, modal_id=result_id: self.EndModal(modal_id),
            )
            button_row.Add(button, 0, wx.LEFT, _dip(root, 8))
            if is_default:
                default_button = button
                if result_id == wx.ID_NO:
                    self._decline_button = button

        outer.Add(
            button_row,
            0,
            wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM,
            _dip(root, 18),
        )
        root.SetSizer(outer)

        dialog_sizer = wx.BoxSizer(wx.VERTICAL)
        dialog_sizer.Add(root, 1, wx.EXPAND)
        self.SetSizer(dialog_sizer)
        self.Fit()
        size = self.GetSize()
        self.SetSize((max(size.width, _dip(self, 420)), max(size.height, _dip(self, 210))))
        self.CenterOnParent()

        if default_button is not None:
            try:
                default_button.SetFocus()
            except Exception:
                pass

        self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)

    def _on_char_hook(self, event):
        """Escape dismisses a notice or declines a request for confirmation."""
        if event.GetKeyCode() == wx.WXK_ESCAPE:
            if self._message_style & wx.YES_NO:
                self.EndModal(wx.ID_NO)
            elif self._message_style & wx.CANCEL:
                self.EndModal(wx.ID_CANCEL)
            else:
                self.EndModal(wx.ID_OK)
            return
        event.Skip()


def _show_dark_message(
    message,
    caption="Message",
    style=wx.OK | wx.CENTRE,
    parent=None,
    *unused_position,
):
    """Shows a message with the plugin's colors and returns the button the user chose."""
    dialog = DarkMessageDialog(parent, message, caption, style)
    try:
        return _show_modal(dialog)
    finally:
        dialog.Destroy()


def _file_actions():
    """Groups related file actions and gives each one a name that stays the same if it moves."""
    return (
        (
            ("save", "Save current settings now",
             "Saves your rules, selected entries, options and window sizes right away."),
        ),
        (
            ("settings", "Open settings folder",
             "Opens the folder containing Advanced Block Replacer.config."),
            ("plugin", "Open plugin folder",
             "Opens the folder containing the Advanced Block Replacer plugin you are using."),
        ),
        (
            ("import", "Import settings...",
             "Replaces your saved settings with a backup you choose and applies the settings the "
             "plugin recognizes. This replaces your current rules."),
            ("export", "Export settings...",
             "Saves a backup of your rules and settings in a file you choose. The plugin keeps "
             "using its usual settings file."),
        ),
        (
            ("repair", "Repair settings file",
             "Tries to correct formatting errors that prevent the settings file from opening. "
             "Keeps the settings it can recover."),
            ("reset", "Reset settings to defaults",
             "Removes your saved rules and restores the default settings."),
        ),
        (
            ("delete", "Delete settings file",
             "Deletes Advanced Block Replacer.config, removes your saved rules and restores the "
             "default settings. Your worlds and the plugin stay in place."),
        ),
    )


class DarkActionPickerDialog(wx.Dialog):
    """Lists the available actions in Manage Plugin Files."""

    def __init__(
        self,
        parent,
        actions,
        initial_size=None,
        on_size_changed=None,
    ):
        super().__init__(
            parent,
            title="Manage Plugin Files - Advanced Block Replacer",
            style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
        )
        _mark_custom_ui_owned(
            self,
            f"{CUSTOM_UI_NAME_PREFIX}:AdvancedBlockReplacerSettingsDialog",
        )
        self._selection = None
        self._on_size_changed = on_size_changed
        self.SetBackgroundColour(THEME["window"])
        _style_title_bar(self, THEME["window"], THEME["text"])
        root = wx.Panel(self, style=wx.BORDER_NONE | wx.CLIP_CHILDREN)
        _mark_custom_ui_owned(root)
        root.SetBackgroundColour(THEME["window"])
        outer = wx.BoxSizer(wx.VERTICAL)

        title = _make_text(root, "MANAGE PLUGIN FILES", point_size=14, bold=True)
        outer.Add(title, 0, wx.LEFT | wx.RIGHT | wx.TOP, _dip(root, 12))
        guide = _make_text(root, "Hover over an action for details.", muted=True)
        outer.AddSpacer(_dip(root, 4))
        outer.Add(guide, 0, wx.LEFT | wx.RIGHT, _dip(root, 12))

        list_card = RoundedPanel(
            root,
            background=THEME["surface"],
            border=THEME["border_soft"],
            radius=10,
        )
        self._scroll = ModernScrollViewport(list_card, background=THEME["surface"])
        content = self._scroll.GetContentWindow()
        layout = wx.BoxSizer(wx.VERTICAL)
        self._rows = []
        self._choices = {}
        gap = _dip(content, 6)
        for group in actions:
            buttons = []
            for key, label, help_text in group:
                button = ModernChoiceOption(content, label)
                button.SetName(label)
                width, height = button.GetTextExtent(label)
                button.SetMinSize((width + _dip(button, 26), max(_dip(button, 34), height + _dip(button, 10))))
                button.Bind(wx.EVT_BUTTON, self._select)
                button.Bind(wx.EVT_LEFT_DCLICK, self._accept)
                _dialog_help(self, button, help_text)
                button.Bind(wx.EVT_SET_FOCUS, self._focus)
                button.Bind(wx.EVT_KILL_FOCUS, self._dismiss)
                self._choices[button] = key
                buttons.append(button)

            row = wx.BoxSizer(wx.HORIZONTAL)
            for index, button in enumerate(buttons):
                if index:
                    row.AddSpacer(gap)
                row.Add(button, 1, wx.EXPAND)
            if self._rows:
                layout.AddSpacer(gap)
            layout.Add(row, 0, wx.EXPAND)
            self._rows.append(buttons)

        self._scroll.SetContentSizer(layout)
        self._scrollbar = ModernScrollBar(list_card, self._scroll, self._dismiss)
        body = wx.BoxSizer(wx.HORIZONTAL)
        body.Add(self._scroll, 1, wx.EXPAND | wx.ALL, gap)
        body.Add(self._scrollbar, 0, wx.EXPAND | wx.TOP | wx.BOTTOM | wx.RIGHT, gap)
        list_card.SetSizer(body)
        outer.Add(list_card, 1, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, _dip(root, 10))

        footer = wx.BoxSizer(wx.HORIZONTAL)
        footer.AddStretchSpacer(1)
        self._open_button = ModernButton(root, "Continue", primary=True, compact=True)
        self._open_button.Enable(False)
        self._open_button.Bind(wx.EVT_BUTTON, self._accept)
        close_button = ModernButton(root, "Close", compact=True)
        close_button.Bind(wx.EVT_BUTTON, lambda event: self.EndModal(wx.ID_CANCEL))
        _dialog_help(self, self._open_button, "Runs the selected action.")
        _dialog_help(self, close_button, "Closes this window without running an action.")
        for button in (self._open_button, close_button):
            width, height = button.GetTextExtent(button.GetLabel())
            button.SetMinSize((
                max(_dip(root, 96), width + _dip(root, 26)),
                max(_dip(root, 34), height + _dip(root, 10)),
            ))
            footer.Add(button, 0, wx.LEFT, _dip(root, 8))
        outer.Add(footer, 0, wx.EXPAND | wx.ALL, _dip(root, 10))
        root.SetSizer(outer)
        dialog_sizer = wx.BoxSizer(wx.VERTICAL)
        dialog_sizer.Add(root, 1, wx.EXPAND)
        self.SetSizer(dialog_sizer)

        # Measuring the rows keeps both columns wide enough for their labels, even when
        # the scrollbar appears. The header and bottom buttons stay outside the scrolling list.
        tallest = max(button.GetMinSize().height for button in self._choices)
        list_card.SetMinSize((
            layout.CalcMin().width + 3 * gap + _dip(root, UI_SCROLLBAR_WIDTH),
            3 * tallest + 4 * gap,
        ))
        minimum = self.ClientToWindowSize(outer.CalcMin())
        self.SetMinSize(minimum)
        if not (
            isinstance(initial_size, (list, tuple))
            and len(initial_size) == 2
            and all(type(value) is int and value > 0 for value in initial_size)
        ):
            initial_size = MANAGE_DIALOG_DEFAULT_SIZE
        width, height = initial_size
        area = _work_area(parent)
        width, height = min(width, area.width), min(height, area.height)
        self.SetSize((max(minimum.width, width), max(minimum.height, height)))
        self.CenterOnParent()
        self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)
        self.Bind(wx.EVT_SIZE, self._on_size)
        self.Bind(wx.EVT_SHOW, self._on_show)
        self.Bind(wx.EVT_MOVE, self._dismiss)
        list_card.Bind(wx.EVT_SIZE, self._fit_list)

    def _on_show(self, event):
        if event.IsShown():
            self.Layout()
            self._fit_list()
            self._rows[0][0].SetFocus()
        else:
            self._dismiss()
        event.Skip()

    def _fit_list(self, event=None):
        """Shows the scrollbar only when the full set of rows needs more height."""
        if event is not None:
            event.Skip()
        card = self._scroll.GetParent()
        height = card.GetClientSize().height - 2 * _dip(card, 6)
        layout = self._scroll.GetContentWindow().GetSizer()
        self._scrollbar.Show(layout.CalcMin().height > height)
        card.Layout()
        self._scrollbar.sync()
        focused = wx.Window.FindFocus()
        if focused in self._choices:
            self._scroll.ScrollChildIntoView(focused)

    def _on_size(self, event):
        self._dismiss()
        if self._on_size_changed is not None:
            self._on_size_changed(self)
        event.Skip()

    def _dismiss(self, event=None):
        host = _dialog_host(self)
        if host and hasattr(host, "_hide_control_help"):
            host._hide_control_help()
        if event is not None:
            event.Skip()

    def _focus(self, event):
        self._scroll.ScrollChildIntoView(event.GetEventObject())
        self._scrollbar.Refresh(False)
        event.Skip()

    def GetSelection(self):
        """Returns the action name so rearranging the buttons cannot change what they do."""
        return self._selection

    def _select(self, event):
        button = event.GetEventObject()
        self._selection = self._choices[button]
        for other in self._choices:
            other.SetSelected(other is button)
        self._open_button.Enable(True)

    def _accept(self, event):
        button = event.GetEventObject()
        if button in self._choices:
            self._selection = self._choices[button]
        if self._selection is not None:
            self.EndModal(wx.ID_OK)

    def _on_char_hook(self, event):
        """Enter runs the focused action, even if a different action was selected earlier."""
        key = event.GetKeyCode()
        self._dismiss()
        if key == wx.WXK_ESCAPE:
            self.EndModal(wx.ID_CANCEL)
            return
        button = wx.Window.FindFocus()
        if button in self._choices:
            if key in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
                self._selection = self._choices[button]
                self.EndModal(wx.ID_OK)
                return
            if key in (wx.WXK_LEFT, wx.WXK_RIGHT, wx.WXK_UP, wx.WXK_DOWN):
                row = next(i for i, line in enumerate(self._rows) if button in line)
                column = self._rows[row].index(button)
                if key in (wx.WXK_LEFT, wx.WXK_RIGHT):
                    column += 1 if key == wx.WXK_RIGHT else -1
                else:
                    row += 1 if key == wx.WXK_DOWN else -1
                if 0 <= row < len(self._rows):
                    line = self._rows[row]
                    line[max(0, min(column, len(line) - 1))].SetFocus()
                return
        event.Skip()


# ---------------------------
# TOOLTIPS AND WINDOW SUPPORT
# ---------------------------

def _apply_rounded_window_shape(window, radius=10):
    """Shapes the window to follow its rounded border so the area behind each corner stays visible."""
    try:
        size = window.GetClientSize()
        width = int(size.GetWidth())
        height = int(size.GetHeight())
    except Exception:
        try:
            width, height = map(int, window.GetClientSize())
        except Exception:
            return False

    if width <= 0 or height <= 0:
        return False

    try:
        radius_px = max(1, int(_dip(window, radius)))
    except Exception:
        radius_px = max(1, int(radius))
    radius_px = min(radius_px, width // 2, height // 2)

    try:
        if radius_px <= 1:
            region = wx.Region(0, 0, width, height)
        else:
            region = None
            for left, top, span, depth in _rounded_bands(width, height, radius_px):
                band = wx.Region(left, top, max(1, span), depth)
                if region is None:
                    region = band
                else:
                    region.Union(band)

        result = window.SetShape(region)
        return result is not False
    except Exception:
        return False


def _hint_position(anchor, size, *, at_pointer):
    """Keeps help beside the pointer or the console, moving it away from screen edges when needed."""
    width, height = size
    if at_pointer:
        origin = wx.GetMousePosition()
        gap = _dip(anchor, 16)
        below = _dip(anchor, 20)
        x = origin.x + gap
        y = origin.y + below
    else:
        origin = anchor.ClientToScreen((0, 0))
        box = anchor.GetClientSize()
        gap = _dip(anchor, 10)
        x = origin.x + box.width + gap
        y = origin.y + max(0, (box.height - height) // 2)

    area = _work_area(anchor, origin)
    if x + width > area.GetRight():
        x = origin.x - width - gap
    if at_pointer and y + height > area.GetBottom():
        y = origin.y - height - below
    return (max(area.x, min(x, area.GetRight() - width)),
            max(area.y, min(y, area.GetBottom() - height)))


class _PortableTooltipFrame(wx.Frame):
    """Draws the rounded help window used for controls and the report console."""

    def __init__(self, owner, name, text=None):
        style = wx.FRAME_NO_TASKBAR | wx.BORDER_NONE
        style |= getattr(wx, "FRAME_FLOAT_ON_PARENT", 0)
        style |= getattr(wx, "FRAME_SHAPED", 0)
        super().__init__(owner, title="", style=style)
        _mark_custom_ui_owned(self, f"{CUSTOM_UI_NAME_PREFIX}:{name}")
        self._shape_radius = 10
        try:
            self.SetBackgroundColour(TOOLTIP_BORDER_COLOUR)
            self.SetBackgroundStyle(wx.BG_STYLE_PAINT)
        except Exception:
            pass

        self._panel = RoundedPanel(
            self,
            background=THEME["surface"],
            border=TOOLTIP_BORDER_COLOUR,
            radius=self._shape_radius,
            clear_background=TOOLTIP_BORDER_COLOUR,
        )
        # The console has one message. Other controls share a window whose text changes as the pointer moves.
        self._label = _make_text(self._panel, "" if text is None else text, point_size=8)
        if text is not None:
            self._label.Wrap(_dip(self._panel, CONSOLE_HINT_WIDTH))
        panel_sizer = wx.BoxSizer(wx.VERTICAL)
        panel_sizer.Add(self._label, 0, wx.ALL | wx.EXPAND, _dip(self._panel, 10))
        self._panel.SetSizer(panel_sizer)

        frame_sizer = wx.BoxSizer(wx.VERTICAL)
        frame_sizer.Add(self._panel, 1, wx.EXPAND)
        if text is None:
            self.SetSizer(frame_sizer)
        else:
            self.SetSizerAndFit(frame_sizer)
        self.Bind(wx.EVT_SIZE, self._on_shape_size)
        if text is not None:
            _apply_rounded_window_shape(self, self._shape_radius)

    def _on_shape_size(self, event):
        try:
            event.Skip()
        except Exception:
            pass
        try:
            wx.CallAfter(_apply_rounded_window_shape, self, self._shape_radius)
        except Exception:
            _apply_rounded_window_shape(self, self._shape_radius)

    def _show_hint(self, anchor, *, at_pointer):
        """Keeps the current field focused when the window system supports it."""
        try:
            _apply_rounded_window_shape(self, self._shape_radius)
            self.Move(_hint_position(anchor, self.GetSize(), at_pointer=at_pointer))
            show_without_activating = getattr(self, "ShowWithoutActivating", None)
            if callable(show_without_activating):
                show_without_activating()
            else:
                self.Show(True)
            # A dialog keeps keyboard focus while its help is visible.
            if not at_pointer or not isinstance(self.GetParent(), wx.Dialog):
                self.Raise()
            wx.CallAfter(_apply_rounded_window_shape, self, self._shape_radius)
        except Exception:
            pass

    def dismiss(self):
        try:
            self.Hide()
        except Exception:
            pass


class _PortableAnchoredConsoleHint(_PortableTooltipFrame):
    """Keeps the report explanation beside the console."""

    def __init__(self, owner, text):
        super().__init__(owner, "PortableConsoleHint", text)

    def show_for(self, anchor):
        self._show_hint(anchor, at_pointer=False)


class _PortableCursorControlHint(_PortableTooltipFrame):
    """Shows the current control's help beside the pointer."""

    def __init__(self, owner):
        super().__init__(owner, "PortableControlHint")

    def set_text(self, text):
        """Wraps the current message and fits the window to its new size."""
        try:
            self._label.SetLabel(str(text))
            self._label.Wrap(_dip(self._panel, CONTROL_HINT_WIDTH))
            self._panel.Layout()
            self.GetSizer().Fit(self)
            _apply_rounded_window_shape(self, self._shape_radius)
        except Exception:
            pass

    def show_at_pointer(self, anchor):
        self._show_hint(anchor, at_pointer=True)


if os.name == "nt":
    class _WinPoint(ctypes.Structure):
        _fields_ = [
            ("x", ctypes.c_long),
            ("y", ctypes.c_long),
        ]


    class _WinSize(ctypes.Structure):
        _fields_ = [
            ("cx", ctypes.c_long),
            ("cy", ctypes.c_long),
        ]


    class _WinBlendFunction(ctypes.Structure):
        _fields_ = [
            ("BlendOp", ctypes.c_ubyte),
            ("BlendFlags", ctypes.c_ubyte),
            ("SourceConstantAlpha", ctypes.c_ubyte),
            ("AlphaFormat", ctypes.c_ubyte),
        ]


    class _WinBitmapInfoHeader(ctypes.Structure):
        _fields_ = [
            ("biSize", ctypes.c_uint32),
            ("biWidth", ctypes.c_int32),
            ("biHeight", ctypes.c_int32),
            ("biPlanes", ctypes.c_uint16),
            ("biBitCount", ctypes.c_uint16),
            ("biCompression", ctypes.c_uint32),
            ("biSizeImage", ctypes.c_uint32),
            ("biXPelsPerMeter", ctypes.c_int32),
            ("biYPelsPerMeter", ctypes.c_int32),
            ("biClrUsed", ctypes.c_uint32),
            ("biClrImportant", ctypes.c_uint32),
        ]


    class _WinBitmapInfo(ctypes.Structure):
        _fields_ = [
            ("bmiHeader", _WinBitmapInfoHeader),
            ("bmiColors", ctypes.c_uint32 * 3),
        ]
else:
    _WinPoint = None
    _WinSize = None
    _WinBlendFunction = None
    _WinBitmapInfoHeader = None
    _WinBitmapInfo = None


def _wx_colour_tuple(colour, alpha=255):
    """Returns the red, green, blue and alpha (opacity) values of a wx color."""
    return (
        int(colour.Red()),
        int(colour.Green()),
        int(colour.Blue()),
        int(alpha),
    )


def _load_layered_tooltip_font(pixel_size):
    """Loads a normal Windows UI font for the layered tooltip bitmap."""
    if ImageFont is None:
        return None

    candidates = []
    windows_root = os.environ.get("WINDIR", "").strip()
    if windows_root:
        font_root = Path(windows_root) / "Fonts"
        candidates.extend(
            (
                font_root / "segoeui.ttf",
                font_root / "arial.ttf",
                font_root / "tahoma.ttf",
            )
        )

    for candidate in candidates:
        try:
            if candidate.is_file():
                return ImageFont.truetype(
                    str(candidate),
                    max(8, int(pixel_size)),
                )
        except Exception:
            continue

    try:
        return ImageFont.load_default()
    except Exception:
        return None


def _pil_text_width(draw, text, font):
    """Measures a line of text with Pillow."""
    try:
        return max(
            0,
            int(round(draw.textlength(str(text), font=font))),
        )
    except Exception:
        try:
            box = draw.textbbox((0, 0), str(text), font=font)
            return max(0, int(box[2] - box[0]))
        except Exception:
            return 0


def _wrap_pil_tooltip_text(draw, text, font, max_width):
    """Wraps the help text so each line fits the available width."""
    lines = []
    paragraphs = str(text).replace("\r\n", "\n").split("\n")

    for paragraph in paragraphs:
        words = paragraph.split()
        if not words:
            lines.append("")
            continue

        current = words[0]
        for word in words[1:]:
            candidate = f"{current} {word}"
            if _pil_text_width(draw, candidate, font) <= max_width:
                current = candidate
            else:
                lines.append(current)
                current = word
        lines.append(current)

    return lines or [""]


def _premultiplied_bgra_bytes(image):
    """Prepares the tooltip pixels for Windows.

    Windows expects the colors in blue, green, red order followed by opacity. Each color is
    multiplied by the opacity so partly transparent edges blend into the background.
    """
    rgba = image.convert("RGBA").tobytes()
    output = bytearray(len(rgba))

    for index in range(0, len(rgba), 4):
        red = rgba[index]
        green = rgba[index + 1]
        blue = rgba[index + 2]
        alpha = rgba[index + 3]
        output[index] = (blue * alpha + 127) // 255
        output[index + 1] = (green * alpha + 127) // 255
        output[index + 2] = (red * alpha + 127) // 255
        output[index + 3] = alpha

    return bytes(output)


def _window_style_functions(user32):
    """Selects the Windows functions that read and change a window's appearance."""
    get_style = getattr(user32, "GetWindowLongPtrW", user32.GetWindowLongW)
    set_style = getattr(user32, "SetWindowLongPtrW", user32.SetWindowLongW)
    try:
        # The window handle and style values need to fit the size used by Windows.
        get_style.argtypes = [ctypes.c_void_p, ctypes.c_int]
        get_style.restype = ctypes.c_ssize_t
        set_style.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_ssize_t]
        set_style.restype = ctypes.c_ssize_t
    except Exception:
        pass
    return get_style, set_style


def _refresh_window_frame(user32, hwnd):
    """Applies the new frame style without moving, resizing or focusing the window."""
    SWP_NOSIZE = 0x0001
    SWP_NOMOVE = 0x0002
    SWP_NOZORDER = 0x0004
    SWP_NOACTIVATE = 0x0010
    SWP_FRAMECHANGED = 0x0020
    flags = SWP_NOSIZE | SWP_NOMOVE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED
    user32.SetWindowPos(hwnd, None, 0, 0, 0, 0, flags)


class _WindowsLayeredTooltipFrame(wx.Frame):
    """Draws a Windows tooltip with transparent, smoothly rounded edges.

    UpdateLayeredWindow displays a transparent 32-bit bitmap so the edges
    blend with the Amulet interface underneath.
    """

    _SUPERSAMPLE = 4

    def __init__(self, owner, max_text_width):
        style = wx.FRAME_NO_TASKBAR | wx.BORDER_NONE
        style |= getattr(wx, "FRAME_FLOAT_ON_PARENT", 0)
        super().__init__(owner, title="", size=(1, 1), style=style)
        _mark_custom_ui_owned(
            self,
            f"{CUSTOM_UI_NAME_PREFIX}:LayeredHint",
        )
        self._owner = owner
        self._max_text_width = max(80, int(max_text_width))
        self._text = ""
        self._rendered_image = None
        self._rendered_size = (1, 1)
        self._layered_ready = self._configure_layered_window()
        self._fallback = None
        try:
            self.Hide()
        except Exception:
            pass

    def _configure_layered_window(self):
        """Enables the Windows layered-window styles so the tooltip stays transparent, does not
        take focus and lets clicks pass through it.
        """
        if os.name != "nt":
            return False
        try:
            handle = int(self.GetHandle())
            if not handle:
                return False

            user32 = ctypes.windll.user32
            get_window_long, set_window_long = _window_style_functions(user32)

            GWL_STYLE = -16
            GWL_EXSTYLE = -20

            WS_BORDER = 0x00800000
            WS_DLGFRAME = 0x00400000
            WS_THICKFRAME = 0x00040000
            WS_CAPTION = 0x00C00000

            WS_EX_TRANSPARENT = 0x00000020
            WS_EX_TOOLWINDOW = 0x00000080
            WS_EX_WINDOWEDGE = 0x00000100
            WS_EX_CLIENTEDGE = 0x00000200
            WS_EX_LAYERED = 0x00080000
            WS_EX_NOACTIVATE = 0x08000000

            hwnd = ctypes.c_void_p(handle)
            style = int(get_window_long(hwnd, GWL_STYLE))
            style &= ~(WS_BORDER | WS_DLGFRAME | WS_THICKFRAME | WS_CAPTION)
            set_window_long(hwnd, GWL_STYLE, ctypes.c_ssize_t(style))

            ex_style = int(get_window_long(hwnd, GWL_EXSTYLE))
            ex_style &= ~(WS_EX_WINDOWEDGE | WS_EX_CLIENTEDGE)
            ex_style |= WS_EX_LAYERED | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE | WS_EX_TRANSPARENT
            set_window_long(hwnd, GWL_EXSTYLE, ctypes.c_ssize_t(ex_style))
            _refresh_window_frame(user32, hwnd)
            return True
        except Exception:
            return False

    def _render_text(self, text):
        """Draws the tooltip at a larger size and then shrinks it for smooth transparent edges."""
        if (
            Image is None
            or ImageDraw is None
            or ImageFont is None
        ):
            self._rendered_image = None
            self._rendered_size = (1, 1)
            return False

        try:
            scale = self._SUPERSAMPLE
            padding = max(6, _dip(self, 10))
            radius = max(5, _dip(self, 10))
            border_width = max(
                1,
                _dip(self, TOOLTIP_BORDER_WIDTH),
            )
            font_size = max(9, _dip(self, 11))
            max_text_width = max(
                80,
                _dip(self, self._max_text_width),
            )

            font = _load_layered_tooltip_font(font_size * scale)
            if font is None:
                return False

            measure_image = Image.new(
                "RGBA",
                (max_text_width * scale, 64 * scale),
                (0, 0, 0, 0),
            )
            measure_draw = ImageDraw.Draw(measure_image)
            lines = _wrap_pil_tooltip_text(
                measure_draw,
                text,
                font,
                max_text_width * scale,
            )

            try:
                sample_box = measure_draw.textbbox(
                    (0, 0),
                    "Ag",
                    font=font,
                )
                line_height = max(
                    1,
                    int(sample_box[3] - sample_box[1]),
                )
                baseline_offset = int(sample_box[1])
            except Exception:
                line_height = max(1, font_size * scale)
                baseline_offset = 0

            line_gap = max(1, _dip(self, 2)) * scale
            measured_widths = [
                _pil_text_width(
                    measure_draw,
                    line,
                    font,
                )
                for line in lines
            ]
            text_width = max(measured_widths or [1])
            text_height = (
                line_height * len(lines)
                + line_gap * max(0, len(lines) - 1)
            )

            final_width = max(
                2,
                int(round(text_width / scale))
                + padding * 2,
            )
            final_height = max(
                2,
                int(round(text_height / scale))
                + padding * 2,
            )

            render_width = final_width * scale
            render_height = final_height * scale
            image = Image.new(
                "RGBA",
                (render_width, render_height),
                (0, 0, 0, 0),
            )
            draw = ImageDraw.Draw(image)

            border_rgba = _wx_colour_tuple(
                TOOLTIP_BORDER_COLOUR,
            )
            surface_rgba = _wx_colour_tuple(
                THEME["surface"],
            )
            text_rgba = _wx_colour_tuple(
                THEME["text"],
            )

            outer_radius = radius * scale
            draw.rounded_rectangle(
                (
                    0,
                    0,
                    render_width - 1,
                    render_height - 1,
                ),
                radius=outer_radius,
                fill=border_rgba,
            )

            inset = border_width * scale
            draw.rounded_rectangle(
                (
                    inset,
                    inset,
                    render_width - 1 - inset,
                    render_height - 1 - inset,
                ),
                radius=max(1, outer_radius - inset),
                fill=surface_rgba,
            )

            text_x = padding * scale
            text_y = padding * scale
            for line in lines:
                draw.text(
                    (
                        text_x,
                        text_y - baseline_offset,
                    ),
                    line,
                    font=font,
                    fill=text_rgba,
                )
                text_y += line_height + line_gap

            try:
                resampling = Image.Resampling.LANCZOS
            except Exception:
                resampling = Image.LANCZOS
            image = image.resize(
                (final_width, final_height),
                resampling,
            )

            self._rendered_image = image
            self._rendered_size = (
                final_width,
                final_height,
            )
            try:
                self.SetSize(self._rendered_size)
            except Exception:
                pass
            return True
        except Exception:
            self._rendered_image = None
            self._rendered_size = (1, 1)
            return False

    def _update_layered_window(self, x, y):
        """Sends the current bitmap to Windows with its per-pixel opacity."""
        if (
            not self._layered_ready
            or self._rendered_image is None
            or os.name != "nt"
        ):
            return False

        screen_dc = None
        memory_dc = None
        bitmap = None
        old_bitmap = None

        try:
            width, height = self._rendered_size
            if width <= 0 or height <= 0:
                return False

            handle = int(self.GetHandle())
            if not handle:
                return False

            user32 = ctypes.windll.user32
            gdi32 = ctypes.windll.gdi32

            user32.GetDC.restype = ctypes.c_void_p
            gdi32.CreateCompatibleDC.restype = ctypes.c_void_p
            gdi32.CreateDIBSection.restype = ctypes.c_void_p
            gdi32.SelectObject.restype = ctypes.c_void_p

            screen_dc = user32.GetDC(None)
            if not screen_dc:
                return False

            memory_dc = gdi32.CreateCompatibleDC(
                ctypes.c_void_p(screen_dc)
            )
            if not memory_dc:
                return False

            bitmap_info = _WinBitmapInfo()
            bitmap_info.bmiHeader.biSize = ctypes.sizeof(
                _WinBitmapInfoHeader
            )
            bitmap_info.bmiHeader.biWidth = int(width)
            bitmap_info.bmiHeader.biHeight = -int(height)
            bitmap_info.bmiHeader.biPlanes = 1
            bitmap_info.bmiHeader.biBitCount = 32
            bitmap_info.bmiHeader.biCompression = 0
            bitmap_info.bmiHeader.biSizeImage = (
                int(width) * int(height) * 4
            )

            pixel_pointer = ctypes.c_void_p()
            bitmap = gdi32.CreateDIBSection(
                ctypes.c_void_p(screen_dc),
                ctypes.byref(bitmap_info),
                0,
                ctypes.byref(pixel_pointer),
                None,
                0,
            )
            if not bitmap or not pixel_pointer.value:
                return False

            pixels = _premultiplied_bgra_bytes(
                self._rendered_image
            )
            ctypes.memmove(
                pixel_pointer,
                pixels,
                len(pixels),
            )

            old_bitmap = gdi32.SelectObject(
                ctypes.c_void_p(memory_dc),
                ctypes.c_void_p(bitmap),
            )

            destination = _WinPoint(int(x), int(y))
            source = _WinPoint(0, 0)
            size = _WinSize(int(width), int(height))
            blend = _WinBlendFunction(
                0,
                0,
                255,
                1,
            )

            user32.UpdateLayeredWindow.argtypes = [
                ctypes.c_void_p,
                ctypes.c_void_p,
                ctypes.POINTER(_WinPoint),
                ctypes.POINTER(_WinSize),
                ctypes.c_void_p,
                ctypes.POINTER(_WinPoint),
                ctypes.c_uint32,
                ctypes.POINTER(_WinBlendFunction),
                ctypes.c_uint32,
            ]
            user32.UpdateLayeredWindow.restype = ctypes.c_int

            updated = user32.UpdateLayeredWindow(
                ctypes.c_void_p(handle),
                ctypes.c_void_p(screen_dc),
                ctypes.byref(destination),
                ctypes.byref(size),
                ctypes.c_void_p(memory_dc),
                ctypes.byref(source),
                0,
                ctypes.byref(blend),
                0x00000002,
            )
            if not updated:
                return False

            user32.ShowWindow(
                ctypes.c_void_p(handle),
                4,
            )
            user32.SetWindowPos(
                ctypes.c_void_p(handle),
                None,
                int(x),
                int(y),
                int(width),
                int(height),
                0x0010 | 0x0040,
            )
            return True
        except Exception:
            return False
        finally:
            try:
                if old_bitmap and memory_dc:
                    ctypes.windll.gdi32.SelectObject(
                        ctypes.c_void_p(memory_dc),
                        ctypes.c_void_p(old_bitmap),
                    )
            except Exception:
                pass
            try:
                if bitmap:
                    ctypes.windll.gdi32.DeleteObject(
                        ctypes.c_void_p(bitmap)
                    )
            except Exception:
                pass
            try:
                if memory_dc:
                    ctypes.windll.gdi32.DeleteDC(
                        ctypes.c_void_p(memory_dc)
                    )
            except Exception:
                pass
            try:
                if screen_dc:
                    ctypes.windll.user32.ReleaseDC(
                        None,
                        ctypes.c_void_p(screen_dc),
                    )
            except Exception:
                pass

    def _hide_layered_window(self):
        try:
            handle = int(self.GetHandle())
            if handle and os.name == "nt":
                ctypes.windll.user32.ShowWindow(
                    ctypes.c_void_p(handle),
                    0,
                )
                return
        except Exception:
            pass
        try:
            self.Hide()
        except Exception:
            pass

    def dismiss(self):
        self._hide_layered_window()
        fallback = self._fallback
        if fallback is not None:
            try:
                fallback.dismiss()
            except Exception:
                pass

    def _show_layered_hint(self, anchor, *, at_pointer):
        """Hides the backup window once Windows can display the rounded help bubble directly."""
        try:
            position = _hint_position(anchor, self._rendered_size, at_pointer=at_pointer)
            if self._update_layered_window(*position):
                if self._fallback is not None:
                    self._fallback.dismiss()
                return True
        except Exception:
            pass
        return False


class _WindowsLayeredAnchoredConsoleHint(_WindowsLayeredTooltipFrame):
    """Shows the report explanation beside the console."""

    def __init__(self, owner, text):
        super().__init__(owner, max_text_width=CONSOLE_HINT_WIDTH)
        self._text = str(text)
        self._render_text(self._text)

    def show_for(self, anchor):
        if self._show_layered_hint(anchor, at_pointer=False):
            return
        if self._fallback is None:
            self._fallback = _PortableAnchoredConsoleHint(self._owner, self._text)
        self._fallback.show_for(anchor)


class _WindowsLayeredCursorControlHint(_WindowsLayeredTooltipFrame):
    """Shows help beside the pointer, using the same message in either window."""

    def __init__(self, owner):
        super().__init__(owner, max_text_width=CONTROL_HINT_WIDTH)

    def set_text(self, text):
        self._text = str(text)
        self._render_text(self._text)
        if self._fallback is not None:
            self._fallback.set_text(self._text)

    def show_at_pointer(self, anchor):
        if self._show_layered_hint(anchor, at_pointer=True):
            return
        if self._fallback is None:
            self._fallback = _PortableCursorControlHint(self._owner)
            self._fallback.set_text(self._text)
        self._fallback.show_at_pointer(anchor)


if (
    os.name == "nt"
    and Image is not None
    and ImageDraw is not None
    and ImageFont is not None
):
    AnchoredConsoleHint = _WindowsLayeredAnchoredConsoleHint
    CursorControlHint = _WindowsLayeredCursorControlHint
else:
    AnchoredConsoleHint = _PortableAnchoredConsoleHint
    CursorControlHint = _PortableCursorControlHint

# -------------------------
# FLOATING WINDOW AND HOST
# -------------------------

class AdvancedBlockReplacerWindow(wx.Frame):
    """A single floating window that can be used without blocking Amulet's main frame."""

    def __init__(self, owner, host):
        style = wx.DEFAULT_FRAME_STYLE
        style |= getattr(wx, "FRAME_FLOAT_ON_PARENT", 0)
        super().__init__(
            owner,
            title="Advanced Block Replacer",
            size=_initial_size(owner, FLOATING_DEFAULT_SIZE),
            style=style,
        )
        _mark_custom_ui_owned(self, f"{CUSTOM_UI_NAME_PREFIX}:AdvancedBlockReplacer")
        self._host_ref = weakref.ref(host)
        self.SetBackgroundColour(THEME["window"])
        _style_title_bar(self, THEME["window"], THEME["text"])
        self.SetMinSize(_initial_size(owner, FLOATING_MIN_SIZE))
        self.Bind(wx.EVT_CLOSE, self._on_close)
        self.Bind(wx.EVT_SHOW, self._on_show)

    def _on_close(self, event):
        """Ends block picking when hiding the window for reuse. Amulet can close it during shutdown."""
        host = self._host_ref()
        owner_closing = False
        try:
            owner = self.GetParent()
            owner_closing = bool(owner is not None and owner.IsBeingDeleted())
        except Exception:
            owner_closing = False
        if (
            host is not None
            and not getattr(host, "_destroying", False)
            and not owner_closing
            and event.CanVeto()
        ):
            self.Hide()
            host._discard_pick()
            host._update_launcher_status(False)
            event.Veto()
            return
        event.Skip()

    def _on_show(self, event):
        """Updates the launcher to match whether the floating window is visible."""
        host = self._host_ref()
        if host is not None:
            host._update_launcher_status(bool(event.IsShown()))
        event.Skip()


class AdvancedBlockReplacer(wx.Panel, DefaultOperationUI):
    """Connects the floating rule editor to the current world and selection."""

    SETTINGS_CONFIG_FILENAME = "Advanced Block Replacer.config"
    SETTINGS_CONFIG_FORMAT_VERSION = 1
    SETTINGS_SAVE_DELAY_MS = 500

    # The settings area gets more of the extra height than the report console when the window
    # is enlarged.
    SETTINGS_VIEWPORT_HEIGHT = 280
    SETTINGS_GROW_PROPORTION = 4
    CONSOLE_GROW_PROPORTION = 1
    # The report has room for several lines. On shorter screens it shares the available
    # space with the settings above it.
    CONSOLE_MIN_TEXT_HEIGHT = 150
    CONSOLE_MIN_CARD_HEIGHT = 194
    FLOATING_CONSOLE_VISIBLE_MIN_HEIGHT = 720
    CONSOLE_TOOLTIP_DELAY_MS = 650
    CONTROL_TOOLTIP_DELAY_MS = 550

    # Dark Mode UI recognizes the console's shared name and preserves its black background and
    # green text.
    CONSOLE_SEMANTIC_NAME = "AmuletPluginConsole:AdvancedBlockReplacer"

    def __init__(self, parent, canvas, world, options_path):
        """Creates the launcher in Amulet and the separate window for editing rules."""
        wx.Panel.__init__(self, parent)
        DefaultOperationUI.__init__(self, parent, canvas, world, options_path)

        self._destroying = False
        self._plugin_window = None
        self._window_has_been_shown = False
        self._console_visible = True
        self._scroll_refresh_call = None
        self._window_geometry_events_ready = False
        self._last_normal_window_size = list(_initial_size(parent, FLOATING_DEFAULT_SIZE))
        self._last_manage_dialog_size = list(MANAGE_DIALOG_DEFAULT_SIZE)
        self._picker_window_size = None
        self._operation_running = False
        self._operation_ui_generation = 0
        self._operation_button_restore_call = None
        self.rules = [_new_rule()]
        self.active = 0
        self._pending_pick = None
        self._console_help_window = None
        self._console_help_call = None
        self._console_help_hovered = False
        self._control_help_window = None
        self._control_help_call = None
        self._control_help_anchor_ref = None
        self._control_help_text = ""

        # Settings are saved in one local JSON file. A short delay combines rapid rule
        # changes into fewer writes. Malformed settings are kept until the user repairs,
        # resets, replaces or deletes the file.
        self._settings_config_save_call = None
        self._settings_config_applying = False
        self._settings_config_load_error = ""
        self._settings_config_write_error = ""
        self._settings_defaults = {}

        # The report remains owned by the operation host. Closing the floating
        # window only hides it, so worker callbacks can safely keep updating the
        # status and console while the operation continues.
        self._report_lines = []
        self._last_report_text = ""

        self._build_launcher_ui()
        self._build_floating_ui()
        self._initialize_settings_persistence()
        self._bind_floating_window_geometry_events()

        self.Bind(wx.EVT_WINDOW_DESTROY, self._on_host_destroy)
        wx.CallAfter(self._show_plugin_window)

    def _build_launcher_ui(self):
        """Builds the small panel in Amulet's Operations tab that opens the plugin window."""
        outer = wx.BoxSizer(wx.VERTICAL)
        self.SetSizer(outer)
        margin = _dip(self, 6)

        title = wx.StaticText(self, label="Advanced\nBlock Replacer")
        try:
            font = title.GetFont()
            font.SetPointSize(max(font.GetPointSize(), 11))
            font.SetWeight(wx.FONTWEIGHT_BOLD)
            title.SetFont(font)
        except Exception:
            pass
        outer.Add(
            title,
            0,
            wx.LEFT | wx.RIGHT | wx.TOP | wx.EXPAND,
            margin,
        )

        description = wx.StaticText(
            self,
            label="Floating interface.",
        )
        outer.Add(
            description,
            0,
            wx.LEFT | wx.RIGHT | wx.TOP | wx.EXPAND,
            margin,
        )

        self.open_window_button = ModernButton(
            self,
            "Open Window",
            primary=True,
            compact=True,
        )
        self.open_window_button.Bind(wx.EVT_BUTTON, self._show_plugin_window)
        self._set_control_tooltip(
            self.open_window_button,
            "Opens the Advanced Block Replacer window or brings it to the front.",
        )
        outer.Add(
            self.open_window_button,
            0,
            wx.LEFT | wx.RIGHT | wx.TOP | wx.EXPAND,
            margin,
        )

        self.launcher_status = wx.StaticText(
            self,
            label="Opens automatically.",
        )
        outer.Add(
            self.launcher_status,
            0,
            wx.ALL | wx.EXPAND,
            margin,
        )
        # Keeps the launcher at its intended display-scaled size or larger when its controls need more room.
        minimum = outer.GetMinSize()
        size = (max(_dip(self, 150), minimum.width), max(_dip(self, 130), minimum.height))
        self.SetMinSize(size)
        self.SetSize(size)
        self.Layout()

    def _create_card(self, parent, title, subtitle=None):
        """Creates a rounded settings panel and returns it with the layout that arranges its controls."""
        card = RoundedPanel(parent)
        sizer = wx.BoxSizer(wx.VERTICAL)
        card.SetSizer(sizer)
        heading = _make_text(card, title.upper(), point_size=9, bold=True)
        sizer.Add(heading, 0, wx.LEFT | wx.RIGHT | wx.TOP | wx.EXPAND, _dip(card, UI_CARD_PADDING))
        if subtitle:
            subtitle_control = _make_wrapped_text(
                card,
                subtitle,
                point_size=8,
                muted=True,
            )
            sizer.Add(subtitle_control, 0, wx.LEFT | wx.RIGHT | wx.TOP | wx.EXPAND, _dip(card, UI_CARD_PADDING))
        sizer.AddSpacer(_dip(card, 6))
        return card, sizer

    def _sync_main_content_width(self):
        """Centers the settings column and limits its width.

        The column fills a narrow window. In a wider window, equal margins keep the controls
        centered.
        """
        root = getattr(self, "_main_content_root", None)
        panel = getattr(self, "_main_content_panel", None)
        item = getattr(self, "_main_content_sizer_item", None)
        if root is None or panel is None or item is None:
            return

        try:
            available_width = int(root.GetClientSize().width)
        except Exception:
            return
        if available_width <= 0:
            return

        target_width = min(
            available_width,
            _dip(root, UI_MAIN_CONTENT_MAX_WIDTH),
        )
        if target_width == getattr(self, "_main_content_width", None):
            return

        self._main_content_width = target_width
        try:
            panel.SetMinSize((target_width, -1))
        except Exception:
            pass
        try:
            item.SetMinSize((target_width, -1))
        except Exception:
            pass
        try:
            panel.InvalidateBestSize()
        except Exception:
            pass
        try:
            root.Layout()
        except Exception:
            pass

    def _on_main_content_root_size(self, event):
        """Adjusts the width of the settings column when the window changes size."""
        self._sync_main_content_width()
        event.Skip()

    def _build_floating_ui(self):
        """Builds the floating Advanced Block Replacer interface without blocking Amulet's main window."""
        owner = wx.GetTopLevelParent(self) or self
        self._plugin_window = AdvancedBlockReplacerWindow(owner, self)

        root = wx.Panel(
            self._plugin_window,
            style=wx.BORDER_NONE | wx.FULL_REPAINT_ON_RESIZE | wx.CLIP_CHILDREN,
        )
        _mark_custom_ui_owned(root, f"{CUSTOM_UI_NAME_PREFIX}:AdvancedBlockReplacerRoot")
        root.SetBackgroundColour(THEME["window"])
        root_sizer = wx.BoxSizer(wx.HORIZONTAL)
        root.SetSizer(root_sizer)

        # Keeps the complete interface centered inside a comfortable width while
        # allowing the outer frame to remain freely resizable.
        self._main_content_root = root
        self._main_content_panel = wx.Panel(
            root,
            style=wx.BORDER_NONE | wx.FULL_REPAINT_ON_RESIZE | wx.CLIP_CHILDREN,
        )
        _mark_custom_ui_owned(
            self._main_content_panel,
            f"{CUSTOM_UI_NAME_PREFIX}:AdvancedBlockReplacerMainContent",
        )
        self._main_content_panel.SetBackgroundColour(
            THEME["window"]
        )
        main_content_sizer = wx.BoxSizer(wx.VERTICAL)
        self._main_content_panel.SetSizer(main_content_sizer)

        root_sizer.AddStretchSpacer(1)
        self._main_content_sizer_item = root_sizer.Add(
            self._main_content_panel,
            0,
            wx.EXPAND,
        )
        root_sizer.AddStretchSpacer(1)

        initial_content_width = _dip(
            root,
            min(FLOATING_DEFAULT_SIZE[0], UI_MAIN_CONTENT_MAX_WIDTH),
        )
        self._main_content_width = initial_content_width
        self._main_content_panel.SetMinSize((initial_content_width, -1))
        self._main_content_sizer_item.SetMinSize((initial_content_width, -1))
        root.Bind(wx.EVT_SIZE, self._on_main_content_root_size)

        # Header
        header = wx.Panel(
            self._main_content_panel,
            style=wx.BORDER_NONE | wx.FULL_REPAINT_ON_RESIZE | wx.CLIP_CHILDREN,
        )
        _mark_custom_ui_owned(header)
        header.SetBackgroundColour(THEME["window"])
        header_sizer = wx.BoxSizer(wx.VERTICAL)
        header.SetSizer(header_sizer)
        title = _make_text(header, "ADVANCED BLOCK REPLACER", point_size=16, bold=True)
        subtitle = _make_wrapped_text(
            header,
            "Replacement can remove stored items, sign text and water layers.",
            point_size=9,
            muted=True,
        )
        header_sizer.Add(title, 0, wx.LEFT | wx.RIGHT | wx.TOP | wx.EXPAND, _dip(root, 9))
        header_sizer.Add(subtitle, 0, wx.LEFT | wx.RIGHT | wx.TOP | wx.BOTTOM | wx.EXPAND, _dip(root, 9))
        main_content_sizer.Add(header, 0, wx.EXPAND)

        # Scrollable settings area
        settings_host = wx.Panel(
            self._main_content_panel,
            style=wx.BORDER_NONE | wx.CLIP_CHILDREN,
        )
        _mark_custom_ui_owned(settings_host)
        settings_host.SetBackgroundColour(THEME["window"])
        settings_row = wx.BoxSizer(wx.HORIZONTAL)
        settings_host.SetSizer(settings_row)

        self.scroll = ModernScrollViewport(
            settings_host,
            background=THEME["window"],
        )
        _mark_custom_ui_owned(self.scroll, f"{CUSTOM_UI_NAME_PREFIX}:AdvancedBlockReplacerSettings")
        # On shorter displays the two scrolling areas share the available height.
        # The status line and action buttons stay in view.
        shortage = max(0, _dip(root, self.FLOATING_CONSOLE_VISIBLE_MIN_HEIGHT) - _work_area(owner).height)
        console_reduction = min(_dip(root, 104), shortage // 2)
        settings_height = _dip(root, self.SETTINGS_VIEWPORT_HEIGHT) - shortage + console_reduction
        self.scroll.SetMinSize((-1, max(_dip(root, 64), settings_height)))
        self.settings_content_panel = self.scroll.GetContentWindow()
        content = wx.BoxSizer(wx.VERTICAL)
        self.scroll.SetContentSizer(content)
        content.AddSpacer(_dip(self.scroll, 2))

        self._build_rules(content)
        # Plugin files card
        files_card, files_sizer = self._create_card(
            self.settings_content_panel,
            "Plugin Files",
            "Save, import, export, repair, reset, or delete Advanced Block Replacer.config.",
        )
        self.manage_settings_button = ModernButton(files_card, "Manage Plugin Files...", primary=False)
        self._set_control_tooltip(
            self.manage_settings_button,
            "Opens tools to save, back up, import, repair, reset or delete settings and rules. "
            "You can also open the settings or plugin folder.",
        )
        self.manage_settings_button.Bind(wx.EVT_BUTTON, self._manage_settings)
        files_sizer.Add(self.manage_settings_button, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, _dip(root, UI_CARD_PADDING))
        content.Add(files_card, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, _dip(root, UI_CARD_MARGIN))
        content.AddSpacer(_dip(self.scroll, 2))
        settings_row.Add(self.scroll, 1, wx.EXPAND)
        self.settings_scrollbar = ModernScrollBar(
            settings_host,
            self.scroll,
            on_scrolled=self._on_settings_scroll,
        )
        settings_row.Add(
            self.settings_scrollbar,
            0,
            wx.EXPAND | wx.LEFT | wx.RIGHT,
            _dip(settings_host, 3),
        )
        main_content_sizer.Add(
            settings_host,
            self.SETTINGS_GROW_PROPORTION,
            wx.EXPAND,
        )

        # Status and action area
        footer = wx.Panel(
            self._main_content_panel,
            style=wx.BORDER_NONE | wx.FULL_REPAINT_ON_RESIZE | wx.CLIP_CHILDREN,
        )
        _mark_custom_ui_owned(footer)
        footer.SetBackgroundColour(THEME["window"])
        footer_sizer = wx.BoxSizer(wx.VERTICAL)
        footer.SetSizer(footer_sizer)

        status_card = RoundedPanel(footer, background=THEME["surface_alt"])
        status_sizer = wx.BoxSizer(wx.HORIZONTAL)
        status_card.SetSizer(status_sizer)
        status_caption = _make_text(status_card, "STATUS", point_size=8, bold=True, muted=True)
        self.status = _make_text(status_card, "Idle", point_size=9)
        self._set_control_tooltip(
            self.status,
            "Shows the current status and the most recent result.",
        )
        status_sizer.Add(status_caption, 0, wx.ALL | wx.ALIGN_CENTER_VERTICAL, _dip(root, 12))
        status_sizer.Add(self.status, 1, wx.TOP | wx.RIGHT | wx.BOTTOM | wx.ALIGN_CENTER_VERTICAL, _dip(root, 12))
        footer_sizer.Add(status_card, 0, wx.LEFT | wx.RIGHT | wx.TOP | wx.EXPAND, _dip(root, UI_FOOTER_MARGIN))

        action_row = wx.BoxSizer(wx.HORIZONTAL)
        self.replace_button = ModernButton(footer, "Replace", primary=True)
        self.replace_button.ProtectFromExternalDisable(True)
        self._set_control_tooltip(
            self.replace_button,
            "Applies all enabled rules to the current selection.",
        )
        self.replace_button.Bind(wx.EVT_BUTTON, self._run_operation)
        action_row.Add(self.replace_button, 1, wx.RIGHT | wx.EXPAND, _dip(root, 8))
        self.save_report_button = ModernButton(footer, "Save Report", primary=False)
        self.save_report_button.ProtectFromExternalDisable(True)
        self.save_report_button.Bind(wx.EVT_BUTTON, self._save_last_report)
        self.save_report_button.SetAvailable(False)
        self._set_control_tooltip(
            self.save_report_button,
            "Saves the latest report as a text file.",
        )
        action_row.Add(self.save_report_button, 1, wx.RIGHT | wx.EXPAND, _dip(root, 8))
        self.console_toggle_button = ModernButton(footer, "Hide Console", compact=True)
        self._set_control_tooltip(self.console_toggle_button, "Shows or hides the report without clearing it.")
        self.console_toggle_button.Bind(wx.EVT_BUTTON, self._toggle_console)
        action_row.Add(self.console_toggle_button, 1, wx.EXPAND)
        footer_sizer.Add(action_row, 0, wx.ALL | wx.EXPAND, _dip(root, UI_FOOTER_MARGIN))
        main_content_sizer.Add(footer, 0, wx.EXPAND)

        # Report console
        self.console_card = RoundedPanel(
            self._main_content_panel,
            background=THEME["console_bg"],
            border=THEME["border"],
        )
        console_sizer = wx.BoxSizer(wx.VERTICAL)
        self.console_card.SetSizer(console_sizer)
        console_title = _make_text(self.console_card, "REPORT CONSOLE", point_size=8, bold=True, muted=True)
        console_sizer.Add(console_title, 0, wx.LEFT | wx.RIGHT | wx.TOP | wx.EXPAND, _dip(root, 12))
        font = wx.Font(9, wx.FONTFAMILY_TELETYPE, wx.FONTSTYLE_NORMAL, wx.FONTWEIGHT_NORMAL)
        if stc is not None:
            console = _ReportView(self.console_card, font)
            self.text = console.text
            self._write_console = console.write
        else:
            # Some copies of Amulet include only the basic text box.
            console = self.text = wx.TextCtrl(
                self.console_card, style=wx.TE_MULTILINE | wx.TE_READONLY | wx.HSCROLL | wx.BORDER_NONE
            )
            self.text.SetFont(font)
            self.text.SetForegroundColour(THEME["console_text"])
            self.text.SetBackgroundColour(THEME["console_bg"])
            wx.CallAfter(_try_apply_dark_native_theme, self.text)

            def write_line(line):
                if line:
                    console.AppendText(line)
                else:
                    console.SetValue("")

            self._write_console = write_line
        _mark_custom_ui_owned(self.text, self.CONSOLE_SEMANTIC_NAME)
        console.SetMinSize((_dip(root, 340), _dip(root, self.CONSOLE_MIN_TEXT_HEIGHT) - console_reduction))
        self.console_card.SetMinSize((-1, _dip(root, self.CONSOLE_MIN_CARD_HEIGHT) - console_reduction))
        self._console_help_text = (
            "Shows how many blocks each rule changed, how many were already identical and how long "
            "the operation took. Select text in the console to copy it."
        )
        for target in (console_title, self.console_card, console, *console.GetChildren()):
            target.Bind(wx.EVT_ENTER_WINDOW, self._on_console_help_enter)
            target.Bind(wx.EVT_LEAVE_WINDOW, self._on_console_help_leave)
        self.text.Bind(wx.EVT_LEFT_DOWN, self._on_console_text_interaction)
        self.text.Bind(wx.EVT_SET_FOCUS, self._on_console_text_interaction)
        console_sizer.Add(console, 1, wx.ALL | wx.EXPAND, _dip(root, 12))
        main_content_sizer.Add(
            self.console_card,
            self.CONSOLE_GROW_PROPORTION,
            wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND,
            _dip(root, UI_FOOTER_MARGIN),
        )
        self._update_floating_minimum_size(resize_if_needed=True)

        frame_sizer = wx.BoxSizer(wx.VERTICAL)
        frame_sizer.Add(root, 1, wx.EXPAND)
        self._plugin_window.SetSizer(frame_sizer)
        self._plugin_window.Layout()
        self._sync_main_content_width()
        self._sync_settings_viewport()

        # The frame is still hidden here. Repaints are scheduled after wx creates and shows
        # its child windows so the first visible frame has the correct appearance.
        try:
            wx.CallAfter(self._refresh_scrolled_custom_controls)
            wx.CallLater(90, self._refresh_scrolled_custom_controls)
        except Exception:
            pass

    def _show_plugin_window(self, _event=None):
        """Opens the plugin window or brings it to the front if it is already open."""
        window = self._plugin_window
        if window is None:
            return
        try:
            if window.IsIconized():
                window.Iconize(False)
            if not self._window_has_been_shown:
                self._position_plugin_window_at_amulet_edge()
                self._window_has_been_shown = True
            if not window.IsShown():
                window.Show(True)
            window.Raise()
            window.SetFocus()
            self._update_launcher_status(True)
            try:
                window.Layout()
                window.Refresh(False)
                window.Update()
            except Exception:
                pass
            try:
                wx.CallAfter(self._refresh_scrolled_custom_controls)
                wx.CallLater(75, self._refresh_scrolled_custom_controls)
            except Exception:
                pass
        except Exception:
            pass

    def _position_plugin_window_at_amulet_edge(self):
        """Centers the window on Amulet's left edge when there is enough room.
        Near a screen edge, the window moves inward to stay in view.
        """
        window = self._plugin_window
        if window is None:
            return

        try:
            owner = window.GetParent()
        except Exception:
            owner = None
        if owner is None:
            try:
                owner = wx.GetTopLevelParent(self) or self
            except Exception:
                owner = self

        try:
            owner_rect = owner.GetScreenRect()
            window_size = window.GetSize()

            # The plugin is centered over Amulet's left border when the monitor has room,
            # leaving half of the window on each side of that border.
            desired_x = int(owner_rect.x - (window_size.width / 2))
            desired_y = int(
                owner_rect.y
                + (owner_rect.height - window_size.height) / 2
            )
        except Exception:
            try:
                window.CentreOnParent()
            except Exception:
                window.CentreOnScreen()
            return

        try:
            display_index = wx.Display.GetFromWindow(owner)
            if display_index == wx.NOT_FOUND:
                owner_center = wx.Point(
                    int(owner_rect.x + owner_rect.width / 2),
                    int(owner_rect.y + owner_rect.height / 2),
                )
                display_index = wx.Display.GetFromPoint(owner_center)
            if display_index == wx.NOT_FOUND:
                display_index = 0

            work_area = wx.Display(display_index).GetClientArea()
            size = window.GetSize()
            max_x = work_area.x + max(0, work_area.width - size.width)
            max_y = work_area.y + max(0, work_area.height - size.height)
            desired_x = max(work_area.x, min(int(desired_x), max_x))
            desired_y = max(work_area.y, min(int(desired_y), max_y))
        except Exception:
            pass

        try:
            window.SetPosition((int(desired_x), int(desired_y)))
        except Exception:
            pass

    def _on_settings_scroll(self):
        """Schedules one complete redraw after the last scroll movement."""
        if self._destroying:
            return
        pending = self._scroll_refresh_call
        if pending is not None:
            try:
                pending.Stop()
            except Exception:
                pass
        try:
            self._scroll_refresh_call = wx.CallLater(45, self._finish_settings_scroll_refresh)
        except Exception:
            self._scroll_refresh_call = None
            self._refresh_scrolled_custom_controls()

    def _finish_settings_scroll_refresh(self):
        self._scroll_refresh_call = None
        if not self._destroying:
            self._refresh_scrolled_custom_controls()

    def _refresh_scrolled_custom_controls(self):
        """Redraws the visible settings controls after scrolling or a layout change."""
        if self._destroying:
            return
        scroll = getattr(self, "scroll", None)
        if scroll is None:
            return

        try:
            scroll.Refresh(True)
        except Exception:
            pass

        pending = [scroll]
        seen = set()
        while pending:
            parent = pending.pop()
            marker = id(parent)
            if marker in seen:
                continue
            seen.add(marker)
            try:
                children = list(parent.GetChildren())
            except Exception:
                children = []
            for child in children:
                pending.append(child)
                try:
                    if child.IsShownOnScreen():
                        child.Refresh(True)
                except Exception:
                    try:
                        child.Refresh(True)
                    except Exception:
                        pass

        try:
            scroll.Update()
        except Exception:
            pass

    def _bind_floating_window_geometry_events(self):
        """Connects window size changes to the layout and settings updates."""
        window = self._plugin_window
        if window is None:
            return
        try:
            window.Bind(wx.EVT_SIZE, self._on_plugin_window_size)
            self._window_geometry_events_ready = True
        except Exception:
            self._window_geometry_events_ready = False

    def _on_plugin_window_size(self, event):
        """Updates the layout and schedules a save when the window is resized normally."""
        try:
            event.Skip()
        except Exception:
            pass

        window = self._plugin_window
        if window is None:
            return
        try:
            window.Refresh(False)
            wx.CallAfter(self._refresh_floating_layout)
        except Exception:
            pass

        if not self._window_geometry_events_ready or self._settings_config_applying:
            return
        try:
            if window.IsIconized() or window.IsMaximized():
                return
            size = window.GetSize()
            minimum_width, minimum_height = self._current_floating_minimum_size()
            self._last_normal_window_size = [
                max(minimum_width, int(size.width)),
                max(minimum_height, int(size.height)),
            ]
        except Exception:
            pass
        self._schedule_settings_config_save()

    def _current_window_size_config(self):
        """Returns the last normal window size so saving while minimized or maximized keeps it."""
        window = self._plugin_window
        if window is None:
            return list(self._last_normal_window_size)
        try:
            if window.IsIconized() or window.IsMaximized():
                return list(self._last_normal_window_size)
            size = window.GetSize()
            minimum_width, minimum_height = self._current_floating_minimum_size()
            width = max(minimum_width, int(size.width))
            height = max(minimum_height, int(size.height))
            self._last_normal_window_size = [width, height]
            return [width, height]
        except Exception:
            return list(self._last_normal_window_size)

    def _apply_saved_window_size(self, data):
        """Restores the saved window size within the limits of the layout and screen."""
        window = self._plugin_window
        if window is None or not isinstance(data, dict):
            return
        ui_data = data.get("ui")
        if not isinstance(ui_data, dict):
            return
        saved_size = ui_data.get("window_size")
        if (
            not isinstance(saved_size, (list, tuple))
            or len(saved_size) != 2
            or any(isinstance(value, bool) or not isinstance(value, int) for value in saved_size)
        ):
            return

        minimum_width, minimum_height = self._current_floating_minimum_size()
        width = max(minimum_width, int(saved_size[0]))
        height = max(minimum_height, int(saved_size[1]))
        try:
            work_area = _work_area(self.open_window_button)
            width = min(width, max(minimum_width, work_area.width))
            height = min(height, max(minimum_height, work_area.height))
        except Exception:
            pass
        self._last_normal_window_size = [width, height]
        try:
            window.SetSize((width, height))
            window.Layout()
        except Exception:
            pass

    def _current_manage_dialog_size_config(self):
        """Returns a copy of the last normal size of Manage Plugin Files for the settings file."""
        try:
            width = max(
                MANAGE_DIALOG_MIN_SIZE[0],
                int(self._last_manage_dialog_size[0]),
            )
            height = max(
                MANAGE_DIALOG_MIN_SIZE[1],
                int(self._last_manage_dialog_size[1]),
            )
            self._last_manage_dialog_size = [width, height]
        except Exception:
            self._last_manage_dialog_size = list(MANAGE_DIALOG_DEFAULT_SIZE)
        return list(self._last_manage_dialog_size)

    def _remember_manage_dialog_size(self, dialog, save_size=True):
        """Remembers the last normal size of Manage Plugin Files for the next time it opens."""
        if dialog is None or self._settings_config_applying:
            return
        try:
            if dialog.IsIconized() or dialog.IsMaximized():
                return
        except Exception:
            pass
        try:
            size = dialog.GetSize()
            self._last_manage_dialog_size = [
                max(MANAGE_DIALOG_MIN_SIZE[0], int(size.width)),
                max(MANAGE_DIALOG_MIN_SIZE[1], int(size.height)),
            ]
        except Exception:
            return
        if save_size:
            self._schedule_settings_config_save()

    def _apply_saved_manage_dialog_size(self, data):
        """Restores a validated Manage Plugin Files size for its next opening."""
        if not isinstance(data, dict):
            return
        ui_data = data.get("ui")
        if not isinstance(ui_data, dict):
            return
        saved_size = ui_data.get("manage_window_size")
        if (
            not isinstance(saved_size, (list, tuple))
            or len(saved_size) != 2
            or any(
                isinstance(value, bool) or not isinstance(value, int)
                for value in saved_size
            )
        ):
            return
        self._last_manage_dialog_size = [
            max(MANAGE_DIALOG_MIN_SIZE[0], int(saved_size[0])),
            max(MANAGE_DIALOG_MIN_SIZE[1], int(saved_size[1])),
        ]

    def _update_launcher_status(self, is_open):
        """Updates the launcher to show whether the plugin window is open."""
        try:
            if is_open:
                self.launcher_status.SetLabel("Status: Open")
                self.open_window_button.SetLabel("Focus Window")
            else:
                self.launcher_status.SetLabel("Status: Closed")
                self.open_window_button.SetLabel("Open Window")
            self.Layout()
        except Exception:
            pass

    def _begin_operation_ui(self):
        """Marks the window as busy and returns a number that identifies this operation."""
        self._console_help_hovered = False
        self._hide_control_help()
        self._hide_console_help()
        self._operation_ui_generation += 1
        generation = self._operation_ui_generation
        self._operation_running = True

        pending = self._operation_button_restore_call
        self._operation_button_restore_call = None
        if pending is not None:
            try:
                pending.Stop()
            except Exception:
                pass

        try:
            # The native wx control stays enabled. The busy state blocks clicks and draws the
            # inactive palette without relying on Amulet to re-enable the button afterward.
            self.replace_button.SetAvailable(True)
            self.replace_button.SetLabel("Processing...")
            self.replace_button.SetBusy(True)
            self.replace_button.Refresh(False)
        except Exception:
            pass
        return generation

    def _restore_operation_buttons(self, generation):
        """Restores buttons only if this operation is still current and has finished."""
        if self._destroying or generation != self._operation_ui_generation:
            return
        if self._operation_running:
            return

        try:
            self.replace_button.SetAvailable(True)
            self.replace_button.SetBusy(False)
            self.replace_button.SetLabel("Replace")
            self.replace_button.Refresh(False)
            self.replace_button.Update()
        except Exception:
            pass

        try:
            self.save_report_button.SetAvailable(bool(self._last_report_text))
            self.save_report_button.Refresh(False)
        except Exception:
            pass

    def _finish_operation_ui(self, status_label, generation):
        """Shows the result and restores the controls for the matching operation."""
        if self._destroying or generation != self._operation_ui_generation:
            return

        self._operation_running = False
        try:
            self.status.SetLabel(status_label)
        except Exception:
            pass

        self._restore_operation_buttons(generation)

        # Amulet may change the operation button more than once as processing ends. A few
        # delayed checks restore the custom button state after those changes.
        self._schedule_operation_button_restore(generation, 0)

    def _schedule_operation_button_restore(self, generation, attempt):
        """Schedules a few short checks so the buttons are ready again after Amulet finishes an
        operation.
        """
        delays = (80, 180, 320, 520, 800)
        if (
            self._destroying
            or generation != self._operation_ui_generation
            or self._operation_running
            or attempt >= len(delays)
        ):
            return
        try:
            self._operation_button_restore_call = wx.CallLater(
                delays[attempt],
                self._settle_operation_buttons,
                generation,
                attempt,
            )
        except Exception:
            self._operation_button_restore_call = None

    def _settle_operation_buttons(self, generation, attempt):
        """Restores the buttons when the plugin is open and no operation is running."""
        self._operation_button_restore_call = None
        if (
            self._destroying
            or generation != self._operation_ui_generation
            or self._operation_running
        ):
            return
        self._restore_operation_buttons(generation)
        self._schedule_operation_button_restore(generation, attempt + 1)

    def _current_floating_minimum_size(self):
        """Returns the minimum window size for the current console visibility."""
        minimum_height = (
            self.FLOATING_CONSOLE_VISIBLE_MIN_HEIGHT
            if self._console_visible
            else FLOATING_MIN_SIZE[1]
        )
        return FLOATING_MIN_SIZE[0], minimum_height

    def _update_floating_minimum_size(self, resize_if_needed=False):
        """Adjusts the minimum window size to leave room for the console when it is visible."""
        window = self._plugin_window
        if window is None:
            return
        minimum_width, minimum_height = self._current_floating_minimum_size()
        try:
            minimum_width, minimum_height = _initial_size(window.GetParent(), (minimum_width, minimum_height))
            window.SetMinSize((minimum_width, minimum_height))
        except Exception:
            return
        if not resize_if_needed:
            return
        try:
            if window.IsIconized() or window.IsMaximized():
                return
            size = window.GetSize()
            width = max(int(size.width), minimum_width)
            height = max(int(size.height), minimum_height)
            if width != size.width or height != size.height:
                window.SetSize((width, height))
        except Exception:
            pass

    def _tooltip_targets(self, window):
        """Returns one control and its current child windows without duplicates."""
        result = []
        stack = [window]
        seen = set()
        while stack:
            current = stack.pop()
            if current is None or id(current) in seen:
                continue
            seen.add(id(current))
            result.append(current)
            try:
                stack.extend(list(current.GetChildren()))
            except Exception:
                pass
        return result

    def _set_control_tooltip(self, window, text):
        """Shows help when the pointer rests on a control or one of its parts."""
        if window is None or not str(text).strip():
            return
        tooltip_text = str(text)
        root_ref = weakref.ref(window)

        # Every part of this control shares the same help, even when the pointer moves between its parts.
        def on_enter(event):
            self._on_control_help_enter(event, root_ref, tooltip_text)

        def on_leave(event):
            self._on_control_help_leave(event, root_ref)

        def on_interaction(event):
            self._hide_control_help()
            try:
                event.Skip()
            except Exception:
                pass

        for target in self._tooltip_targets(window):
            try:
                unset_tooltip = getattr(target, "UnsetToolTip", None)
                if callable(unset_tooltip):
                    unset_tooltip()
                else:
                    target.SetToolTip(None)
            except Exception:
                pass
            try:
                target.Bind(wx.EVT_ENTER_WINDOW, on_enter)
                target.Bind(wx.EVT_LEAVE_WINDOW, on_leave)
                target.Bind(wx.EVT_LEFT_DOWN, on_interaction)
                target.Bind(wx.EVT_RIGHT_DOWN, on_interaction)
                target.Bind(wx.EVT_MIDDLE_DOWN, on_interaction)
                target.Bind(wx.EVT_SET_FOCUS, on_interaction)
            except Exception:
                pass

    def _help_blocked(self):
        """Checks whether the plugin is running an operation, closing or temporarily hiding help."""
        return (
            getattr(self, "_tooltips_suspended", False)
            or getattr(self, "_operation_running", False)
            or getattr(self, "_destroying", False)
        )

    def _control_help_anchor(self):
        """Returns the control whose help is pending or visible, if the control still exists."""
        try:
            return self._control_help_anchor_ref() if self._control_help_anchor_ref is not None else None
        except Exception:
            return None

    def _cancel_control_help(self):
        """Cancels a tooltip that has been scheduled but has not appeared yet."""
        pending = self._control_help_call
        self._control_help_call = None
        if pending is not None:
            try:
                pending.Stop()
            except Exception:
                pass

    def _hide_control_help(self, clear_anchor=True):
        """Hides the current tooltip and cancels any delayed tooltip updates."""
        self._cancel_control_help()
        window = self._control_help_window
        if window is not None:
            try:
                window.dismiss()
            except Exception:
                pass
        if clear_anchor:
            self._control_help_anchor_ref = None
            self._control_help_text = ""

    def _on_control_help_enter(self, event, anchor_ref, text):
        """Schedules one reliable tooltip for a control and its child windows."""
        try:
            event.Skip()
        except Exception:
            pass

        if self._help_blocked():
            self._hide_control_help()
            return

        try:
            anchor = anchor_ref()
        except Exception:
            anchor = None
        if anchor is None:
            return

        current_anchor = self._control_help_anchor()

        same_tip = (
            current_anchor is anchor
            and self._control_help_text == str(text)
        )
        if same_tip:
            try:
                if self._control_help_call is not None or (
                    self._control_help_window is not None
                    and self._control_help_window.IsShown()
                ):
                    return
            except Exception:
                pass

        self._hide_control_help()
        self._control_help_anchor_ref = anchor_ref
        self._control_help_text = str(text)
        try:
            self._control_help_call = wx.CallLater(
                self.CONTROL_TOOLTIP_DELAY_MS,
                self._show_control_help,
            )
        except Exception:
            self._control_help_call = None

    def _on_control_help_leave(self, event, anchor_ref):
        """Hides the tooltip only after the pointer leaves the control and all its children."""
        try:
            event.Skip()
        except Exception:
            pass

        # Moving the pointer between parts of a custom control can trigger both leave and
        # enter events. The tooltip checks the pointer after wx updates it so moving within
        # the control does not cancel the help bubble.
        try:
            wx.CallAfter(
                self._hide_control_help_if_pointer_left,
                anchor_ref,
            )
        except Exception:
            self._hide_control_help_if_pointer_left(anchor_ref)

    def _hide_control_help_if_pointer_left(self, anchor_ref):
        """Hides the tooltip when the pointer is no longer over the control that opened it."""
        current_anchor = self._control_help_anchor()
        try:
            leaving_anchor = anchor_ref()
        except Exception:
            leaving_anchor = None

        if current_anchor is not leaving_anchor:
            return

        try:
            if (
                leaving_anchor is not None
                and leaving_anchor.IsShownOnScreen()
                and leaving_anchor.GetScreenRect().Contains(
                    wx.GetMousePosition()
                )
            ):
                return
        except Exception:
            pass

        self._hide_control_help()

    def _show_control_help(self):
        """Shows the delayed tooltip only if the pointer is still over the control or one of its parts."""
        self._control_help_call = None
        if self._help_blocked():
            self._hide_control_help()
            return

        anchor = self._control_help_anchor()
        if anchor is None or not self._control_help_text:
            return

        try:
            if not anchor.IsShownOnScreen():
                return
            if not anchor.GetScreenRect().Contains(wx.GetMousePosition()):
                return
            if wx.GetMouseState().LeftIsDown():
                # If a click overlaps the delayed tooltip update, the tooltip briefly tries
                # again while the pointer remains over the same control.
                self._control_help_call = wx.CallLater(
                    120,
                    self._show_control_help,
                )
                return
        except Exception:
            return

        try:
            # A dialog can cover the main window. Its help belongs above that dialog.
            owner = wx.GetTopLevelParent(anchor)
            hint = self._control_help_window
            if hint and hint.GetParent() is not owner:
                hint.Destroy()
                self._control_help_window = None
            if not self._control_help_window:
                self._control_help_window = CursorControlHint(owner)
            self._control_help_window.set_text(self._control_help_text)
            self._control_help_window.show_at_pointer(anchor)
            self._control_help_call = wx.CallLater(100, self._check_control_help, self._control_help_anchor_ref)
        except Exception:
            pass

    def _check_control_help(self, anchor_ref):
        """Checks a visible hint even when crossing a scrollbar skips a mouse leave event."""
        if self._destroying or not anchor_ref or anchor_ref is not self._control_help_anchor_ref:
            return
        self._control_help_call = None
        self._hide_control_help_if_pointer_left(anchor_ref)
        if anchor_ref is self._control_help_anchor_ref and self._control_help_window and self._control_help_window.IsShown():
            self._control_help_call = wx.CallLater(100, self._check_control_help, anchor_ref)

    def _cancel_console_help(self):
        """Cancels the pending help message for the console."""
        pending = self._console_help_call
        self._console_help_call = None
        if pending is not None:
            try:
                pending.Stop()
            except Exception:
                pass

    def _hide_console_help(self):
        """Cancels pending help and hides the console tooltip without changing the text."""
        self._cancel_console_help()
        window = self._console_help_window
        if window is not None:
            try:
                window.dismiss()
            except Exception:
                pass

    def _on_console_help_enter(self, event):
        """Schedules the console tooltip only while the plugin is idle."""
        try:
            event.Skip()
        except Exception:
            pass
        if self._help_blocked():
            self._console_help_hovered = False
            self._hide_console_help()
            return
        self._console_help_hovered = True
        self._cancel_console_help()
        try:
            self._console_help_call = wx.CallLater(
                self.CONSOLE_TOOLTIP_DELAY_MS,
                self._show_console_help,
            )
        except Exception:
            self._console_help_call = None

    def _on_console_help_leave(self, event):
        """Keeps the tooltip active when the pointer moves between parts of the console."""
        try:
            event.Skip()
        except Exception:
            pass
        try:
            screen_point = wx.GetMousePosition()
            console_rect = self.console_card.GetScreenRect()
            if console_rect.Contains(screen_point):
                return
        except Exception:
            pass
        self._console_help_hovered = False
        self._hide_console_help()

    def _on_console_text_interaction(self, event):
        """The help bubble does not interfere with text selection / copying."""
        self._console_help_hovered = False
        self._hide_console_help()
        try:
            event.Skip()
        except Exception:
            pass

    def _show_console_help(self):
        """Shows the console hint only while it remains safe and unobtrusive."""
        self._console_help_call = None
        if self._help_blocked() or not self._console_help_hovered or not self._console_visible:
            self._hide_console_help()
            return
        try:
            if self.text.HasFocus() or wx.GetMouseState().LeftIsDown():
                return
        except Exception:
            pass
        if self._console_help_window is None:
            try:
                self._console_help_window = AnchoredConsoleHint(
                    self._plugin_window,
                    self._console_help_text,
                )
            except Exception:
                self._console_help_window = None
                return
        try:
            self._console_help_window.show_for(self.console_card)
        except Exception:
            pass

    def _apply_saved_console_visibility(self, data):
        """Restores the saved console visibility without emitting events."""
        visible = True
        try:
            ui_data = data.get("ui", {}) if isinstance(data, dict) else {}
            saved = ui_data.get("console_visible", True)
            if isinstance(saved, bool):
                visible = saved
        except Exception:
            visible = True
        self._console_visible = bool(visible)
        try:
            self.console_card.Show(self._console_visible)
            self.console_toggle_button.SetLabel(
                "Hide Console" if self._console_visible else "Show Console"
            )
            self._hide_console_help()
            self._update_floating_minimum_size(resize_if_needed=self._console_visible)
            self._refresh_floating_layout()
        except Exception:
            pass

    def _toggle_console(self, _event=None):
        """Shows or hides the console without clearing its contents."""
        self._console_visible = not self._console_visible
        self.console_card.Show(self._console_visible)
        self.console_toggle_button.SetLabel(
            "Hide Console" if self._console_visible else "Show Console"
        )
        self._hide_console_help()
        self._update_floating_minimum_size(resize_if_needed=self._console_visible)
        self._refresh_floating_layout()
        self._schedule_settings_config_save()

    def _sync_settings_viewport(self):
        """Updates the settings layout once, even while the scrollbar is still being created."""
        scroll = getattr(self, "scroll", None)
        if scroll is None:
            return
        try:
            bar = getattr(self, "settings_scrollbar", None)
            if bar is None:
                scroll._modern_sync_layout()
            else:
                bar.sync()
        except Exception:
            pass

    def _refresh_floating_layout(self):
        """Rearranges the window after controls appear or disappear."""
        try:
            self._sync_settings_viewport()
        except Exception:
            pass
        try:
            self._plugin_window.Layout()
            self._plugin_window.Refresh(False)
        except Exception:
            pass

    def _on_host_destroy(self, event):
        """Destroys the floating window when Amulet unloads this operation host."""
        try:
            if event.GetEventObject() is not self:
                event.Skip()
                return
        except Exception:
            pass
        self._destroying = True
        self._discard_pick()
        pending_restore = self._operation_button_restore_call
        self._operation_button_restore_call = None
        if pending_restore is not None:
            try:
                pending_restore.Stop()
            except Exception:
                pass
        pending = self._scroll_refresh_call
        self._scroll_refresh_call = None
        if pending is not None:
            try:
                pending.Stop()
            except Exception:
                pass
        self._stop_pending_settings_save()
        self._hide_control_help()
        control_help_window = self._control_help_window
        self._control_help_window = None
        if control_help_window is not None:
            try:
                control_help_window.Destroy()
            except Exception:
                pass
        self._hide_console_help()
        help_window = self._console_help_window
        self._console_help_window = None
        if help_window is not None:
            try:
                help_window.Destroy()
            except Exception:
                pass
        try:
            self._write_settings_config(create_if_missing=True)
        except Exception:
            pass
        window = self._plugin_window
        self._plugin_window = None
        if window is not None:
            try:
                window.Destroy()
            except Exception:
                pass
        event.Skip()

    # Amulet calls these methods when the operation becomes active.
    def bind_events(self):
        """Connects selection controls when Amulet activates this operation."""
        super().bind_events()
        self._selection.bind_events()
        self.canvas.Bind(EVT_INPUT_PRESS, self._world_click)
        self.canvas.Bind(wx.EVT_CHAR_HOOK, self._cancel_pick)
        self.canvas.Bind(wx.EVT_KEY_DOWN, self._cancel_pick)
        self._selection.enable()

    def enable(self):
        """Enables block selection in Amulet while this operation is active."""
        self._selection = BlockSelectionBehaviour(self.canvas)
        self._selection.enable()

    # =========================
    # SETTINGS PERSISTENCE
    # =========================
    def _get_settings_config_path(self):
        """Returns the usual location of the plugin settings file.

        The path uses the current user's local data folder. Looking up the path does not
        create any folders.
        """
        local_app_data = os.environ.get("LOCALAPPDATA", "").strip()
        if local_app_data:
            root = Path(local_app_data)
        else:
            root = Path.home() / "AppData" / "Local"

        return (
            root
            / "AmuletTeam"
            / "AmuletMapEditor"
            / "Config"
            / "plugins"
            / "edit_plugins"
            / self.SETTINGS_CONFIG_FILENAME
        )

    def _collect_current_settings_config(self):
        """Collects the current settings and window sizes in the format used by the settings file."""
        settings = {"rules": deepcopy(self.rules)}
        return {
            "format_version": self.SETTINGS_CONFIG_FORMAT_VERSION,
            "plugin": "Advanced Block Replacer",
            "settings": settings,
            "ui": {
                "window_size": self._current_window_size_config(),
                "manage_window_size": self._current_manage_dialog_size_config(),
                "picker_window_size": list(self._picker_window_size) if self._picker_window_size else None,
                "active_rule": self.active,
                "active_find": self.sources.GetSelection(),
                "console_visible": bool(self._console_visible),
            },
        }

    def _capture_settings_defaults(self):
        """Records the defaults before saved settings replace them."""
        self._settings_defaults = self._collect_current_settings_config()

    def _load_settings_config_data(self, path):
        """Reads and checks the settings file without changing it or applying the values."""
        try:
            path = Path(path)
            if not path.is_file():
                return None

            with path.open("r", encoding="utf-8-sig") as handle:
                data = json.load(handle)

            if not isinstance(data, dict):
                raise ValueError("top-level JSON value must be an object")
            if not isinstance(data.get("settings", {}), dict):
                raise ValueError("'settings' must be a JSON object")
            _validate_rules(data.get("settings", {}).get("rules", [_new_rule()]))
            return data
        except Exception as exc:
            self._settings_config_load_error = str(exc)
            return None

    def _apply_settings_config_data(self, data):
        """Applies recognized values while retaining unknown data for compatibility."""
        self._settings_config_applying = True
        try:
            saved_settings = data.get("settings", {})
            self.rules = deepcopy(saved_settings.get("rules", [_new_rule()]))
            ui = data.get("ui")
            if not isinstance(ui, dict):
                ui = {}
            size = ui.get("picker_window_size")
            self._picker_window_size = None
            if (isinstance(size, (list, tuple)) and len(size) == 2
                    and all(type(value) is int and value > 0 for value in size)):
                self._picker_window_size = tuple(size)

            # Older settings have no saved selection. If a rule is missing, its Find
            # selection must not carry over to a different rule.
            rule = ui.get("active_rule")
            entry = ui.get("active_find")
            self.active = 0
            source_index = None
            if type(rule) is int and 0 <= rule < len(self.rules):
                self.active = rule
                if type(entry) is int and 0 <= entry < len(self._row["find"]):
                    source_index = entry
            self._display(source_index=source_index)
            # Restoring the console first lets the window use its smaller minimum height
            # when the report was hidden.
            self._apply_saved_console_visibility(data)
            self._apply_saved_window_size(data)
            self._apply_saved_manage_dialog_size(data)
        finally:
            self._settings_config_applying = False

    def _merge_settings_config_data(self, existing):
        """Updates the settings the plugin recognizes and keeps other entries in the file."""
        merged = dict(existing) if isinstance(existing, dict) else {}
        current = self._collect_current_settings_config()

        merged["format_version"] = self.SETTINGS_CONFIG_FORMAT_VERSION
        merged["plugin"] = "Advanced Block Replacer"

        existing_settings = merged.get("settings")
        if not isinstance(existing_settings, dict):
            existing_settings = {}
        existing_settings.update(current["settings"])
        merged["settings"] = existing_settings

        existing_ui = merged.get("ui")
        if not isinstance(existing_ui, dict):
            existing_ui = {}
        current_ui = current.get("ui", {})
        if isinstance(current_ui, dict):
            existing_ui.update(current_ui)
        merged["ui"] = existing_ui
        return merged

    def _write_text_atomically(self, destination, content):
        """Writes the full text to a temporary file, then replaces the destination. This avoids
        leaving a partly written settings or report file if writing fails.
        """
        destination = Path(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary_path = None

        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                newline="\n",
                prefix=destination.name + ".",
                suffix=".tmp",
                dir=str(destination.parent),
                delete=False,
            ) as handle:
                # Keeping the path now lets cleanup run even if writing or flushing fails.
                temporary_path = Path(handle.name)
                handle.write(content)
                handle.flush()
                try:
                    os.fsync(handle.fileno())
                except Exception:
                    pass

            os.replace(str(temporary_path), str(destination))
            temporary_path = None
        finally:
            if temporary_path is not None:
                try:
                    temporary_path.unlink()
                except Exception:
                    pass

    @staticmethod
    def _format_settings_config(data):
        """Keeps saved settings and backups readable with the same spacing and key order."""
        return json.dumps(data, indent=2, ensure_ascii=False, sort_keys=True) + "\n"

    def _write_settings_config(self, create_if_missing=True):
        """Writes current settings while preserving a malformed existing file."""
        if self._settings_config_applying:
            return False

        path = self._get_settings_config_path()
        if not create_if_missing and not path.is_file():
            return False

        existing = None
        if path.is_file():
            self._settings_config_load_error = ""
            existing = self._load_settings_config_data(path)
            if existing is None and self._settings_config_load_error:
                self._settings_config_write_error = (
                    "The settings file could not be read. Try Repair settings file first."
                )
                return False

        merged = self._merge_settings_config_data(existing)
        content = self._format_settings_config(merged)

        try:
            self._write_text_atomically(path, content)
            self._settings_config_load_error = ""
            self._settings_config_write_error = ""
            return True
        except Exception as exc:
            self._settings_config_write_error = str(exc)
            return False

    def _schedule_settings_config_save(self, event=None):
        """Restarts the 500 ms save delay after a user setting changes."""
        if self._settings_config_applying:
            try:
                if event is not None:
                    event.Skip()
            except Exception:
                pass
            return

        pending = self._settings_config_save_call
        if pending is not None:
            try:
                pending.Stop()
            except Exception:
                pass

        try:
            self._settings_config_save_call = wx.CallLater(
                self.SETTINGS_SAVE_DELAY_MS,
                self._save_settings_config_after_delay,
            )
        except Exception:
            self._write_settings_config(create_if_missing=True)

        try:
            if event is not None:
                event.Skip()
        except Exception:
            pass

    def _save_settings_config_after_delay(self):
        """Writes settings after the short save delay ends."""
        self._settings_config_save_call = None
        self._write_settings_config(create_if_missing=True)

    def _initialize_settings_persistence(self):
        """Records the defaults, loads available settings and prepares automatic saving."""
        self._capture_settings_defaults()
        path = self._get_settings_config_path()
        self._settings_config_load_error = ""
        data = self._load_settings_config_data(path)

        if data is not None:
            self._apply_settings_config_data(data)
            # Adds any supported defaults missing from the saved file while
            # preserving all unknown keys from the existing file.
            self._write_settings_config(create_if_missing=False)
        else:
            if path.is_file() and self._settings_config_load_error:
                self.status.SetLabel(
                    "Open Manage Plugin Files to repair settings."
                )

    def _stop_pending_settings_save(self):
        """Stops a delayed save before the plugin changes a settings file."""
        pending = self._settings_config_save_call
        self._settings_config_save_call = None
        if pending is not None:
            try:
                pending.Stop()
            except Exception:
                pass

    def _reset_settings_to_defaults(self):
        """Restores the default settings and replaces the active settings file."""
        defaults = self._settings_defaults
        if not isinstance(defaults, dict):
            return False

        self._stop_pending_settings_save()
        normalized = self._format_settings_config(defaults)

        try:
            self._write_text_atomically(
                self._get_settings_config_path(),
                normalized,
            )
        except Exception as exc:
            self._settings_config_write_error = str(exc)
            return False

        self._settings_config_load_error = ""
        self._settings_config_write_error = ""
        self._apply_settings_config_data(defaults)
        return True

    def _repair_json_missing_line_commas(self, content):
        """Restores a missing comma when a complete value is followed by another
        quoted entry on the next non-empty line.
        """
        lines = content.splitlines()
        repaired = list(lines)

        for index, line in enumerate(lines[:-1]):
            current = line.rstrip()
            stripped = current.strip()
            if not stripped or stripped.endswith((",", "{", "[", ":")):
                continue

            next_index = index + 1
            while next_index < len(lines) and not lines[next_index].strip():
                next_index += 1
            if next_index >= len(lines):
                continue

            if not lines[next_index].lstrip().startswith('"'):
                continue

            if (
                stripped.endswith(("}", "]", '"'))
                or re.search(
                    r"(?:true|false|null|-?\d+(?:\.\d+)?)$",
                    stripped,
                )
            ):
                repaired[index] = current + ","

        return "\n".join(repaired)

    @staticmethod
    def _remove_trailing_settings_commas(content):
        """Removes commas before closing brackets or braces, keeping quoted text intact."""
        parts = []
        start = 0
        quote = None
        escaped = False
        for index, char in enumerate(content):
            if quote is not None:
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == quote:
                    quote = None
            elif char in ('"', "'"):
                # Repair also accepts settings written with single quotes.
                quote = char
            elif char == ",":
                following = index + 1
                while following < len(content) and content[following].isspace():
                    following += 1
                if following < len(content) and content[following] in "]}":
                    parts.append(content[start:index])
                    start = index + 1
        if not parts:
            return content
        parts.append(content[start:])
        return "".join(parts)

    def _attempt_parse_repaired_settings_config(self, content):
        """Tries to read the settings as written, then tries simple repairs. Returns the
        settings and the repair label, or no settings if the file is still unreadable.
        """
        repairs = []

        def try_json(candidate, repair_name):
            try:
                data = json.loads(candidate)
                if isinstance(data, dict):
                    if repair_name:
                        repairs.append(repair_name)
                    return data
            except Exception:
                pass
            return None

        normalized = content.lstrip("\ufeff")
        data = try_json(normalized, "")
        if data is not None:
            return data, repairs

        without_trailing_commas = self._remove_trailing_settings_commas(normalized)
        data = try_json(without_trailing_commas, "Removed trailing commas")
        if data is not None:
            return data, repairs

        with_line_commas = self._repair_json_missing_line_commas(
            without_trailing_commas
        )
        data = try_json(with_line_commas, "Restored missing commas between entries")
        if data is not None:
            return data, repairs

        # This can recover single quotes and Python values such as True, False and None
        # without running commands from the file.
        try:
            literal_data = ast.literal_eval(with_line_commas)
            if isinstance(literal_data, dict):
                repairs.append("Converted Python-style values to JSON")
                return literal_data, repairs
        except Exception:
            pass

        return None, repairs

    def _validate_repaired_settings_config(self, data):
        """Validates the minimum structure required for a safe repair."""
        if not isinstance(data, dict):
            return False, "The top-level value is not an object."
        if not isinstance(data.get("settings", {}), dict):
            return False, "The settings entry is not an object."
        try:
            _validate_rules(data.get("settings", {}).get("rules", [_new_rule()]))
        except ValueError as exc:
            return False, str(exc)
        return True, ""

    def _merge_recovered_settings_config_data(self, recovered):
        """Keeps recovered entries and fills gaps with defaults. The controls may still
        show defaults if the damaged file could not be loaded.
        """
        merged = dict(recovered) if isinstance(recovered, dict) else {}
        defaults = (
            self._settings_defaults
            if isinstance(self._settings_defaults, dict)
            else self._collect_current_settings_config()
        )

        merged["format_version"] = self.SETTINGS_CONFIG_FORMAT_VERSION
        merged["plugin"] = "Advanced Block Replacer"

        recovered_settings = merged.get("settings")
        if not isinstance(recovered_settings, dict):
            recovered_settings = {}

        default_settings = defaults.get("settings", {})
        if isinstance(default_settings, dict):
            for key, value in default_settings.items():
                recovered_settings.setdefault(key, value)
        merged["settings"] = recovered_settings

        recovered_ui = merged.get("ui")
        if not isinstance(recovered_ui, dict):
            recovered_ui = {}
        default_ui = defaults.get("ui", {})
        if isinstance(default_ui, dict):
            for key, value in default_ui.items():
                recovered_ui.setdefault(key, value)
        merged["ui"] = recovered_ui
        return merged

    def _repair_existing_settings_config(self):
        """Repairs supported settings errors and replaces the file only after validating the
        repaired data.
        """
        path = self._get_settings_config_path()
        if not path.is_file():
            _show_dark_message(
                "No active Advanced Block Replacer settings file was found.",
                "Advanced Block Replacer",
                wx.OK | wx.ICON_INFORMATION,
                self._plugin_window or self,
            )
            return

        try:
            content = path.read_text(
                encoding="utf-8-sig",
                errors="strict",
            )
        except Exception as exc:
            _show_dark_message(
                f"The settings file could not be read.\n\nReason: {exc}",
                "Advanced Block Replacer",
                wx.OK | wx.ICON_WARNING,
                self._plugin_window or self,
            )
            return

        repaired_data, repairs = self._attempt_parse_repaired_settings_config(
            content
        )
        if repaired_data is None:
            _show_dark_message(
                "The settings file could not be repaired safely.\n\n"
                "No changes were made. Check the file for typing errors or import a saved backup.",
                "Advanced Block Replacer",
                wx.OK | wx.ICON_WARNING,
                self._plugin_window or self,
            )
            return

        valid, reason = self._validate_repaired_settings_config(repaired_data)
        if not valid:
            _show_dark_message(
                "The settings file could not be repaired safely.\n\n"
                f"Reason: {reason}\n\nNo changes were made.",
                "Advanced Block Replacer",
                wx.OK | wx.ICON_WARNING,
                self._plugin_window or self,
            )
            return

        confirmation_lines = [
            "Repair the Advanced Block Replacer settings file?",
            "",
            "The plugin checks the settings it recognizes before applying them.",
            "Other entries stay in the file.",
            "Missing settings return to their defaults.",
            "The original file changes only after the repaired file is complete.",
        ]
        if repairs:
            confirmation_lines.extend(
                ["", "Detected repairs:", *[f"• {item}" for item in repairs]]
            )
        else:
            confirmation_lines.extend(
                [
                    "",
                    "The file is readable. The plugin can check the values and fill in missing settings.",
                ]
            )

        confirmation = DarkMessageDialog(
            self._plugin_window or self,
            "\n".join(confirmation_lines),
            "Repair settings file?",
            wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING,
        )
        try:
            if _show_modal(confirmation) != wx.ID_YES:
                return
        finally:
            confirmation.Destroy()

        merged = self._merge_recovered_settings_config_data(repaired_data)
        normalized_content = self._format_settings_config(merged)

        self._stop_pending_settings_save()
        try:
            self._write_text_atomically(path, normalized_content)
        except Exception as exc:
            _show_dark_message(
                "The repaired settings file could not be written.\n\n"
                f"Reason: {exc}",
                "Advanced Block Replacer",
                wx.OK | wx.ICON_WARNING,
                self._plugin_window or self,
            )
            return

        self._settings_config_load_error = ""
        self._settings_config_write_error = ""
        self._apply_settings_config_data(merged)

        _show_dark_message(
            "The settings file was repaired and reloaded successfully.",
            "Advanced Block Replacer",
            wx.OK | wx.ICON_INFORMATION,
            self._plugin_window or self,
        )

    def _choose_config_path(self, *, export: bool):
        """Import requires an existing file. Export asks before replacing a backup."""
        action = "Export" if export else "Import"
        style = wx.FD_SAVE | wx.FD_OVERWRITE_PROMPT if export else wx.FD_OPEN | wx.FD_FILE_MUST_EXIST
        dialog = wx.FileDialog(
            self._plugin_window or self,
            f"{action} Advanced Block Replacer settings",
            defaultFile=self.SETTINGS_CONFIG_FILENAME if export else "",
            wildcard="Advanced Block Replacer config (*.config)|*.config|All files (*.*)|*.*",
            style=style,
        )
        try:
            if dialog.ShowModal() != wx.ID_OK:
                return None
            return Path(dialog.GetPath())
        finally:
            dialog.Destroy()

    def _import_settings_config(self):
        """Checks a settings backup before saving it and applying the options the plugin recognizes."""
        source_path = self._choose_config_path(export=False)
        if source_path is None:
            return

        self._settings_config_load_error = ""
        data = self._load_settings_config_data(source_path)
        if data is None:
            _show_dark_message(
                "The selected settings file could not be imported.\n\n"
                f"Reason: {self._settings_config_load_error or 'Invalid file'}",
                "Advanced Block Replacer",
                wx.OK | wx.ICON_WARNING,
                self._plugin_window or self,
            )
            return

        merged = self._merge_recovered_settings_config_data(data)
        content = self._format_settings_config(merged)

        self._stop_pending_settings_save()
        try:
            self._write_text_atomically(
                self._get_settings_config_path(),
                content,
            )
        except Exception as exc:
            _show_dark_message(
                "The selected settings were valid, but the active settings file "
                "could not be written. The visible settings were not changed.\n\n"
                f"Reason: {exc}",
                "Advanced Block Replacer",
                wx.OK | wx.ICON_WARNING,
                self._plugin_window or self,
            )
            return

        self._settings_config_load_error = ""
        self._settings_config_write_error = ""
        self._apply_settings_config_data(merged)
        _show_dark_message(
            "Settings imported successfully.",
            "Advanced Block Replacer",
            wx.OK | wx.ICON_INFORMATION,
            self._plugin_window or self,
        )

    def _export_settings_config(self):
        """Saves a backup of the current settings without changing which file the plugin uses."""
        active_path = self._get_settings_config_path()
        existing = None
        if active_path.is_file():
            self._settings_config_load_error = ""
            existing = self._load_settings_config_data(active_path)
            if existing is None:
                _show_dark_message(
                    "The active settings file could not be read. Exporting now could leave "
                    "saved settings out of your backup.\n\n"
                    "Check that the file is accessible or try Repair settings file before exporting again.",
                    "Advanced Block Replacer",
                    wx.OK | wx.ICON_WARNING,
                    self._plugin_window or self,
                )
                return

        destination = self._choose_config_path(export=True)
        if destination is None:
            return

        merged = self._merge_settings_config_data(existing)
        content = self._format_settings_config(merged)

        try:
            self._write_text_atomically(destination, content)
        except Exception as exc:
            _show_dark_message(
                f"Could not export the settings file.\n\nReason: {exc}",
                "Advanced Block Replacer",
                wx.OK | wx.ICON_WARNING,
                self._plugin_window or self,
            )
            return

        _show_dark_message(
            "Settings exported successfully.",
            "Advanced Block Replacer",
            wx.OK | wx.ICON_INFORMATION,
            self._plugin_window or self,
        )

    def _show_settings_action_dialog(self, save_size):
        """Returns the chosen file action or None when the window closes without a choice."""
        self._hide_control_help()
        parent = self._plugin_window or wx.GetTopLevelParent(self) or self
        dialog = DarkActionPickerDialog(
            parent,
            _file_actions(),
            initial_size=self._current_manage_dialog_size_config(),
            on_size_changed=self._remember_manage_dialog_size if save_size else None,
        )
        try:
            result = _show_modal(dialog)
            self._remember_manage_dialog_size(dialog, save_size)
            if result != wx.ID_OK:
                return None
            return dialog.GetSelection()
        finally:
            self._hide_control_help()
            dialog.Destroy()

    def _manage_settings(self, _):
        """Returns to Manage Plugin Files after each action until the user closes it."""
        save_size = True
        while True:
            action = self._show_settings_action_dialog(save_size)
            if action is None:
                return
            self._run_file_action(action)
            # Showing the menu again must not recreate a settings file the user just deleted.
            try:
                save_size = self._get_settings_config_path().is_file()
            except OSError:
                save_size = False

    def _run_file_action(self, action):
        """Runs one choice. Cancelling a prompt ends only that action."""
        if action == "save":
            self._stop_pending_settings_save()
            if self._write_settings_config(create_if_missing=True):
                _show_dark_message(
                    "Current settings were saved successfully.",
                    "Advanced Block Replacer",
                    wx.OK | wx.ICON_INFORMATION,
                    self._plugin_window or self,
                )
            else:
                _show_dark_message(
                    "The settings file could not be saved.\n\n"
                    f"Reason: {self._settings_config_write_error or 'Unknown error'}",
                    "Advanced Block Replacer",
                    wx.OK | wx.ICON_WARNING,
                    self._plugin_window or self,
                )
            return

        if action in ("settings", "plugin"):
            try:
                if action == "settings":
                    directory = self._get_settings_config_path().parent
                    directory.mkdir(parents=True, exist_ok=True)
                else:
                    directory = Path(__file__).resolve().parent
                if not wx.LaunchDefaultApplication(str(directory)):
                    raise OSError("No application opened the folder.")
            except Exception as exc:
                _show_dark_message(
                    f"Could not open the {action} folder.\n\nReason: {exc}",
                    "Advanced Block Replacer",
                    wx.OK | wx.ICON_WARNING,
                    self._plugin_window or self,
                )
            return

        if action == "reset":
            confirmation = DarkMessageDialog(
                self._plugin_window or self,
                "Reset Advanced Block Replacer to its default settings?\n\n"
                "This replaces your saved rules and options. Your world stays unchanged.",
                "Reset saved settings?",
                wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING,
            )
            try:
                confirmed = _show_modal(confirmation) == wx.ID_YES
            finally:
                confirmation.Destroy()
            if not confirmed:
                return

            if self._reset_settings_to_defaults():
                _show_dark_message(
                    "Advanced Block Replacer settings were reset successfully.",
                    "Advanced Block Replacer",
                    wx.OK | wx.ICON_INFORMATION,
                    self._plugin_window or self,
                )
            else:
                _show_dark_message(
                    "The settings could not be reset.\n\n"
                    f"Reason: {self._settings_config_write_error or 'Unknown error'}",
                    "Advanced Block Replacer",
                    wx.OK | wx.ICON_WARNING,
                    self._plugin_window or self,
                )
            return

        if action == "repair":
            self._repair_existing_settings_config()
            return

        if action == "import":
            self._import_settings_config()
            return

        if action == "export":
            self._export_settings_config()
            return

        if action != "delete":
            return

        confirmation = DarkMessageDialog(
            self._plugin_window or self,
            "Delete Advanced Block Replacer.config?\n\n"
            "This removes your saved rules and restores the default settings. "
            "Your worlds and the plugin stay in place.",
            "Delete Advanced Block Replacer settings?",
            wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING,
        )
        try:
            confirmed = _show_modal(confirmation) == wx.ID_YES
        finally:
            confirmation.Destroy()
        if not confirmed:
            return

        self._stop_pending_settings_save()
        path = self._get_settings_config_path()
        try:
            if path.is_file():
                path.unlink()
        except Exception as exc:
            _show_dark_message(
                f"The settings file could not be deleted.\n\nReason: {exc}",
                "Advanced Block Replacer",
                wx.OK | wx.ICON_WARNING,
                self._plugin_window or self,
            )
            return

        defaults = self._settings_defaults
        if isinstance(defaults, dict):
            self._apply_settings_config_data(defaults)
        self._settings_config_load_error = ""
        self._settings_config_write_error = ""

        _show_dark_message(
            "Advanced Block Replacer.config was deleted and visible settings were restored "
            "to defaults.",
            "Advanced Block Replacer",
            wx.OK | wx.ICON_INFORMATION,
            self._plugin_window or self,
        )

    # =========================
    # BUILT-IN CONSOLE AND REPORT
    # =========================
    def _clear_log(self):
        """Clears the visible report console."""
        try:
            wx.CallAfter(self._write_console, "")
        except Exception:
            try:
                self._write_console("")
            except Exception:
                pass

    def _append_log_text(self, message):
        """Adds one line to the visible console."""
        try:
            self._write_console(str(message) + "\n")
        except Exception:
            pass

    def _log(self, message):
        """Sends a line to standard output, the visible console and the report kept in memory."""
        message = str(message)
        try:
            print("[Advanced Block Replacer] " + message.replace("\n", "\n[Advanced Block Replacer] "))
        except (OSError, ValueError):
            pass

        try:
            self._report_lines.append(message)
        except Exception:
            pass

        try:
            wx.CallAfter(self._append_log_text, message)
        except Exception:
            self._append_log_text(message)

    def _reset_report(self):
        """Clears the in-memory report before a new run."""
        self._report_lines = []
        self._last_report_text = ""
        try:
            self.save_report_button.SetAvailable(False)
        except Exception:
            pass

    def _finalize_report(self):
        """Collects the console lines and makes Save Report available when there is text to save."""
        self._last_report_text = "\n".join(self._report_lines).strip()

        # A new run can clear the report before a delayed button update reaches the window.
        def update_button():
            if self.save_report_button:
                self.save_report_button.SetAvailable(bool(self._last_report_text))

        if wx.IsMainThread():
            update_button()
        else:
            wx.CallAfter(update_button)

    def _save_last_report(self, _):
        """Saves the latest report as a text file. The new file is written in full before it
        replaces an existing report.
        """
        if not self._last_report_text:
            _show_dark_message(
                "No report is available yet. Run Advanced Block Replacer first.",
                "No Report",
                wx.OK | wx.ICON_INFORMATION,
                self._plugin_window or self,
            )
            return

        default_name = (
            "Advanced Block Replacer report; "
            + datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
            + ".txt"
        )
        dialog = wx.FileDialog(
            self._plugin_window or self,
            message="Save Advanced Block Replacer report",
            defaultFile=default_name,
            wildcard="Text files (*.txt)|*.txt|All files (*.*)|*.*",
            style=wx.FD_SAVE | wx.FD_OVERWRITE_PROMPT,
        )
        try:
            if dialog.ShowModal() != wx.ID_OK:
                return
            path = Path(dialog.GetPath())
        finally:
            dialog.Destroy()

        try:
            self._write_text_atomically(
                path,
                self._last_report_text + "\n",
            )
            _show_dark_message(
                f"Report saved:\n{path}",
                "Report Saved",
                wx.OK | wx.ICON_INFORMATION,
                self._plugin_window or self,
            )
        except Exception as exc:
            _show_dark_message(
                f"Could not save report:\n{exc}",
                "Save Failed",
                wx.OK | wx.ICON_ERROR,
                self._plugin_window or self,
            )

    def _stored_dialog(self, event):
        # Choices belong to this rule. The dialog works on a copy until Save is pressed.
        options = self._row.get("stored", {})
        dialog = wx.Dialog(self._plugin_window, title=f"Stored data  /  Rule {self.active + 1}")
        try:
            _mark_custom_ui_owned(dialog)
            dialog.SetBackgroundColour(THEME["window"])
            _style_title_bar(dialog, THEME["window"], THEME["text"])
            margin = _dip(dialog, 14)
            layout = wx.BoxSizer(wx.VERTICAL)
            dialog.SetSizer(layout)
            grid = wx.FlexGridSizer(0, 2, _dip(dialog, 8), margin)
            grid.AddGrowableCol(1)
            layout.Add(grid, 0, wx.EXPAND | wx.ALL, margin)

            def choice(label, labels, selected, hint):
                grid.Add(_make_text(dialog, label), 0, wx.ALIGN_CENTER_VERTICAL)
                native = wx.Choice(dialog, choices=list(labels.values()))
                native.SetSelection(list(labels).index(selected))
                grid.Add(native, 1, wx.EXPAND)
                field = _PickerChoice(native, self, hint)
                field.SetMinSize((max(field.GetTextExtent(t)[0] for t in labels.values()) + _dip(dialog, 64),
                                  _dip(dialog, 34)))
                field.option_keys = tuple(labels)
                return field

            actions = {"": "Replace blocks", **_CLEAR_ACTIONS}
            action = choice("Action", actions, options.get("clear", ""),
                            "Clear keeps the matching blocks in place. It removes only the chosen type of contents.")
            fields = {}
            for kind, labels in _PROTECTION_LABELS.items():
                choices = {"": "Protect none", **labels, "all": "Protect all"}
                fields[kind] = choice("Protect " + _DATA_LABELS[kind].lower(), choices, options.get(kind, ""),
                                      "Choose which blocks to keep. Protect none allows this rule to replace the whole group.")
            other = ModernCheckBox(dialog, "Protect other blocks with stored data", "other" in options)
            self._set_control_tooltip(other, "Skips other blocks with a data record, such as a mob spawner or a banner.")
            layout.Add(other, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, margin)
            lists = ModernCheckBox(dialog, "Protect other blocks with item lists", "lists" in options)
            self._set_control_tooltip(lists, "Keeps unfamiliar blocks with a visible item list, even if empty. "
                                      "Some add-ons store items differently. This never clears their contents.")
            layout.Add(lists, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, margin)
            note = _make_text(dialog, "")
            layout.Add(note, 0, wx.EXPAND | wx.ALL, margin)
            row = wx.BoxSizer(wx.HORIZONTAL)
            layout.Add(row, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, margin)
            for label, result in (("Cancel", wx.ID_CANCEL), ("Save", wx.ID_OK)):
                button = ModernButton(dialog, label, primary=result == wx.ID_OK, compact=True)
                button.Bind(wx.EVT_BUTTON, lambda evt, code=result: dialog.EndModal(code))
                row.Add(button, 1, wx.EXPAND)
                if result == wx.ID_CANCEL:
                    row.AddSpacer(margin)

            def sync(event=None):
                replacing = action.native.GetSelection() == 0
                for field in fields.values():
                    field.Enable(replacing)
                other.Enable(replacing)
                lists.Enable(replacing)
                help_text = {
                    "items": "This empties item slots, including fuel. Select both halves of a double chest to empty it.",
                    "text": "This erases the writing on both sides of each matching sign.",
                    "command": "This erases commands and can interrupt chains. Previous output stays in place.",
                }
                note.SetLabel("To remove only empty chests, find Chest, choose With items here and click Use air after saving. "
                              "Select both halves of double chests, including copper chests. With items keeps both if either holds an item." if replacing else
                              help_text[action.option_keys[action.native.GetSelection()]] +
                              " Saving removes this rule's replacement and protection choices. Click Replace to run the rules.")
                note.Wrap(grid.GetMinSize().width)
                dialog.Fit()
                dialog.Layout()

            action.native.Bind(wx.EVT_CHOICE, sync)
            dialog.Bind(wx.EVT_CHAR_HOOK, lambda e: dialog.EndModal(wx.ID_CANCEL)
                        if e.GetKeyCode() == wx.WXK_ESCAPE else e.Skip())
            sync()
            dialog.CentreOnParent()
            if _show_modal(dialog) != wx.ID_OK:
                return
            clear = action.option_keys[action.native.GetSelection()]
            if clear:
                saved = {"clear": clear}
                self._row.update(to=None, keep=False)
            else:
                saved = {kind: field.option_keys[field.native.GetSelection()] for kind, field in fields.items()
                         if field.native.GetSelection() > 0}
                if other.GetValue():
                    saved["other"] = "all"
                if lists.GetValue():
                    saved["lists"] = "all"
            if saved:
                self._row["stored"] = saved
            else:
                self._row.pop("stored", None)
            self._display(True, self.sources.GetSelection())
        finally:
            self._hide_control_help()
            dialog.Destroy()

    def _build_rules(self, content):
        """The active row is edited directly. There is no separate step to commit a rule."""
        card, layout = self._create_card(self.settings_content_panel, "Find",
            "List the blocks to replace or leave out. Double-click a block to edit it.")
        self.find_heading = layout.GetItem(0).GetWindow()

        def field(height=None, *, rows=None):
            control = _BlockList(card, height, rows=rows)
            self._set_control_tooltip(control.vertical, "Drag to see more rows in this list.")
            self._set_control_tooltip(control.scrollbar, "Drag to read the full line, or use the left and right arrow keys.")
            layout.Add(control.GetParent(), 0, wx.EXPAND | wx.LEFT | wx.RIGHT, _dip(card, UI_CARD_PADDING))
            return control

        hints = {
            "Add block": "For ordinary Stone, type stone in Block name. For a group, try *_stairs. Click Examples for more ideas.",
            "Choose block": "Chooses or edits the replacement block and its properties.",
            "Stored data...": "Protects matching blocks or clears their items, sign text or command without replacing the block.",
            "Use air": "Sets the replacement to air. Blocks are removed when you click Replace.",
            "Add rule": "Starts a new rule with its own list and replacement.",
            "Duplicate": "Copies this rule so you can edit the copy independently.",
            "Move up": "Checks this rule earlier. The first matching rule wins.",
            "Move down": "Checks this rule after the one below it.",
        }

        def actions(*buttons):
            row = wx.BoxSizer(wx.HORIZONTAL)
            for title, handler in buttons:
                button = ModernButton(card, title, compact=True)
                # Equal shares keep a longer label from squeezing the last button in the row.
                button.SetMinSize((1, _dip(card, 34)))
                if title == "Choose block":
                    self.replacement_button = button
                elif title == "Use air":
                    self.air_button = button
                hint = hints.get(title)
                if title == "Remove":
                    hint = ("Removes the selected block from this rule's list." if handler == self._remove_source
                            else "Removes the entire selected rule, including its replacement.")
                self._set_control_tooltip(button, hint)
                button.Bind(wx.EVT_BUTTON, handler)
                if row.GetItemCount():
                    row.AddSpacer(_dip(card, UI_CONTROL_GAP))
                row.Add(button, 1, wx.EXPAND)
            layout.Add(row, 0, wx.EXPAND | wx.ALL, _dip(card, UI_CARD_PADDING))
            return row.GetItem(0).GetWindow()

        self.sources = field(rows=4)
        self._set_control_tooltip(self.sources, "Double-click a block or pattern to edit it. Remove takes the selected entry off the list.")
        self.sources.Bind(wx.EVT_LISTBOX, self._schedule_settings_config_save)
        self.sources.Bind(wx.EVT_LISTBOX_DCLICK, self._edit_source)
        actions(("Add block", lambda e: self._pick("add")), ("Remove", self._remove_source))
        self.exclude = ModernCheckBox(card, "Replace everything except listed blocks")
        self._set_control_tooltip(self.exclude, "This rule skips blocks that match any entry in the list. "
                                  "Include Air in the list to keep empty spaces. Other rules can still change listed blocks.")
        self.exclude.Bind(wx.EVT_CHECKBOX, self._flags)
        layout.Add(self.exclude, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, _dip(card, UI_CARD_PADDING))
        self.action_heading = _make_text(card, "REPLACE WITH", point_size=9, bold=True)
        layout.Add(self.action_heading,
                   0, wx.LEFT | wx.BOTTOM, _dip(card, UI_CARD_PADDING))
        self.destination = field(42)
        self._set_control_tooltip(self.destination, "Double-click to edit the replacement or the clear action.")
        self.destination.Bind(wx.EVT_LISTBOX_DCLICK, lambda e: self._stored_dialog(e)
                              if "clear" in self._row.get("stored", {}) else self._pick("to"))
        actions(("Choose block", lambda e: self._pick("to")), ("Use air", self._air),
                ("Stored data...", self._stored_dialog))
        self.keep = ModernCheckBox(card, "Keep matching placement properties")
        self._set_control_tooltip(self.keep, "Keeps details such as stair direction, slab placement, open doors "
                                  "and compatible rail shapes. These override the replacement's settings. "
                                  "Some blocks can also keep a layer of water.")
        self.keep.Bind(wx.EVT_CHECKBOX, self._flags)
        layout.Add(self.keep, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, _dip(card, UI_CARD_PADDING))
        content.Add(card, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, _dip(card, UI_CARD_MARGIN))

        card, layout = self._create_card(self.settings_content_panel, "Rules",
            "Select a rule to edit it above. The first enabled match wins. Each block is checked only once.")
        self.rows = field(rows=5)
        self._set_control_tooltip(self.rows, "Select a rule to edit it. The first enabled match wins.")
        self.rows.Bind(wx.EVT_LISTBOX, self._select_rule)
        duplicate = actions(("Duplicate", self._duplicate), ("Move up", lambda e: self._move(-1)),
                ("Move down", lambda e: self._move(1)), ("Remove", self._remove_rule))
        self.enabled = ModernCheckBox(card, "Use this rule", True)
        self._set_control_tooltip(self.enabled, "Uncheck to skip this rule without deleting it.")
        self.enabled.Bind(wx.EVT_CHECKBOX, self._flags)
        footer = wx.BoxSizer(wx.HORIZONTAL)
        footer.Add(self.enabled, 1, wx.ALIGN_CENTER_VERTICAL)
        add_rule = ModernButton(card, "Add rule", compact=True)
        self._set_control_tooltip(add_rule, hints["Add rule"])
        add_rule.Bind(wx.EVT_BUTTON, self._add_rule)
        footer.Add(add_rule, 0, wx.LEFT, _dip(card, UI_CONTROL_GAP))

        def match_size(event):
            # The action row can change width as the window grows or shrinks.
            add_rule.SetMinSize(event.GetSize())
            footer.Layout()
            event.Skip()

        duplicate.Bind(wx.EVT_SIZE, match_size)
        layout.Add(footer, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, _dip(card, UI_CARD_PADDING))
        content.Add(card, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, _dip(card, UI_CARD_MARGIN))
        self._display()

    @property
    def _row(self):
        return self.rules[self.active]

    def _display(self, save=False, source_index=None):
        """Shows exactly which list is being edited, including a disabled or unfinished row."""
        summaries = []
        for number, rule in enumerate(self.rules, 1):
            prefix = "" if rule["enabled"] else "(Off) "
            names = _find_summary(rule)
            summaries.append(f"{number}. {prefix}{names}  ->  {_action_label(rule)}")
        self.rows.Set(summaries)
        self.rows.SetSelection(self.active)
        self._display_details(source_index)
        if save:
            self.status.SetLabel(f"Editing rule {self.active + 1} of {len(self.rules)}")
            self._schedule_settings_config_save()

    def _display_details(self, source_index=None):
        """Shows the selected rule without rebuilding the Rules list."""
        self._discard_pick()
        heading = "EXCEPT" if self._row.get("exclude") else "FIND"
        self.find_heading.SetLabel(f"{heading}    /    RULE {self.active + 1} OF {len(self.rules)}")
        self.find_heading.GetParent().Layout()
        self.sources.Set([_label(item) for item in self._row["find"]])
        if self._row["find"]:
            # A new entry goes at the end. Changes to this rule keep the selected Find
            # entry, so Remove still acts on the block the user chose.
            last = len(self._row["find"]) - 1
            index = last if source_index in (None, wx.NOT_FOUND) else min(source_index, last)
            self.sources.SetSelection(index)
        options = self._row.get("stored", {})
        clearing = "clear" in options
        self.action_heading.SetLabel("CLEAR ONLY" if clearing else "REPLACE WITH")
        self.exclude.SetLabel("Clear contents except on listed blocks" if clearing else "Replace everything except listed blocks")
        self.destination.Set([_action_label(self._row)])
        self.replacement_button.Enable(not clearing)
        self.air_button.Enable(not clearing)
        self.keep.Enable(not clearing)
        self.replacement_button.SetLabel("Edit" if self._row["to"] else "Choose block")
        self.enabled.SetValue(self._row["enabled"])
        self.keep.SetValue(self._row["keep"])
        self.exclude.SetValue(self._row.get("exclude", False))

    def _select_rule(self, event):
        """Shows the selected rule. Selecting it again keeps the same Find entry highlighted."""
        index = event.GetSelection()
        changed = self.active != index
        source_index = None if changed else self.sources.GetSelection()
        self.active = index
        self._display_details(source_index)
        if changed:
            self._schedule_settings_config_save()
        self.status.SetLabel(f"Editing rule {self.active + 1} of {len(self.rules)}")

    def _add_rule(self, event):
        """Selects a new blank rule at the end of the list, after all existing rules."""
        self.rules.append(_new_rule())
        self.active = len(self.rules) - 1
        self._display(True)

    def _duplicate(self, event):
        """The copy can be edited without changing the original rule."""
        self.rules.insert(self.active + 1, deepcopy(self._row))
        self.active += 1
        self._display(True, self.sources.GetSelection())

    def _remove_rule(self, event):
        """Removes the selected rule and leaves a blank row if it was the last one."""
        self.rules.pop(self.active)
        if not self.rules:
            self.rules.append(_new_rule())
        self.active = min(self.active, len(self.rules) - 1)
        self._display(True)

    def _move(self, delta):
        """Moves the selected rule earlier or later in the order used to check blocks."""
        other = self.active + delta
        if 0 <= other < len(self.rules):
            self.rules.insert(other, self.rules.pop(self.active))
            self.active = other
            self._display(True, self.sources.GetSelection())

    def _flags(self, event):
        """Saves the rule options while keeping the same Find entry selected."""
        self._row.update(enabled=self.enabled.GetValue(), keep=self.keep.GetValue(),
                         exclude=self.exclude.GetValue())
        self._display(True, self.sources.GetSelection())

    def _edit_source(self, event):
        index = self.sources.GetSelection()
        if index != wx.NOT_FOUND:
            self._pick(index)

    def _remove_source(self, event):
        """Removes one Find entry. The next entry takes its place, or the previous one if it was last."""
        index = self.sources.GetSelection()
        if index != wx.NOT_FOUND:
            self._row["find"].pop(index)
            self._display(True, index)

    def _default_block(self, name):
        """Builds a picker entry using the last version Amulet lists for this game edition."""
        platform = self.world.level_wrapper.platform
        versions = self.world.translation_manager.version_numbers(platform)
        return dict(platform=platform, version=list(versions[-1]), force=False,
                    namespace="minecraft", name=name, properties={})

    def _air(self, event):
        """Sets the replacement to air. The world changes only when Replace runs."""
        if "clear" in self._row.get("stored", {}):
            return
        self._row["to"] = self._default_block("air")
        self._display(True, self.sources.GetSelection())

    def _pick(self, slot, sampled=None):
        """Opens the picker for a Find entry or the replacement. Amulet supplies the names and
        properties for the selected game version.
        """
        if self._destroying:
            return
        self._discard_pick()
        self._hide_control_help()
        source = slot != "to"
        if not source and "clear" in self._row.get("stored", {}):
            return
        spec = sampled or (self._row["to"] if not source else
                           None if slot == "add" else self._row["find"][slot])
        initial = spec or self._default_block("")
        # The same Save button adds a new entry or changes the one opened for editing.
        if slot == "add":
            title = "Add block"
            hint = "Adds this block to the list and keeps the other entries."
        elif source:
            title = "Edit block"
            hint = "Changes only the block you opened for editing."
        else:
            title = "Replacement block"
            hint = "Sets this rule's replacement block and properties."
        dialog = wx.Dialog(self._plugin_window, title=title, style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        try:
            layout = wx.BoxSizer(wx.VERTICAL)
            # A panel covers the entire inside corner, leaving only the window border
            # as the resize handle, just like the settings window.
            root = wx.Panel(dialog, style=wx.BORDER_NONE | wx.CLIP_CHILDREN)
            root.SetBackgroundColour(THEME["window"])
            root.SetSizer(layout)
            outer = wx.BoxSizer(wx.VERTICAL)
            outer.Add(root, 1, wx.EXPAND)
            dialog.SetSizer(outer)
            _mark_custom_ui_owned(root)
            _mark_custom_ui_owned(dialog)
            dialog.SetBackgroundColour(THEME["window"])
            dialog.SetForegroundColour(THEME["text"])
            _style_title_bar(dialog, THEME["window"], THEME["text"])
            if source:
                header = wx.BoxSizer(wx.HORIZONTAL)
                header.Add(_make_text(root, "Try stone or oak_*", point_size=9), 1, wx.ALIGN_CENTER_VERTICAL)
                layout.Add(header, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, _dip(root, 8))
            scroll = _PickerViewport(root)
            picker = BlockDefine(scroll.clip, self.world.translation_manager, orientation=wx.HORIZONTAL,
                                 platform=initial["platform"], version_number=tuple(initial["version"]),
                                 force_blockstate=initial["force"], namespace=initial["namespace"],
                                 block_name=initial["name"], properties=initial["properties"],
                                 wildcard_properties=source, show_pick_block=False)
            scroll.picker = picker
            selector = picker._picker
            names = _PickerNames(selector)

            def block_changed(event):
                # A click on the already selected block must keep its values and stars.
                # Amulet rebuilds the fields only for a different block or game version.
                if picker._property_picker.version_block != _picker_key(picker):
                    event.Skip()

            selector.Bind(EVT_ITEM_CHANGE, block_changed)
            self._set_control_tooltip(names, "Choose one block or save a pattern with * as one entry. The list may show only the pattern you typed."
                                      if source else "Select one replacement block from the list.")
            self._set_control_tooltip(names.vertical, "Drag to see more matching blocks.")
            self._set_control_tooltip(names.scrollbar, "Drag to read longer block names.")
            self._set_control_tooltip(scroll.horizontal, "Drag to see fields farther left or right.")
            self._set_control_tooltip(scroll.vertical, "Drag to see the rest of the block properties.")
            # An empty search shows the whole list. The selected block keeps its properties.
            if spec and sampled is None and spec["name"] in selector._names:
                selector.set_name("")

            layout.Add(scroll, 1, wx.EXPAND | wx.ALL, _dip(root, 8))

            fields = picker._property_picker
            manual = fields._manual
            add_property = next((w for w in manual.GetChildren() if isinstance(w, wx.BitmapButton)), None)

            def stars(all_values=False):
                if fields._manual_enabled:
                    if all_values:
                        for _, value in manual._properties.values():
                            value.ChangeValue("*")
                    return
                # A star in a dropdown is a choice rather than a number or text value.
                for key, choice in fields._simple._properties.items():
                    if all_values or initial["properties"].get(key) == "*":
                        choice.SetStringSelection("*")

            def property_changed(event):
                _manual_feedback(manual, source)
                event.Skip()

            manual.Bind(EVT_PROPERTIES_CHANGE, property_changed)

            def style_fields(parent):
                # Choosing a different block creates new property fields. Existing
                # menus only need their labels and available choices refreshed.
                for field in list(parent.GetChildren()):
                    if field is names.GetParent():
                        continue
                    if isinstance(field, _PickerChoice):
                        field.sync()
                        continue
                    if isinstance(field, (wx.Choice, wx.ComboBox)) and field.GetContainingSizer():
                        if field.IsShown():
                            hint = hints.get(field, "Chooses a value or * to match any value." if source
                                             else "Chooses the value to place on the new block.")
                            _PickerChoice(field, self, hint)
                        continue
                    entry = isinstance(field, (wx.TextCtrl, wx.SearchCtrl))
                    if not getattr(field, "_abr_styled", False):
                        field._abr_styled = True
                        if entry:
                            _style_picker_entry(field)
                        else:
                            field.SetBackgroundColour(THEME["surface"])
                            field.SetForegroundColour(THEME["text"])
                        if isinstance(field, wx.SearchCtrl):
                            if wx.Platform == "__WXMSW__":
                                field.SetSearchBitmap(_picker_search_bitmap(field))
                            self._set_control_tooltip(field,
                                "Type stone for one block or oak_* for names starting with oak_. "
                                "Leave out the namespace and colon."
                                if source else "Type part of a name to narrow the list. Choose one block without a star.")
                        elif isinstance(field, wx.TextCtrl):
                            self._set_control_tooltip(field, "Enter a property name on the left and a value on the right. "
                                                      "Use a whole number or text in double quotes.")
                        elif parent is manual and isinstance(field, wx.BitmapButton):
                            self._set_control_tooltip(field, "Adds a property to this block." if field is add_property
                                                      else "Removes this property from the block.")
                    if not entry:
                        style_fields(field)

            def refresh_fields():
                if scroll and not scroll.IsBeingDeleted():
                    style_fields(scroll.clip)
                    if fields._manual_enabled:
                        _manual_feedback(manual, source)
                    scroll.vertical.sync()

            def resize(event):
                refresh_fields()
                event.Skip()

            version_picker = getattr(picker, "_version_picker", None)
            hints = {
                getattr(version_picker, "_platform_choice", None): "Chooses the game edition for the block list.",
                getattr(version_picker, "_version_choice", None): "Lists blocks available in this game version.",
                getattr(version_picker, "_blockstate_choice", None): "Chooses how the block properties are written.",
                getattr(selector, "_namespace_combo", None):
                    "Leave minecraft for Java Edition or Bedrock Edition, or universal_minecraft for Universal. "
                    "Change this field first if you need an add-on namespace or * for any namespace."
                    if source else "Choose one namespace without a star. Universal uses universal_minecraft. "
                    "Java Edition and Bedrock Edition use minecraft.",
            }

            def edition_changed(event):
                # Amulet has chosen the new version and is about to load the block names.
                # Universal keeps its standard blocks under a different namespace.
                if event.platform == "universal":
                    selector.set_namespace("universal_minecraft")
                event.Skip()

            picker.Bind(EVT_VERSION_CHANGE, edition_changed)
            picker.Bind(EVT_WIDGET_SIZE_CHANGED, resize)
            row = wx.BoxSizer(wx.HORIZONTAL)

            def action(text, hint, result, section=row):
                button = ModernButton(root, text, primary=result == wx.ID_OK, compact=True)
                self._set_control_tooltip(button, hint)

                def clicked(event):
                    if result is None:
                        stars(True)
                        refresh_fields()
                    elif result == wx.ID_HELP:
                        _show_dark_message(
                            "For standard blocks in Java Edition or Bedrock Edition, leave Namespace set to minecraft. "
                            "Type just one of these in Block name, without a colon.\n\n"
                            "stone     Only Stone\n"
                            "oak_*     Names starting with oak_, like oak_log\n"
                            "*_stairs     Names ending in _stairs\n"
                            "*glass*     Names containing glass, including glass itself\n\n"
                            "Like the star in *.png in File Explorer, * stands for any text, including none. Save oak_* and the rule shows minecraft:oak_* automatically.\n\n"
                            "For Universal, keep universal_minecraft and use names from its list, such as stairs.\n\n"
                            "To find stone in every namespace, set Namespace to * first, then type stone in Block name. "
                            "For all blocks from one add-on namespace, enter its actual name first, then type * in Block name.",
                            "What to type", wx.OK, dialog)
                    elif dialog.IsModal():
                        dialog.EndModal(result)

                button.Bind(wx.EVT_BUTTON, clicked)
                if section.GetItemCount():
                    section.AddSpacer(_dip(root, 6))
                if section is row:
                    section.Add(button, 1, wx.EXPAND)
                else:
                    button.SetMinSize((_dip(root, 115), _dip(root, 34)))
                    section.Add(button, 0, wx.EXPAND)

            if source:
                stars()
                action("Examples", "Shows what to type for one block, a group of blocks or an add-on.", wx.ID_HELP, header)
                action("Any values", "Sets each listed property to *. The namespace and block name stay the same.", None, header)
            action("Pick from world", "Click a block to copy its properties. Esc returns to this picker.", wx.ID_MORE)
            action("Cancel", "Closes the picker without changing this rule.", wx.ID_CANCEL)
            action("Save" if source else "Use block", hint, wx.ID_OK)
            layout.Add(row, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, _dip(root, 8))
            area = _work_area(self._plugin_window)
            minimum = _initial_size(self._plugin_window, (480, 330))
            dialog.SetMinSize(minimum)
            refresh_fields()
            # Until the first resize, the picker makes room for the first few results.
            # A saved size already includes the display scale. A smaller screen can
            # temporarily limit the size without replacing the user's preference.
            if self._picker_window_size is None:
                width = _dip(dialog, 620)
                height = max(_dip(dialog, 390), min(_dip(dialog, 460),
                             picker.GetSizer().CalcMin().height + _dip(dialog, 120 if source else 76)))
            else:
                width, height = self._picker_window_size
            dialog.SetSize((min(area.width, max(minimum[0], width)),
                            min(area.height, max(minimum[1], height))))
            dialog.CentreOnParent()
            dialog.Layout()
            scroll._modern_sync_layout()

            def cancel(event):
                if event.GetKeyCode() == wx.WXK_ESCAPE and dialog.IsModal():
                    dialog.EndModal(wx.ID_CANCEL)
                else:
                    event.Skip()

            dialog.Bind(wx.EVT_CHAR_HOOK, cancel)
            dialog._last_picker_size = tuple(dialog.GetSize())

            def resized(event):
                event.Skip()
                if dialog.IsShown():
                    self._remember_picker_size(dialog)

            dialog.Bind(wx.EVT_SIZE, resized)
        except Exception as exc:
            dialog.Destroy()
            _show_dark_message(str(exc), title, wx.OK | wx.ICON_WARNING, self._plugin_window)
            return
        self._present_picker(slot, dialog, picker)

    def _remember_picker_size(self, dialog):
        """Shares the last normal window size across adding, editing and choosing a replacement."""
        if self._destroying or dialog.IsIconized() or dialog.IsMaximized():
            return
        size = tuple(dialog.GetSize())
        if size == dialog._last_picker_size or min(size) <= 0:
            return
        dialog._last_picker_size = size
        if size != self._picker_window_size:
            self._picker_window_size = size
            self._schedule_settings_config_save()

    def _present_picker(self, slot, dialog, picker):
        """Keeps the current search and property choices while the user looks around the world."""
        source = slot != "to"
        try:
            while True:
                result = _show_modal(dialog)
                # A quick close can arrive before the last resize event. Cancel keeps
                # the window size without saving changes to the block.
                self._remember_picker_size(dialog)
                self._hide_control_help()
                if result != wx.ID_OK:
                    break
                try:
                    item = _picker_item(picker, source)
                    if not source:
                        _target(self.world.translation_manager, item)
                except ValueError as exc:
                    # The same fields reopen so a typing mistake can be corrected in place.
                    _show_dark_message(str(exc), dialog.GetTitle(), wx.OK | wx.ICON_WARNING, self._plugin_window)
                    continue
                break
            if result == wx.ID_MORE:
                self.status.SetLabel("Click a block in the world. Esc returns to the picker.")
                self.canvas.SetFocus()
                self._pending_pick = (slot, dialog, picker)
            elif result == wx.ID_OK:
                if not source:
                    self._row["to"] = item
                    index = self.sources.GetSelection()
                elif slot == "add":
                    self._row["find"].append(item)
                    index = len(self._row["find"]) - 1
                else:
                    self._row["find"][slot] = item
                    index = slot
                self._display(True, index)
        except Exception as exc:
            _show_dark_message(str(exc), dialog.GetTitle(), wx.OK | wx.ICON_WARNING, self._plugin_window)
        finally:
            if not self._pending_pick and dialog:
                dialog.Destroy()

    def disable(self):
        """Releases a waiting picker when the user switches to another operation."""
        self._discard_pick()
        super().disable()

    def _discard_pick(self):
        """Closes a waiting picker when its rule or window is no longer active."""
        pending = self._pending_pick
        self._pending_pick = None
        if pending:
            if pending[1]:
                pending[1].Destroy()
            if not self._destroying and self.status:
                self.status.SetLabel("Idle")

    def _return_to_picker(self, pending, sample=None):
        """Reopens the waiting picker with the sampled block or the previous choices."""
        # The key or click must finish before the picker receives input again.
        if self._destroying or self._pending_pick is not pending:
            return
        slot, dialog, picker = pending
        self._show_plugin_window()
        if sample is None:
            self._pending_pick = None
            self._present_picker(slot, dialog, picker)
        else:
            self._pick(slot, sample)

    def _cancel_pick(self, event):
        """Returns to the picker on Esc and leaves other keys for Amulet to handle."""
        if self._pending_pick and event.GetKeyCode() == wx.WXK_ESCAPE:
            self.status.SetLabel("Pick cancelled")
            wx.CallAfter(self._return_to_picker, self._pending_pick)
        else:
            event.Skip()

    def _world_click(self, event):
        """Samples the clicked block without moving the user's selection."""
        if not self._pending_pick or event.action_id != ACT_BOX_CLICK:
            event.Skip()
            return
        picker = self._pending_pick[2]
        platform, version, force = picker.platform, tuple(picker.version_number), picker.force_blockstate
        item = None
        try:
            if self.canvas.camera.projection_mode == Projection.TOP_DOWN:
                pos, found = self._selection.closest_block_2d(self.world.bounds(self.canvas.dimension).min_y)
            else:
                pos, found = self._selection.closest_block_3d()
            if not found:
                self.status.SetLabel("No block found. Try picking closer.")
                wx.CallAfter(self._return_to_picker, self._pending_pick)
                return
            old = self.world.get_block(*map(int, pos), self.canvas.dimension)
            translator = self.world.translation_manager.get_version(platform, version).block
            sample = translator.from_universal(old.base_block, None, force)[0]
            item = dict(platform=platform, version=list(version), force=force,
                        namespace=sample.namespace, name=sample.base_name,
                        properties={k: v.to_snbt() for k, v in sample.properties.items()})
        except Exception as exc:
            self.status.SetLabel("Could not pick this block.")
            self._log(f"Picking a block failed: {_diagnostic_error(exc)}")
        wx.CallAfter(self._return_to_picker, self._pending_pick, item)

    def _run_operation(self, event=None):
        """Checks the selection and rules before starting one operation that Amulet can undo."""
        if self._operation_running:
            return
        self._discard_pick()
        dimension = self.canvas.dimension
        selection = self.canvas.selection.selection_group
        limits = None
        try:
            limits = self.world.bounds(dimension)
            selection = _checked_selection(selection, limits)
        except ValueError as exc:
            self._reset_report()
            self._clear_log()
            reason = "Check the selection and build limits."
            if not any(box.volume for box in selection.selection_boxes):
                reason = "Select an area in Amulet first."
            elif limits is not None:
                low, high = limits.bounds
                reason = f"Check the selected area. Valid Y levels: {low[1]} to {high[1] - 1}."
            self._log(f"Operation not started: {reason} {_diagnostic_error(exc)}")
            self._finalize_report()
            _show_dark_message(str(exc), "Advanced Block Replacer", wx.OK | wx.ICON_WARNING, self._plugin_window)
            return
        # The operation and its report use the same copy of the rules, so the
        # reported counts stay paired with the blocks each rule searched for.
        rules = deepcopy(self.rules)
        try:
            compiled = _compile_rules(self.world.translation_manager, rules)
        except ValueError as exc:
            self._reset_report()
            self._clear_log()
            self._log(f"Operation not started: checking replacement rules failed. {_diagnostic_error(exc)}")
            self._finalize_report()
            _show_dark_message(str(exc), "Advanced Block Replacer", wx.OK, self._plugin_window)
            return
        groups, _, exclusions = compiled
        has_patterns = any(patterns for _, _, _, patterns in groups.values())
        clearing = [_action_label(rules[i]) for i in compiled[1] if "clear" in rules[i].get("stored", {})]
        if exclusions or has_patterns or clearing:
            title = "Replace everything except listed blocks?" if exclusions else "Replace blocks using patterns?"
            warnings = []
            if clearing:
                title = "Clear stored contents?"
                warnings.append(", ".join(dict.fromkeys(clearing)))
                warnings.append("The selected contents will be erased. The blocks will stay in place. "
                                "Check your selection and backup first.")
                if _CLEAR_ACTIONS["items"] in clearing:
                    warnings.append("This includes both sides of a double chest when both halves match the rule.")
            if has_patterns:
                warnings.append("A star in a namespace or block name can match many blocks, including air. "
                                "Check the patterns and the selected area before continuing.")
            if exclusions:
                warnings.append("Each 'Everything except' rule can change every block in the selection outside its list, including air. "
                                "Include Air to keep empty spaces. Other rules can still change listed blocks.")
            if len(clearing) < len(compiled[1]):
                warnings.append("Replacing containers can delete their contents.")
            warnings.append("Run the enabled rules?")
            if _show_dark_message("\n\n".join(warnings), title, wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING,
                                  self._plugin_window) != wx.ID_YES:
                return
        generation = self._begin_operation_ui()
        self._reset_report()
        self._clear_log()
        start = perf_counter()
        skipped = [0] * len(rules)
        label = "Replace"
        status = "Operation stopped"
        try:
            failure = None

            def operation():
                nonlocal failure
                try:
                    return (yield from _replace(self.world, dimension, selection, rules, compiled, skipped))
                except BaseSilentException:
                    raise
                except Exception as exc:
                    failure = f"Replacing blocks failed: {_diagnostic_error(exc)}"
                    raise OperationError(f"Advanced Block Replacer: {failure}") from None

            self._log("Advanced Block Replacer Report")
            self._log(f"Enabled rules in this operation: {len(compiled[1]):,}")
            try:
                result = self.canvas.run_operation(operation, "Advanced Block Replacer", label)
            except Exception as exc:
                failure = failure or f"Operation runner failed: {_diagnostic_error(exc)}"
                result = None
            if result is None:
                if failure:
                    status = "Operation failed. Review the report."
                self._log(failure or "Operation cancelled or stopped. No completed report.")
                return
            counts, scanned, unchanged, missing, discarded = result
            duration = perf_counter() - start
            status = f"Blocks changed: {sum(counts):,} in {duration:.2f} s"
            self._log(f"Blocks scanned: {scanned:,}")
            self._log("")
            self._log("Changes by rule")
            for i, rule in enumerate(rules):
                if rule["enabled"] and rule["find"]:
                    # Rule numbers connect the totals to the list without copying custom names or property values.
                    mode = "Except" if rule.get("exclude") else "Find"
                    patterns = sum("*" in item["namespace"] or "*" in item["name"] for item in rule["find"])
                    names = f"{mode} entries: {len(rule['find'])}  |  Patterns: {patterns}"
                    action = _action_label(rule, for_report=True)
                    keep = "  |  Keep placement" if rule["keep"] else ""
                    self._log(f"Rule {i + 1}  |  {names}  |  {action}{keep}  |  Changed: {counts[i]:,}")
                    if skipped[i]:
                        self._log(f"  Protected or unreadable: {skipped[i]:,}")
            self._log("")
            self._log(status)
            self._log(f"Already identical: {unchanged:,}  |  Missing chunks: {missing:,}")
            self._log(f"Stored block data removed: {discarded:,}")
        finally:
            self._finalize_report()
            self._finish_operation_ui(status, generation)


# Amulet discovers this module-level registration directly.
export = dict(name="Advanced Block Replacer", operation=AdvancedBlockReplacer)
