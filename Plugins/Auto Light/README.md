# Auto Light

Auto Light is an Amulet Map Editor operation plugin for placing light sources across selected Minecraft Bedrock Edition world regions. It is intended to reduce repetitive lighting work in caves, tunnels, farms, builds, underground spaces, testing areas, and other large selections.

## Main Features

* Places torches, lanterns, copper lights, decorative light blocks, End Rods, invisible Light Blocks, or firefly bushes.
* Can detect existing lights within a fixed distance using Legacy Light Radius.
* Can estimate how far recognized Minecraft Bedrock Edition light sources reach, based on their brightness and saved state.
* Includes spread placement and regular row / grid spacing.
* Supports floor, wall, and ceiling attachment rules where appropriate.
* Can replace approved grass, flowers, and other small decorative plants at placement positions.
* Handles connected plant halves so supported tall plants are not left incomplete or floating.
* Keeps block selection available while the floating window is open.
* Uses a resizable custom floating window with a compact launcher in Amulet's Operations panel.
* Includes an optional visual light-source selector using Minecraft textures saved by Amulet. If the textures are unavailable, the selector shows text instead.
* Remembers the main-window size, Manage Plugin Files window size, report-console visibility, and whether the visual selector is enabled.
* Saves settings automatically and includes local settings-management tools.
* Includes a built-in operation report with warnings, timing, and placement details.

## Installation

1. Download one Auto Light `.py` file from this folder or the repository's [Releases](https://github.com/ZeroTraceAPI/Amulet-Utility-Plugins/releases) page.
2. Move the file into:

```text
%LOCALAPPDATA%\AmuletTeam\AmuletMapEditor\plugins\operations
```

3. Restart Amulet Editor.
4. Open a world, navigate to the Operations tab, and refresh the plugin list if necessary.

## Commented and Uncommented Files

The repository includes two editions of Auto Light. Release assets contain only the uncommented edition:

* **Uncommented:** Recommended for normal use in Amulet. It is the smaller file, without explanations in the code.
* **Commented:** Recommended for anyone who wants to read, learn from, or edit the code. It includes explanations of how the code works, so the file is larger.

Both versions are intended to work the same way in Amulet. The difference in loading speed is normally very small.

Install only one version at a time. Installing both can make the plugin appear twice in the Operations tab.

## Basic Use

1. Create a backup of the world before making any changes in case you change your mind.
2. Open a Minecraft Bedrock Edition world in Amulet.
3. Open **Auto Light** from the Operations tab. Its floating window opens automatically. Use the small launcher in the Operations tab to bring the window forward or reopen it.
4. Select the area that should be checked.
5. Choose a light type and detection mode.
6. Adjust spacing and the placement options shown for that light type.
7. Select **Place Lights**.
8. Review the built-in report before saving the world.

## Light Types

Supported light types:

* Torch
* Soul Torch
* Copper Torch
* Lantern
* Soul Lantern
* Copper Lantern
* Exposed Copper Lantern
* Weathered Copper Lantern
* Oxidized Copper Lantern
* Copper Bulb
* Exposed Copper Bulb
* Weathered Copper Bulb
* Oxidized Copper Bulb
* Sea Lantern
* Firefly Bush
* Glowstone
* Shroomlight
* Ochre Froglight
* Verdant Froglight
* Pearlescent Froglight
* Crying Obsidian
* Jack o'Lantern
* End Rod
* Light Block

Copper lanterns and bulbs can optionally use waxed variants. Copper bulbs can also be placed in their lit state. Froglights are placed upright, and Jack o'Lanterns face north. End Rods emit light level 14 and can point away from floors, walls or ceilings. Light Blocks provide invisible lighting with a brightness slider from 1 to 15 (15 by default). Their icon reflects the selected brightness when the texture is available.

Some lights are unavailable in older worlds. If Amulet cannot place the selected light correctly in your world version, Auto Light stops before making any changes.

## Detection Modes

### Legacy Light Radius

Legacy mode checks for recognized pre-existing light-source blocks within one fixed radius. The source's actual brightness is ignored, so weak and strong sources use the same selected distance.

This remains the default mode and is useful when a predictable fixed-distance rule is preferred.

### Calculated Light Coverage

Calculated coverage estimates how light from recognized Minecraft Bedrock Edition light sources gets weaker with distance in open space. Stronger sources cover farther than weaker sources, supported active and inactive states are considered, and lights placed during the current operation contribute to later placement decisions.

The strongest nearby source is used. Light values are not added together. When Auto Light replaces an existing light, it no longer uses the old light for later placement decisions.

Calculated coverage is an estimate, not a full Minecraft lighting simulation. It does not currently account for walls, slabs, stairs, or other blocks that reduce or block light. Use Legacy Light Radius when fixed and fully predictable spacing is more important than estimates based on brightness.

### Inactive Light Sources

**Treat inactive light sources as lit** is enabled by default. This helps prevent permanent lights from being placed next to lamps, bulbs, campfires, furnaces, candles, and other light sources that may be turned on later.

Turn it off to use the current saved state of supported light sources instead.

## Placement and Spacing

**Light Spacing** controls the minimum gap between lights placed during the current operation.

* In row / grid mode, the value means the number of blocks skipped before the next placement. A value of 5 skips five blocks and places on the sixth.
* In spread mode, it controls the spread-distance rule.

Additional controls appear when relevant:

* **Allow floor torches**
* **Allow wall torches**
* **Allow floor lanterns**
* **Allow ceiling lanterns**
* **Allow floor End Rods**
* **Allow wall End Rods**
* **Allow ceiling End Rods**
* **Waxed copper variants**
* **Lit copper bulbs**
* **Only place on air**
* **Replace plants / grass with lights**

Torches, lanterns and End Rods check the surface they will attach to. End Rods prefer floors, then walls, then ceilings when multiple enabled surfaces are suitable. For example, a torch can stand on an upper slab, but not on a lower slab. Lanterns can hang from vertical chains. Some partial or unusual blocks are skipped when their support is uncertain.

Light Blocks are placed only in air, regardless of the two replacement options. They do not replace plants, liquids, existing Light Blocks or other blocks.

When plant replacement is enabled, Auto Light only replaces plants on its approved list, including short grass, dry grass, flowers, and older two-block plants. Most crops, saplings, and unfamiliar plants are left alone. Tall seagrass and other supported two-block plants are left alone when only one half is selected. Auto Light leaves lower cactus, bamboo, kelp, and big dripleaf stems alone when another part of the plant is above them. Replacing an approved underwater plant can also remove the water in that block.

## Settings and Reports

Settings are saved automatically to:

```text
%LOCALAPPDATA%\AmuletTeam\AmuletMapEditor\Config\plugins\edit_plugins\Auto Light.config
```

**Manage Plugin Files...** can save, reset, repair, import, export, delete, or open the folder for the config file. Settings the plugin does not recognize are kept where possible for compatibility.

The built-in console reports:

* Active settings and selection details
* Recognized light-source information
* Placement and skip totals
* Missing or unavailable chunks
* Warnings and operation timing
* Performance information

Use **Save Report** to save the latest report as a text file (UTF-8).

## Things to Consider

* Auto Light is designed for Minecraft Bedrock Edition worlds.
* Calculated coverage estimates recognized block light and should not be treated as an exact copy of Minecraft's complete lighting engine.
* Unavailable selection or neighboring chunks are skipped safely and reported instead of stopping the entire operation.
* If any part of your selection extends outside the build limits of the dimension, Auto Light stops before making changes. Light detection and support checks also stay within those limits.
* When selection boxes overlap, the same block positions are not processed repeatedly.
* Large selections may take time depending on world data, settings, and system performance.
* Review the result in Amulet and keep the backup until you are satisfied with the changes.

## Screenshots

Screenshots and preview media are available in [`Media/Auto-Light`](../../Media/Auto-Light).

## Support and Contact

Report problems through [GitHub Issues](https://github.com/ZeroTraceAPI/Amulet-Utility-Plugins/issues) and include the Auto Light version, Amulet version, Minecraft Bedrock Edition version, settings used, and the saved report when relevant.

If you do not want to create a GitHub account, contact the maintainer at `ZeroTraceAPI@proton.me`. Email support is not guaranteed, but reasonable project-related messages are welcome.

The official source is the [Amulet Utility Plugins GitHub repository](https://github.com/ZeroTraceAPI/Amulet-Utility-Plugins).
