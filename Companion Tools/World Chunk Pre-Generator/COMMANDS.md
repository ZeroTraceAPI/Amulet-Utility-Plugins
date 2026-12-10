# World Chunk Pre-Generator Commands

Commands require cheats and an operator. Generation is supported in the Overworld.

| Command | Purpose |
|---|---|
| `/function wcp` | Opens the generation menu. |
| `/wcp:menu` | Opens the same menu. |
| `/wcp:book` | Supplies the vanilla menu book if one is missing and there is room in the inventory. |
| `/wcp:status` | Shows generation progress or the last operation's result in chat. |
| `/wcp:stop` | Requests a safe stop. |
| `/wcp:cleanup` | Removes the pack's temporary loading area when generation is inactive. Requests a stop instead if generation is active. |

## Region and speed

The menu allows you to enter a radius from 0 to 20,000 chunks. Radius 0 covers your starting chunk only. Radius 40 covers 81 x 81 chunks. The confirmation screen displays the exact target region and selected settings.

Optimized generation chooses batch sizes automatically. Advanced configuration offers five Speed presets, from Very slow to Very fast, and Manual settings for individual loading and work limits. Use a slower preset if Minecraft struggles with Optimized generation.

## Interrupted generation

Use `/wcp:stop` to cancel a run. If a loading request remains pending, save and reopen the world before starting another operation. Use `/wcp:cleanup` or select Cleanup temporary loading area under Status if a temporary loading area remains.

Save and exit normally before inspecting the world in Amulet. A finished operation confirms that all target chunks were processed, but does not guarantee Minecraft has saved them to disk. If any chunks are skipped, the result is marked Incomplete.
