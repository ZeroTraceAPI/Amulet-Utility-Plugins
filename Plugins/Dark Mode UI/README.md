# Dark Mode UI

Dark Mode UI is an Amulet Map Editor operation plugin that applies a dark theme to Amulet. You can restore the original colors whenever you want. It changes interface colors only and does not edit the opened world.

## Main Features

* Applies dark colors to supported Amulet windows and controls.
* Keeps the theme active when switching operations when the saved settings allow it.
* Can apply dark colors to newly opened panels and windows, including supported block and biome search fields.
* Protects the custom floating interfaces and child dialogs of Auto Farmland, Auto Light, Blocks to Storage, and Dark Mode UI.
* Can apply the theme to the current Amulet window or to other supported windows as well.
* Can preserve Amulet selection value colors and optionally color coordinate labels.
* Leaves the 3D world view and similar drawing areas alone by default.
* Includes options to improve button text when hovering and to color supported tabs.
* Preserves the intended black background and green text of supported plugin consoles.
* Uses a resizable matte-black floating window with a compact launcher in Amulet's Operations panel.
* Remembers the main-window size, Manage Plugin Files window size, and log-console visibility.
* Includes status reports, UI scanning, logs, and settings-file tools to help troubleshoot problems.

## Installation

1. Download one Dark Mode UI `.py` file from this folder or the repository's [Releases](https://github.com/ZeroTraceAPI/Amulet-Utility-Plugins/releases) page.
2. Move the file into:

```text
%LOCALAPPDATA%\AmuletTeam\AmuletMapEditor\plugins\operations
```

3. Restart Amulet Editor.
4. Open a world, navigate to the Operations tab, and refresh the plugin list if necessary.

## Commented and Uncommented Files

The repository includes two editions of Dark Mode UI. Release assets contain only the uncommented edition:

* **Uncommented:** Recommended for normal use in Amulet. It is the smaller file, without explanations in the code.
* **Commented:** Recommended for anyone who wants to read, learn from, or edit the code. It includes explanations of how the code works, so the file is larger.

Both versions are intended to work the same way in Amulet. The difference in loading speed is normally very small.

Install only one version at a time. Installing both can make the plugin appear twice in the Operations tab.

## Basic Use

1. Open **Dark Mode UI** from the Operations tab. Its floating window opens automatically. Use the small launcher in the Operations tab to bring the window forward or reopen it.
2. Choose which windows to theme and how they should look.
3. Select **Apply Dark Mode**.
4. Use **Save Settings** to keep the current configuration.
5. Select **Restore Saved Colors** when the dark theme should be removed.

Depending on the saved settings, the theme can remain active after leaving the Dark Mode UI operation panel.

## Settings

### Target Scope

* **This Amulet window** applies dark colors to the main Amulet window and its related dialogs.
* **All top-level wx windows** also applies dark colors to separate wxPython windows, such as World Select.

The second option can make more Amulet windows match the dark theme. Switching back to **This Amulet window** restores the original colors of windows and controls that are no longer covered. Both options leave the custom interfaces of Auto Farmland, Auto Light, Blocks to Storage, and Dark Mode UI unchanged.

### Apply Dark Mode When Editor Loads

Applies the saved theme automatically once Amulet has loaded the editor and the controls are ready.

Some parts of Amulet may briefly show their normal colors while the editor loads, before the dark theme is applied.

### Watch Newly Shown Panels

Automatically applies dark colors to supported panels and dialogs that open after dark mode is applied.

The plugin does not need to check the entire interface every time you switch focus or resize a window.

### Skip OpenGL / Canvas-Like Controls

Enabled by default. This leaves Amulet's 3D world view and similar drawing areas alone. Other controls in the same part of the editor, such as the File panel and operation tools, can still use the dark theme.

### Button Hover Readability Fix

Makes button text easier to read when Windows gives a button a lighter background as you move the mouse over it.

### Preserve / Darken Selection Value Colors

Keeps Amulet's selection coordinate fields and Move Point buttons easy to distinguish from other dark input fields.

### Color Coordinate Labels

Optionally colors the `x1 / y1 / z1` and `x2 / y2 / z2` labels. This can help when the usual selection value colors are turned off.

### Try Notebook / Tab Colors

Tries to apply dark colors to supported tabs, including their borders and shaded backgrounds. Turning this option off restores the saved tab colors. Some tabs may still use colors set by Windows or by the control itself.

### Max Depth and Max Controls

These limits control how much of the interface is checked while applying the theme. Increase these limits only if parts of a large interface, or controls inside several layers of panels, are not being themed.

## Controls and Diagnostics

* **Apply Dark Mode** applies the current settings and keeps automatic theming active when enabled.
* **Restore Saved Colors** restores the saved original colors and stops automatic theming until dark mode is applied again.
* **Save Settings** saves the current settings.
* **Theme Status** shows whether dark mode is active, which windows it applies to, and whether automatic theming is enabled.
* **Scan UI** records information about the controls in the selected windows to help troubleshoot theme problems.
* **Save Log** saves the current log.
* **Manage Plugin Files** opens the plugin and settings folders and provides reset, repair, import, export, and config-deletion actions.
* **Clear Log** clears the visible diagnostic log.

UI scanning and status tools only collect information. They do not modify your world.

## Settings Location

Settings are stored at:

```text
%LOCALAPPDATA%\AmuletTeam\AmuletMapEditor\Config\plugins\edit_plugins\Dark Mode UI.config
```

Deleting the config file resets saved behavior the next time the plugin loads. **Manage Plugin Files** can open the plugin or settings folder and can reset, repair, import, export, or delete the config.

## Supported Plugin Consoles

Dark Mode UI recognizes the report consoles used by Amulet Utility Plugins and keeps their black backgrounds and green text. The custom floating windows, their controls, and their dialogs keep their own appearance. The small launcher panels in Amulet's Operations tab can match the editor theme, while their custom controls keep their original appearance.

Consoles using the older name are also recognized.

## Things to Consider

* Dark Mode UI is currently tested and supported on Windows.
* Some controls may remain partly light because Windows or wxPython controls their appearance.
* Updates to Amulet or wxPython may require changes to the dark theme.
* Newly opened windows or panels may take a moment to become fully dark.
* Restoring colors uses the original colors saved before or during the current dark-mode session. After the colors have been restored successfully, the plugin saves the original colors again the next time you apply dark mode.
* Refreshing the plugin while dark mode is active keeps the original colors that were saved. Restart Amulet after upgrading from an older version so the plugin can save the original colors correctly.
* The **All top-level wx windows** option can also change the colors of separate windows outside the main editor.
* The plugin changes UI colors only and does not edit the world.

## Screenshots

Screenshots and preview media are available in [`Media/Dark-Mode-UI`](../../Media/Dark-Mode-UI).

## Support and Contact

Report problems through [GitHub Issues](https://github.com/ZeroTraceAPI/Amulet-Utility-Plugins/issues) and include the Dark Mode UI version, Amulet version, Windows version, which Target Scope option you used, the affected control or window, and a saved Scan UI log when relevant.

If you do not want to create a GitHub account, contact the maintainer at `ZeroTraceAPI@proton.me`. Email support is not guaranteed, but reasonable project-related messages are welcome.

The official source is the [Amulet Utility Plugins GitHub repository](https://github.com/ZeroTraceAPI/Amulet-Utility-Plugins).
