# Advanced Block Replacer

Advanced Block Replacer changes several kinds of blocks in one Amulet Map Editor operation. Each rule can replace matching blocks or clear their contents while keeping the blocks in place.

## Main Features

* Several original blocks can share a replacement. Different rules can use different replacements.
* Each position in the selection changes at most once, even if selection boxes overlap.
* The block picker lets you search by name, sample a block from the world and choose which properties matter.
* A star in a namespace or block name lets one entry match a whole group of blocks.
* The report shows how many blocks each rule changed and how many chunks were missing.
* Remembers your main window size, file manager size and whether the console was visible.

## Installation

Close Amulet and put one Python file in the operations folder. Use `Advanced_Block_Replacer.py` for normal use or `Advanced_Block_Replacer_commented.py` to read explanations alongside the code. Both provide the same controls.

The Windows operations folder is `%LOCALAPPDATA%\AmuletTeam\AmuletMapEditor\plugins\operations`. Create the folder if needed. Restart Amulet and open a world.

## Basic Use

> [!WARNING]
> Back up your world first. Replacing a block can remove an extra layer such as water. Removing a container can delete its items. Removing a sign can delete its text.

Open **Advanced Block Replacer** from the Operations tab. Its floating window opens automatically. Use the small launcher in the Operations tab to bring the window forward or reopen it.

1. Select an area in the 3D Editor. If any part extends outside the dimension's build limits, the plugin stops before scanning and shows the valid Y levels. Adjust the selection and try again.
2. Click **Add block** under **Find**. Choose a block and click **Save**. Repeat to give several blocks the same replacement.
3. Click **Choose block**, pick a replacement and click **Use block**. The button then reads **Edit**. To remove the blocks matched by the rule, click **Use air**.
4. For a different replacement, click **Add rule** under **Rules**, then fill in both sides of the new rule.
5. Click **Replace** to apply all enabled rules in one operation.
6. Review the report and inspect the result before saving the world. One Undo reverses the completed batch.

For example, these three rules can run together.

| Rule | Find | Replace with |
| --- | --- | --- |
| 1 | Grass Block, Stone | Dirt |
| 2 | Copper Ore | Coal Ore |
| 3 | Web | Lava |

## Finding and Editing Blocks

Double-click a **Find** entry to edit it. **Save** changes only that entry. **Cancel** leaves the list unchanged. To keep the original and add another block, click **Add block**. Changing the replacement or a rule option keeps the selected Find entry highlighted.

Type part of a name to narrow the list. For example, type `grass` to see names containing those letters. Choose each block you want with **Add block**. Without a star, saving adds only the selected block. Typing a complete name selects that block. For example, typing `stone` selects Stone even if Red Sandstone was selected. Clicking the selected name again keeps its property values.

The picker uses the names for the chosen game edition and version. For example, a cobweb can appear as `web` in Minecraft Bedrock Edition. The picker fills in **Namespace** when you choose an edition.

**Pick from world** lets you click a block in the editor and review it in the picker. Press Esc in the editor to return to the same picker with your search and property choices intact. Press Esc with a dropdown open to close just the list.

### Finding one block or a group

For ordinary Stone, click **Add block**, leave **Namespace** alone and type `stone` in **Block name**. Select Stone and click **Save**. You do not need a star or a colon.

For a group of blocks, change just what you type in **Block name**. A star (`*`) stands for any number of characters, including none. If you use File Explorer, think of `*.png` for files ending in `.png`. Here, `*_stairs` finds block names ending in `_stairs`. Only the star works as a wildcard. Capital letters and underscores matter.

For standard blocks in Java Edition or Bedrock Edition, leave **Namespace** set to `minecraft`. Pick **one** example below.

| What you want | Type in Block name | Examples |
| --- | --- | --- |
| Just Stone | `stone` | Stone only, excluding Sandstone |
| Names starting with `oak_` | `oak_*` | `oak_log`, `oak_planks` |
| Names ending in `_stairs` | `*_stairs` | `oak_stairs`, `birch_stairs` |
| Names containing glass | `*glass*` | `glass`, `glass_pane`, `tinted_glass` |

For example, type only `oak_*` and click **Save**. The rule shows `minecraft:oak_*` because it displays the two fields together. The plugin supplies the colon. You can save a pattern even if the picker shows only the text you typed. The plugin checks the blocks in your selection when you click **Replace**.

**Universal** fills in `universal_minecraft`. Leave that in place and use names from its list. For example, Universal can group oak and birch stairs under `stairs`. Searching for `*_stairs` would miss the plain name `stairs`.

### When to change Namespace

The namespace tells Amulet which group of block names to use. Change it first, since doing so refreshes the name list. These are separate options.

* **Stone in every namespace.** Enter `*` in **Namespace** and `stone` in **Block name**. The rule shows `*:stone`. This includes blocks named `stone` from add-ons as well as ordinary Stone.
* **All blocks in one add-on namespace.** Use **Pick from world** to check the namespace of a block you recognize. Enter that namespace in **Namespace** and just `*` in **Block name**. If the namespace were `example`, the rule would show `example:*`. Use the actual name from your world.

To clear matching blocks, use **Find** and choose **Use air**. Try a small area first. Amulet can only match names that survive translation, and multiple add-ons can share a namespace. Replacing blocks does not uninstall a pack.

**Except** reverses which blocks this rule changes. For example, `*_stairs` in **Except** leaves matching stairs alone while other blocks, including air, can change. Putting a star in both fields in **Find** can replace every main block Amulet can translate, including air.

For a pattern, leave the property rows empty to include all variations. In Java Edition, try `*_stairs` with `half` set to `"top"` for upside-down stairs only. **Any values** clears the property restrictions and keeps the name pattern. Choose a single replacement without a star, then review the rule before confirming.

Before switching to a copy of the plugin without name pattern support, restore settings saved before you added patterns. If an **Except** rule reads a star as ordinary text, it can replace blocks you meant to keep.

## Replacing Everything Except Listed Blocks

Check **Replace everything except listed blocks** to turn **Find** into **Except** for that rule. Add at least one block to leave out. A block stays out of this rule if it matches any entry, including the property choices for that entry. Choose **Any values** to leave out every variation of a block.

For example, to clear a selection around a stone path, list **Stone** and choose **Use air**. Click **Replace** and review the warning before continuing. To fill the area around the path with Dirt while keeping empty spaces, list both **Stone** and **Air** and choose **Dirt**.

Air counts as a block. Leaving it off the list can fill empty rooms. Other rules can still change listed blocks. Put specific replacements first and a broad rule last so the first match does what you expect.

## Protecting blocks or clearing their contents

Open **Stored data...** on the rule you want to change. The choices apply to that rule only. By default, **Replace blocks** has no protection. **Protect** means "leave these blocks and their contents alone."

### Which chests should I keep?

Add Chest under **Find**. Choose **Any values** to include every facing direction. Pick one of these examples.

| What you want | Action | Protect containers | Replacement |
| --- | --- | --- | --- |
| Remove empty chests and keep the ones holding items | Replace blocks | With items | Use air |
| Remove chests holding items and keep empty ones | Replace blocks | Without items | Use air |
| Keep every chest and empty its inventory | Clear items only | Unavailable | None needed |
| Turn empty chests into barrels | Replace blocks | With items | Choose block, then Barrel |

Click **Save** to apply the choices to the rule. Check the other enabled rules, then click **Replace** to run them. Clearing contents asks for confirmation. Removing a filled chest or clearing its inventory deletes the items. Back up your world first.

### What the choices cover

* **Protect containers** checks items in single and double chests (including trapped and copper chests), barrels, shulker boxes, hoppers, dispensers, droppers, furnaces, blast furnaces, smokers and brewing stands. **Clear items only** empties the item slots, including fuel slots. It leaves other details such as custom names alone.
* **Protect signs** checks both sides when available. A message on the back counts as text. Choose **With text** to keep written signs or **Blank** to keep blank ones. **Clear sign text only** erases the writing on both sides. This includes standing, wall and hanging signs.
* **Protect command blocks** checks the command in impulse, chain and repeating command blocks. **Clear commands only** erases the command. It leaves the block, its settings and any previous output in place. Clearing a command can interrupt a chain.
* **Protect all** skips the entire group. **Protect other blocks with stored data** skips blocks outside these three groups if Amulet provides a separate data record, such as a banner's patterns. It does not cover player inventories or data Amulet cannot see.

### Double chests

For a content check or **Clear items only**, select both halves and choose **Any values** for Chest under **Find**. For trapped chests, add Trapped Chest too. You can select the halves in separate boxes. Both must match the same rule.

* **With items** keeps the whole double chest if either half holds even one item.
* **Without items** keeps the chest only if both halves are empty. If either half has items, replacing the chest affects both halves and can delete those items.
* **Clear items only** empties both halves and keeps them connected. The report counts changed blocks. If only one half had items, it shows one change.

For example, to remove only empty chests, choose **With items** and **Use air**. A double chest with all its items on the right stays intact. An empty double chest becomes two air blocks.

When checking or clearing items, the rule skips a double chest if a half is outside the selection, the link cannot be verified or the two halves match different rules. For a replacement chest, choose a single chest as the destination. Choosing a specific left or right half skips the pair.

### Copper chests

For all copper chests, leave **Namespace** set to `minecraft` and type `*copper_chest` in **Block name**. Choose **Any values**. This includes copper, exposed, weathered and oxidized chests and their waxed versions. The star also matches any other name ending in `copper_chest`. For just one finish, enter its exact name, such as `waxed_weathered_copper_chest`. Choose a game version that lists the blocks in your world.

In Universal, choose Chest and check the material. Ignoring all properties here can also include wooden chests. For double copper chests, select both halves. If Amulet shows a link on only one side, the plugin checks where it points and compares the material and facing. Two chests next to each other do not count as a pair without a link.

### Protecting unfamiliar blocks

For a replacement rule, check **Protect other blocks with item lists** to leave unfamiliar blocks alone when Amulet shows an item list, even an empty one. For example, this can keep a crafter or an add-on storage box while allowing a banner to be replaced. The option is off by default. It works separately from **Protect containers** and never clears an unfamiliar inventory.

This checks lists named `Items` or `items` in the block's data or its `utags` section. A list can have another purpose. Blocks that hide their inventory or use another format can be missed. **Protect other blocks with stored data** covers more blocks, including those with a separate record but no visible item list. Back up your world before using broad replacements.

### Other safeguards

Content checks and clear actions skip containers with pending loot and records the plugin cannot read reliably. An empty container needs a readable empty inventory. **Protect none** allows ordinary replacement of a selected half on its own, even if the contents cannot be checked.

A clear action only matches its own group. For example, **Clear items only** leaves signs available to later rules. Saving a clear action removes that rule's replacement and protection choices. To replace blocks again, select **Replace blocks**, save and choose a replacement.

The first matching rule wins. If it protects a chest, a later rule cannot remove that chest. Put protective rules above broad replacements. With **Except**, the list still names the blocks to leave out.

Before switching to a copy of the plugin without **Stored data...**, restore settings saved before you used these options. Older copies can ignore protections.

## Properties

Each property describes a detail such as direction or placement. In **Find**, choose `*` to ignore one detail or click **Any values** to ignore all the listed choices. For example, match upside-down stairs facing any direction by setting `upside_down_bit` to `1b` and `weirdo_direction` to `*`. Other specified properties still apply. The same property choices work in **Except**. A property star never changes which names match.

The replacement normally uses the values in its picker. **Keep matching placement properties** lets each original block supply supported details such as the direction and upper or lower half of stairs when Amulet recognizes both blocks as the same family. This overrides the corresponding destination choices. Leave it off to set those values yourself.

For example, changing acacia stairs to oak stairs keeps each step facing the same way. Slabs keep their top, bottom or double placement. Doors, trapdoors and fence gates can keep their open and powered states. Gates can also keep their position in a wall. Fences and walls can keep their connections. Leaves can keep the settings that affect whether they decay.

Straight and sloping rails can keep their shape when you switch rail types. If a curve will not fit the new rail, the replacement uses the shape you chose. The game may recalculate connections, power or leaf decay after the change.

Stairs, single slabs, fences, walls and trapdoors can keep a single layer of water when you change material within the same family. An extra layer already on the replacement takes priority. Other layers can be lost. The details available depend on the game edition and block.

### Entering properties by hand

For a name pattern or a block outside the list, use one row per property. Type its name on the left and its value on the right. For example, `1b` is a number stored as a byte, while `"1"` is text. The value shown beside the row tells you how the picker reads it.

In **Find**, a bare `*` matches any value. To match an actual star character, type `"*"`. **Any values** also works on manually entered rows. For the replacement, enter the value you want to place.

If a name is missing or repeated, or a value cannot be read as entered, the picker identifies the row and keeps your entries so you can correct it. Check that your world supports the block and properties you chose.

## Rule Order and Saved Settings

Select a row under **Rules** to edit it. When a line is too long, drag the bar below the list or use the left and right arrow keys to read the rest. Duplicate a row to reuse its settings. Move rules up or down to change priority. Clear **Use this rule** to skip a row. Empty rows have no effect. A replacement rule needs both sides. A clear action needs only the list of blocks.

Only the first enabled match applies to each original block. For example, Stone to Dirt and Dirt to Stone swap the two materials in one operation. The second rule checks the blocks that were originally Dirt.

A match still takes priority if it leaves a block unchanged. For example, if Stone to Stone comes before Stone to Dirt, ordinary Stone stays Stone. The report lists these matches under **Already identical**. Only changed blocks count toward the rule total.

The plugin remembers your rules, the selected rule and the highlighted **Find** entry in that rule. Selecting a rule changes which one you are editing. **Replace** still runs all enabled rules.

**Add block**, **Edit block** and **Replacement block** share one size. Resize any of them to set it. **Cancel** keeps the new size and discards your block edits. On smaller displays the picker fits the available space.

## Settings and Reports

The plugin saves your settings automatically in this file.

```text
%LOCALAPPDATA%\AmuletTeam\AmuletMapEditor\Config\plugins\edit_plugins\Advanced Block Replacer.config
```

### Manage Plugin Files

Open **Manage Plugin Files...** and hover over an action to see what it does. Select an action and choose **Continue**, or double-click the action. After each action, you can choose another one. Select **Close** or press **Esc** to leave the file manager.

* **Save current settings now** saves the settings shown in the plugin.
* **Open settings folder** shows where the plugin saves your settings. **Open plugin folder** shows where the plugin is installed.
* **Export settings...** saves a backup to a file you choose. You can export the settings shown in the plugin even if you have no settings file yet.
* **Import settings...** replaces your saved settings with the backup you choose and applies the settings the plugin recognizes.
* **Repair settings file** tries to recover settings from a damaged file.
* **Reset settings to defaults** replaces your saved settings with the defaults.
* **Delete settings file** removes the saved file and returns the plugin to its defaults.

If the plugin cannot read your existing settings file, it stops the export to protect your backup. Check that you can open the file or try **Repair settings file**, then export again.

Your settings include your rules. Importing a backup replaces your current rules. Resetting or deleting settings removes them. To keep a copy, choose **Export settings...** first.

### Report Console

**Save Report** saves the latest report as a UTF-8 text file. **Hide Console** hides the report without clearing it. **Show Console** brings it back. You can select and copy text. When the themed scrollbars are available, hold **Shift** and use the mouse wheel to read across long lines.

Under **Changes by rule**, look for the rule number. **Rule 2** means the second rule in the list when you ran the plugin, even if you moved it later.

Each line shows what the rule did, what it protected and how many blocks it changed. **Patterns** counts the names in **Find** or **Except** that use `*`. The report leaves out custom names, block settings and the dimension name.

**Before sharing a report or screenshot**, hide private details. For example, a file path in the Amulet console may show your username. Share only the lines that help explain the problem. Never send passwords or secrets.

## Before Saving Your World

The count for each rule includes positions where only the contents changed. **Protected or unreadable** counts positions the rule skipped. Clearing contents keeps the record and does not count as removing it. **Already identical** counts matching blocks that already had the intended result.

The count next to **Stored block data removed** refers to records such as a chest inventory. A chest full of items can count as a single record.

The operation uses existing chunks in the current dimension and skips missing chunks. It matches the main block through Amulet's translation system. Available names and properties depend on the selected game version. Choose blocks your world supports. The picker can offer newer blocks that an older world cannot store. Check both halves of doors and double chests because the operation only changes matching positions inside the selection.

## License

Original material is licensed under the [Open Works Reciprocal License (OWRL), Version 1.0](../../LICENSE).
