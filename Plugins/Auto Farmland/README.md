# Auto Farmland

Auto Farmland is an Amulet Map Editor operation plugin for turning exposed terrain into farmland, planting crops, and adding water safely in selected areas of Minecraft Bedrock Edition worlds.

## Main Features

* Replaces suitable exposed grass blocks with farmland or adds a raised layer of farmland without removing the terrain underneath.
* Supports farmland-only operations, one crop, alternating crop rows, assorted crops, and melon or pumpkin stem layouts.
* Supports a fixed crop growth stage or a repeatable random range of growth stages.
* Chooses the automatic row direction separately for each selection box.
* Detects existing water before planning new irrigation.
* Combines nearby planned water sources when one safe source can cover the same farmland without displacing more crops or requiring more dirt floors.
* Adds open water or waterlogged upper-slab covers when safe positions are available.
* Includes 100 selectable upper-slab types, including sulfur, cinnabar, poplar, wool and concrete variants. Available materials depend on the world version.
* Protects blocks with stored data, such as chests, as well as crops and other useful plants, unsuitable surfaces, and unfamiliar obstacles.
* Checks the completed farm plan before changing blocks. The changes can be undone as one Amulet operation.
* Uses a resizable custom floating window with a compact launcher in Amulet's Operations panel.
* Includes optional crop and slab selectors using Minecraft textures saved by Amulet. If the textures are unavailable, the selectors show text instead.
* Remembers the main-window size, Manage Plugin Files window size, report-console visibility, and whether the visual selectors are enabled.
* Saves settings automatically and includes a built-in operation report.

## Installation

1. Download one Auto Farmland `.py` file from this folder or the repository's [Releases](https://github.com/ZeroTraceAPI/Amulet-Utility-Plugins/releases) page.
2. Move the file into:

```text
%LOCALAPPDATA%\AmuletTeam\AmuletMapEditor\plugins\operations
```

3. Restart Amulet Editor.
4. Open a world, navigate to the Operations tab, and refresh the plugin list if necessary.

## Commented and Uncommented Files

The repository includes two editions of Auto Farmland. Release assets contain only the uncommented edition:

* **Uncommented:** Recommended for normal use in Amulet. It is the smaller file, without explanations in the code.
* **Commented:** Recommended for anyone who wants to read, learn from, or edit the code. It includes explanations of how the code works, so the file is larger.

Both versions are intended to work the same way in Amulet. The difference in loading speed is normally very small.

Install only one version at a time. Installing both can make the plugin appear twice in the Operations tab.

## Basic Use

1. Create a backup of the world before making any changes in case you change your mind.
2. Open a Minecraft Bedrock Edition world in Amulet.
3. Open **Auto Farmland** from the Operations tab. Its floating window opens automatically. Use the small launcher in the Operations tab to bring the window forward or reopen it.
4. Select the terrain and enough vertical space for the intended farmland and crops.
5. Choose the farmland placement mode and crop layout.
6. Configure growth, row direction, stem spacing, and irrigation.
7. Select **Create Farm**.
8. Review the built-in report and inspect the result before saving the world.

## Farmland Placement

### Replace Grass Blocks

When **Replace grass blocks with farmland** is enabled, eligible exposed grass blocks become farmland at their current position. Existing farmland can also remain part of the plan.

The plugin does not dig down to buried grass if the top exposed block is unsuitable. It uses the highest safe exposed block in each selected column.

### Raised Farmland

When grass replacement is disabled, the original support block remains and farmland is placed one block above it.

Raised mode supports:

* **Natural terrain only**, which uses an approved list of full blocks that look like natural terrain.
* **Any safe full block**, which uses recognized full blocks, including double slabs, while rejecting single slabs, other partial blocks, liquids, plants, interactive blocks, unfamiliar blocks, and blocks with stored data.

**Skip isolated raised farmland** can prevent scattered single farmland blocks from appearing across rough terrain.

### Decorative Plants

**Replace decorative plants above targets** allows grass, ferns, flowers, mushrooms and other fungi, moss carpets, and similar decorations on the approved list to be removed when needed.

Existing crops, saplings, berry bushes, cactus, bamboo, productive vines, unfamiliar plants, and other protected blocks are not cleared automatically. Both halves of supported two-block plants, including older tall flowers and double-height grass, are removed together only when their saved states match and the entire plant can be safely removed. Waterlogged plants and other water-bearing blocks are protected so clearing vegetation does not remove irrigation water.

## Crop Layouts

### Farmland Only

Creates farmland without planting crops.

### Single Crop

Plants Wheat, Carrots, Potatoes, or Beetroot across all eligible farmland.

### Alternating Crop Rows

Alternates the selected standard crops by row.

* **Automatic** chooses the longer horizontal axis separately for each selection box.
* **Along X** or **Along Z** uses the chosen direction and row alignment across the selected area.
* When selections overlap, the earlier selection sets the row pattern in the shared columns.

### Assorted Crops

Distributes the selected standard crops using the saved pattern seed. The same seed and world coordinates reproduce the same crop pattern.

### Melon and Pumpkin Stems

Creates dedicated stem rows with neighboring fruit lanes. **Blocks skipped between stems** controls stem spacing from 0 through 2 blocks.

The plugin leaves space for melons and pumpkins to grow and skips stems without a safe space next to them. Raised mode may keep farmland under the fruit rows, while replace mode leaves grass used only for fruit unchanged.

## Growth Settings

Standard crops support:

* **Fixed growth state**, from state 0 through 7.
* **Random growth range**, choosing repeatable random values between the selected minimum and maximum.

The pattern seed controls assorted crop choices and randomized growth. The same seed and coordinates produce the same result, which makes layouts repeatable.

Stem layouts use the selected fixed growth state.

## Irrigation

Auto Farmland checks for existing water within normal farmland hydration range before adding new sources.

When **Add water sources where safely needed** is enabled, the plugin chooses safe positions that supply water to the most farmland still needing it. New water requires suitable surrounding ground and a solid floor, such as a recognized full block or an upper slab. The plugin does not place water in space reserved for fruit. Nearby planned sources can be combined when one source provides the required coverage without reducing crop space or requiring more dirt floors.

**Add dirt floors beneath new water sources** is optional and off by default. When enabled, the plugin can fill air or replace a dry lower slab or stair with ordinary dirt directly beneath a new water source, provided that position is inside the selection. Suitable existing floors are preferred when they provide the same hydration coverage. Waterlogged blocks, blocks with stored data and other unsuitable materials are not replaced. Only the floors needed by the final water placements are changed. Include the block layer below the intended water sources in the selection if you want the plugin to add dirt there.

New water can be placed as:

* **Open Water**
* **Waterlogged Upper Slab**

Waterlogged covers use upper-half slabs with source water stored in the same block position. If a selected slab is needed for new covered irrigation but is not supported by the world version, Auto Farmland reports the problem before changing any blocks.

Initial farmland moisture can be set to:

* **Match planned irrigation**
* **Force dry**
* **Force fully hydrated**

Forced moisture values may later change normally when the world runs in Minecraft.

## Safety and Selection Behavior

Auto Farmland plans first and writes afterward. Before applying the farm, it checks that the relevant source blocks still match the plan. This includes the floors and surrounding ground of new water sources, and existing water used when irrigation is enabled.

The plugin also:

* Requires farmland and crop positions to remain inside the selected height.
* Rejects selections outside the dimension's build limits before scanning, so the operation does not place blocks that cannot be saved.
* Protects blocks with stored data and unsuitable top blocks.
* Checks nearby blocks at the edges of the selection within the dimension's build limits, without changing blocks outside the selected farm.
* Skips unavailable chunks safely.
* Keeps the earlier layout when selection boxes overlap.
* Applies the completed farm as one undoable Amulet operation.

If the selection is too short, blocked, disconnected, or unsuitable for the chosen mode, some columns may be skipped. The report explains why.

## Settings and Reports

Settings are saved automatically to:

```text
%LOCALAPPDATA%\AmuletTeam\AmuletMapEditor\Config\plugins\edit_plugins\Auto Farmland.config
```

**Manage Plugin Files...** can reset, repair, import, export, or delete the settings file and can open the relevant plugin or settings folders.

The built-in report includes:

* Active settings and selection details
* Eligible and skipped surface columns
* Farmland, crop, growth, stem, and fruit-lane totals
* Existing and newly planned irrigation
* Missing or unavailable chunks
* Planning and write timing
* Warnings and validation results

Use **Save Report** to save the latest report as a text file (UTF-8).

## Things to Consider

* Auto Farmland is designed for Minecraft Bedrock Edition worlds.
* Automatic row direction may differ between separate selection boxes by design.
* Existing water sources are used when possible, but safe placement rules can leave some farmland without newly added water.
* Waterlogged slab covers depend on the world and Amulet version correctly saving both the slab and the water in the same position.
* Large or irregular selections may require more planning time.
* Keep the backup until you are satisfied with the changes, even though the operation supports Amulet undo.

## Screenshots

Screenshots and preview media are available in [`Media/Auto-Farmland`](../../Media/Auto-Farmland).

## Support and Contact

Report problems through [GitHub Issues](https://github.com/ZeroTraceAPI/Amulet-Utility-Plugins/issues) and include the Auto Farmland version, Amulet version, Minecraft Bedrock Edition version, settings used, and the saved report when relevant.

If you do not want to create a GitHub account, contact the maintainer at `ZeroTraceAPI@proton.me`. Email support is not guaranteed, but reasonable project-related messages are welcome.

The official source is the [Amulet Utility Plugins GitHub repository](https://github.com/ZeroTraceAPI/Amulet-Utility-Plugins).
