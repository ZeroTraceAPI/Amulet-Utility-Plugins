# Amulet Utility Plugins

A collection of free utility plugins for Amulet Map Editor and optional companion tools for Minecraft Bedrock Edition. The project focuses on practical world-editing automation, cleanup, interface improvements, quality-of-life features, and reducing repetitive manual work. For download and installation instructions, see [Plugin Installation and Compatibility](#plugin-installation-and-compatibility).

Some tools are broadly useful, while others are designed for specialized workflows, uncommon situations, or tasks that are otherwise tedious or difficult to perform manually.

The collection is designed for map creators, builders, technical players, testers, world editors, and anyone who regularly works with Amulet or Minecraft Bedrock Edition. Bug reports, feature requests, testing notes, documentation improvements, and new ideas are welcome.

## Current Plugins

### [Auto Light](Plugins/Auto%20Light)

Places selected light sources across Minecraft Bedrock Edition world regions using a fixed distance or an estimate based on light-source brightness. It supports configurable spacing, attachment rules, safe plant replacement, saved settings, and operation reports.

### [Auto Farmland](Plugins/Auto%20Farmland)

Converts suitable exposed terrain into farmland and can plant single crops, alternating rows, assorted crops, or melon and pumpkin stem layouts. It also supports repeatable growth patterns, checks for existing water, safe irrigation, and 100 selectable waterlogged upper-slab covers.

### [Blocks to Storage](Plugins/Blocks%20to%20Storage)

Clears selected regions and stores supported blocks as inventory items for later use. Skipped blocks are also cleared unless protected. It supports several container layouts, separated and labeled groups, packing items into shulker boxes inside storage, Minecraft Bedrock Edition item conversion, saved settings, and detailed export reports.

### [Dark Mode UI](Plugins/Dark%20Mode%20UI)

Applies a dark theme to Amulet, including newly opened panels. The original colors can be restored, and supported plugin consoles keep their intended appearance. It changes interface colors only and does not modify the world.

### [Advanced Block Replacer](Plugins/Advanced%20Block%20Replacer)

Replaces several kinds of blocks in one go. For example, you can change acacia stairs and slabs to oak and keep their original placement with **Keep matching placement properties**. You can also protect chests that contain items or empty them without removing the chests.

## Optional Companion Tool

### [World Chunk Pre-Generator](Companion%20Tools/World%20Chunk%20Pre-Generator)

<details>
<summary>Details</summary>

Pre-generates a customizable square area around the player in Minecraft Bedrock Edition using temporary chunk loading without moving the player. It is intended for Amulet preparation, map testing, and reducing later terrain-generation pauses. Optimized generation selects batch sizes automatically, while Advanced configuration offers speed presets and manual settings. Temporary loading areas are removed when generation ends normally.

See the tool's [README](Companion%20Tools/World%20Chunk%20Pre-Generator/README.md) for installation and usage or [COMMANDS.md](Companion%20Tools/World%20Chunk%20Pre-Generator/COMMANDS.md) for commands.

</details>

## Screenshots

Preview media is available in the [Media](Media) folder, with separate folders for [Auto Light](Media/Auto-Light), [Auto Farmland](Media/Auto-Farmland), [Blocks to Storage](Media/Blocks-to-Storage), and [Dark Mode UI](Media/Dark-Mode-UI).

![Amulet Utility Plugins preview](Media/Misc/Cover.gif)

## Plugin Installation and Compatibility

1. Download one `.py` file for each plugin you want to use from its folder or the repository's [Releases](https://github.com/ZeroTraceAPI/Amulet-Utility-Plugins/releases) page.
2. Move the files into:

```text
%LOCALAPPDATA%\AmuletTeam\AmuletMapEditor\plugins\operations
```

3. Restart Amulet Editor.
4. Open a world, navigate to the Operations tab, and refresh the plugin list if necessary.

Create the folders manually if they do not already exist.

<details>
<summary>Plugin files</summary>

The repository includes three editions of each plugin. All three are designed to work the same way in Amulet.

* **Uncommented:** Smaller than the commented edition. Recommended for normal use. This is the edition included in release assets.
* **Commented:** Largest file. It includes explanations for anyone who wants to read, learn from, or edit the code.
* **Compressed:** Smallest file. It is a losslessly compressed copy of the uncommented edition for users who want to save storage space. No extra software or manual extraction is needed.

The uncommented edition can load faster than the other editions. The compressed edition takes longer to load because Python has to unpack and compile the code each time Amulet loads or reloads it. Once loaded, it runs the same code as the other editions. Install only one edition of each plugin at a time. Installing more than one can make the same plugin appear multiple times in the Operations tab.

</details>

World Chunk Pre-Generator is designed for Minecraft Bedrock Edition, and its import and activation steps may differ by platform.

## Availability, Contact, and Contributing

All plugins and companion tools are free from the original maintainer, with no required payment or forced paywall. Donations may be accepted but are optional.

The official source is the [Amulet Utility Plugins GitHub repository](https://github.com/ZeroTraceAPI/Amulet-Utility-Plugins). When sharing, forking, modifying, packaging, or redistributing these tools, please link back to the official repository so users can find a clean and current copy.

Contributions are welcome. See [`CONTRIBUTING.md`](CONTRIBUTING.md) for details. Use GitHub Issues or GitHub Discussions for public questions, bug reports, requests, compatibility reports, and testing notes when possible.

If you do not want to create a GitHub account, or a message should not be public, contact the maintainer at:

`ZeroTraceAPI@proton.me`

Include the plugin or tool version, Amulet version, Minecraft edition and version, operating system, and a clear description when relevant. Email support is not guaranteed, but reasonable project-related messages are welcome.

## License

Unless stated otherwise, all original material in this repository is licensed under the [Open Works Reciprocal License (OWRL), Version 1.0](LICENSE).
