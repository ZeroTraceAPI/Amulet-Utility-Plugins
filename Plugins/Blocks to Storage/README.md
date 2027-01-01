# Blocks to Storage

Blocks to Storage collects blocks from a selected Minecraft Bedrock Edition region in Amulet Map Editor and stores the resulting items in chests, barrels or shulker boxes. It is useful for clearing terrain and structures while keeping the materials for later use.

## Main Features

* Single and double chests, barrels and colored shulker boxes with adjustable vertical stacks.
* Alphabetical sorting, separate item groups, adjustable spacing and regular or glow item-frame labels.
* Optional packing into shulker boxes inside chests or barrels to reduce the number of storage blocks needed.
* Support for many modern, older and imported block variants, including blocks with different placed and inventory names.
* Fast scanning and clearing, saved settings and detailed export reports.
* A resizable floating window with optional Minecraft texture selectors for containers and colors. Text is shown if the cached textures are unavailable.
* Remembers your main window size, file manager size and whether the console was visible. It also remembers whether you prefer icons or text.

## Installation

Download one Blocks to Storage `.py` file and follow the [repository installation instructions](../../README.md#plugin-installation-and-compatibility).

Install only one edition. The uncommented edition is recommended for normal use. The commented edition explains the code. The compressed edition saves the most space but takes longer to load.

## Before You Run It

> [!WARNING]
> Back up your world before using Blocks to Storage. It clears the selected area, including blocks skipped during conversion unless protected. Existing container contents are not collected as separate items.

The selection is both the source area and the available storage area. It must contain enough room for the resulting containers. Overlapping selections are counted once. Unselected gaps, ungenerated chunks and protected positions are not used for storage.

The operation stops before clearing if storage does not fit, the selection extends outside the dimension's build limits, or required chunk data cannot be read. If an error interrupts world editing, the plugin reports it to Amulet so the last undo point can be restored. An item-frame label that cannot be prepared may be skipped without stopping the export.

## Basic Use

1. Open a Minecraft Bedrock Edition world in Amulet and select the area you want to clear.
2. Open **Blocks to Storage** from the Operations tab. Its floating window opens automatically. Use the small launcher in the Operations tab to bring the window forward or reopen it.
3. Choose a storage container, layout and any additional options.
4. Review the **Safety** settings, then select **Scan & Store**.
5. Review the report and inspect the storage in Amulet before saving. Check important exports in Minecraft, especially item frames and nested shulker boxes, and keep your backup until you are satisfied with the result.

## Storage Options

### Storage Container

| Container | Slots |
| --- | ---: |
| Single chest | 27 |
| Double chest | 54 |
| Barrel | 27 |
| Shulker box | 27 |

Select **Use double chests** with Chest to use connected 54-slot containers. Shulker boxes have a selectable color.

**Vertical stack height** controls how many containers are stacked before starting a new line (default 8, maximum 40, limited by the selection height).

### Sorting and Separated Groups

**ABC item order** sorts items by their Minecraft Bedrock Edition display names where available, with known names or readable identifiers as a fallback. Disable it to keep first-seen scan order. Sorting changes organization only, not item data or quantities.

**One block type per storage group** keeps each resulting item type in its own sequence of containers. Set **Spacing between separated groups** from 0 to 8 blocks (default 1). **Add item frames for separated groups** labels the first container of each group. Valuable groups may receive glow item frames.

Group spacing, double-chest pairs and the two blocks of front clearance reserved for item frames can increase the room needed for storage.

### Nested Shulker Storage

**Pack into shulker boxes inside storage** places filled shulker-box items inside the generated chests or barrels. This option is unavailable when Shulker Box is the outer storage container.

* **Balanced - large groups only:** Packs groups needing more than 27 slots into shulker boxes and leaves smaller groups directly in storage.
* **Compact - all groups:** Uses shulker boxes for almost every group to reduce the space needed.

Choose a nested shulker color if desired. Shulker-box items themselves are never packed inside other shulker boxes. If your selection contains shulker boxes, choose Chest or Barrel storage. The operation stops before clearing if Shulker Box storage is selected.

## Safety and Performance

* **Preserve bedrock:** Enabled by default. Keeps bedrock in place and prevents storage from using those positions.
* **Include unusual blocks:** Disabled by default. Allows supported technical or normally unobtainable item forms. Leave disabled for normal survival-friendly exports. Unsupported or unsafe item forms may still be skipped when enabled. Nether portals and infested blocks are excluded by default, including their older identifiers.
* **Show large selection warning:** Enabled by default for selections estimated at 500,000 blocks or more. Large exports may require extra time and memory.
* **Fast direct chunk scan** and **Fast direct chunk clear:** Enabled by default. Scan repeated block states and clear selected chunk regions together where safe, preserving protected block data. Repeated conversion decisions can also be reused during auditing and candidate recording. Unclear identities are checked using Amulet's safer lookup methods. The fast methods fall back to safer methods where supported. Ungenerated chunks count as air and remain unchanged.

## Block-to-Item Conversion

Placed blocks do not always have the same names or quantities as inventory items. The plugin uses built-in state and identity rules and known item corrections first, then optional user-approved local rules, then plugin-reviewed Amulet conversion fallbacks when enabled. **Use plugin-reviewed conversion fallback** is enabled by default.

Examples:

* Double slabs normally produce two matching slab items. With unusual blocks enabled, supported double slabs may instead retain their unusual item form.
* Beds, including straw beds, count as one item rather than separate head and foot items. Supported double-height plants are counted from their lower half; tall seagrass also counts once when both halves are selected.
* Candles, sea pickles, pink petals, wildflowers, leaf litter and snow layers are counted by the number of pieces or layers represented. Full snow blocks remain separate. Powder snow is stored as one filled powder snow bucket per block, including the bucket.
* Older stone, dirt, sand, wood, plant, slab and colored-block variants retain their material or color where supported and use the inventory format for the world version. Logs, wood with bark on all sides and stripped wood remain distinct. Fence, stone brick, sandstone, prismarine, quartz, anvil, coral and skull variants are preserved where their identities can be read. Shulker boxes retain their color, including older color variants.
* Signs, hanging signs, banners and straw beds use stacks of up to 16 items. Regular beds, shulker boxes and powder snow buckets use one slot per item.

The plugin also handles many stairs, walls, doors, signs, coral, copper, sulfur and cinnabar variants. Imported Java Edition blocks and translated data are supported only when the matching Bedrock Edition item can be safely identified.

Some blocks have no safe inventory equivalent, and Amulet may normalize states before the plugin reads them. Unsupported or unidentified items are skipped by default to avoid empty or ghost slots and unsafe item data. The report distinguishes intentional safety skips from unresolved conversions. Source-block and item counts can therefore differ.

## Settings and Reports

The plugin saves your settings automatically in this file.

```text
%LOCALAPPDATA%\AmuletTeam\AmuletMapEditor\Config\plugins\edit_plugins\Blocks to Storage.config
```

### Manage Plugin Files

Open **Manage Plugin Files...** and hover over an action to see what it does. Select an action and choose **Continue**, or double-click the action. After each action, you can choose another one. Select **Close** or press **Esc** to leave the file manager.

* **Save current settings now** saves the settings shown in the plugin.
* **Open settings folder** shows where the plugin saves your settings. **Open plugin folder** shows where the plugin is installed.
* **Export settings...** saves a backup to a file you choose. You can export the settings shown in the plugin even if you have no settings file yet.
* **Import settings...** replaces your saved settings with the backup you choose and applies the settings the plugin recognizes.
* **Repair settings file** tries to recover settings from a damaged file.
* **Reset settings to defaults** replaces your saved settings with the defaults.
* **Delete selected files...** lets you choose which files to remove. Deleting the settings file returns the plugin to its defaults.

If the plugin cannot read your existing settings file, it stops the export to protect your backup. Check that you can open the file or try **Repair settings file**, then export again.

The plugin keeps settings it does not recognize whenever possible. Where supported, it writes settings and local data to a temporary file before replacing the original.

### Report Console

The built-in console reports source and item counts, conversion and display-name sources, skip reasons, protected and unavailable positions, storage, nested shulker and item-frame totals, and scan, clear, placement and total times, including fast-method fallback results.

**Save Report** saves the latest report as a UTF-8 text file. **Hide Console** hides the report without clearing it. **Show Console** brings it back. You can select and copy text. When the themed scrollbars are available, hold **Shift** and use the mouse wheel to read across long lines.

**Selection span** tells you how wide, tall and deep your selection is.

**Is an item frame empty or showing the wrong item?**

Turn on **Include item frame label audit in report** before you run the plugin. The report pairs each frame with its chest or other container.

* **Storage** and **Frame** show positions inside your selection. The corner with the lowest X, Y and Z is `(0, 0, 0)`. A frame at `(0, 0, 1)` is one block from that corner in the positive Z direction.
* **Planned slots** tells you how many slots the plugin expected to fill. For example, `30 of 54` means 27 slots in one half of a double chest and 3 in the other. **Storage** points to the left half. Open the chest in the game to check what it holds.

**What does Other ID 1 mean?**

The plugin uses a label like **Other ID 1** for a name it doesn't recognize. The same label means the same name throughout that report. The number may change the next time you run the plugin.

If the plugin skips a conversion rule, look for the reason and, when available, the line number. The report leaves out the rule itself and text from your language file.

**Before sharing a report or screenshot**, hide private details. For example, a file path in the Amulet console may show your username. Share only the lines that help explain the problem. Never send passwords or secrets.

In **Diagnostics**, leave optional audits, candidate recording and **Advanced Diagnostics** disabled for ordinary exports. **Attempt unresolved item writes** should also remain disabled for normal use because unresolved items may produce empty or ghost slots. The conversion comparison audit distinguishes early conversion observations from the final plan, including planned items, unresolved items and skipped positions. These counts do not verify saved inventory contents.

<details>
<summary>Optional display-name and conversion files</summary>

In **Manage Plugin Files...**, **Create selected files...** creates missing files without replacing existing ones. **Update names from file** adds missing block and item names from `en_US.lang` to `Found Entries.BTSP` and keeps existing names.

| File | Purpose |
| --- | --- |
| `Found Entries.BTSP` | Stores discovered names and safe identity information. Works independently of the optional language file. |
| `Conversion Entries.BTSP` | Contains user-approved conversion rules read when enabled. Built-in verified rules take priority. The plugin does not automatically write active rules. |
| `Conversion Candidates.BTSP` | Records possible conversions for review. Entries do not affect exports or become active rules automatically. |
| Minecraft `en_US.lang` | Optional fallback for missing names and supported identities. Built-in information takes priority. |

The installed language fallback and automatic detection are disabled by default. Detection checks known Minecraft for Windows installation locations only; you can also select the language file manually. The plugin does not search entire drives or send data online. Normal exports can continue if optional files are missing, empty, malformed, unavailable, read-only or too large. Malformed files are kept rather than silently replaced. The plugin-created cache can optionally be updated from the language file.

</details>

## Screenshots

Screenshots and preview media are available in [`Media/Blocks-to-Storage`](../../Media/Blocks-to-Storage).

## Support and Contact

Report problems through [GitHub Issues](https://github.com/ZeroTraceAPI/Amulet-Utility-Plugins/issues). Tell us which versions of Blocks to Storage, Amulet and Minecraft Bedrock Edition you use. Include the settings and report lines that help explain the problem. If an item was wrong or missing, tell us which block you started with and what you got.

If you'd rather send an email, see [Contact](../../README.md#availability-contact-and-contributing).
