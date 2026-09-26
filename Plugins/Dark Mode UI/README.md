# Dark Mode UI

Dark Mode UI is an Amulet Map Editor operation plugin that applies a reversible dark theme to Amulet's wxPython interface. It changes interface colors only and does not edit the opened world.

## Main Features

* Applies a dark palette to supported Amulet windows and controls.
* Keeps the theme active when switching operations when the saved settings allow it.
* Can theme newly created or newly shown controls and secondary windows.
* Supports either the current Amulet window or all top-level wxPython windows.
* Can preserve Amulet selection value colors and optionally color coordinate labels.
* Skips OpenGL and canvas-like controls by default to avoid disturbing the 3D viewport.
* Includes button-hover and notebook / tab compatibility options.
* Preserves the intended black background and green text of supported plugin consoles.
* Uses a resizable matte-black floating window with a compact launcher in Amulet's Operations panel.
* Remembers the main-window size, Manage Plugin Files window size, and log-console visibility.
* Includes status, UI scanning, logging, and config-file tools for troubleshooting.

## Installation

1. Download one Dark Mode UI `.py` file from this folder or the repository's [Releases](https://github.com/ZeroTraceAPI/Amulet-Utility-Plugins/releases) page.
2. Move the file into:

```text
%LOCALAPPDATA%\AmuletTeam\AmuletMapEditor\plugins\operations
```

3. Restart Amulet Editor.
4. Open a world, open the Operations tab, and refresh the plugin list if needed.

## Commented and Uncommented Files

Some releases provide two versions of the plugin source:

* **Uncommented:** Recommended for normal use in Amulet. It contains the same plugin logic in a smaller, cleaner file with most explanatory comments and docstrings removed.
* **Commented:** Intended for people who want to read, study, review, modify, or navigate the code more easily. It includes explanatory comments and docstrings, so the file is larger.

Both versions work in Amulet and are intended to behave the same. Python ignores comments after reading the source, so the practical loading-speed difference is normally very small. The uncommented version mainly provides a smaller and cleaner normal-use file, while the commented version provides better code documentation.

Install only one version at a time. Installing both can create duplicate operation entries because each file registers the same plugin.

## Basic Use

1. Open **Dark Mode UI** from the Operations tab. Its floating window opens automatically, and the compact launcher remains available for focusing or reopening it.
2. Choose the target scope and appearance options.
3. Select **Apply Dark Mode**.
4. Use **Save Settings** to keep the current configuration.
5. Select **Restore Saved Colors** when the dark theme should be removed.

Depending on the saved settings, the theme can remain active after leaving the Dark Mode UI operation panel.

## Settings

### Target Scope

* **This Amulet window** themes the main Amulet window and related dialogs owned by it.
* **All top-level wx windows** also targets separate wxPython windows such as World Select.

The broader option can improve consistency across secondary windows but affects more windows.

### Apply Dark Mode When Editor Loads

Applies the saved theme after Amulet has loaded enough of the editor and plugin system for the controls to exist.

This is not true earliest-startup theming. Some interface elements may appear in their normal colors briefly before the editor finishes loading and the theme is applied.

### Watch Newly Shown Panels

Automatically themes supported controls that appear after the first theme application, including newly shown operation panels and dialogs.

This option avoids constant full-interface rescanning during ordinary focus or resize activity.

### Skip OpenGL / Canvas-Like Controls

Enabled by default. This avoids recoloring controls that appear to be part of the 3D viewport or another canvas surface.

### Button Hover Readability Fix

Improves text readability when Windows forces a lighter native hover state on buttons.

### Preserve / Darken Selection Value Colors

Keeps Amulet's selection coordinate fields and Move Point buttons visually distinct instead of converting them into ordinary dark inputs.

### Color Coordinate Labels

Optionally colors the `x1 / y1 / z1` and `x2 / y2 / z2` labels. This can be useful when selection value colors are not being preserved.

### Try Notebook / Tab Colors

Attempts additional dark styling for supported notebook and tab controls. Some native or custom tab implementations may still retain operating-system colors.

### Max Depth and Max Controls

These limits control how much of the interface is checked while applying the theme. Increase them only when controls are being missed in unusually deep or large interfaces.

## Controls and Diagnostics

* **Apply Dark Mode** applies the current settings and keeps automatic theming active for supported interface changes.
* **Restore Saved Colors** restores colors captured before theming and stops automatic theming until dark mode is applied again.
* **Save Settings** writes the current configuration.
* **Status** reports theme state, target windows, and automatic theme activity.
* **Scan UI** records information about the current target controls to help troubleshoot Amulet or wxPython compatibility problems.
* **Save Log** saves the current log.
* **Manage Plugin Files** opens the plugin and settings folders and provides reset, repair, import, export, and config-deletion actions.
* **Clear Log** clears the visible diagnostic log.

UI scanning and status tools are diagnostic only. They do not modify world data.

## Settings Location

Settings are stored at:

```text
%LOCALAPPDATA%\AmuletTeam\AmuletMapEditor\Config\plugins\edit_plugins\Dark Mode UI.config
```

Deleting the config file resets saved behavior the next time the plugin loads. **Manage Plugin Files** can open the plugin or settings folder and can reset, repair, import, export, or delete the config.

## Supported Plugin Consoles

Dark Mode UI recognizes the shared console naming used by Amulet Utility Plugins and preserves their intended black background and green text instead of treating them as normal text inputs.

The legacy console name is also recognized for compatibility.

## Things to Consider

* Dark Mode UI is currently tested and supported on Windows.
* Some native Windows or wxPython controls may remain partly light because their appearance is controlled by the operating system or the native widget implementation.
* Amulet or wxPython interface changes can require theme adjustments.
* Newly created interfaces may need a brief follow-up before every supported control is themed.
* Restoring colors depends on the colors captured before or during the current dark-mode session.
* Applying the theme to all top-level wx windows can affect secondary wxPython windows outside the main editor surface.
* The plugin changes UI colors only and does not edit the world.

## Screenshots

Screenshots and preview media are available in [`Media/Dark-Mode-UI`](../../Media/Dark-Mode-UI).

## Support and Contact

Report problems through [GitHub Issues](https://github.com/ZeroTraceAPI/Amulet-Utility-Plugins/issues) and include the Dark Mode UI version, Amulet version, Windows version, target scope, affected control or window, and a saved Scan UI log when relevant.

If you do not want to create a GitHub account, contact the maintainer at `ZeroTraceAPI@proton.me`. Email support is not guaranteed, but reasonable project-related messages are welcome.

The official source is the [Amulet Utility Plugins GitHub repository](https://github.com/ZeroTraceAPI/Amulet-Utility-Plugins).
