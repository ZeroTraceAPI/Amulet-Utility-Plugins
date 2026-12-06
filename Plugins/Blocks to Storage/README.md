# Blocks to Storage

Blocks to Storage is an Amulet Map Editor operation plugin that collects blocks from a selected Minecraft Bedrock Edition world region and places the resulting items into storage instead of permanently discarding them.

The plugin scans and counts the selection, converts supported placed blocks into safe inventory items for Minecraft Bedrock Edition, clears the selected positions, and builds the requested storage layout inside the selected bounds.

## Main Features

* Stores recovered items in chests, barrels, or shulker boxes.
* Supports single chests, double chests, colored shulker boxes, and adjustable vertical stacks.
* Sorts groups by visible Minecraft Bedrock Edition display names or preserves first-seen scan order.
* Can keep each block type in a separate storage group with adjustable spacing.
* Can label separated groups with regular or glow item frames.
* Can pack large exports into shulker-box items stored inside the generated containers.
* Uses saved block information to identify many older, imported, colored, and other block variants, including blocks that have different names when placed.
* By default, skips blocks when their correct inventory item cannot be safely identified.
* Scans and clears chunks quickly, with safer Amulet methods when needed.
* Uses a resizable custom floating window with a compact launcher in Amulet's Operations panel.
* Includes optional visual selectors for storage containers and shulker colors using Minecraft textures saved by Amulet. If the textures are unavailable, the selectors show text instead.
* Remembers the main-window size, Manage Plugin Files window size, report-console visibility, and whether the visual selectors are enabled.
* Saves settings automatically and includes detailed reports and optional diagnostics.

## Installation

1. Download one Blocks to Storage `.py` file from this folder or the repository's [Releases](https://github.com/ZeroTraceAPI/Amulet-Utility-Plugins/releases) page.
2. Move the file into:

```text
%LOCALAPPDATA%\AmuletTeam\AmuletMapEditor\plugins\operations
```

3. Restart Amulet Editor.
4. Open a world, navigate to the Operations tab, and refresh the plugin list if necessary.

## Commented and Uncommented Files

The repository includes two editions of Blocks to Storage. Release assets contain only the uncommented edition:

* **Uncommented:** Recommended for normal use in Amulet. It is the smaller file, without explanations in the code.
* **Commented:** Recommended for anyone who wants to read, learn from, or edit the code. It includes explanations of how the code works, so the file is larger.

Both versions are intended to work the same way in Amulet. The difference in loading speed is normally very small.

Install only one version at a time. Installing both can make the plugin appear twice in the Operations tab.

## Before You Run It

Blocks to Storage intentionally removes blocks from the selection and replaces part of the cleared area with storage. Create a backup of the world before making any changes in case you change your mind, and inspect the selection carefully before starting.

The selected area must be large enough to hold the generated containers. Storage is planned inside the selected bounds, using the available horizontal area and the selected vertical stack height. Protected positions, separated-group spacing, item-frame clearance, and double-chest pairs can reduce the usable space.

The operation stops with a report when the selected area cannot hold the required storage layout.

## Basic Use

1. Create a backup of the world before making any changes in case you change your mind.
2. Open a Minecraft Bedrock Edition world in Amulet.
3. Open **Blocks to Storage** from the Operations tab. Its floating window opens automatically. Use the small launcher in the Operations tab to bring the window forward or reopen it.
4. Select the blocks to collect and enough room for the resulting storage.
5. Choose the storage container and layout options.
6. Review **Safety** settings, especially **Preserve bedrock** and **Include unusual blocks**.
7. Select **Scan & Store**.
8. Review the report, inspect the storage contents, and verify important conversions before saving the world.

## Storage Options

### Storage Container

Choose one of the following:

* **Chest**, with optional 54-slot double chests.
* **Barrel**, using 27-slot containers.
* **Shulker Box**, using 27-slot containers with a selectable color.

When enabled, the visual selectors use Amulet's cached Minecraft textures and fall back to text-only controls when the required artwork is unavailable.

**Vertical stack height** controls how many containers may be stacked before the layout begins another line. The default is 8 and the maximum is 40, limited by the selected height.

### ABC Item Order

When enabled, groups are sorted using verified Minecraft Bedrock Edition display names where available. If a display name is missing, the plugin uses known name corrections or a readable version of the block or item identifier.

When disabled, groups keep first-seen scan order.

Sorting changes organization only. It does not change item conversion, item data, or quantities.

### Separated Groups and Item Frames

**One block type per storage group** keeps each resulting item type in its own container sequence.

Additional options can:

* Add spacing between groups.
* Add an item frame to the first container in each group.
* Use glow item frames for selected valuable groups and regular item frames for common groups.

Space is left in front of containers for item frames. A selection that is large enough for containers without labels may still be too small once group spacing and frame clearance are enabled.

### Nested Shulker Storage

**Pack into shulker boxes inside storage** fills shulker-box items first and places those items inside the main generated containers. This can greatly reduce the number of physical storage blocks required.

Available modes:

* **Balanced - large groups only**, which leaves smaller groups directly in storage.
* **Compact - all groups**, which uses nested shulker boxes for nearly every group to minimize physical storage.

Shulker boxes stored inside containers use more complex item data. Verify important exports in-game before removing the backup.

## Export and Safety Options

### Preserve Bedrock

Enabled by default. Bedrock positions are retained during clearing and excluded from storage placement.

This can reduce the room available for generated containers, especially near the bottom of the world.

### Include Unusual Blocks

Disabled by default. When enabled, supported technical or normally unobtainable block forms may be exported using their unusual inventory item forms.

Leave this disabled for normal survival-friendly exports. Unsafe technical blocks and blocks whose item form cannot be identified may still be skipped when this option is enabled.

### Large Selection Warning

Enabled by default for selections estimated at 500,000 blocks or more. Large exports may require significant time and memory depending on the selection, world, conversion complexity, and storage mode.

## Block-to-Item Conversion

Minecraft world blocks do not always use the same identity or data as inventory items. Blocks to Storage therefore converts supported source blocks before writing them into containers or item frames.

The normal conversion order favors:

1. Built-in rules that use saved block states and known block or item identities.
2. Known corrections to item names and data.
3. User-approved `Conversion Entries.BTSP` rules, when enabled.
4. Reviewed Amulet conversion methods, when enabled.
5. Skipping blocks when no safe result can be found.

The plugin includes handling for many families such as slabs, stairs, walls, doors, signs, logs, leaves, plants, beds, banners, candles, coral, colored blocks, copper variants, sulfur, cinnabar, and imported or legacy identities.

Double slabs normally export as two matching slab items when unusual blocks are disabled. With unusual blocks enabled, supported double slabs can be exported in their unusual block item form instead.

Ordinary signs, hanging signs, banners, and straw beds are packed in stacks of up to 16 items. Regular beds and shulker boxes occupy one slot per item. A straw bed counts as one item rather than counting its head and foot separately, just like a regular bed. Tall seagrass also counts only once when both halves are selected.

Some blocks are skipped deliberately to avoid empty slots, ghost items, or items with invalid or unsafe data. The report separates intentional safety skips from unknown or unsupported conversions.

## Optional Display-Name and Conversion Files

**Manage Plugin Files...** provides local management for the plugin's settings and optional data files.

### `Blocks to Storage.config`

Stores persistent plugin settings.

### `Found Entries.BTSP`

Saves discovered display names and information that can safely help identify blocks or items. It can be used even if the optional Minecraft language file is disabled.

### `Conversion Entries.BTSP`

Contains user-approved local block-to-item rules. The plugin reads this file when enabled but does not automatically write active rules into it.

### `Conversion Candidates.BTSP`

Saves possible conversions for troubleshooting and review. Candidate entries do not affect exports or become active conversion rules automatically.

### Minecraft `en_US.lang`

An optional Minecraft for Windows language file can help find missing display names and safely identify some blocks or items. The plugin's built-in verified information takes priority.

Automatic detection is disabled by default and checks only known installation locations. The plugin does not search your entire drive or send data online.

Normal exports can continue if optional files are missing, empty, incorrectly formatted, unavailable, read-only, or too large. Incorrectly formatted files are kept rather than replaced without warning.

## Performance

**Fast direct chunk scan** and **Fast direct chunk clear** are enabled by default.

* Direct scanning reads chunk data quickly and uses safer Amulet methods to recheck blocks whose identity depends on their saved state or is unclear.
* Direct clearing uses cached chunk data for speed.
* If direct scanning or clearing fails, the plugin uses safer Amulet methods where supported.
* Ungenerated or unavailable chunks are skipped or handled safely and are included in the report.

## Reports and Diagnostics

The built-in console reports:

* Selected source-block counts
* Resulting inventory-item counts
* Conversion and display-name sources
* Skipped blocks grouped by reason
* Storage, nested shulker, and item-frame totals
* Protected and unavailable positions
* Scan, clear, placement, and total timing
* Results from fast scanning and clearing, including when safer Amulet methods were used

Use **Save Report** to save the latest report as a text file.

When the Amulet conversion comparison audit is enabled, the report separates the final storage plan from earlier attempts to identify blocks and convert them to items. It shows how many items are planned for storage, how many could not be fully identified, and how many positions were skipped. These counts describe the plan, not a check of items actually saved in storage.

For normal use, leave **Debug and Diagnostics** and **Advanced Diagnostics** collapsed and disabled. These options help investigate difficult conversion problems, check item-frame data, compare conversion results, and troubleshoot items the plugin cannot fully identify.

**Attempt unresolved item writes** is an advanced troubleshooting option and should remain disabled for normal exports.

## Settings Location

Persistent settings are stored at:

```text
%LOCALAPPDATA%\AmuletTeam\AmuletMapEditor\Config\plugins\edit_plugins\Blocks to Storage.config
```

Where supported, the plugin saves settings and data to temporary files before replacing the original files, reducing the risk of incomplete saves. Settings the plugin does not recognize are kept where possible.

## Important Notes

* Blocks to Storage is designed for Minecraft Bedrock Edition worlds.
* The selection is both the source area and the available storage-placement area.
* Block counts and resulting item counts can differ because some blocks convert into different items or quantities.
* Some placed blocks have no safe inventory equivalent and are skipped intentionally.
* Blocks from imported Java Edition structures, older worlds, or translated data are converted only when the plugin can safely identify the matching Minecraft Bedrock Edition item.
* Item frames and nested shulker boxes use more complex Minecraft Bedrock Edition item data and should be verified after major exports.
* Keep the backup until the result has been checked in both Amulet and Minecraft and you are satisfied with the changes.

## Screenshots

Screenshots and preview media are available in [`Media/Blocks-to-Storage`](../../Media/Blocks-to-Storage).

## Support and Contact

Report problems through [GitHub Issues](https://github.com/ZeroTraceAPI/Amulet-Utility-Plugins/issues) and include the Blocks to Storage version, Amulet version, Minecraft Bedrock Edition version, settings used, the saved report, and the identity of any incorrectly converted or skipped block.

If you do not want to create a GitHub account, contact the maintainer at `ZeroTraceAPI@proton.me`. Email support is not guaranteed, but reasonable project-related messages are welcome.

The official source is the [Amulet Utility Plugins GitHub repository](https://github.com/ZeroTraceAPI/Amulet-Utility-Plugins).
