# Dark Mode UI

Dark Mode UI is an Amulet Map Editor operation plugin that applies a dark theme to Amulet. You can restore the original colors whenever you want. It changes interface colors only and does not edit the opened world.

## Main Features

* Applies dark colors to supported Amulet windows and controls.
* Adjusts Amulet's main title bar and outer border to a darker theme when their original colors can be saved and restored.
* Can keep dark mode active while you switch operations.
* Can apply dark colors to newly opened panels and windows, including supported block and biome search fields.
* Protects the custom floating interfaces and child dialogs of Advanced Block Replacer, Auto Farmland, Auto Light, Blocks to Storage, and Dark Mode UI.
* Can apply the theme to the current Amulet window or to other supported windows as well.
* Can keep the two selection points easy to tell apart by coloring their coordinate fields and labels.
* Leaves the 3D world view and similar drawing areas alone by default.
* Can keep button text readable when you move the pointer over it.
* Can darken the main menu bar and the lists of commands that open from it.
* Can darken the tabs for Main Menu and open worlds, the side tabs and the border around the active page.
* Preserves the intended black background and green text of supported plugin consoles.
* Uses a resizable matte-black floating window with a compact launcher in Amulet's Operations panel.
* Remembers your main window size, file manager size and whether the console was visible.
* Includes status reports, UI scanning, logs, and settings-file tools to help troubleshoot problems.

## Installation

Download one Dark Mode UI `.py` file and follow the [repository installation instructions](../../README.md#plugin-installation-and-compatibility).

Install only one edition. The uncommented edition is recommended for normal use. The commented edition explains the code. The compressed edition saves the most space but takes longer to load.

## Basic Use

1. Open **Dark Mode UI** from the Operations tab. Its floating window opens automatically. Use the small launcher in the Operations tab to bring the window forward or reopen it.
2. Choose which windows to theme and how they should look.
3. Select **Apply Dark Mode**.
4. Use **Save Settings** to keep the current configuration.
5. Select **Restore Saved Colors** when the dark theme should be removed.

Depending on the saved settings, the theme can remain active after leaving the Dark Mode UI operation panel.

## Settings

### Target scope

* **This Amulet window** applies dark colors to the main Amulet window and its related dialogs.
* **All top-level wx windows** also applies dark colors to separate wxPython windows, such as World Select.

The second option can make more Amulet windows match the dark theme. Switching back to **This Amulet window** restores the original colors of windows and controls that are no longer covered. Both options leave the custom interfaces of Advanced Block Replacer, Auto Farmland, Auto Light, Blocks to Storage, and Dark Mode UI unchanged.

### Apply dark mode when editor loads

Applies the saved theme automatically once Amulet has loaded the editor and the controls are ready.

Some parts of Amulet may briefly show their normal colors while the editor loads, before the dark theme is applied.

### Watch newly shown panels

Automatically applies dark colors to supported panels and dialogs that open after dark mode is applied.

The plugin does not need to check the entire interface every time you switch focus or resize a window.

### Skip OpenGL / canvas-like controls

Enabled by default. This leaves Amulet's 3D world view and similar drawing areas alone. Other controls in the same part of the editor, such as the File panel and operation tools, can still use the dark theme.

### Keep button hover text readable

Makes button text easier to read when Windows gives a button a lighter background as you move the mouse over it.

### Preserve / darken selection value colors

Keeps Amulet's selection coordinate fields and Move Point buttons easy to distinguish from other dark input fields.

### Color coordinate labels

Optionally colors the `x1 / y1 / z1` and `x2 / y2 / z2` labels. This can help when the usual selection value colors are turned off.

### Darken the 3D Editor border

This option is off by default. It darkens the narrow inner and outer edges around supported pages. The border follows the visible page when you switch tabs or drag a world tab to a new position. You can use this setting without changing the tab colors.

### Apply custom dark styling to dropdowns

This option is off by default. It keeps supported dropdown fields dark while their lists are open or closed. This includes the dimension and operation selectors. Fields you can type in and lists with pictures keep their usual controls.

### Darken the menu bar

This option darkens the strip below the title bar and the menus that open from it, such as File, Edit, Options and Help. The available commands change with the active page. This setting does not change menus in separate windows.

This option is off by default. If the checkbox is unavailable, Amulet keeps its original menu bar. Amulet keeps its original menus in high contrast mode or when the layout is unsupported.

### Darken world and side tabs

This option is off by default. It darkens the Main Menu and open world tabs at the top of Amulet, along with the About, 3D Editor and Convert tabs on the side. A lighter background marks the selected tab. This setting leaves the menu bar and 3D world view alone.

The same checkbox also darkens other supported tab groups that use a control called FlatNotebook. Turning it off restores their saved tab colors.

The top and side tabs and the page border keep their usual appearance when high contrast mode is on or the plugin cannot check that setting.

### Maximum depth and Maximum controls

These limits control how much of the interface is checked while applying the theme. Maximum depth ranges from 1 to 40 (default 18). Maximum controls ranges from 100 to 5,000 (default 1,500). Increase these limits only if parts of a large interface, or controls inside several layers of panels, are not being themed.

## Controls and Diagnostics

* **Apply Dark Mode** applies the current settings and keeps automatic theming active when enabled.
* **Restore Saved Colors** restores the original colors and turns off **Apply dark mode when editor loads**. To start in dark mode again, select that option and save your settings.
* **Save Settings** saves the current settings.
* **Theme Status** shows whether dark mode is active, which windows it applies to, and whether automatic theming is enabled.
* **Scan UI** lists parts of the selected windows, such as buttons and menus, in order. It shows their colors and sizes but leaves out window titles, labels and file paths.
* **Clear Log** clears the visible diagnostic log.

UI scanning and status tools only collect information. They do not modify your world.

## Settings Location

Dark Mode UI saves your settings in this file.

```text
%LOCALAPPDATA%\AmuletTeam\AmuletMapEditor\Config\plugins\edit_plugins\Dark Mode UI.config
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

### Log Console

**Save Log** saves the current log as a UTF-8 text file. **Hide Console** hides the log without clearing it. **Show Console** brings it back. You can select and copy text. When the themed scrollbars are available, hold **Shift** and use the mouse wheel to read across long lines.

**Before sharing a log or screenshot**, hide private details. For example, a file path in the Amulet console may show your username. Share only the lines that help explain the problem. Never send passwords or secrets.

## Supported Plugin Consoles

Dark Mode UI recognizes the report consoles used by Amulet Utility Plugins and keeps their black backgrounds and green text. The custom floating windows, their controls, and their dialogs keep their own appearance. The small launcher panels in Amulet's Operations tab can match the editor theme, while their custom controls keep their original appearance.

Consoles using the older name are also recognized.

## Things to Consider

* Some controls may remain partly light because Windows or wxPython controls their appearance.
* Updates to Amulet or wxPython may require changes to the dark theme.
* Newly opened windows or panels may take a moment to become fully dark.
* Restoring colors uses the original colors saved before or during the current dark-mode session. After the colors have been restored successfully, the plugin saves the original colors again the next time you apply dark mode.
* Refreshing the plugin while dark mode is active keeps the original colors that were saved. Restart Amulet after upgrading from an older version so the plugin can save the original colors correctly.
* The **All top-level wx windows** option can also change the colors of separate windows outside the main editor.

## Screenshots

Screenshots and preview media are available in [`Media/Dark-Mode-UI`](../../Media/Dark-Mode-UI).

## Support and Contact

Report problems through [GitHub Issues](https://github.com/ZeroTraceAPI/Amulet-Utility-Plugins/issues). Tell us which versions of Dark Mode UI, Amulet and Windows you use. Include the **Target scope** you chose and any helpful lines from **Scan UI**.

If something looks wrong, say where you saw it and what you did just before it happened. For example, "The button at the bottom turned white when I moved the mouse over it."

If you'd rather send an email, see [Contact](../../README.md#availability-contact-and-contributing).
