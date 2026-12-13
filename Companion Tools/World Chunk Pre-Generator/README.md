# World Chunk Pre-Generator

World Chunk Pre-Generator is an optional behavior pack for Minecraft Bedrock Edition 26.30 or newer. It pre-generates a customizable square area around your starting chunk without moving you. It is useful for preparing worlds for Amulet, map editing, and reducing later terrain-generation pauses.

## Installation

1. Back up your world and close Minecraft.
2. Download and open [World Chunk Pre-Generator v2.0.0.0.mcpack](World%20Chunk%20Pre-Generator%20v2.0.0.0.mcpack) to import the behavior pack.
3. Edit or create a world, open Behavior Packs, and activate World Chunk Pre-Generator.
4. Enable cheats and enter the world as an operator. Generation is supported in the Overworld.

Import and activation steps may differ by platform. If upgrading from a version that moved the player, stop any active operation and run its `/function cleanup` command before removing the old pack. Do not keep both versions active.

## Usage

Operators automatically receive a menu book when they enter or respawn in the world if they do not already have one and have a free inventory slot. Hold the book and press Use or Sneak to open the menu. If Use does not work, press Sneak. You can also use `/function wcp` or `/wcp:menu`.

* **Optimized generation:** Recommended starting option. Enter a chunk radius and let the pack choose batch sizes automatically. Choose Fewer loading requests (recommended) or Fixed rectangles for a simpler loading layout. High workload may cause lag or loading failures.
* **Advanced configuration:** Choose Speed presets for ready-made settings (Very slow to Very fast, with Balanced as the default), or Manual settings to choose batch sizes, pauses and work limits yourself. Use a slower preset if Optimized generation struggles.
* **Stop generation:** Requests a safe stop of the active operation. Only one generation operation can run at a time.
* **Status:** Shows current progress or the last result. When generation is inactive, Cleanup temporary loading area is available here.
* **Get missing menu book:** Appears when you do not have the menu book in your inventory. You need a free inventory slot.
* **How it works:** Explains chunk radius, generation and safety considerations.

A chunk is 16 x 16 blocks. Radius 40 covers 81 x 81 chunks (6,561 chunks), centered on the chunk containing the player when the configuration is submitted. Radius 0 covers only your starting chunk. The maximum radius is 20,000. Very large regions may require substantial time and storage.

## How it works

The pack loads groups of chunks, starting near your starting chunk and working outward. Glass is briefly placed in clear air at the top of each chunk, then removed. The surrounding space is checked before placement. If the center is obstructed, other positions within the same chunk are checked. Existing non-air blocks are not replaced. A chunk without a safe position is reported as skipped.

The pack checks region and batch counts before reporting completion. A completed run with skipped chunks is marked incomplete. Status shows processed, unprocessed and skipped counts, along with the coordinates of up to the first 10 skipped chunks. These counts are not a guarantee that Minecraft has written the chunks to disk.

## Advanced configuration

### Speed presets

Choose a radius, a speed and a loading batch size. Lower speeds reduce workload, while higher speeds may cause lag. Automatic batch size uses the chosen speed and available capacity. Smaller groups of up to 8 x 8 or 4 x 4 chunks limit the number of chunks loaded at once.

### Manual settings

* Batch width / depth: 1-64 chunks per side (X / Z), within the available chunk loading capacity shown in the menu. The width multiplied by the depth must fit within that capacity. Larger batches can reduce loading requests but may take longer to load.
* Pause between batches: 1-20 game ticks. A longer pause gives Minecraft more time to settle before loading the next group.
* Chunks per tick: 1-4,096. Higher values allow more work at once. Processing may pause sooner when the work time budget is reached.
* Work time budget: 1-50 milliseconds. Controls how long the pack can process chunks before pausing to let Minecraft handle other work. Higher values may cause lag. A single chunk operation may take longer than this limit.

## Things to consider

* Back up your world before use. Normal world simulation still occurs, and surrounding chunks may also be generated.
* Save and exit normally before opening the world in Amulet to inspect saved chunks. The pack cannot independently verify disk persistence or terrain contents.
* Unexpected shutdown can interrupt restoration or cleanup and may leave glass behind. If a loading request stalls, stop the operation. If the request remains pending, save and reopen the world. Open Status and select Cleanup temporary loading area when necessary.
* Stopped or failed operations do not automatically resume. Do not remove the pack while a generation operation is active.

See [`COMMANDS.md`](COMMANDS.md) for available commands.

## Credits

World Chunk Pre-Generator was inspired by the Bedrock World Generator project created by BSavage81, with earlier efficiency work credited to ThatElektrika.

[BSavage81 / bedrock-world-generator](https://github.com/bsavage81/bedrock-world-generator)

Credit is retained for the original project concept and its role as the foundation and inspiration for this tool.

## License

World Chunk Pre-Generator is licensed under the [Open Works Reciprocal License (OWRL), Version 1.0](../../LICENSE).
