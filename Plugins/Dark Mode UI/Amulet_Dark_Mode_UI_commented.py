r"""Dark Mode UI plugin for Amulet Map Editor.

Purpose:
- Applies a reversible dark theme to Amulet's wxPython interface.
- Keeps dark mode active when you switch operations.
- Leaves other utility plugin windows alone when they manage their own colors.
- Provides local settings, diagnostics, UI scans and log export.

The settings file is stored at
%LOCALAPPDATA%\AmuletTeam\AmuletMapEditor\Config\plugins\edit_plugins\Dark Mode UI.config

This plugin does not edit the world.

Navigation:
1. Configuration, file management and editor-load startup
2. How the plugin applies dark mode and remembers the original colors
3. How newly opened panels and dialogs receive their colors
4. The dark plugin window and its controls
5. Dropdown lists and tooltips
6. Floating window, compact launcher and settings layout
7. Console, diagnostics, log export and Amulet registration"""

import ast  # Reads Python-style settings values without executing code.
import collections  # Counts control types in theme and interface reports.
import ctypes  # Provides Windows API access for custom dropdowns, tooltips and window behavior.
import json  # Reads and writes local settings and related JSON data.
import os  # Locates local files, identifies Windows and supports safe file replacement.
import re  # Recognizes and repairs common settings formatting errors.
import tempfile  # Creates temporary files for safe settings and data writes.
import weakref  # Keeps references to windows and controls without preventing Python from releasing them.
from time import monotonic, perf_counter  # Measures theme-event delays and custom selector interaction timing.
from datetime import datetime  # Records when a scan starts and dates saved log filenames.
from pathlib import Path  # Handles paths to settings, local fonts and logs.
# Describes theme settings, control collections and other values.
from typing import Dict, Iterable, List, Optional, Tuple

import wx  # Provides the plugin windows, controls, drawing and event bindings.

try:
    from wx import stc  # Keeps console text selectable while the plugin draws both scrollbars.
except ImportError:
    stc = None
import wx.aui as aui  # Provides the world tab renderer and notebook events.
import wx.siplib as sip  # Keeps each tab renderer owned by the notebook while it is in use.

try:
    from PIL import Image, ImageDraw, ImageFont  # Creates and draws interface artwork and renders text.
except Exception:
    Image = None
    ImageDraw = None
    ImageFont = None
# Provides Amulet's base operation panel.
from amulet_map_editor.programs.edit.api.operations import DefaultOperationUI

try:
    # Recognizes and themes supported flat notebook tabs when available.
    import wx.lib.agw.flatnotebook as flatnotebook
except Exception:
    flatnotebook = None

try:
    # Provides the optional menu bar and the lists of commands below it.
    import wx.lib.agw.flatmenu as flatmenu
except Exception:
    flatmenu = None


# =========================
# CONFIGURATION AND STARTUP
# =========================
CONFIG_FORMAT_VERSION = 3
MANAGE_DIALOG_DEFAULT_SIZE = (470, 370)
# Saved sizes have a lower limit. The window also measures the buttons so both columns fit.
MANAGE_DIALOG_MIN_SIZE = (340, 230)
# Settings are stored in Amulet's normal per-user plugin config folder.
CONFIG_FILE_NAME = "Dark Mode UI.config"
MAX_CONFIG_FILE_BYTES = 1024 * 1024
CONTROLLER_ATTR_NAME = "_amulet_dark_mode_ui_controller"
EDITOR_LOAD_ATTEMPT_COUNT = 0
EDITOR_LOAD_MAX_ATTEMPTS = 40
EDITOR_LOAD_DELAY_MS = 250
# Newly created or shown controls are collected briefly so one interface action triggers one
# small theme update instead of several full-window updates.
EVENT_RETHEME_DELAY_MS = 120
# Amulet can build a panel in stages. A create or show event may arrive before every control
# exists. A limited follow-up update themes the completed window.
EVENT_SETTLE_DELAY_MS = 320
# Focus changes on target windows provide a backup for Amulet panels that do not pass create
# or show events to their parent.
ROOT_ACTIVITY_COOLDOWN_MS = 250
# Dialogs can finish resizing after their controls are recolored. Watching the dialog's own
# size and repainting its background once keeps empty areas dark without monitoring every
# child.
SECONDARY_DIALOG_SIZE_COOLDOWN_MS = 120

# Plugin consoles use a shared name to request black backgrounds and green text. The older
# console name remains supported.
PLUGIN_CONSOLE_NAME_PREFIX = "AmuletPluginConsole"
LEGACY_CONSOLE_NAME = "DarkModeUIConsole"


# Custom utility-plugin windows can declare that they manage their own theme. Dark Mode UI
# skips those windows and their children, while the surrounding Amulet panel can still be
# themed.
CUSTOM_UI_THEME_OWNED_ATTR = "_amulet_utility_theme_owned"
CUSTOM_UI_NAME_PREFIX = "AmuletUtilityCustomUI"


def _diagnostic_error(exc):
    """Reports the error category and last plugin line without copying paths, file contents or exception text."""
    category = "Unexpected error"
    for kind in (PermissionError, FileNotFoundError, FileExistsError, TimeoutError, OSError,
                 UnicodeError, ValueError, TypeError, KeyError, IndexError, AttributeError,
                 ImportError, MemoryError, ArithmeticError, AssertionError, RuntimeError):
        if isinstance(exc, kind):
            category = kind.__name__
            break
    trace = exc.__traceback__
    line = None
    while trace is not None:
        if trace.tb_frame.f_globals is globals():
            line = trace.tb_lineno
        trace = trace.tb_next
    return f"{category} (plugin line {line})" if line else category



def _config_path() -> Path:
    """Returns the local per-user Dark Mode UI configuration path."""
    base = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
    return base / "AmuletTeam" / "AmuletMapEditor" / "Config" / "plugins" / "edit_plugins" / CONFIG_FILE_NAME


def _default_config() -> Dict[str, object]:
    """Returns default user settings for Dark Mode UI."""
    return {
        "format_version": CONFIG_FORMAT_VERSION,
        "enabled_on_editor_load": False,
        "enabled_on_startup": False,
        "scope_mode": "top",
        "skip_canvas": True,
        "dark_editor_border": False,
        "dark_dropdowns": False,
        "dark_editor_tabs": False,
        "dark_menu_bar": False,
        "button_hover_safe": True,
        "preserve_selection_colors": True,
        "color_coordinate_labels": False,
        "watch_new_controls": True,
        "max_depth": 18,
        "max_controls": 1500,
        "window_size": list(FLOATING_DEFAULT_SIZE),
        "manage_window_size": list(MANAGE_DIALOG_DEFAULT_SIZE),
        "console_visible": True,
    }


def _validated_size_pair(
    value,
    minimum,
    fallback,
    maximum=(2400, 1600),
):
    """Returns a width and height within the allowed size limits."""
    try:
        width, height = value
        if any(
            isinstance(item, bool) or not isinstance(item, int)
            for item in (width, height)
        ):
            raise ValueError
        return [
            max(minimum[0], min(int(width), maximum[0])),
            max(minimum[1], min(int(height), maximum[1])),
        ]
    except Exception:
        return [int(fallback[0]), int(fallback[1])]


def _normalize_config_data(data: Dict[str, object]) -> Dict[str, object]:
    """Normalizes recognized settings while preserving unknown entries."""
    source = dict(data) if isinstance(data, dict) else {}
    defaults = _default_config()
    normalized = dict(source)

    if "preserve_selection_colours" in source:
        source["preserve_selection_colors"] = source.get(
            "preserve_selection_colours"
        )
    if "colour_coordinate_labels" in source:
        source["color_coordinate_labels"] = source.get(
            "colour_coordinate_labels"
        )
    if (
        "enabled_on_editor_load" not in source
        and "enabled_on_startup" in source
    ):
        source["enabled_on_editor_load"] = source.get("enabled_on_startup")

    bool_keys = (
        "enabled_on_editor_load",
        "skip_canvas",
        "dark_editor_border",
        "dark_dropdowns",
        "dark_editor_tabs",
        "dark_menu_bar",
        "button_hover_safe",
        "preserve_selection_colors",
        "color_coordinate_labels",
        "watch_new_controls",
        "console_visible",
    )
    for key in bool_keys:
        value = source.get(key)
        normalized[key] = (
            value if isinstance(value, bool) else bool(defaults[key])
        )

    scope_mode = source.get("scope_mode")
    normalized["scope_mode"] = (
        scope_mode if isinstance(scope_mode, str) and scope_mode in {"top", "all"} else defaults["scope_mode"]
    )

    max_depth = source.get("max_depth")
    if isinstance(max_depth, int) and not isinstance(max_depth, bool):
        normalized["max_depth"] = max(1, min(max_depth, 40))
    else:
        normalized["max_depth"] = defaults["max_depth"]

    max_controls = source.get("max_controls")
    if isinstance(max_controls, int) and not isinstance(max_controls, bool):
        normalized["max_controls"] = max(100, min(max_controls, 5000))
    else:
        normalized["max_controls"] = defaults["max_controls"]

    normalized["window_size"] = _validated_size_pair(
        source.get("window_size"),
        (440, 580),
        defaults["window_size"],
    )
    normalized["manage_window_size"] = _validated_size_pair(
        source.get("manage_window_size"),
        MANAGE_DIALOG_MIN_SIZE,
        defaults["manage_window_size"],
    )

    normalized["format_version"] = CONFIG_FORMAT_VERSION
    normalized["enabled_on_startup"] = False
    normalized.pop("preserve_selection_colours", None)
    normalized.pop("colour_coordinate_labels", None)
    return normalized


def _read_config_text(path: Path) -> str:
    """Reads the original text so repair can also open files with broken JSON."""
    if path.stat().st_size > MAX_CONFIG_FILE_BYTES:
        raise ValueError("The config exceeds the 1 MiB safety limit.")
    return path.read_text(encoding="utf-8-sig")


def _write_config_atomically(path: Path, data: Dict[str, object]) -> None:
    """Uses the same format for settings and backups. The destination is replaced
    only after the full file has been written.
    """
    content = json.dumps(data, indent=2, ensure_ascii=False, sort_keys=True) + "\n"
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_name = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            prefix=path.name + ".",
            suffix=".tmp",
            dir=str(path.parent),
            delete=False,
        ) as temporary:
            # Keeping the path now lets cleanup run even if writing or flushing fails.
            temporary_name = temporary.name
            temporary.write(content)
            temporary.flush()
        os.replace(temporary_name, path)
        temporary_name = None
    finally:
        if temporary_name:
            try:
                Path(temporary_name).unlink()
            except Exception:
                pass


def _load_config() -> Dict[str, object]:
    """Loads, validates, and migrates the active Dark Mode UI configuration."""
    path = _config_path()
    try:
        if path.exists() and path.is_file():
            loaded = json.loads(_read_config_text(path))
            if isinstance(loaded, dict):
                return _normalize_config_data(loaded)
    except Exception:
        pass
    return _default_config()


def _save_config(config: Dict[str, object]) -> Tuple[bool, str]:
    """Saves checked settings and returns details for the local warning if saving fails."""
    path = _config_path()
    try:
        data = _normalize_config_data(config)
        _write_config_atomically(path, data)
        return True, ""
    except Exception as exc:
        return False, _diagnostic_error(exc)


def _find_top_window() -> Optional[wx.Window]:
    """Finds the main Amulet frame, not an arbitrary dialog or a custom plugin window."""
    try:
        windows = list(wx.GetTopLevelWindows())
    except Exception:
        return None
    candidates = []
    for window in windows:
        try:
            if not window or window.IsBeingDeleted() or not isinstance(window, wx.Frame):
                continue
            if window.GetParent() is not None:
                continue
            if getattr(window, CUSTOM_UI_THEME_OWNED_ATTR, False) or str(window.GetName() or "").startswith(CUSTOM_UI_NAME_PREFIX):
                continue
            cls = window.__class__
            # The installed editor identifies its primary frame as AmuletUI.
            if cls.__module__.startswith("amulet_map_editor.") and cls.__name__ == "AmuletUI":
                return window
            if str(window.GetTitle() or "").strip().lower().startswith("amulet "):
                candidates.append(window)
        except Exception:
            pass
    try:
        top = wx.GetApp().GetTopWindow()
        if top in candidates:
            return top
    except Exception:
        pass
    return candidates[0] if candidates else None


def _deactivate_replaced_controller(controller) -> None:
    """Stops event handlers belonging to an older theme controller.

    wx event bindings can keep the old controller alive. When Amulet refreshes the plugin, the
    old controller must stop handling events so it cannot compete with the replacement.
    """
    if controller is None:
        return
    try:
        controller._theme_active = False
    except Exception:
        pass
    try:
        controller.watch_new_controls = False
    except Exception:
        pass
    for pending_name in ("_event_retheme_call", "_settle_retheme_call"):
        try:
            pending = getattr(controller, pending_name, None)
            if pending is not None:
                pending.Stop()
        except Exception:
            pass


def _get_controller(top: wx.Window):
    """Returns the theme controller attached to one Amulet window."""
    existing = None
    try:
        existing = getattr(top, CONTROLLER_ATTR_NAME, None)
        if isinstance(existing, DarkModeController):
            return existing
    except Exception:
        existing = None
    controller = DarkModeController(top)
    was_active = bool(getattr(existing, "_theme_active", False))
    # Retains the original light colors during a plugin refresh instead of capturing dark colors as originals.
    if was_active:
        for name in ("_original_colors", "_original_extra_state", "_semantic_roles"):
            try:
                getattr(controller, name).update(getattr(existing, name))
            except Exception:
                pass
        for name in ("scope_mode", "skip_canvas", "dark_editor_border", "dark_dropdowns", "dark_editor_tabs", "dark_menu_bar", "button_hover_safe", "preserve_selection_colors", "color_coordinate_labels", "watch_new_controls", "max_depth", "max_controls"):
            try:
                setattr(controller, name, getattr(existing, name))
            except Exception:
                pass
    if getattr(existing, "_menus", None) and not existing._menus.close():
        return existing
    controller._restore_editor_frame = getattr(existing, "_restore_editor_frame", None)
    if controller._restore_editor_frame is not None:
        existing._restore_editor_frame = None
    if getattr(existing, "_tab_strips", None):
        existing._clear_editor_tabs()
    if getattr(existing, "_border_books", None):
        existing._clear_editor_borders()
    if getattr(existing, "_dropdowns", None):
        existing._clear_dropdowns()
    _deactivate_replaced_controller(existing)
    try:
        setattr(top, CONTROLLER_ATTR_NAME, controller)
    except Exception:
        pass
    if was_active:
        controller.apply(quiet=True)
    return controller


def _configure_controller(controller, config: Dict[str, object]) -> None:
    """Applies normalized configuration values to a controller instance."""
    controller.configure(
        scope_mode=str(config.get("scope_mode", "top")),
        skip_canvas=bool(config.get("skip_canvas", True)),
        dark_editor_border=bool(config.get("dark_editor_border", False)),
        dark_dropdowns=bool(config.get("dark_dropdowns", False)),
        dark_menu_bar=bool(config.get("dark_menu_bar", False)),
        dark_editor_tabs=bool(config.get("dark_editor_tabs", False)),
        button_hover_safe=bool(config.get("button_hover_safe", True)),
        preserve_selection_colors=bool(config.get("preserve_selection_colors", True)),
        color_coordinate_labels=bool(config.get("color_coordinate_labels", False)),
        watch_new_controls=bool(config.get("watch_new_controls", True)),
        max_depth=int(config.get("max_depth", 18)),
        max_controls=int(config.get("max_controls", 1500)),
    )


def _try_apply_on_editor_load() -> None:
    """Applies dark mode when the editor window and its controls are ready."""
    global EDITOR_LOAD_ATTEMPT_COUNT
    EDITOR_LOAD_ATTEMPT_COUNT += 1
    config = _load_config()
    if not bool(config.get("enabled_on_editor_load", False)):
        return
    top = _find_top_window()
    if top is None:
        if EDITOR_LOAD_ATTEMPT_COUNT < EDITOR_LOAD_MAX_ATTEMPTS:
            try:
                wx.CallLater(EDITOR_LOAD_DELAY_MS, _try_apply_on_editor_load)
            except Exception:
                pass
        return
    try:
        controller = _get_controller(top)
        _configure_controller(controller, config)
        controller.apply(quiet=True)
    except Exception:
        if EDITOR_LOAD_ATTEMPT_COUNT < EDITOR_LOAD_MAX_ATTEMPTS:
            try:
                wx.CallLater(EDITOR_LOAD_DELAY_MS, _try_apply_on_editor_load)
            except Exception:
                pass


def _schedule_editor_load_apply() -> None:
    """Schedules a limited number of checks for applying dark mode after the editor loads."""
    try:
        wx.CallLater(EDITOR_LOAD_DELAY_MS, _try_apply_on_editor_load)
    except Exception:
        try:
            wx.CallAfter(_try_apply_on_editor_load)
        except Exception:
            pass


# =========================
# PERSISTENT THEME CONTROLLER
# =========================
def _set_drawing_font(field, dc):
    font = field.GetFont()
    dc.SetFont(font)
    sample = "Mg"
    target_height = field.GetTextExtent(sample)[1]
    buffer_height = dc.GetTextExtent(sample)[1]
    # Each adjustment is checked because font sizes round to whole pixels.
    for _ in range(3):
        difference = abs(target_height - buffer_height)
        if min(target_height, buffer_height) <= 0 or difference <= 1:
            break
        adjusted = wx.Font(font)
        adjusted.SetFractionalPointSize(font.GetFractionalPointSize() * target_height / buffer_height)
        dc.SetFont(adjusted)
        measured = dc.GetTextExtent(sample)[1]
        if abs(measured - target_height) >= difference:
            dc.SetFont(font)
            break
        font, buffer_height = adjusted, measured
    return font


class _EditorMenus:
    # Amulet keeps its menu objects, keyboard shortcuts and command handlers.
    # Only the main window's visible menu bar changes.
    def __init__(self, controller, frame):
        self.controller = controller
        self.frame = frame
        self.source = None
        self.host = None
        self.bar = None
        self.views = []
        self.layout = None
        self.detached = False
        self.shortcuts = {}
        self.busy = False
        self.original_getter = frame.GetMenuBar
        self.previous_getter = vars(frame).get("GetMenuBar")
        frame.GetMenuBar = self._current_bar
        self.original_setter = frame.SetMenuBar
        self.previous_override = vars(frame).get("SetMenuBar")
        frame.SetMenuBar = self._replace_bar
        self.frame_id = frame.GetId()
        frame.Bind(wx.EVT_WINDOW_DESTROY, self._on_destroy)
        frame.Bind(wx.EVT_CHAR_HOOK, self._on_key)
        frame.Bind(wx.EVT_SYS_COLOUR_CHANGED, self._on_display)
        frame.Bind(wx.EVT_DPI_CHANGED, self._on_display)

    def _current_bar(self):
        # Amulet still needs the previous menu so it can release it on a page change.
        return self.source if self.detached else self.original_getter()

    def _replace_bar(self, menuBar):
        # While the dark strip is visible, a page change only replaces its commands.
        # The original menu stays off the screen until the dark strip is turned off.
        if not self.detached or self.busy or not self.frame or self.frame.IsBeingDeleted():
            result = self.original_setter(menuBar)
            self.sync()
            return result
        self.busy = True
        try:
            self.source = menuBar
            if menuBar and menuBar.GetMenuCount() and self.controller._custom_contrast_allowed():
                self._populate()
                self.bar.Refresh(False)
            else:
                self._restore()
        except Exception:
            self._restore()
            self.controller.log("Amulet kept its original menu bar.")
        finally:
            self.busy = False

    def _on_destroy(self, event):
        event.Skip()
        if event.GetId() == self.frame_id:
            # A detached menu is no longer among the frame's children.
            if self.detached and self.source:
                self.source.Destroy()
            self.frame = self.source = None

    def _on_display(self, event):
        event.Skip()
        wx.CallAfter(self.sync, True)

    def _on_key(self, event):
        key = event.GetKeyCode()
        if self.detached and not self.busy:
            command = self.shortcuts.get((event.GetModifiers(), key))
            if command is not None and self._run_command(command):
                return
        first = key == wx.WXK_F10 and not event.HasAnyModifiers()
        if (first or event.GetModifiers() == wx.MOD_ALT) and self.bar and self.frame.GetMenuBar() is self.source:
            if not any(entry.GetMenu().IsShown() for entry in self.bar._items):
                for entry in self.bar._items:
                    position, title = flatmenu.GetAccelIndex(entry.GetTitle())
                    letter = title[max(0, position):][:1].upper()
                    if first or (letter and ord(letter[0]) == key):
                        self.bar.ActivateMenu(entry)
                        return
        event.Skip()

    def _update_item(self, event):
        # Some commands become available while the same page stays open.
        if self.frame and self.source and self.source is self.frame.GetMenuBar():
            item = self.source.FindItemById(event.GetId())
            if item and not item.IsSeparator():
                event.Enable(item.IsEnabled())
                event.SetText(item.GetItemLabel())
                return
        event.Skip()

    def _command(self, event):
        self._run_command(event.GetId())

    def _run_command(self, command):
        # Clicks and keyboard shortcuts use the same command on the current page.
        if self.busy or not self.detached or not self.source or not self.frame:
            return False
        item = self.source.FindItemById(command)
        if not item or not item.IsEnabled():
            return False
        menu = item.GetMenu()
        event = wx.CommandEvent(wx.wxEVT_MENU, command)
        event.SetEventObject(menu)
        if menu.ProcessEvent(event):
            return True
        return self.frame.GetEventHandler().ProcessEvent(event)

    def _on_capture_lost(self, event):
        # A different window can take control of the pointer while a menu is open.
        menu = event.GetEventObject()
        if menu and menu.IsShown():
            menu.Dismiss(True, True)

    def _copy_menu(self, original):
        view = flatmenu.FlatMenu(self.bar)
        self.views.append(view)
        _mark_custom_ui_owned(view)
        view.Bind(wx.EVT_MOUSE_CAPTURE_LOST, self._on_capture_lost)
        view.GetRenderer = self.bar.GetRenderer
        for item in original.GetMenuItems():
            if item.IsSeparator():
                view.AppendSeparator()
                continue
            # Menus with special controls keep their original presentation.
            if item.GetKind() != wx.ITEM_NORMAL or item.GetBitmap().IsOk():
                raise ValueError
            shortcut = item.GetAccel()
            if shortcut:
                self.shortcuts.setdefault((shortcut.GetFlags(), shortcut.GetKeyCode()), item.GetId())
            child = item.GetSubMenu()
            submenu = self._copy_menu(child) if child else None
            row = flatmenu.FlatMenuItem(view, item.GetId(), item.GetItemLabel(), item.GetHelp(), wx.ITEM_NORMAL, submenu)
            # The menu measures each row as it is added, including space for shortcuts.
            row.SetFont(self.bar.GetFont())
            row.SetTextColour(self.controller.DARK_TEXT)
            row.Enable(item.IsEnabled())
            view.AppendItem(row)
        return view

    def _build(self, book):
        frame = self.frame
        self.host = _mark_custom_ui_owned(wx.Panel(frame, style=wx.BORDER_NONE))
        self.host.Hide()
        self.host.SetBackgroundColour(self.controller.DARK_WINDOW_BG)

        # Each menu bar has its own drawing settings so other windows keep their menu colors.
        class MenuRenderer(flatmenu.FMRenderer):
            def DrawMenuItem(self, item, dc, *args, **kwargs):
                if item.IsSeparator():
                    return super().DrawMenuItem(item, dc, *args, **kwargs)
                # Each command and its keyboard shortcut are drawn together.
                # Changing the font only while drawing keeps the row sizes intact.
                saved = item.GetFont()
                item.SetFont(_set_drawing_font(book, dc))
                try:
                    return super().DrawMenuItem(item, dc, *args, **kwargs)
                finally:
                    item.SetFont(saved)

        renderer = MenuRenderer()
        renderer.menuBarFaceColour = self.controller.DARK_WINDOW_BG
        renderer.menuFaceColour = self.controller.DARK_PANEL_BG
        renderer.SetMenuBarHighlightColour(wx.Colour(40, 40, 40))
        renderer.SetMenuHighlightColour(wx.Colour(40, 40, 40))
        renderer.menuBarFocusBorderColour = renderer.menuFocusBorderColour = wx.Colour(107, 156, 202)
        renderer.itemTextColourDisabled = wx.Colour(165, 165, 165)

        capture_lost = self._on_capture_lost

        class MenuBar(flatmenu.FlatMenuBar):
            def SetBarHeight(self):
                # The editor measures text on the current display. The full height
                # also sets the clickable area and the starting point of each list.
                self._barHeight = self._menuBarHeight = book.GetTextExtent("Mg")[1] + 2 * self._margin

            def GetRenderer(self):
                return renderer

            def UpdateAcceleratorTable(self):
                # The editor keeps its own shortcuts. Menu keys follow the current page.
                pass

            def CreateMoreMenu(self):
                # Narrow windows can group extra menus under an arrow.
                first = not self._moreMenu
                super().CreateMoreMenu()
                if first:
                    self._moreMenu.Bind(wx.EVT_MOUSE_CAPTURE_LOST, capture_lost)
                self._moreMenu.GetRenderer = self.GetRenderer
                _mark_custom_ui_owned(self._moreMenu)

        self.bar = MenuBar(self.host, spacer=frame.FromDIP(3), options=flatmenu.FM_OPT_IS_LCD)
        wx.Panel.SetBackgroundColour(self.bar, self.controller.DARK_WINDOW_BG)
        self.bar.SetFont(book.GetFont())
        self.bar.Bind(wx.EVT_UPDATE_UI, self._update_item)
        self.bar.Bind(wx.EVT_MENU, self._command)
        self._populate()
        height = self.bar.GetSize().height
        self.host.SetMinSize((-1, height))
        inner = wx.BoxSizer(wx.VERTICAL)
        inner.Add(self.bar, 1, wx.EXPAND)
        self.host.SetSizer(inner)
        self.auto_layout = frame.GetAutoLayout()
        self.layout = wx.BoxSizer(wx.VERTICAL)
        self.layout.Add(self.host, 0, wx.EXPAND)
        self.layout.Add(book, 1, wx.EXPAND)
        frame.SetSizer(self.layout)

    def _dismiss(self):
        if self.bar._moreMenu and self.bar._moreMenu.IsShown():
            self.bar._moreMenu.Dismiss(True, True)
        for index in range(self.bar.GetMenuCount()):
            menu = self.bar.GetMenu(index)
            if menu.IsShown():
                menu.Dismiss(True, True)

    def _populate(self):
        # Only the headings and command lists change. The dark strip and the
        # notebook keep their positions while Amulet switches pages.
        self.shortcuts.clear()
        if self.views:
            self._dismiss()
            if self.bar._moreMenu:
                self.bar._moreMenu.Clear()
            while self.bar.GetMenuCount():
                self.bar.Remove(self.bar.GetMenuCount() - 1)
            for view in reversed(self.views):
                view.Destroy()
            self.views.clear()
            self.bar._curretHiliteItem = -1
        for index in range(self.source.GetMenuCount()):
            if not self.source.GetMenuLabelText(index):
                raise ValueError
            if self.source.IsAttached() and not self.source.IsEnabledTop(index):
                raise ValueError
            self.bar.Append(self._copy_menu(self.source.GetMenu(index)), self.source.GetMenuLabel(index))

    def sync(self, refresh=False):
        frame = self.frame
        if self.busy or not frame or frame.IsBeingDeleted():
            return
        source = frame.GetMenuBar()
        if not refresh and source is self.source:
            return
        self.busy = True
        try:
            book = getattr(frame, "_level_notebook", None)
            if self.detached and book and self.controller._custom_contrast_allowed():
                # A display change can resize the strip without showing the native menu.
                self.bar.SetFont(book.GetFont())
                self.bar._margin = frame.FromDIP(3)
                self.bar.SetBarHeight()
                self.host.SetMinSize((-1, self.bar._barHeight))
                self._populate()
                frame.Layout()
                self.host.Layout()
                return
            if not self._restore():
                return
            self.source = source
            if not source or not source.GetMenuCount() or not book or book.GetParent() is not frame:
                return
            # A custom window layout or a high contrast theme keeps its own menu bar.
            if frame.GetSizer() or book.GetContainingSizer() or not self.controller._custom_contrast_allowed():
                return
            self._build(book)
            if self.original_getter() is not source:
                self._restore()
                return
            self.original_setter(None)
            self.detached = self.original_getter() is None
            if not self.detached:
                self._restore()
                return
            self.host.Show()
            frame.Layout()
        except Exception:
            self._restore()
            self.controller.log("The dark menu bar is unavailable for this layout.")
        finally:
            self.busy = False

    def _restore(self):
        frame = self.frame
        if self.detached:
            try:
                self.original_setter(self.source)
                if self.original_getter() is not self.source:
                    return False
            except (RuntimeError, TypeError, wx.PyAssertionError):
                return False
            self.detached = False
        self.shortcuts.clear()
        if self.host:
            if self.bar:
                self._dismiss()
            self.views.clear()
            self.host.Hide()
            if self.layout and frame.GetSizer() is self.layout:
                frame.SetSizer(None)
                frame.SetAutoLayout(self.auto_layout)
            self.host.Destroy()
            self.host = self.bar = self.layout = None
            frame.Layout()
        return True

    def close(self):
        frame = self.frame
        if frame and not frame.IsBeingDeleted():
            self.busy = True
            if not self._restore():
                self.busy = False
                return False
            # A later change made by another plugin must stay in place.
            if frame.GetMenuBar == self._current_bar:
                if self.previous_getter is None:
                    del frame.GetMenuBar
                else:
                    frame.GetMenuBar = self.previous_getter
            if frame.SetMenuBar == self._replace_bar:
                if self.previous_override is None:
                    del frame.SetMenuBar
                else:
                    frame.SetMenuBar = self.previous_override
            frame.Unbind(wx.EVT_WINDOW_DESTROY, handler=self._on_destroy)
            frame.Unbind(wx.EVT_CHAR_HOOK, handler=self._on_key)
            frame.Unbind(wx.EVT_SYS_COLOUR_CHANGED, handler=self._on_display)
            frame.Unbind(wx.EVT_DPI_CHANGED, handler=self._on_display)
        self.frame = self.source = None
        return True


class _SideTabFace(wx.Window):
    # The tab keeps its own dark surface when the editor redraws the page behind it.
    # Only this label is disabled. Windows sends clicks to the original tab underneath.
    def __init__(self, book, rect, index, label):
        self.index = index
        self.label = label
        super().__init__(book, pos=rect.GetPosition(), size=rect.GetSize(), style=wx.BORDER_NONE)
        _mark_custom_ui_owned(self)
        self.Disable()
        self.SetBackgroundStyle(wx.BG_STYLE_PAINT)
        self.Bind(wx.EVT_PAINT, self._paint)

    def _paint(self, event):
        dc = wx.AutoBufferedPaintDC(self)
        book = self.GetParent()
        selected = self.index == book.GetSelection()
        shade = 60 if selected else 32
        dc.SetBackground(wx.Brush(wx.Colour(shade, shade, shade)))
        dc.Clear()
        dc.SetFont(book.GetFont())
        dc.SetTextForeground(wx.Colour(240, 240, 240))
        dc.SetBackgroundMode(wx.TRANSPARENT)
        width, height = self.GetClientSize()
        # The label reads from bottom to top, so its length runs along the tab's height.
        length, depth = dc.GetTextExtent(self.label)
        dc.DrawRotatedText(self.label, (width - depth) // 2, (height + length) // 2, 90)
        if selected and book.HasFocus():
            dc.SetPen(wx.Pen(wx.Colour(180, 180, 180), 1, wx.PENSTYLE_DOT))
            dc.SetBrush(wx.TRANSPARENT_BRUSH)
            dc.DrawRectangle(1, 1, width - 2, height - 2)


class _WorldTabArt(aui.AuiDefaultTabArt):
    # Amulet uses the same renderer for the tab labels and the close button,
    # including when the pointer moves over them or leaves the tab row.
    def __init__(self, controller):
        super().__init__()
        self._controller = weakref.ref(controller)

    def DrawBackground(self, dc, window, rect):
        controller = self._controller()
        if not controller or not controller._can_paint_tabs(window):
            return super().DrawBackground(dc, window, rect)
        pen, brush = dc.GetPen(), dc.GetBrush()
        try:
            dc.SetPen(wx.TRANSPARENT_PEN)
            dc.SetBrush(wx.Brush(controller.DARK_WINDOW_BG))
            dc.DrawRectangle(rect)
        finally:
            dc.SetPen(pen)
            dc.SetBrush(brush)

    def DrawTab(self, dc, window, page, slot, state, face, button):
        controller = self._controller()
        if not controller or not controller._can_paint_tabs(window):
            return super().DrawTab(dc, window, page, slot, state, face, button)
        # wx measures the label and close button. The temporary drawing surface
        # uses the same coordinates so each clickable area stays aligned.
        width, height = window.GetClientSize()
        if width > 0 and height > 0:
            try:
                # Windows already reports the strip size in pixels. The bitmap
                # needs the display scale for text and spacing, not extra pixels.
                bitmap = wx.Bitmap(width, height)
                bitmap.SetScaleFactor(window.GetDPIScaleFactor())
                buffer = wx.MemoryDC(bitmap)
                try:
                    if self._same_tab_size(dc, buffer, window, page, state):
                        buffer.SetBackground(wx.WHITE_BRUSH)
                        buffer.Clear()
                        extent = super().DrawTab(buffer, window, page, slot, state, face, button)
                        visible = wx.Rect(face)
                        visible.Intersect(window.GetClientRect())
                        if not visible.IsEmpty():
                            controller._shade_tab(buffer, visible, page.active)
                            x, y, w, h = visible
                            if dc.Blit(x, y, w, h, buffer, x, y):
                                return extent
                finally:
                    buffer.SelectObject(wx.NullBitmap)
            except (AttributeError, RuntimeError, TypeError, ValueError):
                pass
        # A different font measurement would move the next tab and its close
        # button. Drawing on the original surface keeps their positions intact.
        extent = super().DrawTab(dc, window, page, slot, state, face, button)
        visible = wx.Rect(face)
        visible.Intersect(window.GetClientRect())
        if not visible.IsEmpty():
            controller._shade_tab(dc, visible, page.active)
        return extent

    def _same_tab_size(self, dc, buffer, window, page, state):
        if buffer.GetSize() != window.GetClientSize():
            return False
        # The tab width and the distance to the next tab can differ when
        # their edges overlap. Both measurements need to match the screen.
        args = (window, page.caption, page.bitmap, page.active, state)
        return super().GetTabSize(dc, *args) == super().GetTabSize(buffer, *args)


class DarkModeController:
    """Applies, maintains, inspects, and reverses the Amulet dark theme."""
    DARK_WINDOW_BG = wx.Colour(30, 30, 30)
    DARK_PANEL_BG = wx.Colour(37, 37, 38)
    DARK_TEXT = wx.Colour(225, 225, 225)
    DARK_MUTED_TEXT = wx.Colour(185, 185, 185)
    DARK_INPUT_BG = wx.Colour(25, 25, 25)
    DARK_CONSOLE_BG = wx.Colour(0, 0, 0)
    DARK_CONSOLE_TEXT = wx.Colour(0, 255, 0)
    DARK_BUTTON_BG = wx.Colour(50, 50, 50)
    DARK_BUTTON_FORCED_LIGHT_HOVER_TEXT = wx.Colour(24, 24, 24)
    DARK_BUTTON_NORMAL_TEXT = wx.Colour(225, 225, 225)
    DARK_DISABLED_BUTTON_BG = wx.Colour(42, 42, 42)
    DARK_DISABLED_BUTTON_TEXT = wx.Colour(150, 150, 150)
    DARK_DISABLED_INPUT_BG = wx.Colour(32, 32, 32)
    DARK_DISABLED_INPUT_TEXT = wx.Colour(145, 145, 145)
    DARK_BITMAP_BUTTON_BG = wx.Colour(43, 43, 43)
    DARK_BORDER = wx.Colour(70, 70, 70)
    DARK_POINT_1_BG = wx.Colour(54, 126, 70)
    DARK_POINT_2_BG = wx.Colour(84, 76, 150)
    DARK_SELECTION_BOX_BG = wx.Colour(82, 82, 82)
    MAX_SAFE_DEPTH = 40
    MAX_SAFE_CONTROLS = 5000

    def __init__(self, owner: wx.Window):
        """Prepares to track which controls change color in one Amulet window."""
        self.owner_ref = weakref.ref(owner)
        self._restore_editor_frame = None
        self._log_callbacks: List[weakref.ReferenceType] = []
        self._original_colors: "weakref.WeakKeyDictionary[wx.Window, Tuple[wx.Colour, wx.Colour]]" = weakref.WeakKeyDictionary()
        self._original_extra_state: "weakref.WeakKeyDictionary[wx.Window, Dict[str, object]]" = weakref.WeakKeyDictionary()
        self._semantic_roles: "weakref.WeakKeyDictionary[wx.Window, str]" = weakref.WeakKeyDictionary()
        self._hover_bound_windows = weakref.WeakSet()
        self._currently_hovered_buttons = weakref.WeakSet()
        self._dropdowns = weakref.WeakSet()
        self._dropdown_pending = weakref.WeakSet()
        self._tab_strips = weakref.WeakSet()
        self._side_faces = weakref.WeakKeyDictionary()
        self._side_pending = weakref.WeakSet()
        self._side_clipped = weakref.WeakSet()
        # Keeping a reference to each row of world tabs lets the plugin restore
        # the original tab style while the row is still open.
        self._world_art = {}
        self._border_books = weakref.WeakSet()
        self._outer_colors = weakref.WeakKeyDictionary()
        self._border_pending = weakref.WeakSet()
        self._watch_bound_windows = weakref.WeakSet()
        self._property_panels = weakref.WeakSet()
        self._root_activity_bound_windows = weakref.WeakSet()
        self._pending_theme_windows = weakref.WeakSet()
        self._pending_settle_roots = weakref.WeakSet()
        self._known_target_roots = weakref.WeakSet()
        self._root_activity_last_queued = {}
        self._event_retheme_call = None
        self._settle_retheme_call = None
        self._event_retheme_pending = False
        self._event_batch_count = 0
        self._event_window_count = 0
        self._settle_batch_count = 0
        self._last_event_report = ""
        self._theme_active = False
        self.scope_mode = "top"
        self.skip_canvas = True
        self.dark_editor_border = False
        self.dark_dropdowns = False
        self.dark_menu_bar = False
        self._menus = None
        self.dark_editor_tabs = False
        self.button_hover_safe = True
        self.preserve_selection_colors = True
        self.color_coordinate_labels = False
        self.watch_new_controls = True
        self.max_depth = 18
        self.max_controls = 1500

    # ------------------------------------------------------------
    # Logging
    # ------------------------------------------------------------

    def add_logger(self, logger) -> None:
        """Registers a log callback without preventing Python from releasing its owner."""
        try:
            self._log_callbacks.append(weakref.WeakMethod(logger))
        except TypeError:
            try:
                self._log_callbacks.append(weakref.ref(logger))
            except Exception:
                pass

    def log(self, message: str = "") -> None:
        """Writes to stdout and forwards the message to live UI loggers."""
        try:
            print("[Dark Mode UI] " + message.replace("\n", "\n[Dark Mode UI] "))
        except (OSError, ValueError):
            pass
        live = []
        for callback_ref in list(self._log_callbacks):
            try:
                callback = callback_ref()
            except Exception:
                callback = None
            if callback is None:
                continue
            live.append(callback_ref)
            try:
                wx.CallAfter(callback, message)
            except Exception:
                try:
                    callback(message)
                except Exception:
                    pass
        self._log_callbacks = live

    def configure(self, *, scope_mode: str, skip_canvas: bool, button_hover_safe: bool, preserve_selection_colors: bool, color_coordinate_labels: bool, watch_new_controls: bool, max_depth: int, max_controls: int, dark_editor_border: bool = False, dark_dropdowns: bool = False, dark_editor_tabs: bool = False, dark_menu_bar: bool = False) -> None:
        """Applies user settings within their supported limits."""
        self.scope_mode = scope_mode
        self.skip_canvas = skip_canvas
        self.dark_editor_border = dark_editor_border
        self.dark_dropdowns = dark_dropdowns
        self.dark_menu_bar = dark_menu_bar
        self.dark_editor_tabs = dark_editor_tabs
        self.button_hover_safe = button_hover_safe
        self.preserve_selection_colors = preserve_selection_colors
        self.color_coordinate_labels = color_coordinate_labels
        self.watch_new_controls = watch_new_controls
        self.max_depth = max(1, min(int(max_depth), self.MAX_SAFE_DEPTH))
        self.max_controls = max(100, min(int(max_controls), self.MAX_SAFE_CONTROLS))

    # ------------------------------------------------------------
    # Safe wx helpers
    # ------------------------------------------------------------

    def _report_control(self, window):
        """Uses the nearest built-in control type. Custom class names can include names from local plugin files."""
        for kind in type(window).__mro__:
            if vars(wx).get(kind.__name__) is kind or vars(aui).get(kind.__name__) is kind:
                return kind.__name__
        return "Other control"

    def _safe_class_name(self, window: wx.Window) -> str:
        """Returns a control's Python module and class name for the report, falling back to the
        type name if needed.
        """
        try:
            return window.__class__.__module__ + "." + window.__class__.__name__
        except Exception:
            return type(window).__name__

    def _safe_label(self, window: wx.Window) -> str:
        """Returns the first useful display label exposed by a wx window."""
        for method_name in ("GetLabelText", "GetLabel", "GetTitle", "GetName"):
            try:
                method = getattr(window, method_name, None)
                value = method() if method else ""
                if value:
                    return str(value).replace("\n", "\\n")
            except Exception:
                pass
        return ""

    def _safe_color_text(self, color) -> str:
        """Formats a valid color as an RGB hex value, or reports that the color is invalid or unknown."""
        try:
            if not color or not color.IsOk():
                return "invalid"
            return "#{:02X}{:02X}{:02X}".format(color.Red(), color.Green(), color.Blue())
        except Exception:
            return "unknown"

    def _safe_get_bg(self, window: wx.Window):
        """Reads a control's background color, returning None if wxPython cannot read it."""
        try:
            return window.GetBackgroundColour()
        except Exception:
            return None

    def _safe_get_fg(self, window: wx.Window):
        """Reads a control's text or foreground color, returning None if wxPython cannot read it."""
        try:
            return window.GetForegroundColour()
        except Exception:
            return None

    def _safe_is_shown(self, window: wx.Window) -> bool:
        """Checks whether a control is visible. If the check fails, treats it as visible."""
        try:
            return bool(window.IsShown())
        except Exception:
            return True

    def _safe_is_enabled(self, window: wx.Window) -> bool:
        """Checks whether a control is enabled. If the check fails, treats it as enabled."""
        try:
            return bool(window.IsEnabled())
        except Exception:
            return True

    def _safe_children(self, window: wx.Window) -> List[wx.Window]:
        """Returns child windows or an empty list when wx access fails."""
        try:
            return list(window.GetChildren())
        except Exception:
            return []

    def _is_theme_owned(self, window: wx.Window) -> bool:
        """Checks whether a control manages its own complete visual theme."""
        if window is None:
            return False
        try:
            if bool(getattr(window, CUSTOM_UI_THEME_OWNED_ATTR, False)):
                return True
        except Exception:
            pass
        try:
            name = str(window.GetName() or "")
            # Names beginning with the shared prefix mark windows that manage their own theme.
            # Both the Prefix:Role form and compatible suffixes are recognized.
            return name.startswith(CUSTOM_UI_NAME_PREFIX)
        except Exception:
            return False

    def _is_within_theme_owned(self, window: wx.Window) -> bool:
        """Checks whether a window or any of its parents manages its own theme."""
        current = window
        seen = set()
        while current is not None and id(current) not in seen:
            seen.add(id(current))
            if self._is_theme_owned(current):
                return True
            current = self._safe_parent(current)
        return False

    def _theme_target_allowed(self, window: wx.Window, allow_canvas=False) -> bool:
        """Checks whether a control belongs to the chosen window scope, has its own theme, is a
        temporary window or is a canvas excluded by the settings.
        """
        owner = self.owner_ref()
        try:
            if not owner or not window or owner.IsBeingDeleted() or window.IsBeingDeleted():
                return False
        except Exception:
            return False
        if self._is_within_theme_owned(window):
            return False
        root = self._top_level_for_window(window)
        if root is None or self._is_transient_top_level(root):
            return False
        if self.scope_mode != "all" and not self._is_owned_by_window(root, owner):
            return False
        # Amulet places normal editor tools beneath its OpenGL canvas.
        return allow_canvas or not self.skip_canvas or not self._looks_like_canvas(window)

    def _safe_size(self, window: wx.Window) -> str:
        """Returns a compact diagnostic size string."""
        try:
            size = window.GetSize()
            return f"{int(size.width)}x{int(size.height)}"
        except Exception:
            return "unknown"

    def _color_close(self, color, target: wx.Colour, tolerance: int = 10) -> bool:
        """Checks whether the red, green and blue values are each within the allowed difference
        from the target color.
        """
        try:
            return bool(color and color.IsOk() and abs(color.Red() - target.Red()) <= tolerance and abs(color.Green() - target.Green()) <= tolerance and abs(color.Blue() - target.Blue()) <= tolerance)
        except Exception:
            return False

    def _is_property_label(self, window):
        """Identifies labels in Amulet's manual block property editor."""
        return isinstance(window, wx.StaticText) and self._safe_class_name(
            self._safe_parent(window)
        ) == "amulet_map_editor.api.wx.ui.block_select.properties.ManualPropertySelect"

    def _on_property_text(self, event):
        """Keeps the status text readable after Amulet validates a property value."""
        event.Skip()
        if not self._theme_active:
            return
        field = event.GetEventObject()
        if not isinstance(field, wx.TextCtrl):
            return
        row = field.GetContainingSizer()
        if row is None:
            return
        for item in row.GetChildren():
            label = item.GetWindow()
            if self._is_property_label(label) and self._theme_target_allowed(label):
                bg, fg = self._choose_dark_colors(label)
                self._set_window_colors(label, bg, fg)

    def _looks_like_canvas(self, window: wx.Window) -> bool:
        """Recognizes likely drawing and rendering controls by their class or module names. These
        controls can be excluded from recoloring.
        """
        try:
            words = f"{type(window).__module__}.{self._safe_class_name(window)}".lower()
        except Exception:
            words = type(window).__name__.lower()
        return any(token in words for token in ("glcanvas", "opengl", "canvas", "renderer", "viewport"))

    def _is_button_like(self, window: wx.Window) -> bool:
        """Identifies native and custom button-like controls."""
        try:
            if isinstance(window, (wx.Button, wx.ToggleButton, wx.BitmapButton)):
                return True
        except Exception:
            pass
        class_name = self._safe_class_name(window).lower()
        return "button" in class_name or "movebutton" in class_name

    def _is_transient_top_level(self, window: wx.Window) -> bool:
        """Identifies temporary popups and tooltips.

        Native controls recreate these windows as choices, menus or help bubbles open.
        Treating them like permanent theme targets would cause unnecessary repainting.
        """
        transient_types = []
        for type_name in ("PopupWindow", "PopupTransientWindow", "TipWindow"):
            window_type = getattr(wx, type_name, None)
            if window_type is not None:
                transient_types.append(window_type)
        try:
            if transient_types and isinstance(window, tuple(transient_types)):
                return True
        except Exception:
            pass
        class_name = self._safe_class_name(window).lower()
        return any(
            token in class_name
            for token in ("popupwindow", "popuptransient", "tooltip", "tipwindow")
        )

    def _is_owned_by_window(
        self,
        window: wx.Window,
        owner: wx.Window,
    ) -> bool:
        """Checks whether a window belongs to the selected Amulet window.

        World Select may be reused from Main Menu or created again after Close World. Separate
        dialogs can still belong to the selected window even when they are not ordinary child
        panels.
        """
        current = window
        seen = set()
        while current is not None and id(current) not in seen:
            seen.add(id(current))
            if current is owner:
                return True
            current = self._safe_parent(current)
        return False

    def get_targets(self) -> List[wx.Window]:
        """Returns the top-level windows covered by the selected scope.

        Both options include the main window and its dialogs. The wider setting also
        includes separate windows such as World Select. Temporary popups are excluded.
        """
        owner = self.owner_ref()
        try:
            top_levels = [
                window
                for window in wx.GetTopLevelWindows()
                if (
                    window is not None
                    and not self._is_transient_top_level(window)
                    and self._theme_target_allowed(window)
                )
            ]
        except Exception:
            top_levels = []

        if self.scope_mode == "all":
            if top_levels:
                return top_levels
            return [owner] if self._theme_target_allowed(owner) else []

        if owner is None:
            return []

        targets = [owner] if self._theme_target_allowed(owner) else []
        seen = {id(owner)}
        for window in top_levels:
            if id(window) in seen:
                continue
            if self._is_owned_by_window(window, owner):
                targets.append(window)
                seen.add(id(window))
        return targets

    def walk_windows(self, roots: Iterable[wx.Window], include_hidden: bool, max_depth: Optional[int] = None, max_controls: Optional[int] = None) -> Tuple[List[Tuple[int, wx.Window]], bool]:
        """Lists the windows and child controls considered for theme updates and reports,
        respecting the depth and control-count limits. Hidden controls can be included when
        requested. The canvas itself may be skipped later while its ordinary child controls
        remain eligible.
        """
        result: List[Tuple[int, wx.Window]] = []
        truncated = False
        seen = set()
        max_depth = self.max_depth if max_depth is None else int(max_depth)
        max_controls = self.max_controls if max_controls is None else int(max_controls)

        def walk(window: wx.Window, depth: int) -> None:
            """Visits each eligible control once, then checks its children within the depth limit.
            Hidden controls are omitted from the result when requested, but their children can still be visited.
            """
            nonlocal truncated
            if window is None or truncated:
                return
            if not self._theme_target_allowed(window, allow_canvas=True):
                return
            marker = id(window)
            if marker in seen:
                return
            seen.add(marker)
            if len(result) >= max_controls:
                truncated = True
                return
            if include_hidden or self._safe_is_shown(window):
                result.append((depth, window))
            if depth >= max_depth:
                return
            for child in self._safe_children(window):
                walk(child, depth + 1)

        for root in roots:
            walk(root, 0)
        return result, truncated

    # ------------------------------------------------------------
    # Theme color selection and application
    # ------------------------------------------------------------

    def _colors_equal(self, first, second) -> bool:
        """Returns True when two wx colors have the same RGBA components."""
        try:
            if not first or not second or not first.IsOk() or not second.IsOk():
                return False
            return (
                first.Red(),
                first.Green(),
                first.Blue(),
                first.Alpha(),
            ) == (
                second.Red(),
                second.Green(),
                second.Blue(),
                second.Alpha(),
            )
        except Exception:
            return False

    def _safe_parent(self, window: wx.Window) -> Optional[wx.Window]:
        """Returns the parent window without stopping the theme update if the wx object has been
        destroyed.
        """
        try:
            return window.GetParent()
        except Exception:
            return None

    def _top_level_for_window(self, window: wx.Window) -> Optional[wx.Window]:
        """Returns the nearest top-level parent for one themed control."""
        current = window
        last = window
        seen = set()
        while current is not None and id(current) not in seen:
            seen.add(id(current))
            last = current
            try:
                if isinstance(current, wx.TopLevelWindow):
                    return current
            except Exception:
                pass
            current = self._safe_parent(current)
        return last

    def _is_secondary_top_level(self, window: wx.Window) -> bool:
        """Checks whether a window is a separate top-level window other than the main Amulet
        window, excluding temporary popups.
        """
        owner = self.owner_ref()
        try:
            return (
                isinstance(window, wx.TopLevelWindow)
                and window is not owner
                and not self._is_transient_top_level(window)
            )
        except Exception:
            return False

    def _repaint_secondary_dialog(self, root: wx.Window) -> None:
        """Repaints the background of a separate dialog after its native sizing finishes.

        Only the dialog itself is updated immediately, so blank areas receive the theme
        without redrawing every child control individually.
        """
        if not self._is_secondary_top_level(root) or not self._theme_target_allowed(root):
            return

        try:
            self._remember_original_state(root)
            bg, fg = self._choose_dark_colors(root)
            # The dialog's colors are applied again even if wx reports they already match.
            # Resizing can expose the system background although GetBackgroundColour still
            # returns the dark value.
            root.SetBackgroundColour(bg)
            root.SetForegroundColour(fg)
        except Exception:
            pass

        try:
            root.Layout()
        except Exception:
            pass
        try:
            # eraseBackground=True also redraws the empty parts of the dialog.
            root.Refresh(True)
        except Exception:
            try:
                root.Refresh()
            except Exception:
                pass
        try:
            # Only the secondary dialog itself receives an immediate repaint.
            root.Update()
        except Exception:
            pass

    def _event_theme_target(self, window: wx.Window) -> wx.Window:
        """Chooses the window or group of controls affected by a theme event.

        Events inside the main window update the relevant group of controls. Events inside a
        separate dialog update that dialog as a whole so its frame, panels and controls
        receive consistent colors.
        """
        root = self._top_level_for_window(window)
        owner = self.owner_ref()
        if (
            root is not None
            and root is not owner
            and not self._is_transient_top_level(root)
        ):
            return root
        return window

    def _deduplicate_theme_roots(self, windows: Iterable[wx.Window]) -> List[wx.Window]:
        """Combines repeated theme targets and removes child targets already covered by a parent.
        Separate top-level dialogs remain independent targets even if they have a parent
        window.
        """
        # Window IDs keep the first occurrence of each window in the original order.
        unique = {}
        for window in windows:
            if not self._theme_target_allowed(window) or id(window) in unique:
                continue
            try:
                if window.IsBeingDeleted():
                    continue
            except Exception:
                pass
            unique[id(window)] = window

        roots = []
        for window in unique.values():
            # Each top-level window remains a separate theme target, even when wx lists
            # another window as its parent. Owned dialogs may not appear in GetChildren, so
            # combining those targets could miss a new World Select window.
            try:
                if isinstance(window, wx.TopLevelWindow):
                    roots.append(window)
                    continue
            except Exception:
                pass

            parent = self._safe_parent(window)
            has_queued_ancestor = False
            visited = set()
            while parent is not None and id(parent) not in visited:
                visited.add(id(parent))
                if id(parent) in unique:
                    has_queued_ancestor = True
                    break
                parent = self._safe_parent(parent)
            if not has_queued_ancestor:
                roots.append(window)
        return roots

    def _remember_original_state(self, window: wx.Window) -> None:
        """Saves a control's background and foreground colors before the first change. Also saves
        supported notebook tab colors when notebook theming is enabled.
        """
        try:
            if window not in self._original_colors:
                self._original_colors[window] = (wx.Colour(self._safe_get_bg(window)), wx.Colour(self._safe_get_fg(window)))
        except Exception:
            pass
        try:
            if self.dark_editor_tabs and window not in self._original_extra_state:
                state = {}
                if flatnotebook is not None and isinstance(window, flatnotebook.FlatNotebook):
                    for getter_name in ("GetActiveTabColour", "GetActiveTabTextColour", "GetNonActiveTabTextColour", "GetTabAreaColour", "GetGradientColourFrom", "GetGradientColourTo", "GetGradientColourBorder"):
                        getter = getattr(window, getter_name, None)
                        setter = getattr(window, "Set" + getter_name[3:], None)
                        if callable(getter) and callable(setter):
                            try:
                                color = wx.Colour(getter())
                                if color.IsOk():
                                    state[getter_name] = color
                            except Exception:
                                pass
                if state:
                    self._original_extra_state[window] = state
        except Exception:
            pass

    def _set_window_colors(
        self,
        window: wx.Window,
        bg: wx.Colour,
        fg: wx.Colour,
    ) -> Tuple[bool, str, bool]:
        """Applies only color values that differ from the current control state.

        Limiting updates to changed colors avoids repeated native repaints,
        including when all top-level windows are targeted.
        """
        self._remember_original_state(window)
        errors = []
        changed = False

        current_bg = self._safe_get_bg(window)
        if not self._colors_equal(current_bg, bg):
            try:
                window.SetBackgroundColour(bg)
                changed = True
            except Exception as exc:
                errors.append(f"background: {_diagnostic_error(exc)}")

        current_fg = self._safe_get_fg(window)
        if not self._colors_equal(current_fg, fg):
            try:
                window.SetForegroundColour(fg)
                changed = True
            except Exception as exc:
                errors.append(f"foreground: {_diagnostic_error(exc)}")

        if changed:
            try:
                # Refresh schedules one normal repaint rather than immediately
                # repainting each control, which reduces flicker.
                window.Refresh(False)
            except Exception:
                pass

        return not errors, "; ".join(errors), changed

    def _is_static_text_like(self, window: wx.Window) -> bool:
        """Returns whether a control behaves like a static text label."""
        try:
            if isinstance(window, wx.StaticText):
                return True
        except Exception:
            pass
        return "statictext" in self._safe_class_name(window).lower()

    def _is_dark_mode_console(self, window: wx.Window) -> bool:
        """Returns True for recognized plugin report and diagnostic consoles."""
        try:
            name = str(window.GetName() or "")
            return (
                name == LEGACY_CONSOLE_NAME
                or name == PLUGIN_CONSOLE_NAME_PREFIX
                or name.startswith(PLUGIN_CONSOLE_NAME_PREFIX + ":")
            )
        except Exception:
            return False

    def _semantic_dark_colors(self, window: wx.Window) -> Optional[Tuple[wx.Colour, wx.Colour]]:
        """Chooses dark colors based on a recognized control's purpose."""
        role = None
        try:
            role = self._semantic_roles.get(window)
        except Exception:
            role = None

        if role is None:
            current_bg = self._safe_get_bg(window)
            original_bg = None
            try:
                if window in self._original_colors:
                    original_bg = self._original_colors[window][0]
            except Exception:
                original_bg = None

            class_name = self._safe_class_name(window).lower()
            label = self._safe_label(window).lower().strip()
            color_candidates = [current_bg, original_bg]
            is_label = self._is_static_text_like(window)

            is_green = any(self._color_close(bg, wx.Colour(160, 215, 145), 30) for bg in color_candidates)
            is_purple = any(self._color_close(bg, wx.Colour(150, 150, 215), 30) for bg in color_candidates)
            is_gray = any(self._color_close(bg, wx.Colour(150, 150, 150), 40) for bg in color_candidates)

            # Coordinate labels and coordinate value fields need separate roles.
            # The labels are identified by text. The input fields are identified
            # by their original color, not by nearby label text.
            if is_label and label in {"x1", "y1", "z1"}:
                role = "point1_label"
            elif is_label and label in {"x2", "y2", "z2"}:
                role = "point2_label"
            elif is_green and not is_label:
                role = "point1"
            elif is_purple and not is_label:
                role = "point2"
            elif is_gray and not is_label:
                role = "box"
            elif "point1" in class_name or "move point 1" in label or "point 1" in label:
                role = "point1"
            elif "point2" in class_name or "move point 2" in label or "point 2" in label:
                role = "point2"
            elif "selectionmovebutton" in class_name or "move box" in label:
                role = "box"

            if role is not None:
                try:
                    self._semantic_roles[window] = role
                except Exception:
                    pass

        # The Preserve colors option applies to the actual Amulet selection fields / buttons.
        if self.preserve_selection_colors:
            if role == "point1":
                return self.DARK_POINT_1_BG, self.DARK_TEXT
            if role == "point2":
                return self.DARK_POINT_2_BG, self.DARK_TEXT
            if role == "box":
                return self.DARK_SELECTION_BOX_BG, self.DARK_TEXT

        # Coordinate labels are a separate optional visual hint. This lets users
        # turn preserve colors off so the value boxes become normal dark inputs,
        # while still keeping x1 / y1 / z1 and x2 / y2 / z2 easy to identify.
        if self.color_coordinate_labels:
            if role == "point1_label":
                return self.DARK_POINT_1_BG, self.DARK_TEXT
            if role == "point2_label":
                return self.DARK_POINT_2_BG, self.DARK_TEXT

        return None

    def _disabled_dark_colors(self, window: wx.Window) -> Optional[Tuple[wx.Colour, wx.Colour]]:
        """Returns the disabled palette for one control, or None when enabled."""
        if self._safe_is_enabled(window):
            return None
        if self._is_button_like(window):
            return self.DARK_DISABLED_BUTTON_BG, self.DARK_DISABLED_BUTTON_TEXT
        try:
            if isinstance(window, (wx.TextCtrl, wx.SearchCtrl, wx.Choice, wx.ComboBox, wx.ListBox, wx.ListCtrl, wx.TreeCtrl, wx.SpinCtrl, wx.SpinCtrlDouble, wx.SpinButton)):
                return self.DARK_DISABLED_INPUT_BG, self.DARK_DISABLED_INPUT_TEXT
        except Exception:
            pass
        return self.DARK_PANEL_BG, self.DARK_DISABLED_INPUT_TEXT

    def _choose_dark_colors(self, window: wx.Window) -> Tuple[wx.Colour, wx.Colour]:
        """Chooses the final dark foreground and background for one control."""
        if self._is_property_label(window):
            # Amulet owns the pink warning background and clears it when the value is valid.
            current = self._safe_get_bg(window)
            warning = self._colors_equal(current, wx.Colour(255, 200, 200))
            return current, wx.Colour(24, 24, 24) if warning else self.DARK_TEXT

        if self._is_dark_mode_console(window):
            return self.DARK_CONSOLE_BG, self.DARK_CONSOLE_TEXT

        semantic = self._semantic_dark_colors(window)
        if semantic is not None:
            return semantic

        disabled = self._disabled_dark_colors(window)
        if disabled is not None:
            return disabled

        class_name = self._safe_class_name(window).lower()

        if isinstance(window, (wx.TextCtrl, wx.SearchCtrl)):
            return self.DARK_INPUT_BG, self.DARK_TEXT

        if isinstance(window, wx.BitmapButton):
            return self.DARK_BITMAP_BUTTON_BG, self.DARK_BUTTON_NORMAL_TEXT

        if isinstance(window, (wx.Button, wx.ToggleButton)):
            return self.DARK_BUTTON_BG, self.DARK_BUTTON_NORMAL_TEXT

        if isinstance(window, (wx.Choice, wx.ComboBox, wx.ListBox, wx.ListCtrl, wx.TreeCtrl)):
            return self.DARK_INPUT_BG, self.DARK_TEXT

        if isinstance(window, (wx.SpinCtrl, wx.SpinCtrlDouble, wx.SpinButton)):
            return self.DARK_INPUT_BG, self.DARK_TEXT

        if isinstance(window, (wx.Gauge, wx.StaticLine)):
            return self.DARK_BORDER, self.DARK_TEXT

        if "notebook" in class_name:
            return self.DARK_PANEL_BG, self.DARK_TEXT

        if isinstance(window, (wx.Panel, wx.ScrolledWindow, wx.StaticBox)):
            return self.DARK_PANEL_BG, self.DARK_TEXT

        if isinstance(window, wx.StaticText):
            return self.DARK_PANEL_BG, self.DARK_TEXT

        return self.DARK_WINDOW_BG, self.DARK_TEXT

    def _editor_dropdown(self, field):
        # Editable fields need their caret and selection. Picture lists and custom
        # controls also keep their own drawing and keyboard behavior.
        if isinstance(field, wx.ComboBox):
            return type(field) is wx.ComboBox and field.HasFlag(wx.CB_READONLY) and not field.IsEditable()
        return isinstance(field, wx.Choice) and (
            type(field) is wx.Choice or type(field).__module__.startswith("amulet_map_editor.")
        )

    def _dropdown_events(self, field):
        events = (wx.EVT_SET_FOCUS, wx.EVT_KILL_FOCUS, wx.EVT_ENTER_WINDOW,
                  wx.EVT_LEAVE_WINDOW, wx.EVT_LEFT_DOWN, wx.EVT_LEFT_UP, wx.EVT_KEY_DOWN)
        if isinstance(field, wx.ComboBox):
            return events + (wx.EVT_COMBOBOX, wx.EVT_COMBOBOX_DROPDOWN, wx.EVT_COMBOBOX_CLOSEUP)
        return events + (wx.EVT_CHOICE,)

    def _clear_dropdowns(self):
        self._dropdown_pending.clear()
        for field in list(self._dropdowns):
            if field and not field.IsBeingDeleted():
                field.Unbind(wx.EVT_PAINT, handler=self._on_dropdown_paint)
                field.Unbind(wx.EVT_ERASE_BACKGROUND, handler=self._on_dropdown_erase)
                for event in self._dropdown_events(field):
                    field.Unbind(event, handler=self._queue_dropdown)
                field.Refresh(True)
        self._dropdowns.clear()

    def _queue_dropdown(self, event):
        # Amulet processes the selection before the current label is read.
        event.Skip()
        field = event.GetEventObject()
        if field in self._dropdowns and field not in self._dropdown_pending:
            self._dropdown_pending.add(field)
            wx.CallAfter(self._paint_dropdown, weakref.ref(field))

    def _paint_dropdown(self, ref):
        field = ref()
        if not field or field not in self._dropdown_pending:
            return
        self._dropdown_pending.discard(field)
        # Some native controls redraw on input without sending a paint event.
        # A completed paint cancels this extra update.
        self._present_dropdown(field, wx.ClientDC)

    def _can_paint_dropdown(self, field):
        if not self._theme_active or not self.dark_dropdowns or field not in self._dropdowns:
            return False
        if not self._theme_target_allowed(field) or not field.IsShownOnScreen() or not self._editor_dropdown(field):
            return False
        width, height = field.GetClientSize()
        return width >= field.FromDIP(44) and height >= field.FromDIP(14) and self._custom_contrast_allowed()

    def _custom_contrast_allowed(self):
        # The system keeps control of contrast when the setting cannot be read.
        try:
            user = ctypes.WinDLL("user32")
            contrast = (ctypes.c_uint32 * (2 + ctypes.sizeof(ctypes.c_void_p) // 4))()
            contrast[0] = ctypes.sizeof(contrast)
            return bool(user.SystemParametersInfoW(0x0042, contrast[0], ctypes.byref(contrast), 0) and not contrast[1] & 1)
        except (AttributeError, OSError, ctypes.ArgumentError):
            return False

    def _on_dropdown_erase(self, event):
        # The complete field is painted together, without a light background in between.
        if not self._can_paint_dropdown(event.GetEventObject()):
            event.Skip()

    def _on_dropdown_paint(self, event):
        field = event.GetEventObject()
        if self._present_dropdown(field, wx.PaintDC):
            self._dropdown_pending.discard(field)
        else:
            event.Skip()

    def _present_dropdown(self, field, target):
        try:
            if self._can_paint_dropdown(field):
                width, height = field.GetClientSize()
                bitmap = wx.Bitmap(width, height)
                dc = wx.MemoryDC(bitmap)
                try:
                    ready = self._draw_dropdown(field, dc)
                finally:
                    dc.SelectObject(wx.NullBitmap)
                if ready:
                    target(field).DrawBitmap(bitmap, 0, 0, False)
                    return True
        except (AttributeError, RuntimeError, TypeError, OSError):
            pass
        return False

    def _draw_dropdown(self, field, dc):
        # The original control still handles clicks, navigation and the list of values.
        width, height = field.GetClientSize()
        dip = field.FromDIP
        if width < dip(44) or height < dip(14):
            return
        # The drawing buffer can use a different display scale from the field.
        # Only the copy used for drawing needs a size adjustment.
        _set_drawing_font(field, dc)
        # The highlighted item can differ from the saved selection while the list is open.
        index = field.GetCurrentSelection()
        text = field.GetString(index) if 0 <= index < field.GetCount() else field.GetStringSelection()
        radius = max(3, dip(3))
        x = width - dip(8)
        padding = max(2, dip(2))
        available = x - radius - 2 * padding
        if dc.GetTextExtent(text)[0] > available:
            text = wx.Control.Ellipsize(text, dc, wx.ELLIPSIZE_END, available)
        if dc.GetCharHeight() > height - 2:
            return
        enabled = field.IsEnabled()
        hover = enabled and field.GetScreenRect().Contains(wx.GetMousePosition())
        edge = wx.Colour(120, 190, 235) if enabled and field.HasFocus() else self.DARK_BORDER
        ink = self.DARK_TEXT if enabled else wx.Colour(161, 161, 161)
        dc.SetPen(wx.Pen(edge, max(1, dip(1))))
        dc.SetBrush(wx.Brush(self.DARK_BUTTON_BG if hover else self.DARK_INPUT_BG))
        dc.DrawRectangle(0, 0, width, height)
        dc.SetTextForeground(ink)
        dc.SetBackgroundMode(wx.TRANSPARENT)
        dc.SetClippingRegion(padding, 1, available, height - 2)
        dc.DrawText(text, padding, (height - dc.GetCharHeight()) // 2)
        dc.DestroyClippingRegion()

        # Mirrored columns keep both slopes equal at fractional display scales.
        thickness = max(2, dip(1))
        top = (height - radius - thickness) // 2
        dc.SetPen(wx.TRANSPARENT_PEN)
        dc.SetBrush(wx.Brush(ink))
        for offset in range(-radius, radius + 1):
            dc.DrawRectangle(x + offset, top + radius - abs(offset), 1, thickness)
        return True

    def _side_tab_rects(self, book):
        tabs = []
        # TCM_GETITEMRECT tells us where each tab starts and ends, even along the left edge.
        send = ctypes.WinDLL("user32").SendMessageW
        send.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_void_p]
        send.restype = ctypes.c_ssize_t
        for index in range(book.GetPageCount()):
            rect = (ctypes.c_int32 * 4)()
            if not send(book.GetHandle(), 0x130A, index, ctypes.byref(rect)):
                return []
            left, top, right, bottom = rect
            if right <= left or bottom <= top:
                return []
            tabs.append(wx.Rect(left, top, right - left, bottom - top))
        return tabs

    def _bind_editor_tabs(self, window, owner):
        levels = getattr(owner, "_level_notebook", None)
        if not levels or window.GetParent() is not levels or window in self._tab_strips:
            return
        if isinstance(window, aui.AuiTabCtrl):
            # Replacing the renderer releases its previous instance. A copy
            # preserves the original appearance for Restore Saved Colors.
            saved = window.GetArtProvider().Clone()
            if saved is None:
                return
            sip.transferback(saved)
            art = _WorldTabArt(self)
            # A selected tab uses bold text. Measuring with the same bold font
            # leaves room for the label when the user switches tabs.
            font = levels.GetFont()
            art.SetNormalFont(font)
            art.SetSelectedFont(font.Bold())
            art.SetMeasuringFont(font.Bold())
            art.SetFlags(window.GetFlags())
            art.SetSizingInfo(window.GetClientSize(), window.GetPageCount(), window)
            window.SetArtProvider(art)
            sip.transferto(art, None)
            self._world_art[window] = (art, saved)
            window.Bind(wx.EVT_WINDOW_DESTROY, self._on_world_strip_destroy)
        elif (
            isinstance(window, wx.Notebook)
            and self._safe_class_name(window) == "amulet_map_editor.api.framework.pages.world_page.WorldPageUI"
        ):
            self._side_faces[window] = []
            self._clip_side_faces(window)
            for event in self._side_tab_events():
                window.Bind(event, self._on_side_tab_change)
            self._queue_side_layout(window)
        else:
            return
        self._tab_strips.add(window)
        window.Refresh(True)

    def _on_world_strip_destroy(self, event):
        event.Skip()
        strip = event.GetEventObject()
        if strip in self._world_art:
            self._world_art.pop(strip)
            self._tab_strips.discard(strip)

    def _clear_editor_tabs(self):
        self._side_pending.clear()
        for strip in list(self._tab_strips):
            if not strip or strip.IsBeingDeleted():
                continue
            if strip in self._world_art:
                strip.Unbind(wx.EVT_WINDOW_DESTROY, handler=self._on_world_strip_destroy)
                art, saved = self._world_art[strip]
                # The plugin restores the original style only if Amulet is still using the plugin's tab style.
                if strip.GetArtProvider() is art:
                    saved.SetFlags(strip.GetFlags())
                    saved.SetSizingInfo(strip.GetClientSize(), strip.GetPageCount(), strip)
                    strip.SetArtProvider(saved)
                    sip.transferto(saved, None)
            else:
                for event in self._side_tab_events():
                    strip.Unbind(event, handler=self._on_side_tab_change)
                for face in self._side_faces.get(strip, ()):
                    if face:
                        face.Destroy()
                self._clip_side_faces(strip, restore=True)
            strip.Refresh(True)
        self._side_faces.clear()
        self._side_clipped.clear()
        self._world_art.clear()
        self._tab_strips.clear()

    def _can_paint_tabs(self, strip):
        return (
            strip and strip in self._tab_strips and self._theme_active and self.dark_editor_tabs
            and strip.IsShownOnScreen() and self._theme_target_allowed(strip)
            and self._custom_contrast_allowed()
        )

    def _clip_side_faces(self, book, restore=False):
        # Windows normally leaves child windows alone when painting their parent.
        # If the notebook lacks that setting, the plugin adds it only while in use.
        if restore and book not in self._side_clipped:
            return
        user = ctypes.WinDLL("user32")
        handle = ctypes.c_void_p(book.GetHandle())
        style = user.GetWindowLongW(handle, -16)
        clip_children = 0x02000000
        if not style:
            return
        if restore:
            user.SetWindowLongW(handle, -16, style & ~clip_children)
        elif not style & clip_children:
            if user.SetWindowLongW(handle, -16, style | clip_children):
                self._side_clipped.add(book)

    def _side_tab_events(self):
        return (wx.EVT_SIZE, wx.EVT_SHOW, wx.EVT_NOTEBOOK_PAGE_CHANGED,
                wx.EVT_SYS_COLOUR_CHANGED, wx.EVT_DPI_CHANGED, wx.EVT_SET_FOCUS, wx.EVT_KILL_FOCUS)

    def _on_side_tab_change(self, event):
        event.Skip()
        book = event.GetEventObject()
        if book in self._side_faces:
            self._queue_side_layout(book)

    def _queue_side_layout(self, book):
        # Amulet finishes positioning the page before the labels follow its tabs.
        if book not in self._side_pending:
            self._side_pending.add(book)
            wx.CallAfter(self._layout_side_tabs, weakref.ref(book))

    def _layout_side_tabs(self, ref):
        book = ref()
        if not book or book not in self._side_pending:
            return
        self._side_pending.discard(book)
        faces = self._side_faces.get(book)
        if faces is None or book.IsBeingDeleted():
            return
        ready = False
        try:
            if not self._can_paint_tabs(book):
                return
            page = book.GetCurrentPage()
            bounds = book.GetClientRect()
            if not page or not 0 < page.GetRect().x < bounds.width:
                return
            # The page edge keeps each label clear of the canvas and the editor border.
            bounds.width = page.GetRect().x
            tabs = self._side_tab_rects(book)
            if not tabs or len(tabs) != book.GetPageCount():
                return
            labels = []
            for index, rect in enumerate(tabs):
                rect.Intersect(bounds)
                text = book.GetPageText(index)
                if not text or rect.IsEmpty() or (book.GetImageList() and book.GetPageImage(index) != wx.NOT_FOUND):
                    return
                length, depth = book.GetTextExtent(text)
                if length > rect.height or depth > rect.width:
                    return
                labels.append(text)
            while len(faces) > len(tabs):
                faces.pop().Destroy()
            for index, rect in enumerate(tabs):
                if index == len(faces):
                    faces.append(_SideTabFace(book, rect, index, labels[index]))
                face = faces[index]
                face.label = labels[index]
                if face.GetRect() != rect:
                    face.SetSize(rect)
                face.Show()
                face.Refresh(False)
            ready = True
        except (AttributeError, RuntimeError, TypeError, OSError, ctypes.ArgumentError):
            pass
        finally:
            # The original tabs remain visible when their layout cannot be read.
            if not ready:
                for face in faces:
                    if face:
                        face.Hide()

    def _shade_tab(self, dc, rect, selected):
        # Retaining the original shapes keeps long world names and close
        # buttons aligned with their clickable areas at the current display scale.
        x, y, width, height = rect
        bitmap = wx.Bitmap(width, height)
        buffer = wx.MemoryDC(bitmap)
        try:
            if not buffer.Blit(0, 0, width, height, dc, x, y):
                return False
        finally:
            buffer.SelectObject(wx.NullBitmap)
        image = bitmap.ConvertToImage().ConvertToGreyscale()
        pixels = bytes(image.GetData())
        # A sample of pixels tells us whether the tab already looks dark enough to leave alone.
        sample = pixels[::max(3, len(pixels) // 100)]
        if not sample or sum(sample) < 145 * len(sample):
            return False
        # Dark lettering becomes light, and the original light background
        # becomes dark. A lighter shade marks the selected tab.
        base = 60 if selected else 32
        shades = bytes(base + (255 - value) * (240 - base) // 255 for value in range(256))
        image.SetData(pixels.translate(shades))
        dc.DrawBitmap(wx.Bitmap(image), x, y)
        return True

    def _border_handler(self, book):
        # The world tabs use a layout manager that handles painting before the
        # notebook itself. The inner border belongs to the notebook.
        if isinstance(book, wx.Notebook):
            return book
        manager = aui.AuiManager.GetManager(book)
        if manager and manager.GetManagedWindow() == book:
            return manager
        return book

    def _border_page_event(self, book):
        if isinstance(book, wx.Notebook):
            return wx.EVT_NOTEBOOK_PAGE_CHANGED
        return aui.EVT_AUINOTEBOOK_PAGE_CHANGED

    def _outer_border_colors(self, book, manager, restore=False):
        # The world notebook draws its own frame and the gaps around the page.
        # Matching both colors keeps newly exposed edges dark during a switch.
        art = manager.GetArtProvider()
        saved = self._outer_colors.get(book)
        if saved and saved[0] is not art:
            self._outer_colors.pop(book)
            saved = None
        if restore or not self._custom_contrast_allowed():
            if saved:
                for key, color in saved[1].items():
                    if art.GetColour(key) == self.DARK_WINDOW_BG:
                        art.SetColour(key, color)
                self._outer_colors.pop(book)
        elif art and not saved:
            keys = (aui.AUI_DOCKART_BORDER_COLOUR, aui.AUI_DOCKART_BACKGROUND_COLOUR)
            colors = {key: wx.Colour(art.GetColour(key)) for key in keys}
            self._outer_colors[book] = art, colors
            for key in colors:
                art.SetColour(key, self.DARK_WINDOW_BG)

    def _clear_editor_borders(self):
        for book in list(self._border_books):
            if book and not book.IsBeingDeleted():
                handler = self._border_handler(book)
                book.Unbind(self._border_page_event(book), handler=self._on_border_page)
                handler.Unbind(wx.EVT_PAINT, handler=self._on_border_paint)
                if handler is not book:
                    for drag_event in self._border_drag_events:
                        book.Unbind(drag_event, handler=self._on_border_drag)
                    self._outer_border_colors(book, handler, restore=True)
                    handler.Unbind(aui.EVT_AUI_RENDER, handler=self._on_outer_render)
                book.Refresh(True)
        self._outer_colors.clear()
        self._border_books.clear()
        self._border_pending.clear()

    def _on_border_paint(self, event):
        # A final pass covers any light edges left after the tabs are drawn.
        event.Skip()
        self._queue_border(event.GetEventObject())

    def _border_page(self, book):
        if not isinstance(book, aui.AuiNotebook):
            return book.GetCurrentPage()
        # While world tabs change, the selected position can point past
        # the last tab. GetCurrentPage would try to read that missing page.
        # A dragged tab can also leave the old position pointing to a
        # hidden page, so the border follows the page still on screen.
        count = book.GetPageCount()
        selected = book.GetSelection()
        if 0 <= selected < count:
            page = book.GetPage(selected)
            if page and page.IsShown():
                return page
        for index in range(count):
            if index != selected:
                page = book.GetPage(index)
                if page and page.IsShown():
                    return page
        return None

    def _on_border_page(self, event):
        # Switching tools can expose both borders without a resize.
        event.Skip()
        book = event.GetEventObject()
        if book in self._border_books:
            self._queue_border(book)
            self._queue_border(book.GetParent() if isinstance(book, wx.Notebook) else self._border_page(book))

    def _queue_border(self, book):
        if book and book in self._border_books and book not in self._border_pending:
            self._border_pending.add(book)
            wx.CallAfter(self._paint_editor_border, weakref.ref(book))

    _border_drag_events = (
        aui.EVT_AUINOTEBOOK_BEGIN_DRAG,
        aui.EVT_AUINOTEBOOK_DRAG_MOTION,
        aui.EVT_AUINOTEBOOK_END_DRAG,
        aui.EVT_AUINOTEBOOK_DRAG_DONE,
    )

    def _on_border_drag(self, event):
        # Moving a tab can uncover both the outer page border and the inner
        # border around a world tool. Each needs only one pending repaint.
        event.Skip()
        book = getattr(self.owner_ref(), "_level_notebook", None)
        if book and book in self._border_books:
            self._queue_border(book)
            self._queue_border(self._border_page(book))

    def _on_outer_render(self, event):
        # The layout manager can draw the margin in the same pass as the world tabs.
        # The queued repaint remains available if the manager uses another surface.
        event.Skip()
        manager = event.GetManager()
        book = manager.GetManagedWindow() if manager else None
        dc = event.GetDC()
        if book and book in self._border_books:
            self._outer_border_colors(book, manager)
            if isinstance(dc, wx.DC):
                self._draw_editor_border(book, dc)

    def _editor_margin(self, book, page, tabs):
        # Only narrow gaps around the page are eligible. Tab faces and child windows
        # are excluded even when the editor is resized or the display scale changes.
        width, height = book.GetClientSize()
        x, y, w, h = page.GetRect()
        limit = book.FromDIP(12)
        right = width - x - w
        bottom = height - y - h
        if min(w, h) < limit or min(x, y, right, bottom) < 0 or max(right, bottom) > limit:
            return None
        region = wx.Region(0, 0, width, height)
        if tabs:
            if y > limit:
                return None
            gap = max(right, bottom, y)
            if x > gap * 2:
                region.Subtract(wx.Rect(gap, y, x - gap * 2, h))
            for rect in tabs:
                region.Subtract(rect.Inflate(book.FromDIP(2)))
        else:
            if x > limit:
                return None
            region.Subtract(wx.Rect(0, 0, width, y))
        for child in book.GetChildren():
            if child.IsShown():
                region.Subtract(child.GetRect())
        return region

    def _paint_editor_border(self, ref):
        book = ref()
        if not book or book not in self._border_pending:
            return
        self._border_pending.discard(book)
        self._draw_editor_border(book)

    def _draw_editor_border(self, book, surface=None):
        if not self._theme_active or not self.dark_editor_border or not self._theme_target_allowed(book):
            return
        try:
            if not book.IsShownOnScreen():
                return
            page = self._border_page(book)
            if not page or not page.IsShownOnScreen():
                return
            inner = isinstance(book, wx.Notebook)
            # The border belongs to the notebook. Its visible page can be the
            # main menu or any world tool, including About and Convert.
            # System contrast settings take priority over decorative border colors.
            if not self._custom_contrast_allowed():
                return
            tabs = self._side_tab_rects(book) if inner else []
            if inner and not tabs:
                return
            margin = self._editor_margin(book, page, tabs)
            if margin is not None and not margin.IsEmpty():
                if surface is not None:
                    # Only the exposed margin is filled. The rest stays available to Amulet.
                    remaining = wx.Region(book.GetClientRect())
                    remaining.Subtract(margin)
                    pen, brush = surface.GetPen(), surface.GetBrush()
                    try:
                        surface.SetPen(wx.TRANSPARENT_PEN)
                        surface.SetBrush(wx.Brush(self.DARK_WINDOW_BG))
                        for rect in margin:
                            surface.DrawRectangle(rect)
                    finally:
                        surface.SetPen(pen)
                        surface.SetBrush(brush)
                    surface.SetDeviceClippingRegion(remaining)
                    return
                dc = wx.ClientDC(book)
                dc.SetDeviceClippingRegion(margin)
                dc.SetPen(wx.TRANSPARENT_PEN)
                dc.SetBrush(wx.Brush(self.DARK_WINDOW_BG))
                dc.DrawRectangle(book.GetClientRect())
        except (AttributeError, RuntimeError, TypeError, OSError, ctypes.ArgumentError):
            return

    def _apply_flatnotebook_dark(self, window: wx.Window) -> bool:
        """Darkens other tab groups that use FlatNotebook. The same checkbox controls
        these tabs and the tabs at the top and side of Amulet.
        """
        if not self.dark_editor_tabs or flatnotebook is None:
            return False
        try:
            if not isinstance(window, flatnotebook.FlatNotebook):
                return False
        except Exception:
            return False
        touched = False
        calls = {
            "SetActiveTabColour": self.DARK_PANEL_BG,
            "SetActiveTabTextColour": self.DARK_TEXT,
            "SetNonActiveTabTextColour": self.DARK_MUTED_TEXT,
            "SetTabAreaColour": self.DARK_WINDOW_BG,
            "SetGradientColourFrom": self.DARK_PANEL_BG,
            "SetGradientColourTo": self.DARK_PANEL_BG,
            "SetGradientColourBorder": self.DARK_BORDER,
        }
        for method_name, value in calls.items():
            try:
                method = getattr(window, method_name, None)
                # Notebook colors are changed only if their original values were saved and can
                # be restored.
                getter_name = "Get" + method_name[3:]
                original = self._original_extra_state.get(window, {})
                getter = getattr(window, getter_name, None)
                if method is not None and getter is not None and getter_name in original:
                    if not self._colors_equal(getter(), value):
                        method(value)
                        touched = True
            except Exception:
                pass
        return touched

    def _bind_button_hover_readability(self, window: wx.Window) -> None:
        """Connects mouse-enter and mouse-leave handlers to supported Windows buttons so their
        text remains readable while hovered. Each button is connected only once.
        """
        # Native Windows buttons can use a lighter hover background. The text color
        # is adjusted for readability only on those buttons.
        if wx.Platform != "__WXMSW__" or not self.button_hover_safe or not self._is_button_like(window) or not self._safe_is_enabled(window):
            return
        try:
            if window in self._hover_bound_windows:
                return
            self._hover_bound_windows.add(window)
        except Exception:
            return

        def on_enter(event):
            """Uses readable button text during native hover only while the current theme settings permit it."""
            if not self._theme_active or not self.button_hover_safe or not self._theme_target_allowed(window) or not self._safe_is_enabled(window):
                self._currently_hovered_buttons.discard(window)
                try:
                    event.Skip()
                except Exception:
                    pass
                return
            try:
                self._currently_hovered_buttons.add(window)
                current = self._safe_get_fg(window)
                if not self._colors_equal(
                    current,
                    self.DARK_BUTTON_FORCED_LIGHT_HOVER_TEXT,
                ):
                    window.SetForegroundColour(
                        self.DARK_BUTTON_FORCED_LIGHT_HOVER_TEXT
                    )
                    window.Refresh(False)
            except Exception:
                pass
            try:
                event.Skip()
            except Exception:
                pass

        def on_leave(event):
            """Restores the normal theme colors after the pointer leaves, if the control is still eligible."""
            self._currently_hovered_buttons.discard(window)
            if not self._theme_active or not self.button_hover_safe or not self._theme_target_allowed(window):
                try:
                    event.Skip()
                except Exception:
                    pass
                return
            try:
                bg, fg = self._choose_dark_colors(window)
                self._set_window_colors(window, bg, fg)
            except Exception:
                pass
            try:
                event.Skip()
            except Exception:
                pass

        try:
            window.Bind(wx.EVT_ENTER_WINDOW, on_enter)
            window.Bind(wx.EVT_LEAVE_WINDOW, on_leave)
        except Exception:
            pass

    def apply(
        self,
        quiet: bool = False,
        from_watcher: bool = False,
        roots_override: Optional[Iterable[wx.Window]] = None,
    ) -> Dict[str, object]:
        """Applies dark mode to the selected scope or a smaller group of queued controls.

        Manual actions and settings changes check the full scope. Event-driven updates use
        roots_override to avoid repainting every top-level window when a single panel appears.
        """
        # A failed frame restoration can be retried before a fresh application.
        if not self._theme_active and self._restore_editor_frame is not None:
            if self._restore_editor_frame():
                self._restore_editor_frame = None
        self._theme_active = True
        owner = self.owner_ref()
        # Only Amulet's main frame receives a native border and title bar.
        if (
            not from_watcher and self._restore_editor_frame is None
            and self._theme_target_allowed(owner)
            and self._safe_class_name(owner) == "amulet_map_editor.api.framework.amulet_ui.AmuletUI"
        ):
            self._restore_editor_frame = _style_title_bar(
                owner, self.DARK_WINDOW_BG, self.DARK_TEXT, editor=True
            )
        if not self.dark_dropdowns and self._dropdowns:
            self._clear_dropdowns()
        if not self.dark_editor_tabs and self._tab_strips:
            self._clear_editor_tabs()
        if not self.dark_editor_border and self._border_books:
            self._clear_editor_borders()
        settings_restore_failed = 0
        if not from_watcher:
            if (self.dark_menu_bar and flatmenu is not None and wx.Platform == "__WXMSW__"
                    and self._theme_target_allowed(owner)
                    and self._safe_class_name(owner) == "amulet_map_editor.api.framework.amulet_ui.AmuletUI"):
                if self._menus is None:
                    self._menus = _EditorMenus(self, owner)
                self._menus.sync()
            elif self._menus is not None:
                if self._menus.close():
                    self._menus = None
                else:
                    settings_restore_failed += 1
        # Applies changed settings without restoring every color for each event.
        if not from_watcher:
            if not self.button_hover_safe:
                self._currently_hovered_buttons.clear()
            if not self.watch_new_controls:
                self._cancel_pending_rethemes()
            for window in list(self._original_colors):
                if not self._theme_target_allowed(window):
                    _, errors = self._restore_tracked_window(window)
                    settings_restore_failed += errors
            if not self.dark_editor_tabs:
                for window, state in list(self._original_extra_state.items()):
                    if state:
                        _, errors = self._restore_tracked_window(window, restore_colors=False)
                        settings_restore_failed += errors
        roots = (
            self._deduplicate_theme_roots(roots_override)
            if roots_override is not None
            else self.get_targets()
        )
        roots = [root for root in roots if self._theme_target_allowed(root)]

        controls, truncated = self.walk_windows(roots, include_hidden=False)
        themed = changed = unchanged = skipped = 0
        failed = settings_restore_failed
        flatnotebook_touched = 0

        # Saves original colors for all eligible controls before recoloring
        # any of them, since a child may inherit colors from its parent.
        for _depth, window in controls:
            if self._theme_target_allowed(window):
                self._remember_original_state(window)

        for _depth, window in controls:
            if not self._theme_target_allowed(window):
                skipped += 1
                continue
            try:
                if quiet and self.button_hover_safe and self._is_button_like(window) and window in self._currently_hovered_buttons:
                    skipped += 1
                    continue
            except Exception:
                pass

            self._remember_original_state(window)
            bg, fg = self._choose_dark_colors(window)
            ok, errors, window_changed = self._set_window_colors(window, bg, fg)
            if self._is_property_label(window):
                panel = self._safe_parent(window)
                if panel not in self._property_panels:
                    panel.Bind(wx.EVT_TEXT, self._on_property_text)
                    self._property_panels.add(panel)
            self._bind_button_hover_readability(window)
            if self.dark_dropdowns and wx.Platform == "__WXMSW__" and window not in self._dropdowns and self._editor_dropdown(window):
                window.Bind(wx.EVT_PAINT, self._on_dropdown_paint)
                window.Bind(wx.EVT_ERASE_BACKGROUND, self._on_dropdown_erase)
                for event in self._dropdown_events(window):
                    window.Bind(event, self._queue_dropdown)
                self._dropdowns.add(window)
                window.Refresh(True)
            if self.dark_editor_tabs and wx.Platform == "__WXMSW__":
                self._bind_editor_tabs(window, owner)
            if self.dark_editor_border and wx.Platform == "__WXMSW__" and window not in self._border_books:
                levels = getattr(owner, "_level_notebook", None)
                if window is levels or (
                    levels and isinstance(window, wx.Notebook) and window.GetParent() is levels
                    and self._safe_class_name(window) == "amulet_map_editor.api.framework.pages.world_page.WorldPageUI"
                ):
                    handler = self._border_handler(window)
                    window.Bind(self._border_page_event(window), self._on_border_page)
                    handler.Bind(wx.EVT_PAINT, self._on_border_paint)
                    if handler is not window:
                        self._outer_border_colors(window, handler)
                        for drag_event in self._border_drag_events:
                            window.Bind(drag_event, self._on_border_drag)
                        handler.Bind(aui.EVT_AUI_RENDER, self._on_outer_render)
                    self._border_books.add(window)
                    window.Refresh(True)
            if self._apply_flatnotebook_dark(window):
                flatnotebook_touched += 1
                window_changed = True

            if ok:
                themed += 1
                if window_changed:
                    changed += 1
                else:
                    unchanged += 1
            else:
                failed += 1
                if not quiet:
                    self.log(
                        f"Theme failed: {self._report_control(window)} | {errors}"
                    )

        # A top-level window is marked as known only after it is visible and themed.
        # Registering a hidden dialog too early could leave its outer background unthemed.
        for _depth, window in controls:
            try:
                if isinstance(window, wx.TopLevelWindow):
                    self._known_target_roots.add(window)
            except Exception:
                pass

        # The main window schedules a repaint only where colors change. Separate dialogs also
        # receive one background repaint because resizing can expose light areas after their
        # colors were set.
        refresh_roots = self._deduplicate_theme_roots(
            self._top_level_for_window(root) for root in roots
        )
        for root in refresh_roots:
            if self._is_secondary_top_level(root):
                self._repaint_secondary_dialog(root)
                continue
            if changed or flatnotebook_touched:
                try:
                    root.Layout()
                    root.Refresh(False)
                except Exception:
                    pass

        if self.watch_new_controls:
            # Hidden child controls are watched too so they can be themed when shown later.
            watch_controls, _watch_truncated = self.walk_windows(
                roots,
                include_hidden=True,
            )
            self._bind_event_watchers(watch_controls)

        return {
            "controls": len(controls),
            "themed": themed,
            "changed": changed,
            "unchanged": unchanged,
            "skipped": skipped,
            "failed": failed,
            "flatnotebook_touched": flatnotebook_touched,
            "truncated": truncated,
        }

    # ------------------------------------------------------------
    # Event watcher for newly shown controls
    # ------------------------------------------------------------

    def _bind_event_watchers(self, controls: Iterable[Tuple[int, wx.Window]]) -> None:
        """Watches controls that are newly created or shown.

        Create and show events handle most changes. Some Amulet panels replace controls
        without passing those events to watched parents, so top-level activity also schedules
        one follow-up update. Separate dialogs watch their own size to repaint newly exposed
        background areas.
        """
        if not self._theme_active or not self.watch_new_controls:
            return

        create_event = getattr(wx, "EVT_WINDOW_CREATE", None)
        target_root_ids = {id(root) for root in self.get_targets() if root is not None}

        for _depth, window in controls:
            if not self._theme_target_allowed(window):
                continue

            try:
                already_bound = window in self._watch_bound_windows
            except Exception:
                already_bound = True

            if not already_bound:
                try:
                    self._watch_bound_windows.add(window)
                except Exception:
                    continue

                try:
                    window.Bind(wx.EVT_SHOW, self._on_theme_relevant_event)
                except Exception:
                    pass
                if create_event is not None:
                    try:
                        window.Bind(create_event, self._on_theme_relevant_event)
                    except Exception:
                        pass

            # Focus changes are watched once per stable target window. This catches replaced
            # operation panels without monitoring every individual control's focus.
            if id(window) in target_root_ids:
                try:
                    root_bound = window in self._root_activity_bound_windows
                except Exception:
                    root_bound = True
                if not root_bound:
                    try:
                        self._root_activity_bound_windows.add(window)
                        window.Bind(wx.EVT_CHILD_FOCUS, self._on_root_activity_event)
                        activate_event = getattr(wx, "EVT_ACTIVATE", None)
                        if activate_event is not None:
                            window.Bind(activate_event, self._on_root_activity_event)
                        if self._is_secondary_top_level(window):
                            window.Bind(wx.EVT_SIZE, self._on_root_activity_event)
                    except Exception:
                        pass

    def _schedule_settle_retheme(self, window: Optional[wx.Window]) -> None:
        """Combines repeated events into one delayed theme update for the affected top-level window."""
        if window is None or not self._theme_active or not self.watch_new_controls:
            return
        if not self._theme_target_allowed(window):
            return
        root = self._top_level_for_window(window)
        if root is None or self._is_transient_top_level(root):
            return
        try:
            self._pending_settle_roots.add(root)
        except Exception:
            return

        pending = self._settle_retheme_call
        if pending is not None:
            try:
                pending.Stop()
            except Exception:
                pass

        try:
            self._settle_retheme_call = wx.CallLater(
                EVENT_SETTLE_DELAY_MS,
                self._settle_retheme_once,
            )
        except Exception:
            self._settle_retheme_call = None

    def _on_root_activity_event(self, event) -> None:
        """Catches operation switches and newly reconstructed top-level dialogs."""
        try:
            event.Skip()
        except Exception:
            pass
        if not self._theme_active or not self.watch_new_controls:
            return

        window = self._event_window(event)
        root = self._top_level_for_window(window) if window is not None else None
        if root is None:
            try:
                event_object = event.GetEventObject()
                if isinstance(event_object, wx.Window):
                    root = self._top_level_for_window(event_object)
            except Exception:
                root = None
        if not self._theme_target_allowed(root):
            return

        now = monotonic()
        marker = id(root)
        previous = self._root_activity_last_queued.get(marker, 0.0)
        cooldown_ms = (
            SECONDARY_DIALOG_SIZE_COOLDOWN_MS
            if self._is_secondary_top_level(root)
            else ROOT_ACTIVITY_COOLDOWN_MS
        )
        if (now - previous) * 1000.0 < cooldown_ms:
            return
        self._root_activity_last_queued[marker] = now
        self._schedule_settle_retheme(root)

    def _event_window(self, event) -> Optional[wx.Window]:
        """Returns the control most directly associated with a watcher event."""
        for method_name in ("GetWindow", "GetEventObject"):
            try:
                method = getattr(event, method_name, None)
                window = method() if method is not None else None
                if isinstance(window, wx.Window):
                    return window
            except Exception:
                pass
        return None

    def _unseen_target_roots(self) -> List[wx.Window]:
        """Finds top-level windows within the scope that have not yet been themed.

        Only the top-level list is checked here. Existing windows are ignored, and newly found
        windows are scanned by the next theme update.
        """
        unseen = []
        for root in self.get_targets():
            try:
                if root in self._known_target_roots:
                    continue
            except Exception:
                pass
            unseen.append(root)
        return unseen

    def _on_theme_relevant_event(self, event) -> None:
        """Queues a small theme update in response to a relevant wx event."""
        try:
            event.Skip()
        except Exception:
            pass

        if not self._theme_active or not self.watch_new_controls:
            return

        # A hide event does not require theming. The corresponding show event
        # will queue the control when it becomes visible again.
        try:
            if isinstance(event, wx.ShowEvent) and not event.IsShown():
                return
        except Exception:
            pass

        window = self._event_window(event)
        if window is not None:
            if not self._theme_target_allowed(window):
                return
            target = self._event_theme_target(window)
            try:
                self._pending_theme_windows.add(target)
            except Exception:
                pass
            # An event in the main window updates only the relevant controls. An event inside
            # a separate dialog updates the whole dialog so its empty areas also receive the
            # theme. A later update catches controls added shortly afterward.
            self._schedule_settle_retheme(target)

        if self._event_retheme_pending:
            return

        self._event_retheme_pending = True
        try:
            self._event_retheme_call = wx.CallLater(
                EVENT_RETHEME_DELAY_MS,
                self._event_retheme_once,
            )
        except Exception:
            self._event_retheme_call = None
            self._event_retheme_pending = False

    def _event_retheme_once(self) -> None:
        """Handles newly shown controls and lets later events schedule another update."""
        self._event_retheme_call = None
        self._event_retheme_pending = False
        self._apply_pending_theme(settle=False)

    def _settle_retheme_once(self) -> None:
        """Checks the affected windows again after Amulet has had time to finish building them."""
        self._settle_retheme_call = None
        self._apply_pending_theme(settle=True)

    def _apply_pending_theme(self, *, settle: bool) -> None:
        """Updates the windows waiting for this timer and reports changes or failures."""
        queue = self._pending_settle_roots if settle else self._pending_theme_windows
        if not self._theme_active or not self.watch_new_controls:
            queue.clear()
            return

        # New events can arrive while the theme is being applied. Clearing this queue
        # first leaves those events for the next pass and keeps the other timer independent.
        pending = list(queue)
        try:
            queue.clear()
        except Exception:
            if settle:
                self._pending_settle_roots = weakref.WeakSet()
            else:
                self._pending_theme_windows = weakref.WeakSet()

        # A new dialog can appear between the window event and either timer.
        pending.extend(self._unseen_target_roots())
        roots = self._deduplicate_theme_roots(pending)
        if not roots:
            return

        label = "Settle" if settle else "Event"
        try:
            result = self.apply(quiet=True, from_watcher=True, roots_override=roots)
            if settle:
                self._settle_batch_count += 1
            else:
                self._event_batch_count += 1
                self._event_window_count += len(roots)

            if not result["changed"] and not result["failed"]:
                return
            report = (
                f"{label} changed={result['changed']}, "
                f"unchanged={result['unchanged']}, "
                f"skipped={result['skipped']}, "
                f"failed={result['failed']}, "
                f"controls={result['controls']}"
            )
            if report != self._last_event_report:
                self._last_event_report = report
                self.log(report)
        except Exception as exc:
            self.log(f"{label} re-theme failed: {_diagnostic_error(exc)}")

    # ------------------------------------------------------------
    # Color restoration and lightweight diagnostics
    # ------------------------------------------------------------

    def _cancel_pending_rethemes(self) -> None:
        """Cancels delayed theme work when automatic theming is disabled."""
        self._event_retheme_pending = False
        for call_name in ("_event_retheme_call", "_settle_retheme_call"):
            pending_call = getattr(self, call_name, None)
            setattr(self, call_name, None)
            if pending_call is not None:
                try:
                    pending_call.Stop()
                except Exception:
                    pass
        self._pending_theme_windows.clear()
        self._pending_settle_roots.clear()

    def _restore_tracked_window(self, window, restore_colors=True) -> Tuple[int, int]:
        """Restores saved foreground, background and notebook colors as applicable. Custom-themed
        plugin windows are not recolored. Successfully restored values are removed from the
        saved state.
        """
        restored = failed = 0
        if not window or self._is_within_theme_owned(window):
            self._original_colors.pop(window, None)
            self._original_extra_state.pop(window, None)
            return restored, failed
        if restore_colors and window in self._original_colors:
            try:
                bg, fg = self._original_colors[window]
                # The current validation result takes precedence over an old warning color.
                if not self._is_property_label(window):
                    window.SetBackgroundColour(bg)
                # New property labels can inherit light text while the dark theme is active.
                elif self._colors_equal(fg, self.DARK_TEXT):
                    fg = wx.NullColour
                window.SetForegroundColour(fg)
                window.Refresh(False)
                restored += 1
                self._original_colors.pop(window, None)
                self._semantic_roles.pop(window, None)
                self._currently_hovered_buttons.discard(window)
            except Exception:
                failed += 1
        if window in self._original_extra_state:
            state = self._original_extra_state[window]
            try:
                for getter_name, value in state.items():
                    setter = getattr(window, "Set" + getter_name[3:], None)
                    if setter is None:
                        raise AttributeError(getter_name)
                    setter(value)
                if state:
                    window.Refresh(False)
                self._original_extra_state.pop(window, None)
            except Exception:
                failed += 1
        return restored, failed

    def restore(self) -> Dict[str, int]:
        """Restores saved colors and leaves automatic theming inactive until reapplied."""
        self._theme_active = False
        self._clear_dropdowns()
        self._clear_editor_tabs()
        self._clear_editor_borders()
        self._cancel_pending_rethemes()
        self._currently_hovered_buttons.clear()
        restored = failed = 0
        if self._menus is not None:
            if self._menus.close():
                self._menus = None
            else:
                failed += 1
        if self._restore_editor_frame is not None:
            if self._restore_editor_frame():
                self._restore_editor_frame = None
            else:
                failed += 1
        # After restoration succeeds, the saved colors are released so the next dark-mode
        # session can record the current original colors again.
        windows = list(dict.fromkeys(list(self._original_colors) + list(self._original_extra_state)))
        for window in windows:
            count, errors = self._restore_tracked_window(window)
            restored += count
            failed += errors
        self._semantic_roles.clear()
        self._known_target_roots.clear()
        self._root_activity_last_queued.clear()
        for root in self.get_targets():
            try:
                root.Layout()
                root.Refresh()
            except Exception:
                pass
        return {"restored": restored, "failed": failed}

    def status_lines(self) -> List[str]:
        """Returns human-readable theme status lines for the interface and reports."""
        owner = self.owner_ref()
        roots = self.get_targets()
        controls, truncated = self.walk_windows(roots, include_hidden=False)
        class_counts = collections.Counter(self._report_control(window) for _, window in controls)
        lines = [
            "=== DARK MODE UI STATUS ===",
            f"Owner alive: {owner is not None}",
            f"Theme active: {self._theme_active}",
            "Scope: " + ("All windows" if self.scope_mode == "all" else "Main window and its dialogs"),
            f"Target roots: {len(roots)}",
            f"Visible controls: {len(controls)}",
            f"Truncated: {truncated}",
            f"Saved original colors: {len(list(self._original_colors.items()))}",
            f"Hover-bound buttons: {len(list(self._hover_bound_windows))}",
            f"Watch-bound windows: {len(list(self._watch_bound_windows))}",
            f"Root activity / dialog-size watchers: {len(list(self._root_activity_bound_windows))}",
            f"Known target roots: {len(list(self._known_target_roots))}",
            f"Queued event windows: {len(list(self._pending_theme_windows))}",
            f"Queued settle roots: {len(list(self._pending_settle_roots))}",
            f"Incremental event batches: {self._event_batch_count}",
            f"Incremental event roots themed: {self._event_window_count}",
            f"Settle passes: {self._settle_batch_count}",
            f"Settings file: {CONFIG_FILE_NAME}",
            f"Apply when editor loads: {bool(_load_config().get('enabled_on_editor_load', False))}",
            f"Preserve selection value colors: {self.preserve_selection_colors}",
            f"Color coordinate labels: {self.color_coordinate_labels}",
            f"Scan limits: {self.max_controls} controls, depth {self.max_depth}",
            "Class counts:",
        ]
        for class_name, count in class_counts.most_common(20):
            lines.append(f"  {count:4d}  {class_name}")
        lines.append("=== END DARK MODE UI STATUS ===")
        return lines


# -----------------------------------------------------------------------------
# Self-themed Dark Mode UI foundation
# -----------------------------------------------------------------------------
# The Operations panel can follow Amulet's theme, but its custom Open Window button and the
# floating plugin interface keep their own colors. Shared ownership markers tell the theme
# controller to leave those controls and their children alone.
FLOATING_DEFAULT_SIZE = (560, 780)
FLOATING_MIN_SIZE = (440, 580)
SETTINGS_VIEWPORT_HEIGHT = 300
SETTINGS_GROW_PROPORTION = 4
CONSOLE_GROW_PROPORTION = 1
CONSOLE_MIN_TEXT_HEIGHT = 150
CONSOLE_MIN_CARD_HEIGHT = 194
FLOATING_CONSOLE_VISIBLE_MIN_HEIGHT = 720

UI_CARD_MARGIN = 10
UI_CARD_PADDING = 12
UI_CONTROL_GAP = 7
UI_CHECKBOX_GAP = 2
UI_FOOTER_MARGIN = 12
UI_SCROLLBAR_WIDTH = 12

# The floating window can grow wider than the controls. A display-scaled width limit keeps
# extra space outside the settings column instead of stretching cards.
UI_MAIN_CONTENT_MAX_WIDTH = 588

# Compact checkbox geometry keeps labels readable without making cards tall.
# The 18-pixel box leaves three pixels of vertical breathing room, and
# the label begins eight pixels after the box.
UI_CHECKBOX_HEIGHT = 24
UI_CHECKBOX_BOX_SIZE = 18
UI_CHECKBOX_LEFT_PADDING = 2
UI_CHECKBOX_LABEL_GAP = 8
UI_CHECKBOX_RIGHT_PADDING = 12
UI_CHECKBOX_TEXT_VERTICAL_PADDING = 6

# A five-pixel reduction is applied to the vertical space around each row
# without changing its horizontal alignment.
UI_CHECKBOX_GAP_REDUCTION = 5
UI_CHECKBOX_CONTROL_GAP = max(
    0,
    UI_CONTROL_GAP - UI_CHECKBOX_GAP_REDUCTION,
)

# Adds a small gap after the last checkbox in a group, before the next section or card edge.
UI_FINAL_CHECKBOX_BOTTOM_EXTRA = 4


_CHECKBOX_SPACING_SIZERS = {}
_CHECKBOX_SPACING_BASELINES = {}
_CHECKBOX_SPACING_REFRESH_PENDING = set()
_CHECKBOX_GROUP_END_SPACERS = {}


def _register_checkbox_spacing_sizer(sizer):
    """Remembers a layout manager (sizer) whose checkbox spacing needs updating as controls
    appear or disappear.
    """
    try:
        _CHECKBOX_SPACING_SIZERS[id(sizer)] = sizer
    except Exception:
        pass


def _sizer_item_window(item):
    """Returns the window held by a layout item, if it contains one."""
    try:
        return item.GetWindow()
    except Exception:
        return None


def _sizer_item_is_shown(item):
    """Checks whether a layout item contains any currently visible content."""
    window = _sizer_item_window(item)
    if window is not None:
        try:
            return bool(window.IsShown())
        except Exception:
            return True

    try:
        child_sizer = item.GetSizer()
    except Exception:
        child_sizer = None

    if child_sizer is not None:
        try:
            children = child_sizer.GetChildren()
        except Exception:
            return True

        for child in children:
            try:
                if child.IsSpacer():
                    continue
            except Exception:
                pass

            if _sizer_item_is_shown(child):
                return True

        return False

    return True


def _read_spacer_size(item):
    """Returns one spacer's width and height as ordinary integers."""
    spacer = item.GetSpacer()
    try:
        return int(spacer.width), int(spacer.height)
    except Exception:
        return int(spacer[0]), int(spacer[1])


def _capture_checkbox_spacing_baseline(sizer):
    """Saves the original layout sizes and borders so visible gaps can be recalculated later."""
    records = []
    item_count = int(sizer.GetItemCount())

    for index in range(item_count):
        item = sizer.GetItem(index)
        if item.IsSpacer():
            width, height = _read_spacer_size(item)
            records.append(
                {
                    "kind": "spacer",
                    "width": width,
                    "height": height,
                }
            )
        else:
            records.append(
                {
                    "kind": "item",
                    "flags": int(item.GetFlag()),
                    "border": int(item.GetBorder()),
                }
            )

    baseline = {
        "count": item_count,
        "records": records,
    }
    _CHECKBOX_SPACING_BASELINES[id(sizer)] = baseline
    return baseline


def _restore_checkbox_spacing_baseline(sizer, baseline):
    """Restores the original layout before applying the current checkbox spacing."""
    for index, record in enumerate(baseline["records"]):
        item = sizer.GetItem(index)
        if record["kind"] == "spacer":
            item.SetSpacer(
                (
                    int(record["width"]),
                    int(record["height"]),
                )
            )
        else:
            item.SetFlag(int(record["flags"]))
            try:
                item.SetBorder(int(record["border"]))
            except Exception:
                pass


def _is_checkbox_marker(items, baseline, index):
    """Returns whether a zero-height spacer marks the next checkbox row."""
    if index < 0 or index + 1 >= len(items):
        return False

    record = baseline["records"][index]
    if (
        record["kind"] != "spacer"
        or int(record["height"]) != 0
    ):
        return False

    next_window = _sizer_item_window(items[index + 1])
    return isinstance(next_window, ModernCheckBox)


def _spacer_belongs_to_hidden_checkbox(items, index):
    """Checks whether a spacer follows a checkbox that is hidden."""
    if index <= 0:
        return False

    previous_window = _sizer_item_window(items[index - 1])
    if not isinstance(previous_window, ModernCheckBox):
        return False

    try:
        return not bool(previous_window.IsShown())
    except Exception:
        return False


def _refresh_checkbox_spacing(sizer):
    """Recalculates gaps above visible checkboxes.

    Each checkbox has an initially empty spacer just before it. When controls appear or
    disappear, the original layout is restored, the gap after the previous visible item is
    moved into that spacer, and the reduction is applied once. Horizontal borders stay the
    same.
    """
    try:
        item_count = int(sizer.GetItemCount())
    except Exception:
        return

    baseline = _CHECKBOX_SPACING_BASELINES.get(id(sizer))
    if (
        baseline is None
        or int(baseline.get("count", -1)) != item_count
    ):
        try:
            baseline = _capture_checkbox_spacing_baseline(sizer)
        except Exception:
            return

    try:
        _restore_checkbox_spacing_baseline(sizer, baseline)
    except Exception:
        return

    items = [sizer.GetItem(index) for index in range(item_count)]

    # Spacers after hidden checkboxes are hidden too, so optional settings do not leave empty
    # space in their cards.
    group_end_indices = _CHECKBOX_GROUP_END_SPACERS.get(id(sizer), ())
    for spacer_index, spacer_item in enumerate(items):
        if spacer_index in group_end_indices:
            continue
        try:
            is_spacer = spacer_item.IsSpacer()
        except Exception:
            is_spacer = False
        if not is_spacer or not _spacer_belongs_to_hidden_checkbox(
            items,
            spacer_index,
        ):
            continue
        record = baseline["records"][spacer_index]
        if record.get("kind") != "spacer":
            continue
        try:
            spacer_item.SetSpacer((int(record["width"]), 0))
        except Exception:
            pass

    for checkbox_index, checkbox_item in enumerate(items):
        checkbox = _sizer_item_window(checkbox_item)
        if not isinstance(checkbox, ModernCheckBox):
            continue

        try:
            if not checkbox.IsShown():
                continue
        except Exception:
            pass

        marker_index = checkbox_index - 1
        if not _is_checkbox_marker(
            items,
            baseline,
            marker_index,
        ):
            continue

        marker_item = items[marker_index]
        desired_gap = 0
        scan_index = marker_index - 1

        while scan_index >= 0:
            previous_item = items[scan_index]
            record = baseline["records"][scan_index]

            if previous_item.IsSpacer():
                # The gap after a checkbox group stays with that group rather than becoming
                # the gap above the next checkbox.
                if scan_index in _CHECKBOX_GROUP_END_SPACERS.get(
                    id(sizer),
                    (),
                ):
                    scan_index -= 1
                    continue

                if _is_checkbox_marker(
                    items,
                    baseline,
                    scan_index,
                ):
                    scan_index -= 1
                    continue

                if _spacer_belongs_to_hidden_checkbox(
                    items,
                    scan_index,
                ):
                    scan_index -= 1
                    continue

                original_height = max(
                    0,
                    int(record["height"]),
                )

                previous_window = (
                    _sizer_item_window(items[scan_index - 1])
                    if scan_index > 0
                    else None
                )
                if isinstance(previous_window, ModernCheckBox):
                    # This spacer already contains the reduced gap below the previous visible
                    # checkbox. Moving it here avoids reducing the same gap twice.
                    try:
                        previous_visible = previous_window.IsShown()
                    except Exception:
                        previous_visible = True

                    if previous_visible:
                        desired_gap = original_height
                    else:
                        scan_index -= 1
                        continue
                else:
                    desired_gap = max(
                        0,
                        original_height
                        - int(UI_CHECKBOX_GAP_REDUCTION),
                    )

                previous_item.SetSpacer(
                    (
                        int(record["width"]),
                        0,
                    )
                )
                break

            if not _sizer_item_is_shown(previous_item):
                scan_index -= 1
                continue

            original_flags = int(record["flags"])
            original_border = max(
                0,
                int(record["border"]),
            )

            if original_flags & wx.BOTTOM:
                desired_gap = max(
                    0,
                    original_border
                    - int(UI_CHECKBOX_GAP_REDUCTION),
                )
                previous_item.SetFlag(
                    original_flags & ~wx.BOTTOM
                )
            break

        marker_item.SetSpacer((0, desired_gap))

    try:
        sizer.Layout()
    except Exception:
        pass

    try:
        containing_window = sizer.GetContainingWindow()
    except Exception:
        containing_window = None

    if containing_window is not None:
        try:
            containing_window.InvalidateBestSize()
        except Exception:
            pass
        try:
            containing_window.Layout()
        except Exception:
            pass


def _schedule_checkbox_spacing_refresh(sizer=None):
    """Combines repeated requests to adjust the spacing of each checkbox group into one pending
    wxPython event-loop update.
    """
    if sizer is None:
        pending_sizers = list(_CHECKBOX_SPACING_SIZERS.values())
    else:
        _register_checkbox_spacing_sizer(sizer)
        pending_sizers = [sizer]

    for pending_sizer in pending_sizers:
        key = id(pending_sizer)
        if key in _CHECKBOX_SPACING_REFRESH_PENDING:
            continue

        _CHECKBOX_SPACING_REFRESH_PENDING.add(key)

        def refresh(target=pending_sizer, target_key=key):
            _CHECKBOX_SPACING_REFRESH_PENDING.discard(
                target_key
            )
            _refresh_checkbox_spacing(target)

            # The scroll area is updated once after all checkbox groups have been rearranged.
            # This lets cards shrink without recalculating the entire scroll layout for every
            # group.
            if not _CHECKBOX_SPACING_REFRESH_PENDING:
                try:
                    containing_window = target.GetContainingWindow()
                except Exception:
                    containing_window = None
                if containing_window is not None:
                    try:
                        _refresh_wrapped_text_layout(containing_window)
                    except Exception:
                        pass

        try:
            wx.CallAfter(refresh)
        except Exception:
            refresh()


def _place_settings_card(sizer, card):
    """Gives each settings card the same side margins and space below it."""
    sizer.Add(card, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND, UI_CARD_MARGIN)


def _tighten_gap_before_checkbox(sizer):
    """Inserts and maintains the upper-gap marker for the next checkbox row."""
    _register_checkbox_spacing_sizer(sizer)

    # A marker is placed just before each checkbox. Its height is calculated after the rest of
    # the card is built.
    try:
        sizer.AddSpacer(0)
    except Exception:
        return

    _schedule_checkbox_spacing_refresh(sizer)


def _add_checkbox_group_bottom_spacing(sizer):
    """Adds one explicit spacer at a known checkbox-group boundary."""
    _register_checkbox_spacing_sizer(sizer)
    try:
        item = sizer.AddSpacer(
            max(0, int(UI_FINAL_CHECKBOX_BOTTOM_EXTRA))
        )
        index = int(sizer.GetItemCount()) - 1
        _CHECKBOX_GROUP_END_SPACERS.setdefault(
            id(sizer),
            set(),
        ).add(index)
        return item
    except Exception:
        return None


# The scope selector shows text only. The same control can also show icons beside options.
CHOICE_POPUP_RADIUS = 12
CHOICE_SELECTOR_ICON_COLUMNS = 4
CHOICE_SELECTOR_VISIBLE_ROWS = 4
CHOICE_SELECTOR_TILE_HEIGHT = 104
CHOICE_SELECTOR_ICON_SIZE = 72
CHOICE_SELECTOR_MIN_WIDTH = 520
CHOICE_SELECTOR_GRID_GAP = 5
CHOICE_SELECTOR_POPUP_RADIUS = CHOICE_POPUP_RADIUS

# Matte black and deep graphite match the plugin's purpose. A restrained
# steel-gray accent distinguishes interactive controls without making the
# interface visually dominant.
DARK_MODE_UI_THEME = {
    "window": wx.Colour(8, 9, 11),
    "surface": wx.Colour(18, 20, 23),
    "surface_alt": wx.Colour(13, 15, 18),
    "surface_hover": wx.Colour(34, 37, 42),
    "surface_pressed": wx.Colour(48, 52, 59),
    "border": wx.Colour(62, 67, 75),
    "border_soft": wx.Colour(43, 47, 54),
    "text": wx.Colour(235, 237, 241),
    "muted": wx.Colour(156, 162, 173),
    "accent": wx.Colour(82, 91, 103),
    "accent_hover": wx.Colour(101, 112, 127),
    "accent_pressed": wx.Colour(65, 72, 82),
    "disabled": wx.Colour(78, 82, 90),
    "console_bg": wx.Colour(0, 0, 0),
    "console_text": wx.Colour(83, 224, 126),
}

# Tooltips use the same outline color as active controls. Windows scales the border
# width below. The backup window uses the thin outline of a rounded panel.
TOOLTIP_BORDER_COLOUR = DARK_MODE_UI_THEME["accent_hover"]
TOOLTIP_BORDER_WIDTH = 2
CONSOLE_HINT_WIDTH = 260
CONTROL_HINT_WIDTH = 300

# The dropdown reserves a near-black color for the area outside its rounded corners. Windows
# makes that color transparent; other platforms use a matching wx.Region shape to hide those
# pixels.
CHOICE_POPUP_TRANSPARENT_COLOUR = wx.Colour(1, 2, 3)


def _mark_custom_ui_owned(window, semantic_name=None):
    """Marks a wx window as having its own theme so Dark Mode UI leaves it and its children alone."""
    try:
        setattr(window, CUSTOM_UI_THEME_OWNED_ATTR, True)
    except Exception:
        pass
    try:
        name = semantic_name or f"{CUSTOM_UI_NAME_PREFIX}:Control"
        window.SetName(name)
    except Exception:
        pass
    return window


def _style_title_bar(window, background, text, *, editor=False):
    """Matches this window's native title bar to its panel while keeping the usual window buttons."""
    if os.name != "nt":
        return

    class HighContrast(ctypes.Structure):
        _fields_ = [
            ("size", ctypes.c_uint32),
            ("flags", ctypes.c_uint32),
            ("scheme", ctypes.c_void_p),
        ]

    try:
        system_parameters = ctypes.WinDLL("user32").SystemParametersInfoW
        system_parameters.argtypes = [ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32]
        system_parameters.restype = ctypes.c_int
        set_attribute = ctypes.WinDLL("dwmapi").DwmSetWindowAttribute
        set_attribute.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32]
        set_attribute.restype = ctypes.c_int32
    except (AttributeError, OSError):
        return

    window_ref = weakref.ref(window)
    spi_get_high_contrast = 0x0042
    high_contrast_on = 0x00000001
    immersive_dark_mode = 20
    caption_color = 35
    text_color = 36
    system_color = 0xFFFFFFFF
    border_color = 34
    originals = {}
    applied = set()
    if editor:
        try:
            get_attribute = ctypes.WinDLL("dwmapi").DwmGetWindowAttribute
            get_attribute.argtypes = set_attribute.argtypes
            get_attribute.restype = ctypes.c_int32
            # Saves the frame's original settings before changing any of them.
            # Unreadable attributes are left alone so restoration never has to guess.
            handle = window.GetHandle()
            if not handle:
                return
            for attribute in (immersive_dark_mode, border_color, caption_color, text_color):
                previous = ctypes.c_uint32()
                if get_attribute(handle, attribute, ctypes.byref(previous), ctypes.sizeof(previous)) == 0:
                    originals[attribute] = previous.value
            if not originals:
                return
        except (AttributeError, OSError, RuntimeError, ctypes.ArgumentError):
            return

    def update_colors(event=None, restore=False):
        if event is not None:
            event.Skip()
        target = window_ref()
        try:
            if target is None or target.IsBeingDeleted():
                return
            handle = target.GetHandle()
            if not handle:
                return

            def set_value(attribute, value):
                data = ctypes.c_uint32(value)
                if editor and attribute not in originals:
                    return False
                success = set_attribute(handle, attribute, ctypes.byref(data), ctypes.sizeof(data)) == 0
                if editor and success and not restore:
                    applied.add(attribute)
                return success

            if restore:
                for key in list(applied):
                    if set_value(key, originals[key]):
                        applied.remove(key)
                return not applied

            # Windows controls the colors when high contrast is on or cannot be checked.
            contrast = HighContrast()
            contrast.size = ctypes.sizeof(contrast)
            known = system_parameters(spi_get_high_contrast, contrast.size, ctypes.byref(contrast), 0)
            if not known or contrast.flags & high_contrast_on:
                set_value(caption_color, system_color)
                set_value(text_color, system_color)
                set_value(immersive_dark_mode, 0)
                if editor:
                    set_value(border_color, system_color)
                return

            # Windows can still use its dark style if custom colors are unavailable.
            set_value(immersive_dark_mode, 1)
            if editor:
                set_value(border_color, wx.Colour(70, 70, 70).GetRGB())
            if (not editor or text_color in originals) and set_value(caption_color, background.GetRGB()):
                if not set_value(text_color, text.GetRGB()):
                    # Avoids leaving dark lettering on a dark background.
                    set_value(caption_color, originals.get(caption_color, system_color))
        except (AttributeError, OSError, RuntimeError, ctypes.ArgumentError):
            return

    def restore_frame():
        """Restores the captured frame colors and removes this window's theme listener."""
        target = window_ref()
        if not target or target.IsBeingDeleted():
            return True
        target.Unbind(wx.EVT_SYS_COLOUR_CHANGED, handler=update_colors)
        return bool(update_colors(restore=True))

    window.Bind(wx.EVT_SYS_COLOUR_CHANGED, update_colors)
    update_colors()
    if editor:
        return restore_frame


def _try_apply_dark_native_theme(window):
    """Asks Windows to darken a control's built-in scrollbars.

    This leaves the rest of Amulet unchanged. If the theme is unavailable, the control keeps
    its usual colors.
    """
    if os.name != "nt":
        return False
    try:
        handle = int(window.GetHandle())
        if not handle:
            return False
        set_window_theme = ctypes.windll.uxtheme.SetWindowTheme
        set_window_theme.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_wchar_p]
        set_window_theme.restype = ctypes.c_int
        result = set_window_theme(
            ctypes.c_void_p(handle),
            "DarkMode_Explorer",
            None,
        )
        if result == 0:
            try:
                window.Refresh(True)
            except Exception:
                pass
            return True
    except Exception:
        pass
    return False


def _dip(window, value):
    """Scales a size for the display or returns the original size if scaling is unavailable."""
    try:
        return int(window.FromDIP(value))
    except Exception:
        return int(value)


def _work_area(window, point=None, *, screen_fallback=False):
    """Checks the point, the window and then the main screen for the available space.

    Dropdowns can use the full screen size if the desktop cannot report the usable area.
    """
    index = wx.Display.GetFromPoint(point) if point is not None else wx.NOT_FOUND
    if index == wx.NOT_FOUND:
        index = wx.Display.GetFromWindow(window)
    try:
        return wx.Display(0 if index == wx.NOT_FOUND else index).GetClientArea()
    except Exception:
        if screen_fallback:
            return wx.Rect(0, 0, *wx.GetDisplaySize())
        raise


def _parent_background(window):
    """Returns a valid parent background for clearing a custom-painted control."""
    try:
        parent = window.GetParent()
        color = parent.GetBackgroundColour() if parent is not None else None
        if color is not None and color.IsOk():
            return color
    except Exception:
        pass
    return DARK_MODE_UI_THEME["window"]


def _graphics_text_size(graphics_context, text):
    """Reads the text width and height whether wx returns two measurements or four."""
    try:
        extent = graphics_context.GetTextExtent(str(text))
        return float(extent[0]), float(extent[1])
    except Exception:
        return 0.0, 0.0


def _emit_command_event(window, event_binder):
    """Sends the same notification as a standard wx control when the user makes a choice."""
    try:
        event = wx.CommandEvent(event_binder.typeId, window.GetId())
        event.SetEventObject(window)
        window.GetEventHandler().ProcessEvent(event)
    except Exception:
        pass


def _make_text(parent, label, point_size=None, bold=False, muted=False):
    """Creates a text label whose colors are managed by the plugin."""
    control = wx.StaticText(parent, label=label)
    _mark_custom_ui_owned(control)
    try:
        font = control.GetFont()
        if point_size is not None:
            font.SetPointSize(point_size)
        if bold:
            font.SetWeight(wx.FONTWEIGHT_BOLD)
        control.SetFont(font)
    except Exception:
        pass
    try:
        control.SetForegroundColour(
            DARK_MODE_UI_THEME["muted"] if muted else DARK_MODE_UI_THEME["text"]
        )
        control.SetBackgroundColour(parent.GetBackgroundColour())
    except Exception:
        pass
    return control


def _wrap_static_text_lines(device_context, text, maximum_width):
    """Wraps plain descriptive text to the measured width of its control."""
    maximum_width = max(1, int(maximum_width))
    wrapped_lines = []

    for paragraph in str(text).splitlines() or [""]:
        words = paragraph.split()
        if not words:
            wrapped_lines.append("")
            continue

        current_line = words[0]
        for word in words[1:]:
            candidate = f"{current_line} {word}"
            try:
                candidate_width = device_context.GetTextExtent(candidate)[0]
            except Exception:
                candidate_width = maximum_width + 1

            if candidate_width <= maximum_width:
                current_line = candidate
            else:
                wrapped_lines.append(current_line)
                current_line = word

        wrapped_lines.append(current_line)

    return wrapped_lines or [""]


def _refresh_wrapped_text_layout(control_reference):
    """Updates the layout and scrollbar after a label wraps.

    A hidden control can still leave a gap if its old size is remembered. Recalculating the
    sizes of the surrounding panels lets them fit the visible text.
    """
    try:
        control = control_reference()
    except Exception:
        control = control_reference

    if control is None:
        return

    try:
        parent = control.GetParent()
    except Exception:
        parent = None

    current = control
    for _depth in range(12):
        if current is None:
            break
        try:
            current.InvalidateBestSize()
        except Exception:
            pass
        try:
            current = current.GetParent()
        except Exception:
            break

    try:
        if parent is not None:
            parent.Layout()
    except Exception:
        pass

    ancestor = parent
    for _depth in range(12):
        if ancestor is None:
            break

        sync_layout = getattr(ancestor, "_modern_sync_layout", None)
        if callable(sync_layout):
            try:
                sync_layout()
            except Exception:
                pass
            break

        try:
            ancestor = ancestor.GetParent()
        except Exception:
            break


def _make_wrapped_text(
    parent,
    label,
    point_size=None,
    bold=False,
    muted=False,
):
    """Creates a label that wraps to fit the available width. Its height follows the text, and
    repeated requests to update the layout are combined.
    """
    container = wx.Panel(
        parent,
        style=wx.BORDER_NONE | wx.CLIP_CHILDREN,
    )
    _mark_custom_ui_owned(container)
    try:
        container.SetBackgroundColour(parent.GetBackgroundColour())
    except Exception:
        pass

    text_control = _make_text(
        container,
        label,
        point_size=point_size,
        bold=bold,
        muted=muted,
    )
    try:
        text_control.SetWindowStyleFlag(
            text_control.GetWindowStyleFlag()
            | wx.ST_NO_AUTORESIZE
        )
    except Exception:
        pass

    container_sizer = wx.BoxSizer(wx.VERTICAL)
    container_sizer.Add(text_control, 0, wx.EXPAND)
    container.SetSizer(container_sizer)

    text_state = {"source": str(label)}
    layout_state = {
        "signature": None,
        "parent_layout_pending": False,
    }

    try:
        container_reference = weakref.ref(container)
        text_reference = weakref.ref(text_control)
    except Exception:
        container_reference = lambda: container
        text_reference = lambda: text_control

    def measure_line_height(control, device_context):
        try:
            measured_height = int(
                device_context.GetTextExtent("Ag")[1]
            )
        except Exception:
            measured_height = 0
        try:
            character_height = int(control.GetCharHeight())
        except Exception:
            character_height = 0
        return max(
            _dip(control, 12),
            measured_height,
            character_height,
        )

    def queue_parent_layout():
        """Schedules one layout update after the text wraps. Combining requests keeps the same
        panel from being rearranged repeatedly.
        """
        if layout_state["parent_layout_pending"]:
            return
        layout_state["parent_layout_pending"] = True

        def perform_parent_layout():
            layout_state["parent_layout_pending"] = False
            _refresh_wrapped_text_layout(container_reference)

        try:
            wx.CallAfter(perform_parent_layout)
        except Exception:
            perform_parent_layout()

    def apply_wrap(width=None):
        """Wraps text once a usable width is available and updates the parent layout only when needed."""
        wrapped_container = container_reference()
        wrapped_control = text_reference()
        if wrapped_container is None or wrapped_control is None:
            return

        try:
            client_width = int(
                width
                if width is not None
                else wrapped_container.GetClientSize().width
            )
        except Exception:
            client_width = 0

        # EVT_SIZE wraps the text when the control receives its width. Repeated CallAfter
        # retries before then could keep the interface too busy to finish opening.
        if client_width <= _dip(wrapped_container, 40):
            return

        available_width = max(
            _dip(wrapped_container, 80),
            client_width - _dip(wrapped_container, 2),
        )

        try:
            device_context = wx.ClientDC(wrapped_control)
            device_context.SetFont(wrapped_control.GetFont())
            lines = _wrap_static_text_lines(
                device_context,
                text_state["source"],
                available_width,
            )
            rendered_text = "\n".join(lines)
            line_height = measure_line_height(
                wrapped_control,
                device_context,
            )
            line_gap = _dip(wrapped_control, 1)
            required_height = (
                len(lines) * line_height
                + max(0, len(lines) - 1) * line_gap
                + _dip(wrapped_control, 1)
            )
        except Exception:
            return

        layout_signature = (
            available_width,
            rendered_text,
            required_height,
        )
        if layout_state["signature"] == layout_signature:
            return

        # The current text and size are recorded before SetMinSize or Layout can trigger
        # another size event.
        layout_state["signature"] = layout_signature

        try:
            if wrapped_control.GetLabel() != rendered_text:
                wx.StaticText.SetLabel(
                    wrapped_control,
                    rendered_text,
                )
        except Exception:
            pass

        height_changed = False

        try:
            text_minimum = wrapped_control.GetMinSize()
            if int(text_minimum.height) != required_height:
                wrapped_control.SetMinSize(
                    (-1, required_height)
                )
                height_changed = True
        except Exception:
            pass

        try:
            container_minimum = wrapped_container.GetMinSize()
            if (
                int(container_minimum.width) != 1
                or int(container_minimum.height) != required_height
            ):
                wrapped_container.SetMinSize(
                    (1, required_height)
                )
                height_changed = True
        except Exception:
            pass

        if height_changed:
            try:
                wrapped_container.Layout()
            except Exception:
                pass
            queue_parent_layout()

    def on_size(event):
        try:
            apply_wrap(event.GetSize().width)
        except Exception:
            pass
        event.Skip()

    try:
        initial_context = wx.ClientDC(text_control)
        initial_context.SetFont(text_control.GetFont())
        initial_height = measure_line_height(
            text_control,
            initial_context,
        ) + _dip(text_control, 1)
    except Exception:
        initial_height = _dip(container, 16)

    text_control.SetMinSize((-1, initial_height))
    container.SetMinSize((1, initial_height))
    container.Bind(wx.EVT_SIZE, on_size)

    # Stores the text and its update function so changing descriptions can wrap to the
    # available width.
    container._responsive_text_state = text_state
    container._responsive_text_control = text_control
    container._responsive_layout_state = layout_state
    container._responsive_wrap_callback = apply_wrap

    # A delayed update handles controls that already have a usable width. Otherwise, EVT_SIZE
    # wraps them when their width becomes available.
    try:
        wx.CallAfter(apply_wrap)
    except Exception:
        pass

    return container


# -----------------------------------------------------------------------------
# Layered and portable tooltip support
# -----------------------------------------------------------------------------

def _rounded_bands(width, height, radius):
    """Groups rows with matching corners so the painted border and the window outline line up."""
    radius = max(1, min(int(radius), width // 2, height // 2))
    start = 0
    row = 0
    inset = None
    while row < height:
        edge = min(row, height - 1 - row)
        if edge < radius:
            vertical = radius - (edge + 0.5)
            remaining = max(0.0, radius * radius - vertical * vertical)
            padding = min(radius, int(max(0.0, radius - remaining ** 0.5) + 0.999))
            next_row = row + 1
        else:
            # The straight middle has no cutouts, so it can be drawn all at once.
            padding = 0
            next_row = height - radius
        if padding != inset:
            if inset is not None:
                yield inset, start, width - 2 * inset, row - start
            start = row
            inset = padding
        row = next_row
    if inset is not None:
        yield inset, start, width - 2 * inset, height - start


def _draw_rounded_scanline_bands(dc, x, y, width, height, radius):
    """Draws each visible strip of the rounded panel at its own position."""
    for left, top, span, depth in _rounded_bands(width, height, radius):
        if span > 0:
            dc.DrawRectangle(x + left, y + top, span, depth)


def _watch_enabled_appearance(window, apply_visual_state=None):
    """Keeps a custom control's appearance in step with its enabled state.

    A dialog or parent window can temporarily disable its controls without calling
    their Enable methods. The control checks its effective state when the event
    queue becomes idle and before painting. Only a change in that state requires
    its appearance to be updated. Controls with separate labels can also update
    those labels through their existing appearance method.
    """
    window._enabled_appearance = window.IsEnabled()

    def synchronize(event):
        event.Skip()
        if window.IsBeingDeleted():
            return
        painting = event.GetEventType() == wx.EVT_PAINT.typeId
        enabled = window.IsEnabled()
        if enabled == window._enabled_appearance:
            return
        if not painting and not window.IsShownOnScreen():
            return
        window._enabled_appearance = enabled
        if apply_visual_state is not None:
            apply_visual_state()
        elif not painting:
            window.Refresh(False)

    window.SetExtraStyle(window.GetExtraStyle() | wx.WS_EX_PROCESS_IDLE)
    window.Bind(wx.EVT_IDLE, synchronize)
    window.Bind(wx.EVT_PAINT, synchronize)


def _paint_cached_control(window, draw, appearance):
    """Reuses the last rendered control image while its appearance stays unchanged.

    The saved image is compared with the control's size, display scaling, surrounding
    background and current appearance. A change to any of these values requires a new
    image. Only the most recent image is kept for each control, and large controls or
    failed image creation fall back to drawing directly.
    """
    dc = wx.AutoBufferedPaintDC(window)
    size = window.GetClientSize()
    try:
        scale = float(window.GetContentScaleFactor())
        dpi = float(window.GetDPIScaleFactor())
        key = (size.width, size.height, scale, dpi,
               tuple(_parent_background(window).Get()), appearance())
        cached = getattr(window, "_render_cache", None)
        if cached is not None and cached[0] == key:
            dc.DrawBitmap(cached[1], 0, 0, False)
            return
        window._render_cache = None
        if size.width > 1 and size.height > 1 and size.width * size.height * max(1.0, scale) ** 2 <= 1048576:
            bitmap = wx.Bitmap()
            # The Windows control size already includes display scaling.
            # An opaque bitmap avoids unnecessary transparency processing.
            if os.name == "nt":
                created = bitmap.Create(size.width, size.height, 24)
                if created:
                    bitmap.SetScaleFactor(dpi)
            else:
                created = bitmap.Create(size.width, size.height, dc)
            if created and bitmap.IsOk() and bitmap.GetLogicalSize() == size:
                memory = wx.MemoryDC(bitmap)
                try:
                    rendered = memory.IsOk() and draw(memory, size)
                finally:
                    memory.SelectObject(wx.NullBitmap)
                if rendered:
                    dc.DrawBitmap(bitmap, 0, 0, False)
                    window._render_cache = (key, bitmap)
                    return
    except Exception:
        window._render_cache = None
    # The original drawing method remains available if an image cannot be reused.
    draw(dc, size)


class RoundedPanel(wx.Panel):
    """A softly rounded self-painted container used for cards and status rows."""

    def __init__(
        self,
        parent,
        background=None,
        border=None,
        radius=12,
        clear_background=None,
    ):
        super().__init__(
            parent,
            style=(
                wx.BORDER_NONE
                | wx.FULL_REPAINT_ON_RESIZE
                | wx.CLIP_CHILDREN
            ),
        )
        _mark_custom_ui_owned(self)
        self._fill = background or DARK_MODE_UI_THEME["surface"]
        self._border = border or DARK_MODE_UI_THEME["border_soft"]
        self._radius = radius
        # A popup supplies its own background color so its rounded edges do not blend
        # with the window behind it.
        self._clear_background = clear_background
        self.SetBackgroundColour(self._fill)
        self.SetBackgroundStyle(wx.BG_STYLE_PAINT)
        self.Bind(wx.EVT_PAINT, self._on_paint)
        self.Bind(wx.EVT_SIZE, lambda event: (self.Refresh(False), event.Skip()))

    def _on_paint(self, _event):
        """Draws the panel and its rounded border when the window needs repainting."""
        if self._clear_background is not None:
            dc = wx.AutoBufferedPaintDC(self)
            self._draw_control(dc, self.GetClientSize())
        else:
            _paint_cached_control(self, self._draw_control, self._paint_key)

    def _paint_key(self):
        return (self._radius, max(1, _dip(self, self._radius)),
                tuple(self._fill.Get()), tuple(self._border.Get()))

    def _draw_control(self, dc, size):
        """Draws the control into the supplied drawing area."""
        clear_colour = self._clear_background or _parent_background(self)
        dc.SetBackground(wx.Brush(clear_colour))
        dc.Clear()
        if size.width <= 1 or size.height <= 1:
            return False

        radius = max(1, _dip(self, self._radius))
        if self._clear_background is not None:
            # The drawn border follows the window shape. Each edge pixel uses the border
            # or fill color without partial transparency.
            width = int(size.width)
            height = int(size.height)

            dc.SetPen(wx.Pen(self._border, 1))
            dc.SetBrush(wx.Brush(self._border))
            _draw_rounded_scanline_bands(dc, 0, 0, width, height, radius)

            border_width = 1
            inner_x = border_width
            inner_y = border_width
            inner_width = max(1, width - border_width * 2)
            inner_height = max(1, height - border_width * 2)
            inner_radius = max(1, radius - border_width)

            dc.SetPen(wx.Pen(self._fill, 1))
            dc.SetBrush(wx.Brush(self._fill))
            _draw_rounded_scanline_bands(
                dc, inner_x, inner_y, inner_width, inner_height, inner_radius,
            )
            return True

        # Cards inside the window use smoothed borders that blend with the background beneath them.
        gc = wx.GraphicsContext.Create(dc)
        if gc is None:
            return False
        gc.SetPen(wx.Pen(self._border, 1))
        gc.SetBrush(wx.Brush(self._fill))
        inset = 0.5
        gc.DrawRoundedRectangle(
            inset,
            inset,
            max(1, size.width - 1),
            max(1, size.height - 1),
            radius,
        )
        return True


class _PaintedControl(wx.Control):
    """Shares drawing and keyboard focus behavior across controls that draw their own appearance."""

    def __init__(self, parent):
        super().__init__(parent, style=wx.BORDER_NONE | wx.WANTS_CHARS | wx.FULL_REPAINT_ON_RESIZE)
        _mark_custom_ui_owned(self)
        self._hovered = False

    def _bind_control_events(self):
        # Each control handles clicks and dragging separately. All need to redraw when
        # the keyboard focus moves or the control changes size.
        self.Bind(wx.EVT_PAINT, self._on_paint)
        self.Bind(wx.EVT_ENTER_WINDOW, self._on_enter)
        self.Bind(wx.EVT_LEAVE_WINDOW, self._on_leave)
        self.Bind(wx.EVT_KEY_DOWN, self._on_key_down)
        for event in (wx.EVT_SET_FOCUS, wx.EVT_KILL_FOCUS, wx.EVT_SIZE):
            self.Bind(event, self._refresh_on_event)

    def _refresh_on_event(self, event):
        self.Refresh(False)
        event.Skip()

    def _on_enter(self, event):
        self._hovered = True
        self._refresh_on_event(event)

    def _on_paint(self, _event):
        # Each control describes what affects its appearance so an unchanged drawing can be reused.
        _paint_cached_control(self, self._draw_control, self._paint_key)


class _LabeledControl(_PaintedControl):
    """Keeps the displayed text and its next drawing in sync."""

    def __init__(self, parent, label):
        super().__init__(parent)
        self._label = str(label)

    def SetLabel(self, label):
        self._label = str(label)
        self.Refresh(False)

    def GetLabel(self):
        return self._label


class ModernButton(_LabeledControl):
    """Rounded push button that emits the ordinary wx.EVT_BUTTON event."""

    def __init__(
        self,
        parent,
        label,
        primary=False,
        compact=False,
        content_alignment="center",
        trailing_chevron=False,
    ):
        super().__init__(parent, label)
        self._primary = bool(primary)
        self._pressed = False
        # A busy button ignores clicks until the operation finishes. Keeping its window enabled
        # lets the plugin restore its appearance afterward.
        self._busy = False
        # Availability is separate from temporary work. A button can stay unavailable even after
        # an operation finishes.
        self._available = True
        self._protect_from_external_disable = False
        self._compact = bool(compact)
        self._content_alignment = str(content_alignment)
        self._trailing_chevron = bool(trailing_chevron)
        self.SetBackgroundStyle(wx.BG_STYLE_PAINT)
        self.SetCursor(wx.Cursor(wx.CURSOR_HAND))
        self.SetMinSize((-1, _dip(self, 34 if compact else 40)))
        self._bind_control_events()
        self.Bind(wx.EVT_LEFT_DOWN, self._on_left_down)
        self.Bind(wx.EVT_LEFT_UP, self._on_left_up)

    def DoGetBestClientSize(self):
        """Provides wxPython with this control's preferred size."""
        dc = wx.ClientDC(self)
        dc.SetFont(self.GetFont())
        width, height = dc.GetTextExtent(self._label)
        return wx.Size(width + _dip(self, 34), max(height + _dip(self, 16), _dip(self, 34 if self._compact else 40)))

    def ProtectFromExternalDisable(self, protect=True):
        """Lets the plugin keep control of a button when Amulet tries to disable it."""
        self._protect_from_external_disable = bool(protect)
        try:
            wx.Control.Enable(self, True)
        except Exception:
            pass
        self._update_cursor()
        self.Refresh(False)

    def SetAvailable(self, available=True):
        """Controls whether the button accepts input while keeping the window itself enabled."""
        self._available = bool(available)
        if not self._available:
            self._pressed = False
        try:
            wx.Control.Enable(self, True)
        except Exception:
            try:
                super().Enable(True)
            except Exception:
                pass
        self._update_cursor()
        self.Refresh(False)
        return self._available

    def IsAvailable(self):
        """Returns whether the plugin currently allows this button to be used."""
        return bool(self._available)

    def Enable(self, enable=True):
        """Updates whether the button accepts input unless the plugin manages that choice itself."""
        # Amulet can temporarily disable the button that started an operation. Protected buttons
        # let the plugin decide when they can be used again.
        if self._protect_from_external_disable and not bool(enable):
            try:
                wx.Control.Enable(self, True)
            except Exception:
                pass
            self._update_cursor()
            self.Refresh(False)
            return True
        return self.SetAvailable(enable)

    def SetBusy(self, busy=True):
        """Changes the button's appearance and blocks input while work is in progress."""
        self._busy = bool(busy)
        if not self._busy:
            self._pressed = False
        try:
            wx.Control.Enable(self, True)
        except Exception:
            pass
        self._update_cursor()
        self.Refresh(False)

    def IsBusy(self):
        """Returns whether the button is showing that work is in progress."""
        return bool(self._busy)

    def _update_cursor(self):
        interactive = self._available and not self._busy
        try:
            self.SetCursor(
                wx.Cursor(wx.CURSOR_HAND if interactive else wx.CURSOR_ARROW)
            )
        except Exception:
            pass

    def _colors(self):
        enabled = self._available
        if not enabled or self._busy:
            return DARK_MODE_UI_THEME["surface_alt"], DARK_MODE_UI_THEME["disabled"], DARK_MODE_UI_THEME["border_soft"]
        if self._primary:
            if self._pressed:
                fill = DARK_MODE_UI_THEME["accent_pressed"]
            elif self._hovered:
                fill = DARK_MODE_UI_THEME["accent_hover"]
            else:
                fill = DARK_MODE_UI_THEME["accent"]
            return fill, DARK_MODE_UI_THEME["text"], fill
        if self._pressed:
            fill = DARK_MODE_UI_THEME["surface_pressed"]
        elif self._hovered:
            fill = DARK_MODE_UI_THEME["surface_hover"]
        else:
            fill = DARK_MODE_UI_THEME["surface_alt"]
        return fill, DARK_MODE_UI_THEME["text"], DARK_MODE_UI_THEME["border"]

    def _paint_key(self):
        return (self.GetFont().GetNativeFontInfoDesc(), self._label,
                self._content_alignment, self._trailing_chevron,
                tuple(tuple(c.Get()) for c in self._colors()),
                tuple(DARK_MODE_UI_THEME["accent_hover"].Get()),
                self.HasFocus() and self.IsAvailable() and not self.IsBusy())

    def _draw_control(self, dc, size):
        """Draws the control into the supplied drawing area."""
        dc.SetBackground(wx.Brush(_parent_background(self)))
        dc.Clear()
        if size.width <= 1 or size.height <= 1:
            return False
        fill, text_color, border = self._colors()
        gc = wx.GraphicsContext.Create(dc)
        if gc is None:
            return False
        gc.SetPen(wx.Pen(border, 1))
        gc.SetBrush(wx.Brush(fill))
        gc.DrawRoundedRectangle(0.5, 0.5, max(1, size.width - 1), max(1, size.height - 1), _dip(self, 9))
        gc.SetFont(self.GetFont(), text_color)
        text_width, text_height = _graphics_text_size(gc, self._label)
        if self._content_alignment == "left":
            text_x = _dip(self, 12)
        else:
            text_x = (size.width - text_width) / 2
        gc.DrawText(
            self._label,
            text_x,
            (size.height - text_height) / 2,
        )

        if self._trailing_chevron:
            arrow_x = size.width - _dip(self, 18)
            arrow_y = size.height / 2
            gc.SetPen(wx.Pen(text_color, 2))
            gc.StrokeLine(
                arrow_x - _dip(self, 4),
                arrow_y - _dip(self, 2),
                arrow_x,
                arrow_y + _dip(self, 2),
            )
            gc.StrokeLine(
                arrow_x,
                arrow_y + _dip(self, 2),
                arrow_x + _dip(self, 4),
                arrow_y - _dip(self, 2),
            )

        if self.HasFocus() and self._available and not self._busy:
            gc.SetPen(wx.Pen(DARK_MODE_UI_THEME["accent_hover"], 1))
            gc.SetBrush(wx.TRANSPARENT_BRUSH)
            gc.DrawRoundedRectangle(2.5, 2.5, max(1, size.width - 5), max(1, size.height - 5), _dip(self, 7))
        return True

    def _on_leave(self, event):
        self._hovered = False
        if not self.HasCapture():
            self._pressed = False
        self.Refresh(False)
        event.Skip()

    def _on_left_down(self, event):
        if not self._available or self._busy:
            return
        self.SetFocus()
        self._pressed = True
        try:
            self.CaptureMouse()
        except Exception:
            pass
        self.Refresh(False)

    def _on_left_up(self, event):
        if not self._available or self._busy:
            return
        was_pressed = self._pressed
        self._pressed = False
        try:
            if self.HasCapture():
                self.ReleaseMouse()
        except Exception:
            pass
        self.Refresh(False)
        if was_pressed and self.GetClientRect().Contains(event.GetPosition()):
            _emit_command_event(self, wx.EVT_BUTTON)

    def _on_key_down(self, event):
        if self._available and not self._busy and event.GetKeyCode() in (wx.WXK_SPACE, wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            _emit_command_event(self, wx.EVT_BUTTON)
            return
        event.Skip()


class ModernCheckBox(_LabeledControl):
    """Self-painted check box with the standard wx.CheckBox value API."""

    def __init__(self, parent, label, value=False):
        super().__init__(parent, label)
        self._value = bool(value)
        self.SetBackgroundStyle(wx.BG_STYLE_PAINT)
        self.SetCursor(wx.Cursor(wx.CURSOR_HAND))
        self.SetMinSize((-1, _dip(self, UI_CHECKBOX_HEIGHT)))
        self._bind_control_events()
        self.Bind(wx.EVT_LEFT_UP, self._on_activate)
        _watch_enabled_appearance(self)

    def GetValue(self):
        """Returns whether the box is checked."""
        return bool(self._value)

    def SetValue(self, value):
        """Checks or clears the box without sending a click notification."""
        self._value = bool(value)
        self.Refresh(False)

    def DoGetBestClientSize(self):
        """Provides wxPython with this control's preferred size."""
        dc = wx.ClientDC(self)
        dc.SetFont(self.GetFont())
        width, height = dc.GetTextExtent(self._label)
        width_overhead = (
            _dip(self, UI_CHECKBOX_LEFT_PADDING)
            + _dip(self, UI_CHECKBOX_BOX_SIZE)
            + _dip(self, UI_CHECKBOX_LABEL_GAP)
            + _dip(self, UI_CHECKBOX_RIGHT_PADDING)
        )
        return wx.Size(
            width + width_overhead,
            max(
                height + _dip(self, UI_CHECKBOX_TEXT_VERTICAL_PADDING),
                _dip(self, UI_CHECKBOX_HEIGHT),
            ),
        )

    def Enable(self, enable=True):
        """Updates whether the checkbox can be used and changes its appearance and pointer."""
        result = super().Enable(enable)
        self.SetCursor(wx.Cursor(wx.CURSOR_HAND if enable else wx.CURSOR_ARROW))
        self.Refresh(False)
        return result

    def Show(self, show=True):
        """Shows or hides the checkbox and refreshes visible spacing."""
        result = super().Show(show)
        _schedule_checkbox_spacing_refresh()
        return result

    def _paint_key(self):
        return (self.GetFont().GetNativeFontInfoDesc(), self._label,
                self._value, self._hovered, self.IsEnabled(), self.HasFocus(),
                tuple(tuple(DARK_MODE_UI_THEME[k].Get()) for k in
                      ("accent", "surface_alt", "surface_hover", "accent_hover", "border", "text", "disabled")))

    def _draw_control(self, dc, size):
        """Draws the control into the supplied drawing area."""
        dc.SetBackground(wx.Brush(_parent_background(self)))
        dc.Clear()
        box_size = _dip(self, UI_CHECKBOX_BOX_SIZE)
        box_x = _dip(self, UI_CHECKBOX_LEFT_PADDING)
        box_y = max(0, (size.height - box_size) / 2)
        enabled = self.IsEnabled()
        fill = DARK_MODE_UI_THEME["accent"] if self._value and enabled else DARK_MODE_UI_THEME["surface_alt"]
        if self._hovered and enabled and not self._value:
            fill = DARK_MODE_UI_THEME["surface_hover"]
        border = DARK_MODE_UI_THEME["accent_hover"] if self.HasFocus() and enabled else DARK_MODE_UI_THEME["border"]
        text_color = DARK_MODE_UI_THEME["text"] if enabled else DARK_MODE_UI_THEME["disabled"]
        gc = wx.GraphicsContext.Create(dc)
        if gc is None:
            return False
        gc.SetPen(wx.Pen(border, 1))
        gc.SetBrush(wx.Brush(fill))
        gc.DrawRoundedRectangle(box_x + 0.5, box_y + 0.5, box_size - 1, box_size - 1, _dip(self, 4))
        if self._value:
            gc.SetPen(wx.Pen(DARK_MODE_UI_THEME["text"], max(2, _dip(self, 2))))
            gc.StrokeLine(box_x + box_size * 0.25, box_y + box_size * 0.52, box_x + box_size * 0.43, box_y + box_size * 0.70)
            gc.StrokeLine(box_x + box_size * 0.43, box_y + box_size * 0.70, box_x + box_size * 0.76, box_y + box_size * 0.31)
        gc.SetFont(self.GetFont(), text_color)
        _tw, th = _graphics_text_size(gc, self._label)
        gc.DrawText(
            self._label,
            box_x
            + box_size
            + _dip(self, UI_CHECKBOX_LABEL_GAP),
            (size.height - th) / 2,
        )
        return True

    def _on_leave(self, event):
        self._hovered = False
        self.Refresh(False)
        event.Skip()

    def _toggle(self):
        if not self.IsEnabled():
            return
        self._value = not self._value
        self.Refresh(False)
        _emit_command_event(self, wx.EVT_CHECKBOX)

    def _on_activate(self, _event):
        self.SetFocus()
        self._toggle()

    def _on_key_down(self, event):
        if event.GetKeyCode() in (wx.WXK_SPACE, wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            self._toggle()
            return
        event.Skip()


class ModernScrollViewport(wx.Panel):
    """Provides the scroll area used by Dark Mode UI.

    The content panel moves vertically inside a fixed viewing area, avoiding mismatched scroll
    ranges and drawing problems with native wx scrolling.
    """

    def __init__(self, parent, background=None):
        super().__init__(
            parent,
            style=wx.BORDER_NONE | wx.CLIP_CHILDREN | wx.FULL_REPAINT_ON_RESIZE,
        )
        _mark_custom_ui_owned(self)
        self._background = background or DARK_MODE_UI_THEME["window"]
        self.SetBackgroundColour(self._background)
        try:
            self.SetDoubleBuffered(True)
        except Exception:
            pass

        self._content = wx.Panel(
            self,
            style=wx.BORDER_NONE | wx.CLIP_CHILDREN,
        )
        _mark_custom_ui_owned(self._content)
        self._content.SetBackgroundColour(self._background)
        self._content_sizer = None
        self._offset = 0.0
        self._content_height = 1

        self.Bind(wx.EVT_SIZE, self._on_size)

    def GetContentWindow(self):
        """Returns the panel containing the scrollable controls."""
        return self._content

    def SetContentSizer(self, sizer):
        """Sets the layout that arranges the controls inside the scrolling panel."""
        self._content_sizer = sizer
        self._content.SetSizer(sizer)
        self._modern_sync_layout()

    def _modern_sync_layout(self):
        """Recalculates the layout and keeps the scroll position within the available content."""
        try:
            client = self.GetClientSize()
            width = max(1, int(client.width))
            viewport_height = max(1, int(client.height))
        except Exception:
            return

        sizer = self._content_sizer
        if sizer is None:
            content_height = viewport_height
        else:
            try:
                # Expanding controls receive their final width before the minimum content
                # height is calculated.
                current_height = max(1, int(self._content.GetSize().height))
                self._content.SetSize((width, current_height))
                self._content.Layout()
                minimum = sizer.CalcMin()
                content_height = max(viewport_height, int(minimum.height))
            except Exception:
                content_height = viewport_height

        self._content_height = max(1, content_height)
        try:
            self._content.SetSize((width, self._content_height))
            self._content.Layout()
        except Exception:
            pass

        maximum = max(0.0, float(self._content_height - viewport_height))
        self._offset = max(0.0, min(float(self._offset), maximum))
        try:
            self._content.SetPosition((0, -int(round(self._offset))))
        except Exception:
            pass
        try:
            self.Refresh(False)
        except Exception:
            pass

    def _modern_scroll_metrics(self):
        try:
            viewport = max(1, int(self.GetClientSize().height))
        except Exception:
            viewport = 1
        content = max(viewport, int(self._content_height))
        maximum = max(0.0, float(content - viewport))
        offset = max(0.0, min(float(self._offset), maximum))
        return offset, float(viewport), float(content), maximum, 1

    def _modern_scroll_to_pixel(self, offset, refresh=True):
        """Moves the content only when the requested position changes by a visible pixel."""
        _old, _viewport, _content, maximum, _ppu = self._modern_scroll_metrics()
        offset = max(0.0, min(float(offset), maximum))
        pixel = int(round(offset))
        if pixel == int(round(self._offset)):
            return False
        try:
            self._content.SetPosition((0, -pixel))
        except Exception:
            return False
        self._offset = offset
        if refresh:
            try:
                self.Refresh(False)
            except Exception:
                pass
        return True

    def ScrollChildIntoView(self, child, margin=4):
        """Scrolls just enough to bring a control into view."""
        if child is None:
            return
        try:
            content_screen = self._content.ClientToScreen((0, 0))
            child_screen = child.ClientToScreen((0, 0))
            child_top = float(child_screen.y - content_screen.y)
            child_bottom = child_top + float(child.GetSize().height)
            viewport_height = float(max(1, self.GetClientSize().height))
            margin = float(max(0, _dip(self, margin)))
        except Exception:
            return

        offset, _viewport, _content, maximum, _ppu = self._modern_scroll_metrics()
        target = offset
        if child_top - margin < offset:
            target = child_top - margin
        elif child_bottom + margin > offset + viewport_height:
            target = child_bottom + margin - viewport_height
        self._modern_scroll_to_pixel(max(0.0, min(target, maximum)))

    def _on_size(self, event):
        try:
            event.Skip()
        except Exception:
            pass
        try:
            wx.CallAfter(self._modern_sync_layout)
        except Exception:
            self._modern_sync_layout()


class ModernScrollBar(wx.Control):
    """Draws a vertical or horizontal scrollbar and moves its content by wheel or drag."""

    def __init__(self, parent, target, on_scrolled=None, horizontal=False):
        super().__init__(
            parent,
            style=wx.BORDER_NONE | wx.FULL_REPAINT_ON_RESIZE,
        )
        _mark_custom_ui_owned(self)
        self._target_ref = weakref.ref(target)
        self._on_scrolled = on_scrolled
        self._hovered = False
        self._dragging = False
        self._drag_offset = 0.0
        self._drag_position = None
        self._drag_timer = wx.Timer(self)
        self._wheel_remainder = 0.0
        self._wheel_pixels = float(_dip(target, 36))
        self.SetBackgroundStyle(wx.BG_STYLE_PAINT)
        self._horizontal = horizontal
        thickness = _dip(self, UI_SCROLLBAR_WIDTH)
        size = (-1, thickness) if horizontal else (thickness, -1)
        self.SetMinSize(size)
        self.SetMaxSize(size)
        self.SetCursor(wx.Cursor(wx.CURSOR_HAND))

        self.Bind(wx.EVT_PAINT, self._on_paint)
        self.Bind(wx.EVT_ENTER_WINDOW, self._on_enter)
        self.Bind(wx.EVT_LEAVE_WINDOW, self._on_leave)
        self.Bind(wx.EVT_LEFT_DOWN, self._on_left_down)
        self.Bind(wx.EVT_MOTION, self._on_motion)
        self.Bind(wx.EVT_LEFT_UP, self._on_left_up)
        self.Bind(wx.EVT_TIMER, self._on_drag_timer, self._drag_timer)
        self.Bind(wx.EVT_MOUSE_CAPTURE_LOST, self._on_capture_lost)
        self.Bind(
            wx.EVT_SIZE,
            lambda event: (self.Refresh(False), event.Skip()),
        )

        self._wheel_bound_windows = weakref.WeakSet()
        # One scrollbar handles wheel and resize events for both directions.
        if not horizontal:
            self._bind_wheel_tree(target)
            target.Bind(wx.EVT_SIZE, self._on_target_size)

    def _target(self):
        try:
            return self._target_ref()
        except Exception:
            return None

    def _bind_wheel_tree(self, root):
        """Lets the mouse wheel scroll the panel even when the pointer is over a control inside it."""
        pending = [root]
        seen = set()
        while pending:
            window = pending.pop()
            if window is None or id(window) in seen:
                continue
            seen.add(id(window))
            try:
                already_bound = window in self._wheel_bound_windows
            except Exception:
                already_bound = True
            if not already_bound:
                try:
                    self._wheel_bound_windows.add(window)
                    window.Bind(wx.EVT_MOUSEWHEEL, self._on_target_mousewheel)
                except Exception:
                    pass
            try:
                pending.extend(window.GetChildren())
            except Exception:
                pass

    def _metrics(self):
        target = self._target()
        if target is None:
            return 0.0, 1.0, 1.0, 0.0, 1
        try:
            return target._modern_scroll_metrics()
        except Exception:
            return 0.0, 1.0, 1.0, 0.0, 1

    def _thumb_geometry(self):
        """Calculates the size and position of the scrollbar handle from the visible and total
        content sizes. A minimum length keeps the handle easy to grab.
        """
        size = self.GetClientSize()
        track_start = float(_dip(self, 3))
        track_length = max(1.0, float(size.width if self._horizontal else size.height) - track_start * 2.0)
        offset, viewport, content, maximum, _pixels_per_unit = self._metrics()
        if maximum <= 0.0 or content <= viewport:
            return track_start, track_length, track_start, track_length, maximum
        min_thumb = float(_dip(self, 30))
        thumb_length = max(min_thumb, track_length * (viewport / content))
        thumb_length = min(track_length, thumb_length)
        movable = max(1.0, track_length - thumb_length)
        thumb_start = track_start + movable * (offset / maximum)
        return track_start, track_length, thumb_start, thumb_length, maximum

    def _scroll_to_pixel(self, offset):
        """Repaints the scrollbar only when its content has actually moved."""
        target = self._target()
        if target is None:
            return False
        try:
            moved = target._modern_scroll_to_pixel(
                offset,
                refresh=not self._dragging,
            )
        except Exception:
            return False
        if moved:
            self.Refresh(False)
        return moved

    def _notify_scrolled(self):
        callback = self._on_scrolled
        if callback is None:
            return
        try:
            callback()
        except TypeError:
            try:
                callback(None)
            except Exception:
                pass
        except Exception:
            pass

    def sync(self):
        """Updates the content layout, mouse wheel handling and scrollbar thumb size."""
        target = self._target()
        if target is None:
            return
        try:
            target._modern_sync_layout()
        except Exception:
            pass
        self._bind_wheel_tree(target)
        try:
            self.Refresh(False)
        except Exception:
            pass

    def _on_paint(self, _event):
        dc = wx.AutoBufferedPaintDC(self)
        dc.SetBackground(wx.Brush(_parent_background(self)))
        dc.Clear()
        size = self.GetClientSize()
        if size.width <= 1 or size.height <= 1:
            return

        track_start, track_length, thumb_start, thumb_length, maximum = (
            self._thumb_geometry()
        )
        gc = wx.GraphicsContext.Create(dc)
        if gc is None:
            return

        # The same drawing fits both directions when the long edge follows the scroll direction.
        if self._horizontal:
            gc.ConcatTransform(gc.CreateMatrix(0, 1, 1, 0, 0, 0))
        thickness = size.height if self._horizontal else size.width
        gc.SetPen(wx.TRANSPARENT_PEN)
        self._draw_segment(gc, thickness, track_start, track_length, 5, DARK_MODE_UI_THEME["surface_alt"])
        if maximum <= 0.0:
            return

        thumb_width = 7 if self._hovered or self._dragging else 6
        thumb_color = (
            DARK_MODE_UI_THEME["accent_hover"]
            if self._dragging
            else DARK_MODE_UI_THEME["accent"]
            if self._hovered
            else DARK_MODE_UI_THEME["border"]
        )
        self._draw_segment(gc, thickness, thumb_start, thumb_length, thumb_width, thumb_color)

    def _draw_segment(self, gc, thickness, start, length, width, color):
        """Centers the track or the movable part of the scrollbar and rounds both ends."""
        width = float(_dip(self, width))
        gc.SetBrush(wx.Brush(color))
        gc.DrawRoundedRectangle((thickness - width) / 2.0, start, width, length, width / 2.0)

    def _on_enter(self, event):
        self._hovered = True
        self.Refresh(False)
        event.Skip()

    def _on_leave(self, event):
        self._hovered = False
        if not self._dragging:
            self.Refresh(False)
        event.Skip()

    def _event_position(self, event):
        """Reads the pointer along the direction this scrollbar moves."""
        return float(event.GetX() if self._horizontal else event.GetY())

    def _on_left_down(self, event):
        _track_start, _track_length, thumb_start, thumb_length, maximum = (
            self._thumb_geometry()
        )
        if maximum <= 0.0:
            return

        position = self._event_position(event)
        self._drag_position = position
        self._dragging = True
        if thumb_start <= position <= thumb_start + thumb_length:
            self._drag_offset = position - thumb_start
        else:
            self._drag_offset = thumb_length / 2.0
            self._drag_to(position)

        try:
            self.CaptureMouse()
        except Exception:
            pass
        try:
            # Windows can combine rapid pointer events. Reading the pointer at regular
            # intervals keeps the scrollbar responsive during fast dragging.
            self._drag_timer.Start(8)
        except Exception:
            pass
        self.Refresh(False)

    def _drag_to(self, position):
        track_start, track_length, _thumb_start, thumb_length, maximum = (
            self._thumb_geometry()
        )
        if maximum <= 0.0:
            return
        movable = max(1.0, track_length - thumb_length)
        desired_start = max(
            track_start,
            min(float(position) - self._drag_offset, track_start + movable),
        )
        ratio = (desired_start - track_start) / movable
        self._scroll_to_pixel(ratio * maximum)

    def _on_motion(self, event):
        if self._dragging and event.Dragging() and event.LeftIsDown():
            self._drag_position = self._event_position(event)
            return
        event.Skip()

    def _on_drag_timer(self, _event):
        if not self._dragging:
            try:
                self._drag_timer.Stop()
            except Exception:
                pass
            return

        try:
            mouse_state = wx.GetMouseState()
            if not mouse_state.LeftIsDown():
                self._finish_drag()
                self._notify_scrolled()
                return
        except Exception:
            pass

        try:
            point = self.ScreenToClient(wx.GetMousePosition())
            self._drag_position = float(point.x if self._horizontal else point.y)
        except Exception:
            pass
        if self._drag_position is not None:
            self._drag_to(self._drag_position)

    def _finish_drag(self):
        """Ends scrollbar dragging, releases mouse capture and repaints the visible content.
        This keeps the full redraw separate from the frequent drag updates.
        """
        self._dragging = False
        self._drag_position = None
        try:
            self._drag_timer.Stop()
        except Exception:
            pass
        try:
            if self.HasCapture():
                self.ReleaseMouse()
        except Exception:
            pass

        # Repaints the complete viewport once after dragging rather than during
        # every intermediate pointer sample.
        target = self._target()
        if target is not None:
            try:
                target.Refresh(False)
            except Exception:
                pass
        self.Refresh(False)

    def _on_left_up(self, event):
        was_dragging = self._dragging
        if was_dragging:
            self._drag_position = self._event_position(event)
            self._drag_to(self._drag_position)
        self._finish_drag()
        if was_dragging:
            self._notify_scrolled()

    def _on_capture_lost(self, _event):
        self._finish_drag()

    def _on_target_mousewheel(self, event):
        target = self._target()
        if target is None:
            event.Skip()
            return
        try:
            rotation = float(event.GetWheelRotation())
            delta = float(event.GetWheelDelta() or 120)
            lines = max(1, int(event.GetLinesPerAction() or 3))
        except Exception:
            event.Skip()
            return

        self._wheel_remainder += rotation / delta
        whole_steps = int(self._wheel_remainder)
        if whole_steps == 0:
            return
        self._wheel_remainder -= whole_steps

        offset, _viewport, _content, maximum, _pixels_per_unit = self._metrics()
        if maximum <= 0.0:
            event.Skip()
            return
        wheel_pixels = max(float(_dip(target, 24)), self._wheel_pixels)
        if self._scroll_to_pixel(
            offset - whole_steps * lines * wheel_pixels / 3.0
        ):
            self._notify_scrolled()

    def _on_target_size(self, event):
        try:
            event.Skip()
        except Exception:
            pass
        try:
            wx.CallAfter(self.sync)
        except Exception:
            self.sync()


def _scroll_area(panel, wide, tall):
    """Fits both scrollbars around the visible part of a panel."""
    width, height = panel.GetClientSize()
    # Space taken by one bar can make the other one necessary too.
    bar = _dip(panel, UI_SCROLLBAR_WIDTH)
    vertical = tall > height - (bar if wide > width else 0)
    width = max(1, width - (bar if vertical else 0))
    horizontal = wide > width
    height = max(1, height - (bar if horizontal else 0))
    panel.horizontal.SetSize(0, height, width, bar)
    panel.vertical.SetSize(width, 0, bar, height)
    panel.horizontal.Show(horizontal)
    panel.vertical.Show(vertical)
    panel.vertical.Refresh(False)
    panel.horizontal.Refresh(False)
    return width, height


class _ReportBar(ModernScrollBar):
    """Scrolls through the log without changing the text selected for copying."""

    def _on_target_mousewheel(self, event):
        # Shift and the wheel move along long lines without disturbing selected text.
        sideways = event.GetWheelAxis() == wx.MOUSE_WHEEL_HORIZONTAL
        if sideways or event.ShiftDown():
            view = self._target()
            if view and view.horizontal.IsShown():
                bar = view.horizontal
                steps = event.GetWheelRotation() / (event.GetWheelDelta() or 120)
                distance = steps * _dip(bar, 44) * (1 if sideways else -1)
                bar._scroll_to_pixel(bar._metrics()[0] + distance)
                return
        super()._on_target_mousewheel(event)

    def _metrics(self):
        view = self._target()
        if not view or not view.text:
            return 0, 1, 1, 0, 1
        text = view.text
        if self._horizontal:
            offset, total, visible = text.GetXOffset(), text.GetScrollWidth(), text.ClientSize.width
        else:
            line = text.TextHeight(0)
            offset = text.GetFirstVisibleLine() * line
            total, visible = text.GetLineCount() * line, text.LinesOnScreen() * line
        return offset, visible, total, max(0, total - visible), 1

    def _scroll_to_pixel(self, offset):
        current, _, _, maximum, _ = self._metrics()
        offset = max(0, min(maximum, round(offset)))
        if current == offset:
            return False
        text = self._target().text
        if self._horizontal:
            text.SetXOffset(offset)
        else:
            text.SetFirstVisibleLine(round(offset / text.TextHeight(0)))
        self.Refresh(False)
        return True


class _ReportView(wx.Panel):
    """Keeps log lines readable at full length and lets the reader copy any part."""

    def __init__(self, parent, font):
        super().__init__(parent, style=wx.BORDER_NONE | wx.CLIP_CHILDREN)
        _mark_custom_ui_owned(self)
        self.SetBackgroundColour(DARK_MODE_UI_THEME["console_bg"])
        self.text = text = stc.StyledTextCtrl(self, style=wx.BORDER_NONE)
        text.StyleSetFont(stc.STC_STYLE_DEFAULT, font)
        text.StyleSetBackground(stc.STC_STYLE_DEFAULT, DARK_MODE_UI_THEME["console_bg"])
        text.StyleSetForeground(stc.STC_STYLE_DEFAULT, DARK_MODE_UI_THEME["console_text"])
        text.StyleClearAll()
        text.SetSelBackground(True, DARK_MODE_UI_THEME["accent"])
        text.SetSelForeground(True, DARK_MODE_UI_THEME["text"])
        text.SetCaretForeground(DARK_MODE_UI_THEME["text"])
        text.SetMarginWidth(1, 0)
        text.SetWrapMode(stc.STC_WRAP_NONE)
        text.SetUseHorizontalScrollBar(False)
        text.SetUseVerticalScrollBar(False)
        text.SetScrollWidth(1)
        text.SetUndoCollection(False)
        text.SetReadOnly(True)
        self.horizontal = _ReportBar(self, self, horizontal=True)
        self.vertical = _ReportBar(self, self)
        text.Bind(stc.EVT_STC_UPDATEUI, self._moved)

    def _moved(self, event):
        # Arrow keys and selection by dragging can also move the log.
        if event.GetUpdated() & (stc.STC_UPDATE_V_SCROLL | stc.STC_UPDATE_H_SCROLL):
            self.horizontal.Refresh(False)
            self.vertical.Refresh(False)
        event.Skip()

    def _modern_sync_layout(self):
        if not self or not self.text or self.IsBeingDeleted():
            return
        text = self.text
        width, height = _scroll_area(self, text.GetScrollWidth(), text.GetLineCount() * text.TextHeight(0))
        text.SetSize(0, 0, width, height)
        text.SetXOffset(min(text.GetXOffset(), max(0, text.GetScrollWidth() - width)))
        text.SetFirstVisibleLine(min(text.GetFirstVisibleLine(), max(0, text.GetLineCount() - text.LinesOnScreen())))

    def write(self, message):
        """Follows new lines as they arrive. An empty message starts a fresh log."""
        if not self or not self.text:
            return
        text = self.text
        text.SetReadOnly(False)
        try:
            if message:
                text.AppendText(message)
                width = max(text.TextWidth(stc.STC_STYLE_DEFAULT, line) for line in message.splitlines())
                text.SetScrollWidth(max(text.GetScrollWidth(), width + _dip(self, 10)))
            else:
                text.ClearAll()
                text.SetScrollWidth(1)
        finally:
            text.SetReadOnly(True)
        self._modern_sync_layout()
        text.SetFirstVisibleLine(max(0, text.GetLineCount() - text.LinesOnScreen()))


class ModernChoiceOption(ModernButton):
    """A choice that shows when it is selected in a menu or dialog."""

    def __init__(self, parent, label, selected=False, row_height=34):
        super().__init__(
            parent,
            label,
            primary=False,
            compact=True,
            content_alignment="left",
        )
        self._selected = bool(selected)
        self.SetMinSize((-1, _dip(self, row_height)))
        _watch_enabled_appearance(self)

    def SetSelected(self, selected):
        self._selected = bool(selected)
        self.Refresh(False)

    def _colors(self):
        if not self.IsEnabled():
            return (
                DARK_MODE_UI_THEME["surface_alt"],
                DARK_MODE_UI_THEME["disabled"],
                DARK_MODE_UI_THEME["border_soft"],
            )
        if self._pressed:
            return (
                DARK_MODE_UI_THEME["accent_pressed"],
                DARK_MODE_UI_THEME["text"],
                DARK_MODE_UI_THEME["accent_pressed"],
            )
        if self._hovered:
            return (
                DARK_MODE_UI_THEME["surface_hover"],
                DARK_MODE_UI_THEME["text"],
                DARK_MODE_UI_THEME["accent_hover"],
            )
        if self._selected:
            return (
                DARK_MODE_UI_THEME["surface_pressed"],
                DARK_MODE_UI_THEME["text"],
                DARK_MODE_UI_THEME["accent"],
            )
        return (
            DARK_MODE_UI_THEME["surface_alt"],
            DARK_MODE_UI_THEME["text"],
            DARK_MODE_UI_THEME["border_soft"],
        )


class ModernIconChoiceOption(ModernChoiceOption):
    """One selectable tile with centered artwork and an overlaid label."""

    def __init__(self, parent, label, bitmap, selected=False):
        super().__init__(
            parent,
            label,
            selected=selected,
            row_height=CHOICE_SELECTOR_TILE_HEIGHT,
        )
        self._bitmap = bitmap
        try:
            font = self.GetFont()
            font.SetPointSize(max(7, font.GetPointSize() - 1))
            self.SetFont(font)
        except Exception:
            pass

    @staticmethod
    def _wrapped_lines(graphics_context, text, maximum_width):
        """Wraps a tile label to at most two centered lines with an ellipsis."""
        words = str(text).split()
        if not words:
            return [""]
        lines = []
        current = words[0]
        for word in words[1:]:
            candidate = f"{current} {word}"
            width, _height = _graphics_text_size(graphics_context, candidate)
            if width <= maximum_width or not current:
                current = candidate
            else:
                lines.append(current)
                current = word
        lines.append(current)
        if len(lines) <= 2:
            return lines
        second = " ".join(lines[1:])
        while second:
            candidate = second + "…"
            width, _height = _graphics_text_size(graphics_context, candidate)
            if width <= maximum_width:
                second = candidate
                break
            second = second[:-1].rstrip()
        return [lines[0], second or "…"]

    def _on_paint(self, _event):
        dc = wx.AutoBufferedPaintDC(self)
        dc.SetBackground(wx.Brush(_parent_background(self)))
        dc.Clear()
        size = self.GetClientSize()
        if size.width <= 1 or size.height <= 1:
            return
        fill, text_color, border = self._colors()
        gc = wx.GraphicsContext.Create(dc)
        if gc is None:
            return
        gc.SetPen(wx.Pen(border, 1))
        gc.SetBrush(wx.Brush(fill))
        gc.DrawRoundedRectangle(
            0.5,
            0.5,
            max(1, size.width - 1),
            max(1, size.height - 1),
            _dip(self, 9),
        )

        # Centers the complete icon canvas in the tile instead of reserving a
        # separate area below the label. The label is drawn afterward so long
        # names can safely overlay transparent or visible parts of the icon.
        bitmap = self._bitmap
        bitmap_ok = False
        try:
            bitmap_ok = bool(bitmap is not None and bitmap.IsOk())
        except Exception:
            bitmap_ok = False
        if bitmap_ok:
            bitmap_width = float(bitmap.GetWidth())
            bitmap_height = float(bitmap.GetHeight())
            gc.DrawBitmap(
                bitmap,
                (size.width - bitmap_width) / 2.0,
                (size.height - bitmap_height) / 2.0,
                bitmap_width,
                bitmap_height,
            )
        else:
            placeholder = "?"
            try:
                placeholder_font = self.GetFont()
                placeholder_font.SetWeight(wx.FONTWEIGHT_BOLD)
                placeholder_font.SetPointSize(
                    max(10, placeholder_font.GetPointSize() + 3)
                )
                gc.SetFont(placeholder_font, DARK_MODE_UI_THEME["muted"])
            except Exception:
                pass
            text_width, text_height = _graphics_text_size(gc, placeholder)
            gc.DrawText(
                placeholder,
                (size.width - text_width) / 2.0,
                (size.height - text_height) / 2.0,
            )

        gc.SetFont(self.GetFont(), text_color)
        lines = self._wrapped_lines(
            gc,
            self._label,
            max(20.0, float(size.width - _dip(self, 12))),
        )
        line_y = float(_dip(self, 6))
        shadow_color = DARK_MODE_UI_THEME["console_bg"]
        for line in lines:
            text_width, text_height = _graphics_text_size(gc, line)
            text_x = (size.width - text_width) / 2.0
            # A one-pixel dark shadow keeps the label readable when it overlaps
            # bright icon pixels without moving the icon away from the center.
            gc.SetFont(self.GetFont(), shadow_color)
            gc.DrawText(line, text_x + 1, line_y + 1)
            gc.SetFont(self.GetFont(), text_color)
            gc.DrawText(line, text_x, line_y)
            line_y += text_height + _dip(self, 1)

        if self.HasFocus() and self.IsAvailable() and not self.IsBusy():
            gc.SetPen(wx.Pen(DARK_MODE_UI_THEME["accent_hover"], 1))
            gc.SetBrush(wx.TRANSPARENT_BRUSH)
            gc.DrawRoundedRectangle(
                2.5,
                2.5,
                max(1, size.width - 5),
                max(1, size.height - 5),
                _dip(self, 7),
            )


def _window_style_functions(user32):
    """Selects the Windows functions that read and change a window's appearance."""
    get_style = getattr(user32, "GetWindowLongPtrW", user32.GetWindowLongW)
    set_style = getattr(user32, "SetWindowLongPtrW", user32.SetWindowLongW)
    try:
        # The window handle and style values need to fit the size used by Windows.
        get_style.argtypes = [ctypes.c_void_p, ctypes.c_int]
        get_style.restype = ctypes.c_ssize_t
        set_style.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_ssize_t]
        set_style.restype = ctypes.c_ssize_t
    except Exception:
        pass
    return get_style, set_style


def _refresh_window_frame(user32, hwnd):
    """Applies the new frame style without moving, resizing or focusing the window."""
    SWP_NOSIZE = 0x0001
    SWP_NOMOVE = 0x0002
    SWP_NOZORDER = 0x0004
    SWP_NOACTIVATE = 0x0010
    SWP_FRAMECHANGED = 0x0020
    flags = SWP_NOSIZE | SWP_NOMOVE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED
    user32.SetWindowPos(hwnd, None, 0, 0, 0, 0, flags)


class ModernChoicePopup(wx.Frame):
    """Displays a dark dropdown that can remain open without blocking the rest of the interface.

    It uses ordinary wx controls and supports keyboard focus, outside clicks and Escape.
    Windows hides rounded corner pixels using a transparent color key; other platforms use a
    matching window shape.
    """

    def __init__(self, owner):
        parent = wx.GetTopLevelParent(owner) or owner
        style = wx.FRAME_NO_TASKBAR | wx.BORDER_NONE
        try:
            style |= wx.FRAME_FLOAT_ON_PARENT
        except Exception:
            pass
        super().__init__(parent, title="", style=style)
        _mark_custom_ui_owned(
            self,
            f"{CUSTOM_UI_NAME_PREFIX}:DarkModeUIChoicePopup",
        )
        self._owner_ref = weakref.ref(owner)
        self._buttons = []
        self._dismiss_notified = True
        self._closing = False
        self._popup_radius = CHOICE_SELECTOR_POPUP_RADIUS
        self._transparent_corner_colour = (
            CHOICE_POPUP_TRANSPARENT_COLOUR
        )
        self._windows_corner_transparency = False
        self.SetBackgroundColour(
            self._transparent_corner_colour
        )
        try:
            self.SetBackgroundStyle(wx.BG_STYLE_PAINT)
        except Exception:
            pass
        self._windows_corner_transparency = (
            self._configure_windows_corner_transparency()
        )

        shell = RoundedPanel(
            self,
            background=DARK_MODE_UI_THEME["surface"],
            border=DARK_MODE_UI_THEME["border"],
            radius=self._popup_radius,
            clear_background=self._transparent_corner_colour,
        )
        self._shell = shell
        # The popup reports its normal background color to child controls. Reporting the
        # transparent corner color instead could make empty space around the controls
        # disappear too.
        shell_sizer = wx.BoxSizer(wx.VERTICAL)
        # The shared scroll area keeps every option reachable without relying on a
        # platform-specific scrollbar or virtual layout.
        self._scroll = ModernScrollViewport(
            shell,
            background=DARK_MODE_UI_THEME["surface"],
        )
        self._list_content = self._scroll.GetContentWindow()
        self._content = wx.BoxSizer(wx.VERTICAL)
        self._scroll.SetContentSizer(self._content)
        scroll_row = wx.BoxSizer(wx.HORIZONTAL)
        scroll_row.Add(self._scroll, 1, wx.EXPAND)
        self._scrollbar = ModernScrollBar(shell, self._scroll)
        scroll_row.Add(
            self._scrollbar,
            0,
            wx.EXPAND | wx.LEFT,
            _dip(shell, 4),
        )
        shell_sizer.Add(
            scroll_row,
            1,
            wx.EXPAND | wx.ALL,
            _dip(shell, 6),
        )
        shell.SetSizer(shell_sizer)

        outer = wx.BoxSizer(wx.VERTICAL)
        outer.Add(shell, 1, wx.EXPAND)
        self.SetSizer(outer)

        self.Bind(wx.EVT_ACTIVATE, self._on_activate)
        self.Bind(wx.EVT_CLOSE, self._on_close)
        self.Bind(wx.EVT_SIZE, self._on_size)
        self.Bind(wx.EVT_CHAR_HOOK, self._on_key_down)
        self.Bind(wx.EVT_KEY_DOWN, self._on_key_down)
        self._scroll.Bind(wx.EVT_KEY_DOWN, self._on_key_down)

    def _configure_windows_corner_transparency(self):
        """Makes the dropdown's reserved corner color transparent on Windows.

        This keeps the normal interactive child controls while hiding the square corners,
        without blending rounded edges against a temporary white background.
        """
        if os.name != "nt":
            return False

        try:
            handle = int(self.GetHandle())
            if not handle:
                return False

            user32 = ctypes.windll.user32
            get_window_long, set_window_long = _window_style_functions(user32)

            GWL_EXSTYLE = -20
            WS_EX_LAYERED = 0x00080000
            LWA_COLORKEY = 0x00000001

            hwnd = ctypes.c_void_p(handle)
            extended_style = int(get_window_long(hwnd, GWL_EXSTYLE))
            if not extended_style & WS_EX_LAYERED:
                set_window_long(hwnd, GWL_EXSTYLE, ctypes.c_ssize_t(extended_style | WS_EX_LAYERED))
                _refresh_window_frame(user32, hwnd)

            colour = self._transparent_corner_colour
            colour_key = (
                int(colour.Red())
                | (int(colour.Green()) << 8)
                | (int(colour.Blue()) << 16)
            )

            set_layered_attributes = (
                user32.SetLayeredWindowAttributes
            )
            set_layered_attributes.argtypes = [
                ctypes.c_void_p,
                ctypes.c_uint32,
                ctypes.c_ubyte,
                ctypes.c_uint32,
            ]
            set_layered_attributes.restype = ctypes.c_int

            return bool(
                set_layered_attributes(
                    hwnd,
                    colour_key,
                    255,
                    LWA_COLORKEY,
                )
            )
        except Exception:
            return False

    def _refresh_rounded_window_boundary(self):
        """Updates the popup's rounded shape using the method supported by the platform."""
        if os.name == "nt":
            self._windows_corner_transparency = (
                self._configure_windows_corner_transparency()
            )
            if self._windows_corner_transparency:
                return True

        # When transparent corners are unavailable, the window itself follows the rounded
        # outline used by tooltips.
        return _apply_rounded_window_shape(
            self,
            self._popup_radius,
        )

    def _on_size(self, event):
        """Refreshes the rounded boundary whenever the popup is resized."""
        try:
            event.Skip()
        except Exception:
            pass
        try:
            wx.CallAfter(
                self._refresh_rounded_window_boundary
            )
        except Exception:
            self._refresh_rounded_window_boundary()

    def rebuild(self, owner, choices, selection):
        """Rebuilds the dropdown so it shows the current options and selection."""
        old_buttons = list(self._buttons)
        self._buttons = []
        try:
            self._content.Clear(delete_windows=False)
        except Exception:
            pass
        for button in old_buttons:
            try:
                button.Destroy()
            except Exception:
                pass

        self._icon_mode = bool(owner.UsesIconPopup())
        if self._icon_mode:
            grid = wx.GridSizer(
                rows=0,
                cols=CHOICE_SELECTOR_ICON_COLUMNS,
                vgap=_dip(self._list_content, CHOICE_SELECTOR_GRID_GAP),
                hgap=_dip(self._list_content, CHOICE_SELECTOR_GRID_GAP),
            )
            self._content.Add(grid, 0, wx.EXPAND)

        # Both views keep the same choice order. A click or double-click selects the same option in either view.
        for index, label in enumerate(choices):
            if self._icon_mode:
                button = ModernIconChoiceOption(
                    self._list_content, label, owner.GetIconBitmap(label, CHOICE_SELECTOR_ICON_SIZE),
                    selected=index == selection,
                )
                grid.Add(button, 1, wx.EXPAND)
            else:
                button = ModernChoiceOption(
                    self._list_content, label, selected=index == selection, row_height=32,
                )
                self._content.Add(button, 0, wx.EXPAND | wx.BOTTOM, _dip(self._list_content, 2))

            def choose(_event, item_index=index):
                self._choose(item_index)

            button.Bind(wx.EVT_BUTTON, choose)
            button.Bind(wx.EVT_LEFT_DCLICK, choose)
            self._buttons.append(button)

        # The scrollbar also lays out the new choices and connects them to the mouse wheel.
        self._scrollbar.sync()
        self.Layout()

    def show_for(self, owner):
        """Sizes, positions, populates, and shows the popup for one choice field."""
        choices = list(owner._choices)
        self.rebuild(owner, choices, owner.GetSelection())

        owner_rect = owner.GetScreenRect()
        owner_center = wx.Point(
            owner_rect.x + owner_rect.width // 2,
            owner_rect.y + owner_rect.height // 2,
        )
        work_area = _work_area(owner, owner_center, screen_fallback=True)

        if self._icon_mode:
            width = max(
                owner_rect.width,
                _dip(owner, CHOICE_SELECTOR_MIN_WIDTH),
            )
            rows = max(
                1,
                (
                    len(choices)
                    + CHOICE_SELECTOR_ICON_COLUMNS
                    - 1
                )
                // CHOICE_SELECTOR_ICON_COLUMNS,
            )
            visible_rows = min(rows, CHOICE_SELECTOR_VISIBLE_ROWS)
            tile_height = _dip(owner, CHOICE_SELECTOR_TILE_HEIGHT)
            grid_gap = _dip(owner, CHOICE_SELECTOR_GRID_GAP)
            wanted_height = (
                visible_rows * tile_height
                + max(0, visible_rows - 1) * grid_gap
                + _dip(owner, 14)
            )
            minimum_height = _dip(owner, 180)
            maximum_height = max(_dip(owner, 220), int(work_area.height * 0.65))
        else:
            width = max(owner_rect.width, _dip(owner, 240))
            row_height = _dip(owner, 35)
            wanted_height = len(choices) * row_height + _dip(owner, 14)
            minimum_height = _dip(owner, 90)
            maximum_height = max(_dip(owner, 140), int(work_area.height * 0.55))
        edge_margin = _dip(owner, 8)
        popup_gap = _dip(owner, 4)
        work_left = work_area.x + edge_margin
        work_top = work_area.y + edge_margin
        work_right = work_area.x + work_area.width - edge_margin
        work_bottom = work_area.y + work_area.height - edge_margin
        usable_width = max(1, work_right - work_left)
        usable_height = max(1, work_bottom - work_top)

        width = min(width, usable_width)
        preferred_height = min(
            max(minimum_height, wanted_height),
            maximum_height,
            usable_height,
        )

        below_y = owner_rect.y + owner_rect.height + popup_gap
        above_bottom = owner_rect.y - popup_gap
        available_below = max(0, work_bottom - below_y)
        available_above = max(0, above_bottom - work_top)

        # Uses the side that can show the most content. A side that can satisfy
        # the normal minimum height is preferred, but the popup is allowed to
        # become shorter on small displays rather than extending off-screen.
        if available_below >= minimum_height:
            open_below = True
        elif available_above >= minimum_height:
            open_below = False
        else:
            open_below = available_below >= available_above

        available_height = available_below if open_below else available_above
        height = max(1, min(preferred_height, available_height or usable_height))

        # The popup is centered over its selector and kept inside the usable monitor area. The
        # monitor is chosen from the selector's center on the screen, which also supports
        # mixed display scaling.
        x = owner_rect.x + int(round((owner_rect.width - width) / 2.0))
        if open_below:
            y = below_y
        else:
            y = above_bottom - height
        x = min(max(x, work_left), max(work_left, work_right - width))
        y = min(max(y, work_top), max(work_top, work_bottom - height))

        self.SetSize((width, height))
        self.SetPosition((x, y))
        self._refresh_rounded_window_boundary()
        self.Layout()
        self._scrollbar.sync()
        self._dismiss_notified = False
        self._closing = False
        self.Show(True)
        self.Raise()
        try:
            self._shell.Refresh(False)
            self._shell.Update()
        except Exception:
            pass

        # Windows may adjust the popup's size when it becomes visible, especially with display
        # scaling. Its position is checked again so it stays inside the monitor's usable area.
        try:
            realized = self.GetScreenRect()
            realized_width = min(realized.width, usable_width)
            realized_height = min(realized.height, usable_height)
            if (
                realized_width != realized.width
                or realized_height != realized.height
            ):
                self.SetSize((realized_width, realized_height))
                realized = self.GetScreenRect()
            realized_x = min(
                max(realized.x, work_left),
                max(work_left, work_right - realized.width),
            )
            realized_y = min(
                max(realized.y, work_top),
                max(work_top, work_bottom - realized.height),
            )
            if realized_x != realized.x or realized_y != realized.y:
                self.SetPosition((realized_x, realized_y))
        except Exception:
            pass

        selection = owner.GetSelection()
        if 0 <= selection < len(self._buttons):
            try:
                self._buttons[selection].SetFocus()
                self._scroll.ScrollChildIntoView(self._buttons[selection])
            except Exception:
                pass
        else:
            try:
                self.SetFocus()
            except Exception:
                pass

    def Dismiss(self, notify_owner=True):
        """Hides the dropdown once and updates the choice field's open state."""
        if self._closing:
            return
        self._closing = True
        try:
            try:
                if self.IsShown():
                    self.Hide()
            except Exception:
                pass

            if notify_owner and not self._dismiss_notified:
                self._dismiss_notified = True
                owner = self._owner_ref()
                if owner is not None:
                    owner._on_popup_dismissed(self)
        finally:
            self._closing = False

    def _choose(self, index):
        """Applies one popup selection and returns focus to the owning field."""
        owner = self._owner_ref()
        if owner is not None:
            owner._select_from_popup(index)
        self.Dismiss()

    def _on_activate(self, event):
        try:
            active = bool(event.GetActive())
        except Exception:
            active = True
        try:
            event.Skip()
        except Exception:
            pass
        if not active and self.IsShown():
            # Hiding is delayed until wx finishes handling the focus change. This avoids
            # closing a window during the event that caused it to lose focus.
            try:
                wx.CallAfter(self.Dismiss)
            except Exception:
                self.Dismiss()

    def _on_close(self, event):
        # Allows native destruction, including application shutdown and Alt+F4,
        # while keeping the owning field's open state synchronized.
        if not self._dismiss_notified:
            self._dismiss_notified = True
            owner = self._owner_ref()
            if owner is not None:
                owner._on_popup_dismissed(self)
        try:
            event.Skip()
        except Exception:
            pass

    def _on_key_down(self, event):
        if event.GetKeyCode() == wx.WXK_ESCAPE:
            self.Dismiss()
            return
        event.Skip()

    def destroy_safely(self):
        """Closes the dropdown without sending a message to a control that is being removed."""
        try:
            self.Dismiss(notify_owner=False)
        except Exception:
            pass
        self._dismiss_notified = True
        try:
            self.Destroy()
        except Exception:
            pass


class ModernChoice(wx.Panel):
    """Creates a rounded choice field with a dark dropdown that can be opened or closed."""

    def __init__(self, parent, choices, icon_provider=None, show_icons=False):
        super().__init__(
            parent,
            style=(
                wx.BORDER_NONE
                | wx.WANTS_CHARS
                | wx.FULL_REPAINT_ON_RESIZE
                | wx.CLIP_CHILDREN
            ),
        )
        _mark_custom_ui_owned(self)
        self._choices = [str(choice) for choice in choices]
        self._selection = 0 if self._choices else wx.NOT_FOUND
        self._hovered = False
        self._pressed = False
        self._fill = DARK_MODE_UI_THEME["surface_alt"]
        self._radius = 9
        self._popup = None
        self._popup_open = False
        self._suppress_popup_until = 0.0
        self._icon_provider = icon_provider
        self._show_icons = bool(show_icons)

        self.SetBackgroundColour(self._fill)
        self.SetForegroundColour(DARK_MODE_UI_THEME["text"])
        self.SetBackgroundStyle(wx.BG_STYLE_PAINT)
        self.SetCursor(wx.Cursor(wx.CURSOR_HAND))
        # Keeps the closed field compact while leaving enough room to click it comfortably.
        self.SetMinSize((-1, _dip(self, 42)))

        initial_label = (
            self._choices[self._selection]
            if self._selection != wx.NOT_FOUND
            else ""
        )
        row = wx.BoxSizer(wx.HORIZONTAL)
        self._selected_icon_bitmap = wx.NullBitmap
        self._selected_icon_visible = False
        self._selected_icon_slot = 34
        self._label_control = wx.StaticText(self, label=initial_label)
        self._chevron_control = wx.StaticText(self, label="\u25be")
        for child in (
            self._label_control,
            self._chevron_control,
        ):
            _mark_custom_ui_owned(child)
            child.SetBackgroundColour(self._fill)
            child.SetForegroundColour(DARK_MODE_UI_THEME["text"])
            child.SetCursor(wx.Cursor(wx.CURSOR_HAND))
        # Keeps a small left inset even when icons are disabled so the text never
        # touches the rounded outline. When icons are enabled, the conditional
        # spacer reserves the remainder of the icon slot without changing the
        # label's established alignment.
        row.AddSpacer(_dip(self, 12))
        self._icon_spacer_item = row.AddSpacer(
            _dip(self, self._selected_icon_slot + 4)
        )
        row.Add(
            self._label_control,
            1,
            wx.ALIGN_CENTER_VERTICAL,
        )
        row.Add(
            self._chevron_control,
            0,
            wx.RIGHT | wx.ALIGN_CENTER_VERTICAL,
            _dip(self, 12),
        )
        self.SetSizer(row)

        self.Bind(wx.EVT_PAINT, self._on_paint)
        self.Bind(wx.EVT_ERASE_BACKGROUND, lambda _event: None)
        self.Bind(wx.EVT_SIZE, self._on_size)
        self.Bind(wx.EVT_KEY_DOWN, self._on_key_down)
        self.Bind(wx.EVT_SET_FOCUS, self._on_focus_change)
        self.Bind(wx.EVT_KILL_FOCUS, self._on_focus_change)
        self.Bind(wx.EVT_WINDOW_DESTROY, self._on_destroy)

        for target in (self, self._label_control, self._chevron_control):
            target.Bind(wx.EVT_ENTER_WINDOW, self._on_enter)
            target.Bind(wx.EVT_LEAVE_WINDOW, self._on_leave)
            target.Bind(wx.EVT_LEFT_DOWN, self._on_left_down)
            target.Bind(wx.EVT_LEFT_UP, self._on_left_up)

        self._refresh_selected_icon()
        self._apply_visual_state()
        _watch_enabled_appearance(self, self._apply_visual_state)

    def SetShowIcons(self, show_icons=True):
        """Switches between the icon grid and the compact text-only list."""
        requested = bool(show_icons)
        if requested == self._show_icons:
            self._refresh_selected_icon()
            return
        self._show_icons = requested
        self._dismiss_popup()
        self._refresh_selected_icon()
        self.Layout()
        self.Refresh(False)

    def UsesIconPopup(self):
        """Returns whether this field can display the visual icon grid."""
        provider = self._icon_provider
        if not self._show_icons or provider is None:
            return False
        try:
            return provider.available_count() > 0
        except Exception:
            return False

    def GetIconBitmap(self, choice, size, padding=0):
        """Returns a popup icon bitmap or wx.NullBitmap when unavailable."""
        provider = self._icon_provider
        if provider is None:
            return wx.NullBitmap
        try:
            return provider.get_bitmap(
                choice,
                _dip(self, size),
                padding=_dip(self, padding),
            )
        except Exception:
            return wx.NullBitmap

    def GetCompactIconBitmap(self, choice, size):
        """Returns a compact field icon or wx.NullBitmap when unavailable."""
        provider = self._icon_provider
        if provider is None:
            return wx.NullBitmap
        try:
            return provider.get_compact_bitmap(choice, _dip(self, size))
        except Exception:
            return wx.NullBitmap

    def _refresh_selected_icon(self):
        """Updates the compact preview for the selected choice.
        The icon space is hidden when icons are disabled or no valid image is available.
        """
        choice = self.GetStringSelection()
        bitmap = wx.NullBitmap
        show = False
        if self._show_icons and choice:
            # The preview uses the original artwork so resizing it twice cannot blur fine details.
            bitmap = self.GetCompactIconBitmap(choice, 34)
            try:
                show = bool(bitmap.IsOk())
            except Exception:
                show = False
        self._render_cache = None
        self._selected_icon_bitmap = bitmap if show else wx.NullBitmap
        self._selected_icon_visible = bool(show)
        try:
            self._icon_spacer_item.Show(bool(show))
        except Exception:
            pass
        try:
            self.Layout()
            self.Refresh(False)
        except Exception:
            pass

    def FindString(self, value):
        """Returns the index of a displayed value or wx.NOT_FOUND."""
        try:
            return self._choices.index(str(value))
        except ValueError:
            return wx.NOT_FOUND

    def SetSelection(self, selection):
        """Selects one item by index without emitting a choice event."""
        selection = int(selection)
        if 0 <= selection < len(self._choices):
            self._selection = selection
            label = self._choices[selection]
        else:
            self._selection = wx.NOT_FOUND
            label = ""
        self._label_control.SetLabel(label)
        self._refresh_selected_icon()
        self.Layout()
        self.Refresh(False)

    def GetSelection(self):
        """Returns the current item index or wx.NOT_FOUND."""
        return self._selection

    def GetStringSelection(self):
        """Returns the selected display name or an empty string."""
        if 0 <= self._selection < len(self._choices):
            return self._choices[self._selection]
        return ""

    def DoGetBestClientSize(self):
        """Returns the preferred size of the selector."""
        dc = wx.ClientDC(self)
        dc.SetFont(self.GetFont())
        width = max(
            (dc.GetTextExtent(choice)[0] for choice in self._choices),
            default=120,
        )
        return wx.Size(width + _dip(self, 48), _dip(self, 42))

    def Enable(self, enable=True):
        """Enables or disables the selector and its controls together."""
        result = super().Enable(enable)
        self.SetCursor(
            wx.Cursor(wx.CURSOR_HAND if enable else wx.CURSOR_ARROW)
        )
        for child in (self._label_control, self._chevron_control):
            try:
                child.SetCursor(
                    wx.Cursor(
                        wx.CURSOR_HAND if enable else wx.CURSOR_ARROW
                    )
                )
            except Exception:
                pass
        if not enable:
            self._dismiss_popup()
        self._apply_visual_state()
        return result

    def _visual_colors(self):
        if not self.IsEnabled():
            return (
                DARK_MODE_UI_THEME["surface_alt"],
                DARK_MODE_UI_THEME["disabled"],
                DARK_MODE_UI_THEME["border_soft"],
            )
        if self._pressed:
            fill = DARK_MODE_UI_THEME["surface_pressed"]
        elif self._hovered or self._popup_open:
            fill = DARK_MODE_UI_THEME["surface_hover"]
        else:
            fill = DARK_MODE_UI_THEME["surface_alt"]
        border = (
            DARK_MODE_UI_THEME["accent_hover"]
            if self.HasFocus() or self._popup_open
            else DARK_MODE_UI_THEME["border"]
        )
        return fill, DARK_MODE_UI_THEME["text"], border

    def _apply_visual_state(self):
        """Keeps the selector label, arrow and background consistent with its current visual state.
        The arrow points upward while the dropdown is open.
        """
        self._enabled_appearance = self.IsEnabled()
        fill, text_color, _border = self._visual_colors()
        try:
            self.SetBackgroundColour(fill)
        except Exception:
            pass
        try:
            self._chevron_control.SetLabel("\u25b4" if self._popup_open else "\u25be")
        except Exception:
            pass
        for child in (self._label_control, self._chevron_control):
            try:
                child.SetBackgroundColour(fill)
                child.SetForegroundColour(text_color)
                child.Refresh(False)
            except Exception:
                pass
        self.Refresh(False)

    def _on_paint(self, _event):
        # Each control describes what affects its appearance so an unchanged drawing can be reused.
        _paint_cached_control(self, self._draw_control, self._paint_key)

    def _paint_key(self):
        return (self._radius, self._selected_icon_slot, self._selected_icon_visible,
                id(self._selected_icon_bitmap), tuple(tuple(c.Get()) for c in self._visual_colors()))

    def _draw_control(self, dc, size):
        """Draws the control into the supplied drawing area."""
        dc.SetBackground(wx.Brush(_parent_background(self)))
        dc.Clear()
        if size.width <= 1 or size.height <= 1:
            return False
        fill, _text_color, border = self._visual_colors()
        gc = wx.GraphicsContext.Create(dc)
        if gc is None:
            return False
        gc.SetPen(wx.Pen(border, 1))
        gc.SetBrush(wx.Brush(fill))
        gc.DrawRoundedRectangle(
            0.5,
            0.5,
            max(1, size.width - 1),
            max(1, size.height - 1),
            _dip(self, self._radius),
        )

        # Drawing the icon inside the choice field leaves room for its rounded focus border.
        bitmap = self._selected_icon_bitmap
        try:
            bitmap_ok = bool(
                self._selected_icon_visible
                and bitmap is not None
                and bitmap.IsOk()
            )
        except Exception:
            bitmap_ok = False
        if bitmap_ok:
            bitmap_width = float(bitmap.GetWidth())
            bitmap_height = float(bitmap.GetHeight())
            slot_width = float(_dip(self, self._selected_icon_slot))
            slot_left = float(_dip(self, 8))
            icon_x = slot_left + max(0.0, (slot_width - bitmap_width) / 2.0)
            icon_y = max(float(_dip(self, 4)), (size.height - bitmap_height) / 2.0)
            gc.DrawBitmap(
                bitmap,
                icon_x,
                icon_y,
                bitmap_width,
                bitmap_height,
            )
        return True

    def _on_size(self, event):
        try:
            self.Layout()
            self.Refresh(False)
        except Exception:
            pass
        event.Skip()

    def _on_enter(self, event):
        self._hovered = True
        self._apply_visual_state()
        event.Skip()

    def _on_leave(self, event):
        try:
            wx.CallAfter(self._refresh_hover_from_pointer)
        except Exception:
            self._refresh_hover_from_pointer()
        event.Skip()

    def _refresh_hover_from_pointer(self):
        try:
            mouse = wx.GetMousePosition()
            rect = self.GetScreenRect()
            hovered = bool(rect.Contains(mouse))
        except Exception:
            hovered = False
        if hovered != self._hovered:
            self._hovered = hovered
            if not hovered and not self.HasCapture():
                self._pressed = False
            self._apply_visual_state()

    def _on_left_down(self, event):
        if not self.IsEnabled():
            return
        try:
            self.SetFocus()
        except Exception:
            pass
        self._pressed = True
        self._apply_visual_state()

    def _on_left_up(self, event):
        if not self.IsEnabled():
            return
        was_pressed = self._pressed
        self._pressed = False
        self._apply_visual_state()
        if was_pressed:
            self._toggle_popup()

    def _on_focus_change(self, event):
        self._apply_visual_state()
        event.Skip()

    def _toggle_popup(self):
        """Opens or closes the choice list while respecting the short reopening delay.
        The popup is reused when it still exists, and the field state is restored if opening fails.
        """
        if not self.IsEnabled() or not self._choices:
            return
        now = perf_counter()
        if self._popup_open:
            self._dismiss_popup()
            return
        if now < self._suppress_popup_until:
            return

        popup = self._popup
        try:
            popup_alive = popup is not None and not popup.IsBeingDeleted()
        except Exception:
            popup_alive = popup is not None
        if not popup_alive:
            popup = ModernChoicePopup(self)
            self._popup = popup

        self._popup_open = True
        self._apply_visual_state()
        try:
            popup.show_for(self)
        except Exception:
            self._popup_open = False
            self._apply_visual_state()
            raise

    def _dismiss_popup(self):
        popup = self._popup
        if popup is None:
            self._popup_open = False
            self._apply_visual_state()
            return
        try:
            popup.Dismiss()
        except Exception:
            self._popup_open = False
            self._apply_visual_state()

    def _on_popup_dismissed(self, popup):
        if popup is not self._popup:
            return
        self._popup_open = False
        # A dropdown can lose focus before the click reaches the choice field beneath it. The
        # same click is ignored so the popup does not reopen immediately.
        self._suppress_popup_until = perf_counter() + 0.20
        self._pressed = False
        self._apply_visual_state()

    def _select_from_popup(self, index):
        if index == self._selection:
            return
        self.SetSelection(index)
        _emit_command_event(self, wx.EVT_CHOICE)

    def _on_key_down(self, event):
        if not self.IsEnabled():
            event.Skip()
            return
        key = event.GetKeyCode()
        if key in (
            wx.WXK_SPACE,
            wx.WXK_RETURN,
            wx.WXK_NUMPAD_ENTER,
            wx.WXK_DOWN,
        ):
            self._toggle_popup()
            return
        if key == wx.WXK_ESCAPE and self._popup_open:
            self._dismiss_popup()
            return
        if key == wx.WXK_UP and self._choices:
            old = self._selection
            self.SetSelection(max(0, self._selection - 1))
            if self._selection != old:
                _emit_command_event(self, wx.EVT_CHOICE)
            return
        event.Skip()

    def _on_destroy(self, event):
        popup = self._popup
        self._popup = None
        self._popup_open = False
        if popup is not None:
            try:
                destroy_safely = getattr(popup, "destroy_safely", None)
                if destroy_safely is not None:
                    destroy_safely()
                else:
                    popup.Dismiss()
                    popup.Destroy()
            except Exception:
                pass
        event.Skip()


class ModernTextField(RoundedPanel):
    """Rounded wrapper around a native text editor for reliable keyboard input."""

    _FORWARDED_EVENTS = (wx.EVT_TEXT, wx.EVT_TEXT_ENTER, wx.EVT_KILL_FOCUS, wx.EVT_SET_FOCUS)

    def __init__(self, parent, value="", width=64):
        super().__init__(parent, background=DARK_MODE_UI_THEME["surface_alt"], border=DARK_MODE_UI_THEME["border"], radius=8)
        self.SetMinSize((_dip(self, width), _dip(self, 32)))
        sizer = wx.BoxSizer(wx.VERTICAL)
        self._text = wx.TextCtrl(
            self,
            value=str(value),
            style=wx.BORDER_NONE | wx.TE_CENTER | wx.TE_PROCESS_ENTER,
        )
        _mark_custom_ui_owned(self._text)
        self._text.SetBackgroundColour(DARK_MODE_UI_THEME["surface_alt"])
        self._text.SetForegroundColour(DARK_MODE_UI_THEME["text"])
        # Numeric values are intentionally larger than surrounding helper text
        # so they remain easy to read without increasing the field dimensions.
        try:
            font = self._text.GetFont()
            base_size = max(1.0, float(font.GetPointSize()))
            target_size = base_size * 1.25
            set_fractional_size = getattr(font, "SetFractionalPointSize", None)
            if callable(set_fractional_size):
                set_fractional_size(target_size)
            else:
                font.SetPointSize(max(1, int(round(target_size))))
            self._text.SetFont(font)
        except Exception:
            pass
        # Moves the number upward while preserving the total vertical padding
        # and the size of the native editor at each display scale.
        vertical_offset = _dip(self, 2)
        sizer.AddSpacer(_dip(self, 8) - vertical_offset)
        sizer.Add(
            self._text,
            1,
            wx.EXPAND | wx.LEFT | wx.RIGHT,
            _dip(self, 4),
        )
        # A small gap keeps the native text editor away from the rounded bottom border.
        # Otherwise, wx.CLIP_CHILDREN can let the editor cover the border.
        sizer.AddSpacer(_dip(self, 2) + vertical_offset)
        self.SetSizer(sizer)
        self._text.Bind(wx.EVT_SET_FOCUS, self._on_focus_change)
        self._text.Bind(wx.EVT_KILL_FOCUS, self._on_focus_change)
        self.Bind(wx.EVT_LEFT_UP, lambda _event: self._text.SetFocus())

    def Bind(self, event, handler, source=None, id=wx.ID_ANY, id2=wx.ID_ANY):
        """Connects typing and focus events to the text box inside the custom field."""
        if hasattr(self, "_text") and event in self._FORWARDED_EVENTS:
            return self._text.Bind(event, handler, source=source, id=id, id2=id2)
        return super().Bind(event, handler, source=source, id=id, id2=id2)

    def SetValue(self, value):
        """Sets the text and notifies the controls that respond to edits."""
        self._text.SetValue(str(value))

    def ChangeValue(self, value):
        """Sets the text without sending a change notification."""
        self._text.ChangeValue(str(value))

    def GetValue(self):
        """Returns the text currently in the field."""
        return self._text.GetValue()

    def Enable(self, enable=True):
        """Enables or disables the field and its text box together."""
        result = super().Enable(enable)
        self._text.Enable(enable)
        return result

    def _on_focus_change(self, event):
        self._border = DARK_MODE_UI_THEME["accent_hover"] if self._text.HasFocus() else DARK_MODE_UI_THEME["border"]
        self.Refresh(False)
        event.Skip()


def _apply_rounded_window_shape(window, radius=10):
    """Shapes the window to follow its rounded border so the area behind each corner stays visible."""
    try:
        size = window.GetClientSize()
        width = int(size.GetWidth())
        height = int(size.GetHeight())
    except Exception:
        try:
            width, height = map(int, window.GetClientSize())
        except Exception:
            return False

    if width <= 0 or height <= 0:
        return False

    try:
        radius_px = max(1, int(_dip(window, radius)))
    except Exception:
        radius_px = max(1, int(radius))
    radius_px = min(radius_px, width // 2, height // 2)

    try:
        if radius_px <= 1:
            region = wx.Region(0, 0, width, height)
        else:
            region = None
            for left, top, span, depth in _rounded_bands(width, height, radius_px):
                band = wx.Region(left, top, max(1, span), depth)
                if region is None:
                    region = band
                else:
                    region.Union(band)

        result = window.SetShape(region)
        return result is not False
    except Exception:
        return False


def _hint_position(anchor, size, *, at_pointer):
    """Keeps help beside the pointer or the console, moving it away from screen edges when needed."""
    width, height = size
    if at_pointer:
        origin = wx.GetMousePosition()
        gap = _dip(anchor, 16)
        below = _dip(anchor, 20)
        x = origin.x + gap
        y = origin.y + below
    else:
        origin = anchor.ClientToScreen((0, 0))
        box = anchor.GetClientSize()
        gap = _dip(anchor, 10)
        x = origin.x + box.width + gap
        y = origin.y + max(0, (box.height - height) // 2)

    area = _work_area(anchor, origin)
    if x + width > area.GetRight():
        x = origin.x - width - gap
    if at_pointer and y + height > area.GetBottom():
        y = origin.y - height - below
    return (max(area.x, min(x, area.GetRight() - width)),
            max(area.y, min(y, area.GetBottom() - height)))


class _PortableTooltipFrame(wx.Frame):
    """Draws the rounded help window used for controls and the log console."""

    def __init__(self, owner, name, text=None):
        style = wx.FRAME_NO_TASKBAR | wx.BORDER_NONE
        style |= getattr(wx, "FRAME_FLOAT_ON_PARENT", 0)
        style |= getattr(wx, "FRAME_SHAPED", 0)
        super().__init__(owner, title="", style=style)
        _mark_custom_ui_owned(self, f"{CUSTOM_UI_NAME_PREFIX}:{name}")
        self._shape_radius = 10
        try:
            self.SetBackgroundColour(TOOLTIP_BORDER_COLOUR)
            self.SetBackgroundStyle(wx.BG_STYLE_PAINT)
        except Exception:
            pass

        self._panel = RoundedPanel(
            self,
            background=DARK_MODE_UI_THEME["surface"],
            border=TOOLTIP_BORDER_COLOUR,
            radius=self._shape_radius,
            clear_background=TOOLTIP_BORDER_COLOUR,
        )
        # The console has one message. Other controls share a window whose text changes as the pointer moves.
        self._label = _make_text(self._panel, "" if text is None else text, point_size=8)
        if text is not None:
            self._label.Wrap(_dip(self._panel, CONSOLE_HINT_WIDTH))
        panel_sizer = wx.BoxSizer(wx.VERTICAL)
        panel_sizer.Add(self._label, 0, wx.ALL | wx.EXPAND, _dip(self._panel, 10))
        self._panel.SetSizer(panel_sizer)

        frame_sizer = wx.BoxSizer(wx.VERTICAL)
        frame_sizer.Add(self._panel, 1, wx.EXPAND)
        if text is None:
            self.SetSizer(frame_sizer)
        else:
            self.SetSizerAndFit(frame_sizer)
        self.Bind(wx.EVT_SIZE, self._on_shape_size)
        if text is not None:
            _apply_rounded_window_shape(self, self._shape_radius)

    def _on_shape_size(self, event):
        try:
            event.Skip()
        except Exception:
            pass
        try:
            wx.CallAfter(_apply_rounded_window_shape, self, self._shape_radius)
        except Exception:
            _apply_rounded_window_shape(self, self._shape_radius)

    def _show_hint(self, anchor, *, at_pointer):
        """Keeps the current field focused when the window system supports it."""
        try:
            _apply_rounded_window_shape(self, self._shape_radius)
            self.Move(_hint_position(anchor, self.GetSize(), at_pointer=at_pointer))
            show_without_activating = getattr(self, "ShowWithoutActivating", None)
            if callable(show_without_activating):
                show_without_activating()
            else:
                self.Show(True)
            # A dialog keeps keyboard focus while its help is visible.
            if not at_pointer or not isinstance(self.GetParent(), wx.Dialog):
                self.Raise()
            wx.CallAfter(_apply_rounded_window_shape, self, self._shape_radius)
        except Exception:
            pass

    def dismiss(self):
        try:
            self.Hide()
        except Exception:
            pass


class _PortableAnchoredConsoleHint(_PortableTooltipFrame):
    """Keeps the help text beside the log."""

    def __init__(self, owner, text):
        super().__init__(owner, "PortableConsoleHint", text)

    def show_for(self, anchor):
        self._show_hint(anchor, at_pointer=False)


class _PortableCursorControlHint(_PortableTooltipFrame):
    """Shows the current control's help beside the pointer."""

    def __init__(self, owner):
        super().__init__(owner, "PortableControlHint")

    def set_text(self, text):
        """Wraps the current message and fits the window to its new size."""
        try:
            self._label.SetLabel(str(text))
            self._label.Wrap(_dip(self._panel, CONTROL_HINT_WIDTH))
            self._panel.Layout()
            self.GetSizer().Fit(self)
            _apply_rounded_window_shape(self, self._shape_radius)
        except Exception:
            pass

    def show_at_pointer(self, anchor):
        self._show_hint(anchor, at_pointer=True)


if os.name == "nt":
    class _WinPoint(ctypes.Structure):
        _fields_ = [
            ("x", ctypes.c_long),
            ("y", ctypes.c_long),
        ]


    class _WinSize(ctypes.Structure):
        _fields_ = [
            ("cx", ctypes.c_long),
            ("cy", ctypes.c_long),
        ]


    class _WinBlendFunction(ctypes.Structure):
        _fields_ = [
            ("BlendOp", ctypes.c_ubyte),
            ("BlendFlags", ctypes.c_ubyte),
            ("SourceConstantAlpha", ctypes.c_ubyte),
            ("AlphaFormat", ctypes.c_ubyte),
        ]


    class _WinBitmapInfoHeader(ctypes.Structure):
        _fields_ = [
            ("biSize", ctypes.c_uint32),
            ("biWidth", ctypes.c_int32),
            ("biHeight", ctypes.c_int32),
            ("biPlanes", ctypes.c_uint16),
            ("biBitCount", ctypes.c_uint16),
            ("biCompression", ctypes.c_uint32),
            ("biSizeImage", ctypes.c_uint32),
            ("biXPelsPerMeter", ctypes.c_int32),
            ("biYPelsPerMeter", ctypes.c_int32),
            ("biClrUsed", ctypes.c_uint32),
            ("biClrImportant", ctypes.c_uint32),
        ]


    class _WinBitmapInfo(ctypes.Structure):
        _fields_ = [
            ("bmiHeader", _WinBitmapInfoHeader),
            ("bmiColors", ctypes.c_uint32 * 3),
        ]
else:
    _WinPoint = None
    _WinSize = None
    _WinBlendFunction = None
    _WinBitmapInfoHeader = None
    _WinBitmapInfo = None


def _wx_colour_tuple(colour, alpha=255):
    """Returns the red, green, blue and alpha (opacity) values of a wx color."""
    return (
        int(colour.Red()),
        int(colour.Green()),
        int(colour.Blue()),
        int(alpha),
    )


def _load_layered_tooltip_font(pixel_size):
    """Loads a normal Windows UI font for the layered tooltip bitmap."""
    if ImageFont is None:
        return None

    candidates = []
    windows_root = os.environ.get("WINDIR", "").strip()
    if windows_root:
        font_root = Path(windows_root) / "Fonts"
        candidates.extend(
            (
                font_root / "segoeui.ttf",
                font_root / "arial.ttf",
                font_root / "tahoma.ttf",
            )
        )

    for candidate in candidates:
        try:
            if candidate.is_file():
                return ImageFont.truetype(
                    str(candidate),
                    max(8, int(pixel_size)),
                )
        except Exception:
            continue

    try:
        return ImageFont.load_default()
    except Exception:
        return None


def _pil_text_width(draw, text, font):
    """Measures a line of text with Pillow."""
    try:
        return max(
            0,
            int(round(draw.textlength(str(text), font=font))),
        )
    except Exception:
        try:
            box = draw.textbbox((0, 0), str(text), font=font)
            return max(0, int(box[2] - box[0]))
        except Exception:
            return 0


def _wrap_pil_tooltip_text(draw, text, font, max_width):
    """Wraps the help text so each line fits the available width."""
    lines = []
    paragraphs = str(text).replace("\r\n", "\n").split("\n")

    for paragraph in paragraphs:
        words = paragraph.split()
        if not words:
            lines.append("")
            continue

        current = words[0]
        for word in words[1:]:
            candidate = f"{current} {word}"
            if _pil_text_width(draw, candidate, font) <= max_width:
                current = candidate
            else:
                lines.append(current)
                current = word
        lines.append(current)

    return lines or [""]


def _premultiplied_bgra_bytes(image):
    """Prepares the tooltip pixels for Windows.

    Windows expects the colors in blue, green, red order followed by opacity. Each color is
    multiplied by the opacity so partly transparent edges blend into the background.
    """
    rgba = image.convert("RGBA").tobytes()
    output = bytearray(len(rgba))

    for index in range(0, len(rgba), 4):
        red = rgba[index]
        green = rgba[index + 1]
        blue = rgba[index + 2]
        alpha = rgba[index + 3]
        output[index] = (blue * alpha + 127) // 255
        output[index + 1] = (green * alpha + 127) // 255
        output[index + 2] = (red * alpha + 127) // 255
        output[index + 3] = alpha

    return bytes(output)


class _WindowsLayeredTooltipFrame(wx.Frame):
    """Draws a Windows tooltip with smoothly rounded, transparent edges.

    UpdateLayeredWindow displays the entire 32-bit bitmap with each pixel's opacity, so the
    edges blend with the actual Amulet window rather than a temporary background.
    """

    _SUPERSAMPLE = 4

    def __init__(self, owner, max_text_width):
        style = wx.FRAME_NO_TASKBAR | wx.BORDER_NONE
        style |= getattr(wx, "FRAME_FLOAT_ON_PARENT", 0)
        super().__init__(owner, title="", size=(1, 1), style=style)
        _mark_custom_ui_owned(
            self,
            f"{CUSTOM_UI_NAME_PREFIX}:LayeredHint",
        )
        self._owner = owner
        self._max_text_width = max(80, int(max_text_width))
        self._text = ""
        self._rendered_image = None
        self._rendered_size = (1, 1)
        self._layered_ready = self._configure_layered_window()
        self._fallback = None
        try:
            self.Hide()
        except Exception:
            pass

    def _configure_layered_window(self):
        """Enables the Windows layered-window styles so the tooltip stays transparent, does not
        take focus and lets clicks pass through it.
        """
        if os.name != "nt":
            return False
        try:
            handle = int(self.GetHandle())
            if not handle:
                return False

            user32 = ctypes.windll.user32
            get_window_long, set_window_long = _window_style_functions(user32)

            GWL_STYLE = -16
            GWL_EXSTYLE = -20

            WS_BORDER = 0x00800000
            WS_DLGFRAME = 0x00400000
            WS_THICKFRAME = 0x00040000
            WS_CAPTION = 0x00C00000

            WS_EX_TRANSPARENT = 0x00000020
            WS_EX_TOOLWINDOW = 0x00000080
            WS_EX_WINDOWEDGE = 0x00000100
            WS_EX_CLIENTEDGE = 0x00000200
            WS_EX_LAYERED = 0x00080000
            WS_EX_NOACTIVATE = 0x08000000

            hwnd = ctypes.c_void_p(handle)
            style = int(get_window_long(hwnd, GWL_STYLE))
            style &= ~(WS_BORDER | WS_DLGFRAME | WS_THICKFRAME | WS_CAPTION)
            set_window_long(hwnd, GWL_STYLE, ctypes.c_ssize_t(style))

            ex_style = int(get_window_long(hwnd, GWL_EXSTYLE))
            ex_style &= ~(WS_EX_WINDOWEDGE | WS_EX_CLIENTEDGE)
            ex_style |= WS_EX_LAYERED | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE | WS_EX_TRANSPARENT
            set_window_long(hwnd, GWL_EXSTYLE, ctypes.c_ssize_t(ex_style))
            _refresh_window_frame(user32, hwnd)
            return True
        except Exception:
            return False

    def _render_text(self, text):
        """Draws the tooltip at a larger size and then shrinks it for smooth transparent edges."""
        if (
            Image is None
            or ImageDraw is None
            or ImageFont is None
        ):
            self._rendered_image = None
            self._rendered_size = (1, 1)
            return False

        try:
            scale = self._SUPERSAMPLE
            padding = max(6, _dip(self, 10))
            radius = max(5, _dip(self, 10))
            border_width = max(
                1,
                _dip(self, TOOLTIP_BORDER_WIDTH),
            )
            font_size = max(9, _dip(self, 11))
            max_text_width = max(
                80,
                _dip(self, self._max_text_width),
            )

            font = _load_layered_tooltip_font(font_size * scale)
            if font is None:
                return False

            measure_image = Image.new(
                "RGBA",
                (max_text_width * scale, 64 * scale),
                (0, 0, 0, 0),
            )
            measure_draw = ImageDraw.Draw(measure_image)
            lines = _wrap_pil_tooltip_text(
                measure_draw,
                text,
                font,
                max_text_width * scale,
            )

            try:
                sample_box = measure_draw.textbbox(
                    (0, 0),
                    "Ag",
                    font=font,
                )
                line_height = max(
                    1,
                    int(sample_box[3] - sample_box[1]),
                )
                baseline_offset = int(sample_box[1])
            except Exception:
                line_height = max(1, font_size * scale)
                baseline_offset = 0

            line_gap = max(1, _dip(self, 2)) * scale
            measured_widths = [
                _pil_text_width(
                    measure_draw,
                    line,
                    font,
                )
                for line in lines
            ]
            text_width = max(measured_widths or [1])
            text_height = (
                line_height * len(lines)
                + line_gap * max(0, len(lines) - 1)
            )

            final_width = max(
                2,
                int(round(text_width / scale))
                + padding * 2,
            )
            final_height = max(
                2,
                int(round(text_height / scale))
                + padding * 2,
            )

            render_width = final_width * scale
            render_height = final_height * scale
            image = Image.new(
                "RGBA",
                (render_width, render_height),
                (0, 0, 0, 0),
            )
            draw = ImageDraw.Draw(image)

            border_rgba = _wx_colour_tuple(
                TOOLTIP_BORDER_COLOUR,
            )
            surface_rgba = _wx_colour_tuple(
                DARK_MODE_UI_THEME["surface"],
            )
            text_rgba = _wx_colour_tuple(
                DARK_MODE_UI_THEME["text"],
            )

            outer_radius = radius * scale
            draw.rounded_rectangle(
                (
                    0,
                    0,
                    render_width - 1,
                    render_height - 1,
                ),
                radius=outer_radius,
                fill=border_rgba,
            )

            inset = border_width * scale
            draw.rounded_rectangle(
                (
                    inset,
                    inset,
                    render_width - 1 - inset,
                    render_height - 1 - inset,
                ),
                radius=max(1, outer_radius - inset),
                fill=surface_rgba,
            )

            text_x = padding * scale
            text_y = padding * scale
            for line in lines:
                draw.text(
                    (
                        text_x,
                        text_y - baseline_offset,
                    ),
                    line,
                    font=font,
                    fill=text_rgba,
                )
                text_y += line_height + line_gap

            try:
                resampling = Image.Resampling.LANCZOS
            except Exception:
                resampling = Image.LANCZOS
            image = image.resize(
                (final_width, final_height),
                resampling,
            )

            self._rendered_image = image
            self._rendered_size = (
                final_width,
                final_height,
            )
            try:
                self.SetSize(self._rendered_size)
            except Exception:
                pass
            return True
        except Exception:
            self._rendered_image = None
            self._rendered_size = (1, 1)
            return False

    def _update_layered_window(self, x, y):
        """Sends the current bitmap to Windows with its per-pixel opacity."""
        if (
            not self._layered_ready
            or self._rendered_image is None
            or os.name != "nt"
        ):
            return False

        screen_dc = None
        memory_dc = None
        bitmap = None
        old_bitmap = None

        try:
            width, height = self._rendered_size
            if width <= 0 or height <= 0:
                return False

            handle = int(self.GetHandle())
            if not handle:
                return False

            user32 = ctypes.windll.user32
            gdi32 = ctypes.windll.gdi32

            user32.GetDC.restype = ctypes.c_void_p
            gdi32.CreateCompatibleDC.restype = ctypes.c_void_p
            gdi32.CreateDIBSection.restype = ctypes.c_void_p
            gdi32.SelectObject.restype = ctypes.c_void_p

            screen_dc = user32.GetDC(None)
            if not screen_dc:
                return False

            memory_dc = gdi32.CreateCompatibleDC(
                ctypes.c_void_p(screen_dc)
            )
            if not memory_dc:
                return False

            bitmap_info = _WinBitmapInfo()
            bitmap_info.bmiHeader.biSize = ctypes.sizeof(
                _WinBitmapInfoHeader
            )
            bitmap_info.bmiHeader.biWidth = int(width)
            bitmap_info.bmiHeader.biHeight = -int(height)
            bitmap_info.bmiHeader.biPlanes = 1
            bitmap_info.bmiHeader.biBitCount = 32
            bitmap_info.bmiHeader.biCompression = 0
            bitmap_info.bmiHeader.biSizeImage = (
                int(width) * int(height) * 4
            )

            pixel_pointer = ctypes.c_void_p()
            bitmap = gdi32.CreateDIBSection(
                ctypes.c_void_p(screen_dc),
                ctypes.byref(bitmap_info),
                0,
                ctypes.byref(pixel_pointer),
                None,
                0,
            )
            if not bitmap or not pixel_pointer.value:
                return False

            pixels = _premultiplied_bgra_bytes(
                self._rendered_image
            )
            ctypes.memmove(
                pixel_pointer,
                pixels,
                len(pixels),
            )

            old_bitmap = gdi32.SelectObject(
                ctypes.c_void_p(memory_dc),
                ctypes.c_void_p(bitmap),
            )

            destination = _WinPoint(int(x), int(y))
            source = _WinPoint(0, 0)
            size = _WinSize(int(width), int(height))
            blend = _WinBlendFunction(
                0,
                0,
                255,
                1,
            )

            user32.UpdateLayeredWindow.argtypes = [
                ctypes.c_void_p,
                ctypes.c_void_p,
                ctypes.POINTER(_WinPoint),
                ctypes.POINTER(_WinSize),
                ctypes.c_void_p,
                ctypes.POINTER(_WinPoint),
                ctypes.c_uint32,
                ctypes.POINTER(_WinBlendFunction),
                ctypes.c_uint32,
            ]
            user32.UpdateLayeredWindow.restype = ctypes.c_int

            updated = user32.UpdateLayeredWindow(
                ctypes.c_void_p(handle),
                ctypes.c_void_p(screen_dc),
                ctypes.byref(destination),
                ctypes.byref(size),
                ctypes.c_void_p(memory_dc),
                ctypes.byref(source),
                0,
                ctypes.byref(blend),
                0x00000002,
            )
            if not updated:
                return False

            user32.ShowWindow(
                ctypes.c_void_p(handle),
                4,
            )
            user32.SetWindowPos(
                ctypes.c_void_p(handle),
                None,
                int(x),
                int(y),
                int(width),
                int(height),
                0x0010 | 0x0040,
            )
            return True
        except Exception:
            return False
        finally:
            try:
                if old_bitmap and memory_dc:
                    ctypes.windll.gdi32.SelectObject(
                        ctypes.c_void_p(memory_dc),
                        ctypes.c_void_p(old_bitmap),
                    )
            except Exception:
                pass
            try:
                if bitmap:
                    ctypes.windll.gdi32.DeleteObject(
                        ctypes.c_void_p(bitmap)
                    )
            except Exception:
                pass
            try:
                if memory_dc:
                    ctypes.windll.gdi32.DeleteDC(
                        ctypes.c_void_p(memory_dc)
                    )
            except Exception:
                pass
            try:
                if screen_dc:
                    ctypes.windll.user32.ReleaseDC(
                        None,
                        ctypes.c_void_p(screen_dc),
                    )
            except Exception:
                pass

    def _hide_layered_window(self):
        try:
            handle = int(self.GetHandle())
            if handle and os.name == "nt":
                ctypes.windll.user32.ShowWindow(
                    ctypes.c_void_p(handle),
                    0,
                )
                return
        except Exception:
            pass
        try:
            self.Hide()
        except Exception:
            pass

    def dismiss(self):
        self._hide_layered_window()
        fallback = self._fallback
        if fallback is not None:
            try:
                fallback.dismiss()
            except Exception:
                pass

    def _show_layered_hint(self, anchor, *, at_pointer):
        """Hides the backup window once Windows can display the rounded help bubble directly."""
        try:
            position = _hint_position(anchor, self._rendered_size, at_pointer=at_pointer)
            if self._update_layered_window(*position):
                if self._fallback is not None:
                    self._fallback.dismiss()
                return True
        except Exception:
            pass
        return False


class _WindowsLayeredAnchoredConsoleHint(_WindowsLayeredTooltipFrame):
    """Shows the help text beside the log."""

    def __init__(self, owner, text):
        super().__init__(owner, max_text_width=CONSOLE_HINT_WIDTH)
        self._text = str(text)
        self._render_text(self._text)

    def show_for(self, anchor):
        if self._show_layered_hint(anchor, at_pointer=False):
            return
        if self._fallback is None:
            self._fallback = _PortableAnchoredConsoleHint(self._owner, self._text)
        self._fallback.show_for(anchor)


class _WindowsLayeredCursorControlHint(_WindowsLayeredTooltipFrame):
    """Shows help beside the pointer, using the same message in either window."""

    def __init__(self, owner):
        super().__init__(owner, max_text_width=CONTROL_HINT_WIDTH)

    def set_text(self, text):
        self._text = str(text)
        self._render_text(self._text)
        if self._fallback is not None:
            self._fallback.set_text(self._text)

    def show_at_pointer(self, anchor):
        if self._show_layered_hint(anchor, at_pointer=True):
            return
        if self._fallback is None:
            self._fallback = _PortableCursorControlHint(self._owner)
            self._fallback.set_text(self._text)
        self._fallback.show_at_pointer(anchor)


if (
    os.name == "nt"
    and Image is not None
    and ImageDraw is not None
    and ImageFont is not None
):
    AnchoredConsoleHint = _WindowsLayeredAnchoredConsoleHint
    CursorControlHint = _WindowsLayeredCursorControlHint
else:
    AnchoredConsoleHint = _PortableAnchoredConsoleHint
    CursorControlHint = _PortableCursorControlHint

class DarkMessageDialog(wx.Dialog):
    """Shows alerts and confirmations in Dark Mode UI's colors."""

    def __init__(self, parent, message, caption, style=wx.OK | wx.CENTRE):
        dialog_style = wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER
        super().__init__(parent, title=str(caption), style=dialog_style)
        _mark_custom_ui_owned(
            self,
            f"{CUSTOM_UI_NAME_PREFIX}:DarkModeUIDialog",
        )
        self._message_style = int(style)
        self.SetBackgroundColour(DARK_MODE_UI_THEME["window"])
        _style_title_bar(self, DARK_MODE_UI_THEME["window"], DARK_MODE_UI_THEME["text"])
        self.SetMinSize((_dip(self, 390), _dip(self, 190)))

        root = wx.Panel(self, style=wx.BORDER_NONE | wx.CLIP_CHILDREN)
        _mark_custom_ui_owned(root)
        root.SetBackgroundColour(DARK_MODE_UI_THEME["window"])
        outer = wx.BoxSizer(wx.VERTICAL)

        title = _make_text(root, str(caption), point_size=13, bold=True)
        outer.Add(title, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, _dip(root, 18))

        message_text = _make_text(root, str(message), muted=False)
        message_text.Wrap(_dip(root, 470))
        outer.Add(
            message_text,
            1,
            wx.EXPAND | wx.ALL,
            _dip(root, 18),
        )

        button_row = wx.BoxSizer(wx.HORIZONTAL)
        button_row.AddStretchSpacer(1)

        buttons = []
        if style & wx.YES_NO:
            buttons = [
                ("Yes", wx.ID_YES, not bool(style & wx.NO_DEFAULT)),
                ("No", wx.ID_NO, bool(style & wx.NO_DEFAULT)),
            ]
        elif style & wx.OK and style & wx.CANCEL:
            buttons = [
                ("OK", wx.ID_OK, True),
                ("Cancel", wx.ID_CANCEL, False),
            ]
        elif style & wx.CANCEL and not style & wx.OK:
            buttons = [("Cancel", wx.ID_CANCEL, True)]
        else:
            buttons = [("OK", wx.ID_OK, True)]

        default_button = None
        for label, result_id, is_default in buttons:
            button = ModernButton(
                root,
                label,
                primary=is_default,
                compact=True,
            )
            button.SetMinSize((_dip(root, 92), _dip(root, 36)))
            button.Bind(
                wx.EVT_BUTTON,
                lambda _event, modal_id=result_id: self.EndModal(modal_id),
            )
            button_row.Add(button, 0, wx.LEFT, _dip(root, 8))
            if is_default:
                default_button = button

        outer.Add(
            button_row,
            0,
            wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM,
            _dip(root, 18),
        )
        root.SetSizer(outer)

        dialog_sizer = wx.BoxSizer(wx.VERTICAL)
        dialog_sizer.Add(root, 1, wx.EXPAND)
        self.SetSizer(dialog_sizer)
        self.Fit()
        size = self.GetSize()
        self.SetSize((max(size.width, _dip(self, 420)), max(size.height, _dip(self, 210))))
        self.CenterOnParent()

        if default_button is not None:
            try:
                default_button.SetFocus()
            except Exception:
                pass

        self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)

    def _on_char_hook(self, event):
        """Escape dismisses a notice or declines a request for confirmation."""
        if event.GetKeyCode() == wx.WXK_ESCAPE:
            if self._message_style & wx.YES_NO:
                self.EndModal(wx.ID_NO)
            elif self._message_style & wx.CANCEL:
                self.EndModal(wx.ID_CANCEL)
            else:
                self.EndModal(wx.ID_OK)
            return
        event.Skip()


def _file_actions():
    """Groups related file actions and gives each one a name that stays the same if it moves."""
    return (
        (
            ("save", "Save current settings now",
             "Saves the settings shown in the plugin right away."),
        ),
        (
            ("settings", "Open settings folder",
             "Opens the folder containing Dark Mode UI.config."),
            ("plugin", "Open plugin folder",
             "Opens the folder containing the Dark Mode UI plugin you are using."),
        ),
        (
            ("import", "Import settings...",
             "Replaces your saved settings with a backup you choose and applies the settings the "
             "plugin recognizes."),
            ("export", "Export settings...",
             "Saves a backup of your current settings in a file you choose. The plugin keeps "
             "using its usual settings file."),
        ),
        (
            ("repair", "Repair settings file",
             "Tries to correct formatting errors that prevent the settings file from opening. "
             "Keeps the settings it can recover."),
            ("reset", "Reset settings to defaults",
             "Restores the default settings and saves them."),
        ),
        (
            ("delete", "Delete settings file",
             "Deletes Dark Mode UI.config and restores the default settings. Your worlds and the "
             "plugin stay in place."),
        ),
    )


class _ControlHelp:
    """Shares tooltip timing, appearance and dismissal across the plugin and its dialogs."""

    CONTROL_TOOLTIP_DELAY_MS = 550

    def _init_control_help(self):
        self._control_help_window = None
        self._control_help_call = None
        self._control_help_anchor_ref = None
        self._control_help_text = ""

    def _tooltip_targets(self, control):
        """Returns one control and its current child windows without duplicates."""
        result = []
        stack = [control]
        seen = set()
        while stack:
            current = stack.pop()
            if current is None or id(current) in seen:
                continue
            seen.add(id(current))
            result.append(current)
            try:
                stack.extend(list(current.GetChildren()))
            except Exception:
                pass
        return result

    def _set_control_tooltip(self, control, text) -> None:
        """Shows help when the pointer rests on a control or one of its parts."""
        if control is None or not text:
            return
        anchor_ref = weakref.ref(control)
        tooltip_text = str(text)

        # Moving between parts of the same control keeps the same help text.
        def on_enter(event):
            self._on_control_help_enter(event, anchor_ref, tooltip_text)

        def on_leave(event):
            self._on_control_help_leave(event, anchor_ref)

        on_interaction = self._hide_control_help_event
        for target in self._tooltip_targets(control):
            try:
                target.SetToolTip(None)
            except Exception:
                pass
            try:
                target.Bind(wx.EVT_ENTER_WINDOW, on_enter)
                target.Bind(wx.EVT_LEAVE_WINDOW, on_leave)
                target.Bind(wx.EVT_LEFT_DOWN, on_interaction)
                target.Bind(wx.EVT_RIGHT_DOWN, on_interaction)
                target.Bind(wx.EVT_MIDDLE_DOWN, on_interaction)
                target.Bind(wx.EVT_SET_FOCUS, on_interaction)
            except Exception:
                pass

    def _help_blocked(self):
        """Checks whether the plugin is running an operation, closing or temporarily hiding help."""
        return (
            getattr(self, "_tooltips_suspended", False)
            or getattr(self, "_operation_running", False)
            or getattr(self, "_destroying", False)
        )

    def _control_help_anchor(self):
        """Returns the control whose help is pending or visible, if the control still exists."""
        try:
            return self._control_help_anchor_ref() if self._control_help_anchor_ref is not None else None
        except Exception:
            return None

    def _cancel_control_help(self) -> None:
        """Cancels a tooltip that has been scheduled but has not appeared yet."""
        pending = self._control_help_call
        self._control_help_call = None
        if pending is not None:
            try:
                pending.Stop()
            except Exception:
                pass

    def _hide_control_help_event(self, event) -> None:
        self._hide_control_help()
        try:
            event.Skip()
        except Exception:
            pass

    def _hide_control_help(self, clear_anchor=True):
        """Hides the current tooltip and cancels any delayed tooltip updates."""
        self._cancel_control_help()
        window = self._control_help_window
        if window is not None:
            try:
                window.dismiss()
            except Exception:
                pass
        if clear_anchor:
            self._control_help_anchor_ref = None
            self._control_help_text = ""

    def _on_control_help_enter(self, event, anchor_ref, text):
        """Schedules one reliable tooltip for a control and its child windows."""
        try:
            event.Skip()
        except Exception:
            pass

        if self._help_blocked():
            self._hide_control_help()
            return

        try:
            anchor = anchor_ref()
        except Exception:
            anchor = None
        if anchor is None:
            return

        current_anchor = self._control_help_anchor()

        same_tip = (
            current_anchor is anchor
            and self._control_help_text == str(text)
        )
        if same_tip:
            try:
                if self._control_help_call is not None or (
                    self._control_help_window is not None
                    and self._control_help_window.IsShown()
                ):
                    return
            except Exception:
                pass

        self._hide_control_help()
        self._control_help_anchor_ref = anchor_ref
        self._control_help_text = str(text)
        try:
            self._control_help_call = wx.CallLater(
                self.CONTROL_TOOLTIP_DELAY_MS,
                self._show_control_help,
            )
        except Exception:
            self._control_help_call = None

    def _on_control_help_leave(self, event, anchor_ref):
        """Hides the tooltip only after the pointer leaves the control and all its children."""
        try:
            event.Skip()
        except Exception:
            pass

        # Moving the pointer between parts of a custom control can trigger both leave and
        # enter events. The tooltip checks the pointer after wx updates it so moving within
        # the control does not cancel the help bubble.
        try:
            wx.CallAfter(
                self._hide_control_help_if_pointer_left,
                anchor_ref,
            )
        except Exception:
            self._hide_control_help_if_pointer_left(anchor_ref)

    def _hide_control_help_if_pointer_left(self, anchor_ref):
        """Hides the tooltip when the pointer is no longer over the control that opened it."""
        current_anchor = self._control_help_anchor()
        try:
            leaving_anchor = anchor_ref()
        except Exception:
            leaving_anchor = None

        if current_anchor is not leaving_anchor:
            return

        try:
            if (
                leaving_anchor is not None
                and leaving_anchor.IsShownOnScreen()
                and leaving_anchor.GetScreenRect().Contains(
                    wx.GetMousePosition()
                )
            ):
                return
        except Exception:
            pass

        self._hide_control_help()

    def _show_control_help(self):
        """Shows the delayed tooltip only if the pointer is still over the control or one of its parts."""
        self._control_help_call = None
        if self._help_blocked():
            self._hide_control_help()
            return

        anchor = self._control_help_anchor()
        if anchor is None or not self._control_help_text:
            return

        try:
            if not anchor.IsShownOnScreen():
                return
            if not anchor.GetScreenRect().Contains(wx.GetMousePosition()):
                return
            if wx.GetMouseState().LeftIsDown():
                # If a click overlaps the delayed tooltip update, the tooltip briefly tries
                # again while the pointer remains over the same control.
                self._control_help_call = wx.CallLater(
                    120,
                    self._show_control_help,
                )
                return
        except Exception:
            return

        if self._control_help_window is None:
            try:
                owner = getattr(self, "_plugin_window", None)
                if owner is None:
                    owner = self.GetTopLevelParent()
                self._control_help_window = CursorControlHint(owner)
            except Exception:
                self._control_help_window = None
                return

        try:
            self._control_help_window.set_text(self._control_help_text)
            self._control_help_window.show_at_pointer(anchor)
        except Exception:
            pass


class DarkActionPickerDialog(wx.Dialog, _ControlHelp):
    """Lists the available actions in Manage Plugin Files."""

    def __init__(
        self,
        parent,
        actions,
        initial_size=None,
        on_size_changed=None,
    ):
        super().__init__(
            parent,
            title="Manage Plugin Files - Dark Mode UI",
            style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
        )
        _mark_custom_ui_owned(
            self,
            f"{CUSTOM_UI_NAME_PREFIX}:DarkModeUISettingsDialog",
        )
        self._selection = None
        self._on_size_changed = on_size_changed
        self.SetBackgroundColour(DARK_MODE_UI_THEME["window"])
        _style_title_bar(self, DARK_MODE_UI_THEME["window"], DARK_MODE_UI_THEME["text"])

        root = wx.Panel(self, style=wx.BORDER_NONE | wx.CLIP_CHILDREN)
        _mark_custom_ui_owned(root)
        root.SetBackgroundColour(DARK_MODE_UI_THEME["window"])
        outer = wx.BoxSizer(wx.VERTICAL)

        title = _make_text(root, "MANAGE PLUGIN FILES", point_size=14, bold=True)
        outer.Add(title, 0, wx.LEFT | wx.RIGHT | wx.TOP, _dip(root, 12))
        guide = _make_text(root, "Hover over an action for details.", muted=True)
        outer.AddSpacer(_dip(root, 4))
        outer.Add(guide, 0, wx.LEFT | wx.RIGHT, _dip(root, 12))

        list_card = RoundedPanel(
            root,
            background=DARK_MODE_UI_THEME["surface"],
            border=DARK_MODE_UI_THEME["border_soft"],
            radius=10,
        )
        self._scroll = ModernScrollViewport(list_card, background=DARK_MODE_UI_THEME["surface"])
        content = self._scroll.GetContentWindow()
        layout = wx.BoxSizer(wx.VERTICAL)
        self._rows = []
        self._choices = {}
        self._init_control_help()
        gap = _dip(content, 6)
        for group in actions:
            buttons = []
            for key, label, help_text in group:
                button = ModernChoiceOption(content, label)
                button.SetName(label)
                width, height = button.GetTextExtent(label)
                button.SetMinSize((width + _dip(button, 26), max(_dip(button, 34), height + _dip(button, 10))))
                button.Bind(wx.EVT_BUTTON, self._select)
                button.Bind(wx.EVT_LEFT_DCLICK, self._accept)
                self._set_control_tooltip(button, help_text)
                button.Bind(wx.EVT_SET_FOCUS, self._focus)
                button.Bind(wx.EVT_KILL_FOCUS, self._dismiss)
                self._choices[button] = key
                buttons.append(button)

            row = wx.BoxSizer(wx.HORIZONTAL)
            for index, button in enumerate(buttons):
                if index:
                    row.AddSpacer(gap)
                row.Add(button, 1, wx.EXPAND)
            if self._rows:
                layout.AddSpacer(gap)
            layout.Add(row, 0, wx.EXPAND)
            self._rows.append(buttons)

        self._scroll.SetContentSizer(layout)
        self._scrollbar = ModernScrollBar(list_card, self._scroll, self._dismiss)
        body = wx.BoxSizer(wx.HORIZONTAL)
        body.Add(self._scroll, 1, wx.EXPAND | wx.ALL, gap)
        body.Add(self._scrollbar, 0, wx.EXPAND | wx.TOP | wx.BOTTOM | wx.RIGHT, gap)
        list_card.SetSizer(body)
        outer.Add(list_card, 1, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, _dip(root, 10))

        footer = wx.BoxSizer(wx.HORIZONTAL)
        footer.AddStretchSpacer(1)
        self._open_button = ModernButton(root, "Continue", primary=True, compact=True)
        self._open_button.Enable(False)
        self._open_button.Bind(wx.EVT_BUTTON, self._accept)
        close_button = ModernButton(root, "Close", compact=True)
        close_button.Bind(wx.EVT_BUTTON, lambda event: self.EndModal(wx.ID_CANCEL))
        self._set_control_tooltip(self._open_button, "Runs the selected action.")
        self._set_control_tooltip(close_button, "Closes this window without running an action.")
        for button in (self._open_button, close_button):
            width, height = button.GetTextExtent(button.GetLabel())
            button.SetMinSize((
                max(_dip(root, 96), width + _dip(root, 26)),
                max(_dip(root, 34), height + _dip(root, 10)),
            ))
            footer.Add(button, 0, wx.LEFT, _dip(root, 8))
        outer.Add(footer, 0, wx.EXPAND | wx.ALL, _dip(root, 10))
        root.SetSizer(outer)
        dialog_sizer = wx.BoxSizer(wx.VERTICAL)
        dialog_sizer.Add(root, 1, wx.EXPAND)
        self.SetSizer(dialog_sizer)

        # Measuring the rows keeps both columns wide enough for their labels, even when
        # the scrollbar appears. The header and bottom buttons stay outside the scrolling list.
        tallest = max(button.GetMinSize().height for button in self._choices)
        list_card.SetMinSize((
            layout.CalcMin().width + 3 * gap + _dip(root, UI_SCROLLBAR_WIDTH),
            3 * tallest + 4 * gap,
        ))
        minimum = self.ClientToWindowSize(outer.CalcMin())
        self.SetMinSize(minimum)
        if not (
            isinstance(initial_size, (list, tuple))
            and len(initial_size) == 2
            and all(type(value) is int and value > 0 for value in initial_size)
        ):
            initial_size = MANAGE_DIALOG_DEFAULT_SIZE
        width, height = initial_size
        index = wx.Display.GetFromWindow(parent)
        if index != wx.NOT_FOUND:
            area = wx.Display(index).GetClientArea()
            width, height = min(width, area.width), min(height, area.height)
        self.SetSize((max(minimum.width, width), max(minimum.height, height)))
        self.CenterOnParent()
        self.Bind(wx.EVT_CHAR_HOOK, self._on_char_hook)
        self.Bind(wx.EVT_SIZE, self._on_size)
        self.Bind(wx.EVT_SHOW, self._on_show)
        self.Bind(wx.EVT_MOVE, self._dismiss)
        list_card.Bind(wx.EVT_SIZE, self._fit_list)

    def _on_show(self, event):
        if event.IsShown():
            self.Layout()
            self._fit_list()
            self._rows[0][0].SetFocus()
        else:
            self._dismiss()
        event.Skip()

    def _fit_list(self, event=None):
        """Shows the scrollbar only when the full set of rows needs more height."""
        if event is not None:
            event.Skip()
        card = self._scroll.GetParent()
        height = card.GetClientSize().height - 2 * _dip(card, 6)
        layout = self._scroll.GetContentWindow().GetSizer()
        self._scrollbar.Show(layout.CalcMin().height > height)
        card.Layout()
        self._scrollbar.sync()
        focused = wx.Window.FindFocus()
        if focused in self._choices:
            self._scroll.ScrollChildIntoView(focused)

    def _on_size(self, event):
        self._dismiss()
        if self._on_size_changed is not None:
            self._on_size_changed(self)
        event.Skip()

    def _dismiss(self, event=None):
        self._hide_control_help()
        if event is not None:
            event.Skip()

    def _focus(self, event):
        self._scroll.ScrollChildIntoView(event.GetEventObject())
        self._scrollbar.Refresh(False)
        event.Skip()

    def GetSelection(self):
        """Returns the action name so rearranging the buttons cannot change what they do."""
        return self._selection

    def _select(self, event):
        button = event.GetEventObject()
        self._selection = self._choices[button]
        for other in self._choices:
            other.SetSelected(other is button)
        self._open_button.Enable(True)

    def _accept(self, event):
        button = event.GetEventObject()
        if button in self._choices:
            self._selection = self._choices[button]
        if self._selection is not None:
            self.EndModal(wx.ID_OK)

    def _on_char_hook(self, event):
        """Enter runs the focused action, even if a different action was selected earlier."""
        key = event.GetKeyCode()
        self._dismiss()
        if key == wx.WXK_ESCAPE:
            self.EndModal(wx.ID_CANCEL)
            return
        button = wx.Window.FindFocus()
        if button in self._choices:
            if key in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
                self._selection = self._choices[button]
                self.EndModal(wx.ID_OK)
                return
            if key in (wx.WXK_LEFT, wx.WXK_RIGHT, wx.WXK_UP, wx.WXK_DOWN):
                row = next(i for i, line in enumerate(self._rows) if button in line)
                column = self._rows[row].index(button)
                if key in (wx.WXK_LEFT, wx.WXK_RIGHT):
                    column += 1 if key == wx.WXK_RIGHT else -1
                else:
                    row += 1 if key == wx.WXK_DOWN else -1
                if 0 <= row < len(self._rows):
                    line = self._rows[row]
                    line[max(0, min(column, len(line) - 1))].SetFocus()
                return
        event.Skip()


# -----------------------------------------------------------------------------
# Floating window and compact Amulet host
# -----------------------------------------------------------------------------
class DarkModeUIWindow(wx.Frame):
    """Single modeless Dark Mode UI window owned by the Amulet operation host."""

    def __init__(self, parent, host):
        style = wx.DEFAULT_FRAME_STYLE
        style |= getattr(wx, "FRAME_FLOAT_ON_PARENT", 0)
        super().__init__(
            parent,
            title="Dark Mode UI",
            size=FLOATING_DEFAULT_SIZE,
            style=style,
        )
        _mark_custom_ui_owned(
            self,
            f"{CUSTOM_UI_NAME_PREFIX}:DarkModeUIWindow",
        )
        self._host_ref = weakref.ref(host)
        self._allow_destroy = False
        self.SetBackgroundColour(DARK_MODE_UI_THEME["window"])
        _style_title_bar(self, DARK_MODE_UI_THEME["window"], DARK_MODE_UI_THEME["text"])
        self.SetMinSize(
            (
                _dip(self, FLOATING_MIN_SIZE[0]),
                _dip(self, FLOATING_MIN_SIZE[1]),
            )
        )
        self.Bind(wx.EVT_CLOSE, self._on_close)
        self.Bind(wx.EVT_SHOW, self._on_show)

    def destroy_for_host(self):
        """Allows and performs final destruction when the operation host closes."""
        self._allow_destroy = True
        try:
            self.Destroy()
        except Exception:
            pass

    def _on_close(self, event):
        """Saves the window settings and hides the plugin until Amulet closes the operation."""
        if self._allow_destroy:
            event.Skip()
            return
        try:
            event.Veto()
        except Exception:
            pass
        host = self._host_ref()
        if host is not None:
            host._remember_window_size()
            host._save_current_config()
            host._hide_control_help()
            host._hide_console_help()
        self.Hide()
        if host is not None:
            host._update_launcher_status()

    def _on_show(self, event):
        """Updates the launcher to match whether the floating window is visible."""
        host = self._host_ref()
        if host is not None:
            host._update_launcher_status()
        event.Skip()


class PluginClassName(wx.Panel, _ControlHelp, DefaultOperationUI):
    """Persistent Amulet dark-mode controller with a self-themed floating UI."""

    CONSOLE_SEMANTIC_NAME = f"{PLUGIN_CONSOLE_NAME_PREFIX}:DarkModeUI"
    CONSOLE_TOOLTIP_DELAY_MS = 650

    def __init__(self, parent: wx.Window, canvas, world, options_path: str):
        wx.Panel.__init__(self, parent)
        DefaultOperationUI.__init__(self, parent, canvas, world, options_path)

        self._report_lines: List[str] = []
        self._loaded_config = _load_config()
        self._plugin_window = None
        self._window_has_been_shown = False
        self._destroying = False
        self._console_visible = bool(
            self._loaded_config.get("console_visible", True)
        )
        self._normal_window_size = self._validated_window_size(
            self._loaded_config.get("window_size", FLOATING_DEFAULT_SIZE)
        )
        self._manage_dialog_size = self._validated_manage_dialog_size(
            self._loaded_config.get(
                "manage_window_size",
                MANAGE_DIALOG_DEFAULT_SIZE,
            )
        )
        known_config_keys = set(_default_config())
        self._config_unknown_data = {
            key: value
            for key, value in self._loaded_config.items()
            if key not in known_config_keys
        }

        self._init_control_help()
        self._console_help_window = None
        self._console_help_call = None
        self._console_help_hovered = False
        self._console_help_text = (
            "Shows theme changes, status messages and information about the controls scanned by Dark "
            "Mode UI. Select text in the console to copy it."
        )

        self._build_launcher_ui()
        self._build_floating_ui()

        self.controller = self._get_controller()
        self.controller.add_logger(self._append_log_text_from_controller)

        self._set_tooltips()
        self._set_console_visibility(self._console_visible, save=False)
        self.Bind(wx.EVT_WINDOW_DESTROY, self._on_host_destroy)

        self._log("Ready. Dark Mode UI")
        try:
            wx.CallAfter(self._show_plugin_window)
        except Exception:
            self._show_plugin_window()

    # ------------------------------------------------------------------
    # Launcher and window shell
    # ------------------------------------------------------------------

    def _build_launcher_ui(self) -> None:
        """Builds the small panel in Amulet's Operations tab that opens the plugin window."""
        outer = wx.BoxSizer(wx.VERTICAL)
        self.SetSizer(outer)
        margin = _dip(self, 6)

        title = wx.StaticText(self, label="Dark Mode UI")
        try:
            font = title.GetFont()
            font.SetPointSize(max(font.GetPointSize(), 10))
            font.SetWeight(wx.FONTWEIGHT_BOLD)
            title.SetFont(font)
        except Exception:
            pass
        outer.Add(title, 0, wx.LEFT | wx.RIGHT | wx.TOP | wx.EXPAND, margin)

        description = wx.StaticText(self, label="Floating interface.")
        outer.Add(
            description,
            0,
            wx.LEFT | wx.RIGHT | wx.TOP | wx.EXPAND,
            margin,
        )

        self.open_window_button = ModernButton(
            self,
            "Open Window",
            primary=True,
            compact=True,
        )
        self.open_window_button.Bind(wx.EVT_BUTTON, self._show_plugin_window)
        outer.Add(
            self.open_window_button,
            0,
            wx.LEFT | wx.RIGHT | wx.TOP | wx.EXPAND,
            margin,
        )

        self.launcher_status = wx.StaticText(self, label="Opens automatically.")
        outer.Add(self.launcher_status, 0, wx.ALL | wx.EXPAND, margin)
        # Keeps the launcher at its intended display-scaled size or larger when its controls need more room.
        minimum = outer.GetMinSize()
        size = (max(_dip(self, 150), minimum.width), max(_dip(self, 130), minimum.height))
        self.SetMinSize(size)
        self.SetSize(size)
        self.Layout()

    def _create_card(self, parent, title, subtitle=None):
        """Creates a rounded settings panel and returns it with the layout that arranges its controls."""
        card = RoundedPanel(parent)
        sizer = wx.BoxSizer(wx.VERTICAL)
        card.SetSizer(sizer)

        heading = _make_text(card, title.upper(), point_size=9, bold=True)
        sizer.Add(
            heading,
            0,
            wx.LEFT | wx.RIGHT | wx.TOP | wx.EXPAND,
            UI_CARD_PADDING,
        )
        if subtitle:
            subtitle_control = _make_wrapped_text(
                card,
                subtitle,
                point_size=8,
                muted=True,
            )
            sizer.Add(
                subtitle_control,
                0,
                wx.LEFT | wx.RIGHT | wx.TOP | wx.EXPAND,
                UI_CARD_PADDING,
            )
        sizer.AddSpacer(_dip(card, 6))
        return card, sizer

    def _build_labeled_choice(
        self,
        card,
        sizer,
        label,
        choices,
        tooltip,
    ):
        label_control = _make_text(card, label, point_size=9, bold=True)
        sizer.Add(
            label_control,
            0,
            wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND,
            UI_CONTROL_GAP,
        )
        choice = ModernChoice(card, choices)
        self._set_control_tooltip(choice, tooltip)
        sizer.Add(
            choice,
            0,
            wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND,
            UI_CARD_PADDING,
        )
        return label_control, choice

    def _build_labeled_number(
        self,
        card,
        sizer,
        label,
        value,
        tooltip,
        width=110,
    ):
        """Creates a labeled number field with its help attached to the label."""
        row = wx.BoxSizer(wx.HORIZONTAL)
        label_control = _make_text(card, label, point_size=9, bold=True)
        row.Add(
            label_control,
            1,
            wx.RIGHT | wx.ALIGN_CENTER_VERTICAL,
            _dip(card, 10),
        )
        field = ModernTextField(card, value=str(value), width=width)
        # Keeps the tooltip on the descriptive label only. The number field is
        # primarily an editing target, so showing help while the user is trying
        # to change the value would be more distracting than useful.
        self._set_control_tooltip(label_control, tooltip)
        row.Add(field, 0, wx.ALIGN_CENTER_VERTICAL)
        sizer.Add(
            row,
            0,
            wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND,
            UI_CARD_PADDING,
        )
        return label_control, field

    def _sync_main_content_width(self):
        """Centers the settings column and limits its width.

        The column fills a narrow window. In a wider window, equal margins keep the controls
        centered.
        """
        root = getattr(self, "_main_content_root", None)
        panel = getattr(self, "_main_content_panel", None)
        item = getattr(self, "_main_content_sizer_item", None)
        if root is None or panel is None or item is None:
            return

        try:
            available_width = int(root.GetClientSize().width)
        except Exception:
            return
        if available_width <= 0:
            return

        target_width = min(
            available_width,
            _dip(root, UI_MAIN_CONTENT_MAX_WIDTH),
        )
        if target_width == getattr(self, "_main_content_width", None):
            return

        self._main_content_width = target_width
        try:
            panel.SetMinSize((target_width, -1))
        except Exception:
            pass
        try:
            item.SetMinSize((target_width, -1))
        except Exception:
            pass
        try:
            panel.InvalidateBestSize()
        except Exception:
            pass
        try:
            root.Layout()
        except Exception:
            pass

    def _on_main_content_root_size(self, event):
        """Adjusts the width of the settings column when the window changes size."""
        self._sync_main_content_width()
        event.Skip()

    def _settings_checkbox(self, card, key, label, default=False):
        """Starts each checkbox at its saved value or its usual setting on first use."""
        return ModernCheckBox(card, label, bool(self._loaded_config.get(key, default)))

    @staticmethod
    def _place_checkboxes(sizer, *controls):
        """Keeps related options close together and leaves more space after the last one."""
        for control in controls:
            _tighten_gap_before_checkbox(sizer)
            sizer.Add(control, 0, wx.LEFT | wx.RIGHT | wx.EXPAND, UI_CARD_PADDING)
            sizer.AddSpacer(UI_CHECKBOX_CONTROL_GAP if control is controls[-1] else UI_CHECKBOX_GAP)
        _add_checkbox_group_bottom_spacing(sizer)

    def _build_floating_ui(self) -> None:
        """Builds the complete matte-black Dark Mode UI interface."""
        owner = wx.GetTopLevelParent(self) or self
        self._plugin_window = DarkModeUIWindow(owner, self)
        self._plugin_window.SetSize(self._normal_window_size)
        self._plugin_window.Bind(wx.EVT_SIZE, self._on_window_size)

        root = wx.Panel(
            self._plugin_window,
            style=wx.BORDER_NONE | wx.FULL_REPAINT_ON_RESIZE | wx.CLIP_CHILDREN,
        )
        _mark_custom_ui_owned(
            root,
            f"{CUSTOM_UI_NAME_PREFIX}:DarkModeUIRoot",
        )
        root.SetBackgroundColour(DARK_MODE_UI_THEME["window"])
        root_sizer = wx.BoxSizer(wx.HORIZONTAL)
        root.SetSizer(root_sizer)

        # Keeps the complete interface centered inside a comfortable width while
        # allowing the outer frame to remain freely resizable.
        self._main_content_root = root
        self._main_content_panel = wx.Panel(
            root,
            style=wx.BORDER_NONE | wx.FULL_REPAINT_ON_RESIZE | wx.CLIP_CHILDREN,
        )
        _mark_custom_ui_owned(
            self._main_content_panel,
            f"{CUSTOM_UI_NAME_PREFIX}:DarkModeUIMainContent",
        )
        self._main_content_panel.SetBackgroundColour(
            DARK_MODE_UI_THEME["window"]
        )
        main_content_sizer = wx.BoxSizer(wx.VERTICAL)
        self._main_content_panel.SetSizer(main_content_sizer)

        root_sizer.AddStretchSpacer(1)
        self._main_content_sizer_item = root_sizer.Add(
            self._main_content_panel,
            0,
            wx.EXPAND,
        )
        root_sizer.AddStretchSpacer(1)

        initial_content_width = _dip(
            root,
            min(FLOATING_DEFAULT_SIZE[0], UI_MAIN_CONTENT_MAX_WIDTH),
        )
        self._main_content_width = initial_content_width
        self._main_content_panel.SetMinSize((initial_content_width, -1))
        self._main_content_sizer_item.SetMinSize((initial_content_width, -1))
        root.Bind(wx.EVT_SIZE, self._on_main_content_root_size)

        header = wx.Panel(
            self._main_content_panel,
            style=wx.BORDER_NONE | wx.CLIP_CHILDREN,
        )
        _mark_custom_ui_owned(header)
        header.SetBackgroundColour(DARK_MODE_UI_THEME["window"])
        header_sizer = wx.BoxSizer(wx.VERTICAL)
        header.SetSizer(header_sizer)

        title = _make_text(header, "DARK MODE UI", point_size=18, bold=True)
        subtitle = _make_wrapped_text(
            header,
            "Reversible Amulet theming, compatibility controls, and diagnostics",
            point_size=9,
            muted=True,
        )
        header_sizer.Add(
            title,
            0,
            wx.LEFT | wx.RIGHT | wx.TOP | wx.EXPAND,
            16,
        )
        header_sizer.Add(
            subtitle,
            0,
            wx.LEFT | wx.RIGHT | wx.TOP | wx.BOTTOM | wx.EXPAND,
            16,
        )
        main_content_sizer.Add(header, 0, wx.EXPAND)
        self._floating_header = header

        settings_host = wx.Panel(
            self._main_content_panel,
            style=wx.BORDER_NONE | wx.CLIP_CHILDREN,
        )
        _mark_custom_ui_owned(settings_host)
        settings_host.SetBackgroundColour(DARK_MODE_UI_THEME["window"])
        settings_row = wx.BoxSizer(wx.HORIZONTAL)
        settings_host.SetSizer(settings_row)

        self.scroll = ModernScrollViewport(
            settings_host,
            background=DARK_MODE_UI_THEME["window"],
        )
        _mark_custom_ui_owned(
            self.scroll,
            f"{CUSTOM_UI_NAME_PREFIX}:DarkModeUISettings",
        )
        self.scroll.SetMinSize((-1, SETTINGS_VIEWPORT_HEIGHT))
        self.settings_content_panel = self.scroll.GetContentWindow()
        content = wx.BoxSizer(wx.VERTICAL)
        self.scroll.SetContentSizer(content)
        content.AddSpacer(_dip(self.scroll, 4))

        scope_card, scope_sizer = self._create_card(
            self.settings_content_panel,
            "Scope and Startup",
            "Choose which Amulet windows are themed and whether dark mode "
            "returns automatically when the editor loads.",
        )
        _, self.scope_choice = self._build_labeled_choice(
            scope_card,
            scope_sizer,
            "Target scope",
            ("This Amulet window", "All top-level wx windows"),
            "Applies dark mode to this Amulet window and its dialogs. The second option "
            "also includes separate windows such as World Select.",
        )
        self.scope_choice.SetSelection(
            1
            if str(self._loaded_config.get("scope_mode", "top")) == "all"
            else 0
        )

        self.apply_on_editor_load = self._settings_checkbox(
            scope_card, "enabled_on_editor_load", "Apply dark mode when editor loads",
        )
        self._place_checkboxes(scope_sizer, self.apply_on_editor_load)
        _place_settings_card(content, scope_card)

        compatibility_card, compatibility_sizer = self._create_card(
            self.settings_content_panel,
            "Compatibility",
            "Choose which parts of Amulet use dark colors and which keep their original "
            "appearance.",
        )

        self.watch_new_controls = self._settings_checkbox(
            compatibility_card, "watch_new_controls", "Watch newly shown panels", default=True,
        )
        self.skip_canvas = self._settings_checkbox(
            compatibility_card, "skip_canvas", "Skip OpenGL / canvas-like controls", default=True,
        )
        self.button_hover_safe = self._settings_checkbox(
            compatibility_card, "button_hover_safe", "Keep button hover text readable", default=True,
        )
        self.preserve_selection_colors = self._settings_checkbox(
            compatibility_card, "preserve_selection_colors", "Preserve / darken selection value colors", default=True,
        )
        self.color_coordinate_labels = self._settings_checkbox(
            compatibility_card, "color_coordinate_labels", "Color coordinate labels",
        )
        self.dark_menu_bar = self._settings_checkbox(
            compatibility_card, "dark_menu_bar", "Darken the menu bar",
        )
        self.dark_menu_bar.Enable(wx.Platform == "__WXMSW__" and flatmenu is not None)
        self.dark_editor_tabs = self._settings_checkbox(
            compatibility_card, "dark_editor_tabs", "Darken world and side tabs",
        )
        self.dark_dropdowns = self._settings_checkbox(
            compatibility_card, "dark_dropdowns", "Apply custom dark styling to dropdowns",
        )
        self.dark_editor_border = self._settings_checkbox(
            compatibility_card, "dark_editor_border", "Darken the 3D Editor border",
        )

        self._place_checkboxes(
            compatibility_sizer,
            self.watch_new_controls,
            self.skip_canvas,
            self.button_hover_safe,
            self.preserve_selection_colors,
            self.color_coordinate_labels,
            self.dark_editor_border,
            self.dark_dropdowns,
            self.dark_editor_tabs,
            self.dark_menu_bar,
        )
        _place_settings_card(content, compatibility_card)

        limits_card, limits_sizer = self._create_card(
            self.settings_content_panel,
            "Traversal Limits",
            "Limits how much of the interface Dark Mode UI checks at one time.",
        )
        _, self.max_depth = self._build_labeled_number(
            limits_card,
            limits_sizer,
            "Maximum depth",
            int(self._loaded_config.get("max_depth", 18)),
            "Sets how many layers of panels to check inside each window (1 to 40). A lower "
            "limit can leave controls inside nested panels unchanged.",
        )
        _, self.max_controls = self._build_labeled_number(
            limits_card,
            limits_sizer,
            "Maximum controls",
            int(self._loaded_config.get("max_controls", 1500)),
            "Sets how many controls to check at a time (100 to 5,000). The log shows "
            "Truncated: True if the check stops before reaching all controls.",
            width=130,
        )
        _place_settings_card(content, limits_card)

        tools_card, tools_sizer = self._create_card(
            self.settings_content_panel,
            "Tools and Diagnostics",
            "Save settings, check which controls use dark mode, "
            "or manage plugin files.",
        )
        tools_grid = wx.GridSizer(rows=0, cols=2, vgap=8, hgap=8)

        self.save_settings_button = ModernButton(
            tools_card,
            "Save Settings",
            compact=True,
        )
        self.manage_plugin_files_button = ModernButton(
            tools_card,
            "Manage Plugin Files...",
            compact=True,
        )
        self.status_button = ModernButton(
            tools_card,
            "Theme Status",
            compact=True,
        )
        self.scan_button = ModernButton(
            tools_card,
            "Scan UI",
            compact=True,
        )

        for button in (
            self.save_settings_button,
            self.manage_plugin_files_button,
            self.status_button,
            self.scan_button,
        ):
            tools_grid.Add(button, 1, wx.EXPAND)

        tools_sizer.Add(
            tools_grid,
            0,
            wx.LEFT | wx.RIGHT | wx.EXPAND,
            UI_CARD_PADDING,
        )

        self.clear_button = ModernButton(
            tools_card,
            "Clear Log",
            compact=True,
        )
        tools_sizer.Add(
            self.clear_button,
            0,
            wx.ALL | wx.EXPAND,
            UI_CARD_PADDING,
        )
        _place_settings_card(content, tools_card)
        content.AddSpacer(_dip(self.scroll, 2))

        settings_row.Add(self.scroll, 1, wx.EXPAND)
        self.settings_scrollbar = ModernScrollBar(
            settings_host,
            self.scroll,
        )
        settings_row.Add(
            self.settings_scrollbar,
            0,
            wx.EXPAND | wx.LEFT | wx.RIGHT,
            _dip(settings_host, 4),
        )
        main_content_sizer.Add(
            settings_host,
            SETTINGS_GROW_PROPORTION,
            wx.EXPAND,
        )

        footer = wx.Panel(
            self._main_content_panel,
            style=wx.BORDER_NONE | wx.FULL_REPAINT_ON_RESIZE | wx.CLIP_CHILDREN,
        )
        _mark_custom_ui_owned(footer)
        footer.SetBackgroundColour(DARK_MODE_UI_THEME["window"])
        footer_sizer = wx.BoxSizer(wx.VERTICAL)
        footer.SetSizer(footer_sizer)

        status_card = RoundedPanel(
            footer,
            background=DARK_MODE_UI_THEME["surface_alt"],
        )
        status_sizer = wx.BoxSizer(wx.HORIZONTAL)
        status_card.SetSizer(status_sizer)
        status_caption = _make_text(
            status_card,
            "STATUS",
            point_size=8,
            bold=True,
            muted=True,
        )
        self.status = _make_text(status_card, "Ready", point_size=9)
        self._set_control_tooltip(self.status, "Shows the current status and the most recent result.")
        status_sizer.Add(
            status_caption,
            0,
            wx.ALL | wx.ALIGN_CENTER_VERTICAL,
            _dip(status_card, 12),
        )
        status_sizer.Add(
            self.status,
            1,
            wx.TOP | wx.RIGHT | wx.BOTTOM | wx.ALIGN_CENTER_VERTICAL,
            _dip(status_card, 12),
        )
        footer_sizer.Add(
            status_card,
            0,
            wx.LEFT | wx.RIGHT | wx.TOP | wx.EXPAND,
            UI_FOOTER_MARGIN,
        )

        primary_row = wx.BoxSizer(wx.HORIZONTAL)
        self.apply_dark_button = ModernButton(
            footer,
            "Apply Dark Mode",
            primary=True,
        )
        self.restore_button = ModernButton(
            footer,
            "Restore Saved Colors",
        )
        primary_row.Add(
            self.apply_dark_button,
            1,
            wx.RIGHT | wx.EXPAND,
            _dip(footer, 8),
        )
        primary_row.Add(self.restore_button, 1, wx.EXPAND)
        footer_sizer.Add(
            primary_row,
            0,
            wx.LEFT | wx.RIGHT | wx.TOP | wx.EXPAND,
            UI_FOOTER_MARGIN,
        )

        report_row = wx.BoxSizer(wx.HORIZONTAL)
        self.save_report_button = ModernButton(
            footer,
            "Save Log",
            compact=True,
        )
        self.console_toggle_button = ModernButton(
            footer,
            "Hide Console",
            compact=True,
        )
        self._set_control_tooltip(self.console_toggle_button, "Shows or hides the log without clearing it.")
        report_row.Add(
            self.save_report_button,
            1,
            wx.RIGHT | wx.EXPAND,
            _dip(footer, 8),
        )
        report_row.Add(self.console_toggle_button, 1, wx.EXPAND)
        footer_sizer.Add(
            report_row,
            0,
            wx.ALL | wx.EXPAND,
            UI_FOOTER_MARGIN,
        )
        main_content_sizer.Add(footer, 0, wx.EXPAND)
        self._floating_footer = footer

        self.console_card = RoundedPanel(
            self._main_content_panel,
            background=DARK_MODE_UI_THEME["console_bg"],
            border=DARK_MODE_UI_THEME["border"],
            radius=12,
        )
        console_sizer = wx.BoxSizer(wx.VERTICAL)
        self.console_card.SetSizer(console_sizer)
        console_title = _make_text(
            self.console_card,
            "DARK MODE LOG",
            point_size=8,
            bold=True,
            muted=True,
        )
        console_sizer.Add(
            console_title,
            0,
            wx.LEFT | wx.RIGHT | wx.TOP | wx.EXPAND,
            _dip(self.console_card, 12),
        )

        font = wx.Font(9, wx.FONTFAMILY_TELETYPE, wx.FONTSTYLE_NORMAL, wx.FONTWEIGHT_NORMAL)
        if stc is not None:
            console = _ReportView(self.console_card, font)
            self.text = console.text
            self._write_console = console.write
        else:
            # The basic text box keeps the console usable if the styled text control is unavailable.
            console = self.text = wx.TextCtrl(
                self.console_card, style=wx.TE_MULTILINE | wx.TE_READONLY | wx.HSCROLL | wx.BORDER_NONE
            )
            self.text.SetFont(font)
            self.text.SetForegroundColour(DARK_MODE_UI_THEME["console_text"])
            self.text.SetBackgroundColour(DARK_MODE_UI_THEME["console_bg"])
            wx.CallAfter(_try_apply_dark_native_theme, self.text)

            def write_line(line):
                if line:
                    console.AppendText(line)
                else:
                    console.SetValue("")

            self._write_console = write_line
        _mark_custom_ui_owned(self.text, self.CONSOLE_SEMANTIC_NAME)
        console.SetMinSize(
            (
                _dip(self.console_card, 340),
                _dip(self.console_card, CONSOLE_MIN_TEXT_HEIGHT),
            )
        )
        self.console_card.SetMinSize(
            (-1, _dip(root, CONSOLE_MIN_CARD_HEIGHT))
        )
        console_sizer.Add(
            console,
            1,
            wx.ALL | wx.EXPAND,
            _dip(self.console_card, 12),
        )
        main_content_sizer.Add(
            self.console_card,
            CONSOLE_GROW_PROPORTION,
            wx.LEFT | wx.RIGHT | wx.BOTTOM | wx.EXPAND,
            UI_FOOTER_MARGIN,
        )

        frame_sizer = wx.BoxSizer(wx.VERTICAL)
        frame_sizer.Add(root, 1, wx.EXPAND)
        self._plugin_window.SetSizer(frame_sizer)
        self._plugin_window.Layout()
        self._sync_main_content_width()

        # Settings and action bindings.
        for checkbox in (
            self.apply_on_editor_load,
            self.watch_new_controls,
            self.skip_canvas,
            self.button_hover_safe,
            self.preserve_selection_colors,
            self.color_coordinate_labels,
            self.dark_editor_border,
            self.dark_dropdowns,
            self.dark_editor_tabs,
            self.dark_menu_bar,
        ):
            checkbox.Bind(wx.EVT_CHECKBOX, self._on_live_setting_changed)

        self.scope_choice.Bind(wx.EVT_CHOICE, self._on_live_setting_changed)
        for field in (self.max_depth, self.max_controls):
            field.Bind(wx.EVT_TEXT_ENTER, self._on_limit_field_commit)
            field.Bind(wx.EVT_KILL_FOCUS, self._on_limit_field_commit)

        self.apply_dark_button.Bind(
            wx.EVT_BUTTON,
            self._on_apply_dark_theme,
        )
        self.restore_button.Bind(
            wx.EVT_BUTTON,
            self._on_restore_colors,
        )
        self.save_settings_button.Bind(
            wx.EVT_BUTTON,
            self._on_save_settings,
        )
        self.status_button.Bind(
            wx.EVT_BUTTON,
            self._on_controller_status,
        )
        self.scan_button.Bind(
            wx.EVT_BUTTON,
            self._on_scan_controls,
        )
        self.save_report_button.Bind(
            wx.EVT_BUTTON,
            self._on_save_report,
        )
        self.manage_plugin_files_button.Bind(
            wx.EVT_BUTTON,
            self._manage_plugin_files,
        )
        self.clear_button.Bind(
            wx.EVT_BUTTON,
            self._on_clear_log,
        )
        self.console_toggle_button.Bind(
            wx.EVT_BUTTON,
            self._toggle_console,
        )

        for target in (console_title, self.console_card, self.text):
            target.Bind(wx.EVT_ENTER_WINDOW, self._on_console_help_enter)
            target.Bind(wx.EVT_LEAVE_WINDOW, self._on_console_help_leave)
        self.text.Bind(
            wx.EVT_LEFT_DOWN,
            self._hide_console_help_event,
        )
        self.text.Bind(
            wx.EVT_SET_FOCUS,
            self._hide_console_help_event,
        )

        try:
            wx.CallAfter(self._refresh_scrolled_custom_controls)
        except Exception:
            pass

    def _show_plugin_window(self, _event=None) -> None:
        """Opens the plugin window or brings it to the front if it is already open."""
        window = self._plugin_window
        if window is None or self._destroying:
            return
        try:
            if window.IsIconized():
                window.Iconize(False)
            if not self._window_has_been_shown:
                self._position_plugin_window_at_amulet_edge()
                self._window_has_been_shown = True
            if not window.IsShown():
                window.Show(True)
            window.Raise()
            window.SetFocus()
            self._update_launcher_status()
            window.Layout()
            window.Refresh(False)
            try:
                wx.CallAfter(self._refresh_scrolled_custom_controls)
                wx.CallLater(75, self._refresh_scrolled_custom_controls)
            except Exception:
                pass
        except Exception:
            pass

    def _position_plugin_window_at_amulet_edge(self) -> None:
        """Centers the window on Amulet's left edge when there is enough room.
        Near a screen edge, the window moves inward to stay in view.
        """
        window = self._plugin_window
        if window is None:
            return
        try:
            owner = wx.GetTopLevelParent(self)
            owner_rect = owner.GetScreenRect()
            size = window.GetSize()
            work = _work_area(owner)
            x = owner_rect.x - int(round(size.width / 2.0))
            y = owner_rect.y + int(round((owner_rect.height - size.height) / 2.0))
            x = min(max(x, work.x), max(work.x, work.right - size.width))
            y = min(max(y, work.y), max(work.y, work.bottom - size.height))
            window.SetPosition((x, y))
        except Exception:
            try:
                window.CenterOnParent()
            except Exception:
                pass

    def _update_launcher_status(self) -> None:
        # Closing a world can remove the launcher before the floating window closes.
        """Updates the launcher to show whether the plugin window is open."""
        if not self or self.IsBeingDeleted() or not self.launcher_status or not self.open_window_button:
            return
        window = self._plugin_window
        shown = bool(window is not None and window.IsShown())
        self.launcher_status.SetLabel(
            "Status: Open" if shown else "Status: Closed"
        )
        self.open_window_button.SetLabel(
            "Focus Window" if shown else "Open Window"
        )
        try:
            self.Layout()
        except Exception:
            pass

    def _on_window_size(self, event) -> None:
        try:
            event.Skip()
        except Exception:
            pass
        self._remember_window_size()
        try:
            wx.CallAfter(self._refresh_scrolled_custom_controls)
        except Exception:
            pass

    def _remember_window_size(self) -> None:
        """Stores the normal window dimensions within the allowed size limits.
        Minimized or maximized sizes are ignored so they do not replace the usual floating-window size.
        """
        window = self._plugin_window
        if window is None:
            return
        try:
            if window.IsIconized() or window.IsMaximized():
                return
            size = window.GetSize()
            candidate = self._validated_window_size(
                (size.width, size.height)
            )
            self._normal_window_size = candidate
        except Exception:
            pass

    @staticmethod
    def _validated_window_size(value):
        try:
            width, height = value
            width = max(FLOATING_MIN_SIZE[0], min(int(width), 2400))
            height = max(FLOATING_MIN_SIZE[1], min(int(height), 1600))
            return width, height
        except Exception:
            return FLOATING_DEFAULT_SIZE

    def _visible_console_minimum_client_height(self):
        """Calculates the window content height needed to keep the console usable.

        The fixed visible sections, settings area and 194-pixel console-card minimum are
        included. The full settings content height is excluded so the window can stay compact.
        """
        window = self._plugin_window
        if window is None:
            return FLOATING_CONSOLE_VISIBLE_MIN_HEIGHT

        required = _dip(window, FLOATING_CONSOLE_VISIBLE_MIN_HEIGHT)
        try:
            header_height = int(self._floating_header.GetBestSize().height)
        except Exception:
            header_height = 0
        try:
            footer_height = int(self._floating_footer.GetBestSize().height)
        except Exception:
            footer_height = 0

        calculated = (
            header_height
            + _dip(window, SETTINGS_VIEWPORT_HEIGHT)
            + footer_height
            + _dip(window, CONSOLE_MIN_CARD_HEIGHT)
            + _dip(window, UI_FOOTER_MARGIN)
        )
        return max(required, calculated)

    def _current_floating_minimum_size(self):
        """Returns the minimum window size for the current console visibility."""
        window = self._plugin_window
        minimum_width = _dip(window, FLOATING_MIN_SIZE[0])
        if not self._console_visible:
            return minimum_width, _dip(window, FLOATING_MIN_SIZE[1])

        minimum_client_height = self._visible_console_minimum_client_height()
        try:
            frame_size = window.GetSize()
            client_size = window.GetClientSize()
            frame_extra_width = max(
                0,
                int(frame_size.width) - int(client_size.width),
            )
            frame_extra_height = max(
                0,
                int(frame_size.height) - int(client_size.height),
            )
        except Exception:
            frame_extra_width = 0
            frame_extra_height = 0

        return (
            minimum_width + frame_extra_width,
            minimum_client_height + frame_extra_height,
        )

    def _update_floating_min_size(self, resize_if_needed=True) -> None:
        """Keeps the console card and text area large enough to use."""
        window = self._plugin_window
        if window is None:
            return

        minimum_width, minimum_height = self._current_floating_minimum_size()
        try:
            window.SetMinSize((minimum_width, minimum_height))
        except Exception:
            return

        if not resize_if_needed:
            return

        try:
            if window.IsIconized() or window.IsMaximized():
                return
            size = window.GetSize()
            width = max(int(size.width), int(minimum_width))
            height = max(int(size.height), int(minimum_height))
            if width != size.width or height != size.height:
                window.SetSize((width, height))
        except Exception:
            pass

    def _refresh_scrolled_custom_controls(self) -> None:
        """Redraws the visible settings controls after scrolling or a layout change."""
        try:
            self.scroll._modern_sync_layout()
        except Exception:
            pass
        try:
            self.settings_scrollbar.Refresh(False)
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Config and controller helpers
    # ------------------------------------------------------------------

    def _get_controller(self) -> DarkModeController:
        return _get_controller(self.GetTopLevelParent())

    @staticmethod
    def _validated_manage_dialog_size(value):
        """Returns the Manage Plugin Files dialog size within the allowed limits."""
        validated = _validated_size_pair(
            value,
            MANAGE_DIALOG_MIN_SIZE,
            MANAGE_DIALOG_DEFAULT_SIZE,
        )
        return tuple(validated)

    def _remember_manage_dialog_size(self, dialog) -> None:
        """Remembers the last normal size of Manage Plugin Files for the next time it opens."""
        try:
            if dialog.IsIconized() or dialog.IsMaximized():
                return
            size = dialog.GetSize()
            self._manage_dialog_size = self._validated_manage_dialog_size(
                (size.width, size.height)
            )
        except Exception:
            pass

    def _apply_config_data(self, data, resize_window=True) -> None:
        """Applies normalized config values to the visible controls and controller."""
        normalized = _normalize_config_data(data)
        self._loaded_config = normalized
        known_keys = set(_default_config())
        self._config_unknown_data = {
            key: value
            for key, value in normalized.items()
            if key not in known_keys
        }

        self.apply_on_editor_load.SetValue(
            bool(normalized.get("enabled_on_editor_load", False))
        )
        self.scope_choice.SetSelection(
            1 if normalized.get("scope_mode") == "all" else 0
        )
        self.skip_canvas.SetValue(bool(normalized.get("skip_canvas", True)))
        self.dark_editor_border.SetValue(bool(normalized.get("dark_editor_border", False)))
        self.dark_dropdowns.SetValue(bool(normalized.get("dark_dropdowns", False)))
        self.dark_menu_bar.SetValue(bool(normalized.get("dark_menu_bar", False)))
        self.dark_editor_tabs.SetValue(bool(normalized.get("dark_editor_tabs", False)))
        self.button_hover_safe.SetValue(
            bool(normalized.get("button_hover_safe", True))
        )
        self.preserve_selection_colors.SetValue(
            bool(normalized.get("preserve_selection_colors", True))
        )
        self.color_coordinate_labels.SetValue(
            bool(normalized.get("color_coordinate_labels", False))
        )
        self.watch_new_controls.SetValue(
            bool(normalized.get("watch_new_controls", True))
        )
        self.max_depth.ChangeValue(
            str(normalized.get("max_depth", 18))
        )
        self.max_controls.ChangeValue(
            str(normalized.get("max_controls", 1500))
        )

        self._normal_window_size = self._validated_window_size(
            normalized.get("window_size", FLOATING_DEFAULT_SIZE)
        )
        self._manage_dialog_size = self._validated_manage_dialog_size(
            normalized.get(
                "manage_window_size",
                MANAGE_DIALOG_DEFAULT_SIZE,
            )
        )

        # Applies console visibility before restoring dimensions so the active
        # frame minimum matches the saved layout.
        self._set_console_visibility(
            bool(normalized.get("console_visible", True)),
            save=False,
        )
        if resize_window and self._plugin_window is not None:
            try:
                self._plugin_window.SetSize(self._normal_window_size)
            except Exception:
                pass

        self._normalize_limit_fields()
        self._configure_controller()
        try:
            if self.controller._theme_active:
                self.controller.apply(quiet=True)
        except Exception:
            pass

    @staticmethod
    def _repair_json_missing_line_commas(content):
        """Restores a missing comma when a complete value is followed by another
        quoted entry on the next non-empty line.
        """
        lines = content.splitlines()
        repaired = list(lines)

        for index, line in enumerate(lines[:-1]):
            current = line.rstrip()
            stripped = current.strip()
            if not stripped or stripped.endswith((",", "{", "[", ":")):
                continue

            next_index = index + 1
            while next_index < len(lines) and not lines[next_index].strip():
                next_index += 1
            if next_index >= len(lines):
                continue
            if not lines[next_index].lstrip().startswith('"'):
                continue

            if (
                stripped.endswith(("}", "]", '"'))
                or re.search(
                    r"(?:true|false|null|-?\d+(?:\.\d+)?)$",
                    stripped,
                )
            ):
                repaired[index] = current + ","

        return "\n".join(repaired)

    @staticmethod
    def _remove_trailing_settings_commas(content):
        """Removes commas before closing brackets or braces, keeping quoted text intact."""
        parts = []
        start = 0
        quote = None
        escaped = False
        for index, char in enumerate(content):
            if quote is not None:
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == quote:
                    quote = None
            elif char in ('"', "'"):
                # Repair also accepts settings written with single quotes.
                quote = char
            elif char == ",":
                following = index + 1
                while following < len(content) and content[following].isspace():
                    following += 1
                if following < len(content) and content[following] in "]}":
                    parts.append(content[start:index])
                    start = index + 1
        if not parts:
            return content
        parts.append(content[start:])
        return "".join(parts)

    def _attempt_parse_repaired_config(self, content):
        """Tries to read the settings as written, then tries simple repairs. Returns the
        settings and the repair label, or no settings if the file is still unreadable.
        """
        repairs = []

        def try_json(candidate, repair_name):
            try:
                parsed = json.loads(candidate)
                if isinstance(parsed, dict):
                    if repair_name:
                        repairs.append(repair_name)
                    return parsed
            except Exception:
                pass
            return None

        normalized = content.lstrip("\ufeff")
        data = try_json(normalized, "")
        if data is not None:
            return data, repairs

        without_trailing_commas = self._remove_trailing_settings_commas(normalized)
        data = try_json(
            without_trailing_commas,
            "Removed trailing commas",
        )
        if data is not None:
            return data, repairs

        with_line_commas = self._repair_json_missing_line_commas(
            without_trailing_commas
        )
        data = try_json(
            with_line_commas,
            "Restored missing commas between entries",
        )
        if data is not None:
            return data, repairs

        # This can recover single quotes and Python values such as True, False and None
        # without running commands from the file.
        try:
            literal_data = ast.literal_eval(with_line_commas)
            if isinstance(literal_data, dict):
                repairs.append("Converted Python-style values to JSON")
                return literal_data, repairs
        except Exception:
            pass

        return None, repairs

    @staticmethod
    def _config_has_recognized_structure(data):
        """Returns whether recovered data is empty or contains a known setting."""
        if not isinstance(data, dict):
            return False
        if not data:
            return True
        known = set(_default_config())
        known.update(
            {
                "preserve_selection_colours",
                "colour_coordinate_labels",
            }
        )
        return any(key in known for key in data)

    @staticmethod
    def _read_config_file(path):
        """Reads a JSON settings object within the file size limit and returns the data with any
        error message.
        """
        try:
            path = Path(path)
            if not path.is_file():
                return None, "The selected path is not a file."
            data = json.loads(_read_config_text(path))
            if not isinstance(data, dict):
                return None, "The config root must be a JSON object."
            if not PluginClassName._config_has_recognized_structure(data):
                return None, "The file does not contain recognized Dark Mode UI settings."
            return data, ""
        except Exception as exc:
            return None, str(exc)

    @staticmethod
    def _bounded_int(value, minimum, maximum, fallback):
        try:
            parsed = int(str(value).strip())
        except Exception:
            parsed = int(fallback)
        return max(int(minimum), min(int(maximum), parsed))

    def _normalize_limit_fields(self) -> None:
        """Converts the theme depth and control-count fields to supported numeric values.
        Invalid text falls back to defaults, and values outside the allowed ranges are limited.
        """
        depth = self._bounded_int(
            self.max_depth.GetValue(),
            1,
            40,
            18,
        )
        controls = self._bounded_int(
            self.max_controls.GetValue(),
            100,
            5000,
            1500,
        )
        self.max_depth.ChangeValue(str(depth))
        self.max_controls.ChangeValue(str(controls))

    def _current_config(
        self,
        enabled_on_editor_load: Optional[bool] = None,
    ) -> Dict[str, object]:
        """Collects the current interface settings and checks their values before saving."""
        if enabled_on_editor_load is None:
            enabled_on_editor_load = bool(
                self.apply_on_editor_load.GetValue()
            )
        self._remember_window_size()
        data = dict(self._config_unknown_data)
        data.update({
            "format_version": CONFIG_FORMAT_VERSION,
            "enabled_on_editor_load": bool(enabled_on_editor_load),
            "scope_mode": (
                "all" if self.scope_choice.GetSelection() == 1 else "top"
            ),
            "skip_canvas": bool(self.skip_canvas.GetValue()),
            "dark_editor_border": bool(self.dark_editor_border.GetValue()),
            "dark_dropdowns": bool(self.dark_dropdowns.GetValue()),
            "dark_menu_bar": bool(self.dark_menu_bar.GetValue()),
            "dark_editor_tabs": bool(self.dark_editor_tabs.GetValue()),
            "button_hover_safe": bool(self.button_hover_safe.GetValue()),
            "preserve_selection_colors": bool(
                self.preserve_selection_colors.GetValue()
            ),
            "color_coordinate_labels": bool(
                self.color_coordinate_labels.GetValue()
            ),
            "watch_new_controls": bool(
                self.watch_new_controls.GetValue()
            ),
            "max_depth": self._bounded_int(
                self.max_depth.GetValue(),
                1,
                40,
                18,
            ),
            "max_controls": self._bounded_int(
                self.max_controls.GetValue(),
                100,
                5000,
                1500,
            ),
            "window_size": list(self._normal_window_size),
            "manage_window_size": list(self._manage_dialog_size),
            "console_visible": bool(self._console_visible),
        })
        return data

    def _configure_controller(self) -> None:
        _configure_controller(self.controller, self._current_config())

    def _save_current_config(
        self,
        enabled_on_editor_load: Optional[bool] = None,
        log_result: bool = False,
    ) -> bool:
        """Saves the checked interface settings and returns whether saving succeeded.
        The caller can also request a visible report of the result.
        """
        # Saving a window size must leave a damaged settings file available for Repair.
        path = _config_path()
        if path.is_file() and self._read_config_file(path)[0] is None:
            if log_result:
                self._log("Failed to save settings. The settings file could not be read.")
                self._show_message(
                    "The settings file could not be read. Try Repair settings file first.",
                    "Dark Mode UI", wx.OK | wx.ICON_WARNING,
                )
            return False
        ok, detail = _save_config(
            self._current_config(
                enabled_on_editor_load=enabled_on_editor_load
            )
        )
        if log_result:
            self._log("Saved settings." if ok else f"Failed to save settings: {detail}")
            if not ok:
                self._show_message(
                    f"The settings file could not be saved.\n\n{detail}",
                    "Dark Mode UI", wx.OK | wx.ICON_WARNING,
                )
        return ok

    # ------------------------------------------------------------------
    # Tooltips and console presentation
    # ------------------------------------------------------------------

    def _cancel_console_help(self) -> None:
        """Cancels the pending help message for the console."""
        pending = self._console_help_call
        self._console_help_call = None
        if pending is not None:
            try:
                pending.Stop()
            except Exception:
                pass

    def _hide_console_help(self) -> None:
        """Cancels pending help and hides the console tooltip without changing the text."""
        self._cancel_console_help()
        if self._console_help_window is not None:
            try:
                self._console_help_window.dismiss()
            except Exception:
                pass

    def _hide_console_help_event(self, event) -> None:
        self._console_help_hovered = False
        self._hide_console_help()
        try:
            event.Skip()
        except Exception:
            pass

    def _on_console_help_enter(self, event):
        """Schedules the console tooltip only while the plugin is idle."""
        try:
            event.Skip()
        except Exception:
            pass
        if self._help_blocked():
            self._console_help_hovered = False
            self._hide_console_help()
            return
        self._console_help_hovered = True
        self._cancel_console_help()
        try:
            self._console_help_call = wx.CallLater(
                self.CONSOLE_TOOLTIP_DELAY_MS,
                self._show_console_help,
            )
        except Exception:
            self._console_help_call = None

    def _on_console_help_leave(self, event) -> None:
        """Keeps the tooltip active when the pointer moves between parts of the console."""
        try:
            event.Skip()
        except Exception:
            pass
        try:
            if self.console_card.GetScreenRect().Contains(
                wx.GetMousePosition()
            ):
                return
        except Exception:
            pass
        self._console_help_hovered = False
        self._hide_console_help()

    def _show_console_help(self):
        """Shows the console hint only while it remains safe and unobtrusive."""
        self._console_help_call = None
        if self._help_blocked() or not self._console_help_hovered or not self._console_visible:
            self._hide_console_help()
            return
        try:
            if self.text.HasFocus() or wx.GetMouseState().LeftIsDown():
                return
        except Exception:
            pass
        if self._console_help_window is None:
            try:
                self._console_help_window = AnchoredConsoleHint(
                    self._plugin_window,
                    self._console_help_text,
                )
            except Exception:
                self._console_help_window = None
                return
        try:
            self._console_help_window.show_for(self.console_card)
        except Exception:
            pass

    def _set_console_visibility(self, visible, save=True) -> None:
        """Shows or hides the log console and updates the saved layout state."""
        self._console_visible = bool(visible)
        self.console_card.Show(self._console_visible)
        self.console_toggle_button.SetLabel(
            "Hide Console" if self._console_visible else "Show Console"
        )
        try:
            self._plugin_window.Layout()
        except Exception:
            pass
        self._update_floating_min_size(resize_if_needed=True)
        try:
            self._plugin_window.Layout()
            self._plugin_window.Refresh(False)
        except Exception:
            pass
        if not self._console_visible:
            self._hide_console_help()
        if save:
            self._save_current_config()

    def _toggle_console(self, _event) -> None:
        """Shows or hides the console without clearing its contents."""
        self._set_console_visibility(not self._console_visible)

    def _set_tooltips(self) -> None:
        """Provides short explanations when the pointer rests on a control."""
        tooltips = (
            (
                self.open_window_button,
                "Opens the Dark Mode UI window or brings it to the front.",
            ),
            (
                self.apply_on_editor_load,
                "Automatically applies dark mode after Amulet's editor and plugin "
                "interface are available. Some controls may briefly appear in their "
                "normal colors during startup.",
            ),
            (
                self.watch_new_controls,
                "Applies dark mode to supported panels and dialogs as they appear.",
            ),
            (
                self.skip_canvas,
                "Leaves the 3D world view and similar drawing areas unchanged. Nearby buttons "
                "and tools can still use dark colors.",
            ),
            (
                self.button_hover_safe,
                "Keeps button text readable when the background turns light under the pointer.",
            ),
            (
                self.preserve_selection_colors,
                "Keeps the green and purple colors that distinguish the two selection points "
                "and the gray color of Move Box.",
            ),
            (
                self.color_coordinate_labels,
                "Colors only x1 / y1 / z1 and x2 / y2 / z2 labels when enabled.",
            ),
            (
                self.dark_menu_bar,
                "Darkens the menu bar and its lists of commands. Turn this off to use Amulet's original menus.",
            ),
            (
                self.dark_editor_tabs,
                "Darkens Main Menu, open world tabs, side tabs and other supported tab groups.",
            ),
            (
                self.dark_dropdowns,
                "Keeps supported dropdown fields dark while their lists are open or closed.",
            ),
            (
                self.dark_editor_border,
                "Darkens the border around Main Menu and world pages, including About, 3D Editor and Convert.",
            ),
            (
                self.save_settings_button,
                "Validates and saves all Dark Mode UI settings.",
            ),
            (
                self.status_button,
                "Records whether dark mode is active, which windows it covers and whether it "
                "starts automatically.",
            ),
            (
                self.scan_button,
                "Lists the controls in the selected windows to help identify areas that still "
                "look light. Window titles and control labels are left out of the log.",
            ),
            (
                self.manage_plugin_files_button,
                "Opens tools to save, back up, import, repair, reset or delete settings. "
                "You can also open the settings or plugin folder.",
            ),
            (
                self.clear_button,
                "Clears the current log. Previously saved log files stay unchanged.",
            ),
            (
                self.apply_dark_button,
                "Applies dark mode to the windows selected under Target scope.",
            ),
            (
                self.restore_button,
                "Restores the original colors and turns off automatic dark mode at startup.",
            ),
            (
                self.save_report_button,
                "Saves the current log as a text file.",
            ),
        )
        for control, tooltip in tooltips:
            self._set_control_tooltip(control, tooltip)

    # ------------------------------------------------------------------
    # Logging and status
    # ------------------------------------------------------------------

    def _set_status(self, text) -> None:
        try:
            self.status.SetLabel(str(text))
            self.status.GetParent().Layout()
        except Exception:
            pass

    def _append_log_text(self, message: str) -> None:
        """Adds one line to the visible console."""
        try:
            self._write_console(message + "\n")
        except Exception:
            pass

    def _append_log_text_from_controller(self, message: str) -> None:
        self._report_lines.append(message)
        self._append_log_text(message)

    def _log(self, message: str = "") -> None:
        try:
            print("[Dark Mode UI] " + message.replace("\n", "\n[Dark Mode UI] "))
        except (OSError, ValueError):
            pass
        self._report_lines.append(message)
        try:
            wx.CallAfter(self._append_log_text, message)
        except Exception:
            self._append_log_text(message)

    # ------------------------------------------------------------------
    # Event handlers
    # ------------------------------------------------------------------

    def _on_limit_field_commit(self, event) -> None:
        try:
            event.Skip()
        except Exception:
            pass
        self._normalize_limit_fields()
        self._on_live_setting_changed(None)

    def _on_live_setting_changed(self, event) -> None:
        """Applies a changed live setting and persists the interface state."""
        if event is not None:
            try:
                event.Skip()
            except Exception:
                pass
        self._configure_controller()
        self._save_current_config(
            enabled_on_editor_load=bool(
                self.apply_on_editor_load.GetValue()
            )
        )
        try:
            if self.controller._theme_active:
                result = self.controller.apply(quiet=True)
                self._log(
                    "Updated dark mode settings: "
                    f"changed={result['changed']}, "
                    f"unchanged={result['unchanged']}, "
                    f"skipped={result['skipped']}, "
                    f"failed={result['failed']}, "
                    f"controls={result['controls']}"
                )
                self._set_status("Settings applied")
            else:
                self._set_status("Settings saved")
        except Exception as exc:
            self._log(f"Live setting update failed: {_diagnostic_error(exc)}")
            self._set_status("Setting update failed")

    def _on_apply_dark_theme(self, _event) -> None:
        """Applies the current theme settings to the active Amulet window."""
        self._normalize_limit_fields()
        self._configure_controller()
        self._set_status("Applying dark mode...")
        self._log("\n=== APPLY DARK MODE ===")
        try:
            result = self.controller.apply(quiet=False)
        except Exception as exc:
            self._log(f"Applying dark mode failed: {_diagnostic_error(exc)}")
            self._set_status("Applying dark mode failed. Review the log.")
            return
        self._save_current_config(
            enabled_on_editor_load=bool(
                self.apply_on_editor_load.GetValue()
            )
        )
        self._log(f"Controls considered: {result['controls']}")
        self._log(f"Controls matching theme: {result['themed']}")
        self._log(f"Colors changed: {result['changed']}")
        self._log(f"Already correct: {result['unchanged']}")
        self._log(f"Skipped: {result['skipped']}")
        self._log(f"Failed: {result['failed']}")
        self._log(
            "Notebook controls styled: "
            f"{result['flatnotebook_touched']}"
        )
        self._log(f"Truncated: {result['truncated']}")
        self._log("=== END APPLY DARK MODE ===")
        self._set_status(
            f"Dark mode applied, {result['changed']} changed"
        )

    def _on_restore_colors(self, _event) -> None:
        """Restores captured control colors and disables automatic theming at editor startup.
        The result is reported even if some controls could not be restored.
        """
        self._configure_controller()
        self._set_status("Restoring saved colors...")
        self._log("\n=== RESTORE SAVED COLORS ===")
        try:
            result = self.controller.restore()
        except Exception as exc:
            self._log(f"Restoring colors failed: {_diagnostic_error(exc)}")
            self._set_status("Restoring colors failed. Review the log.")
            return
        self.apply_on_editor_load.SetValue(False)
        self._save_current_config(enabled_on_editor_load=False)
        self._log(f"Restored saved colors: {result['restored']}")
        self._log(f"Restore failures: {result['failed']}")
        self._log(
            "Automatic theming disabled until dark mode is applied again."
        )
        self._log("=== END RESTORE SAVED COLORS ===")
        self._set_status(
            f"Restored {result['restored']} controls"
        )

    def _on_save_settings(self, _event) -> bool:
        """Saves the current theme options and reports the result in the status bar and log."""
        self._normalize_limit_fields()
        self._configure_controller()
        ok = self._save_current_config(
            enabled_on_editor_load=bool(
                self.apply_on_editor_load.GetValue()
            ),
            log_result=True,
        )
        self._set_status("Settings saved" if ok else "Settings save failed")
        return ok

    def _on_controller_status(self, _event) -> None:
        self._configure_controller()
        self._log("")
        try:
            lines = self.controller.status_lines()
        except Exception as exc:
            self._log(f"Reading theme status failed: {_diagnostic_error(exc)}")
            self._set_status("Reading theme status failed. Review the log.")
            return
        for line in lines:
            self._log(line)
        self._set_status("Theme status added to log")

    def _on_scan_controls(self, _event) -> None:
        """Scans the current window tree and reports theme coverage."""
        self._configure_controller()
        self._set_status("Scanning UI...")
        self._log("\n=== UI CONTROL SCAN ===")
        try:
            roots = self.controller.get_targets()
            controls, truncated = self.controller.walk_windows(
                roots,
                include_hidden=False,
            )
        except Exception as exc:
            self._log(f"Scanning controls failed: {_diagnostic_error(exc)}")
            self._set_status("Scanning controls failed. Review the log.")
            return
        self._log(
            f"Started: {datetime.now().isoformat(timespec='seconds')}"
        )
        self._log(f"Target roots: {len(roots)}")
        for root in roots:
            self._log(
                "  Root: "
                f"{self.controller._report_control(root)} | "
                f"size={self.controller._safe_size(root)}"
            )
        self._log(f"Controls scanned: {len(controls)}")
        self._log(f"Truncated: {truncated}")

        class_counts = collections.Counter(
            self.controller._report_control(window)
            for _, window in controls
        )
        self._log("Class counts:")
        for class_name, count in class_counts.most_common():
            self._log(f"  {count:4d}  {class_name}")

        self._log("")
        self._log("Control tree:")
        for depth, window in controls:
            indent = "  " * depth
            class_name = self.controller._report_control(window)
            bg = self.controller._safe_color_text(
                self.controller._safe_get_bg(window)
            )
            fg = self.controller._safe_color_text(
                self.controller._safe_get_fg(window)
            )
            shown = self.controller._safe_is_shown(window)
            size = self.controller._safe_size(window)
            children = len(self.controller._safe_children(window))
            canvas_note = (
                " | canvas-like"
                if self.controller._looks_like_canvas(window)
                else ""
            )
            self._log(
                f"{indent}{class_name} | "
                f"bg={bg} | fg={fg} | shown={shown} | "
                f"size={size} | children={children}{canvas_note}"
            )
        self._log("=== END UI CONTROL SCAN ===")
        self._set_status(
            f"Scanned {len(controls)} controls"
        )

    def _on_clear_log(self, _event) -> None:
        self._report_lines = []
        try:
            self._write_console("")
        except Exception:
            pass
        self._set_status("Log cleared")

    def _show_manage_plugin_files_dialog(self, save_size):
        """Returns the chosen file action or None when the window closes without a choice."""
        dialog = DarkActionPickerDialog(
            self._plugin_window,
            _file_actions(),
            initial_size=self._manage_dialog_size,
            on_size_changed=self._remember_manage_dialog_size,
        )
        try:
            result = dialog.ShowModal()
            self._remember_manage_dialog_size(dialog)
            if save_size and (result != wx.ID_OK or dialog.GetSelection() != "save"):
                self._save_current_config()
            if result != wx.ID_OK:
                return None
            return dialog.GetSelection()
        finally:
            dialog.Destroy()

    def _open_directory(self, directory, label):
        """Opens a local directory and reports any platform error."""
        try:
            directory = Path(directory)
            directory.mkdir(parents=True, exist_ok=True)
            if not wx.LaunchDefaultApplication(str(directory)):
                raise OSError("No application opened the folder.")
            self._log(f"Opened {label}.")
            self._set_status(f"{label.capitalize()} opened")
            return True
        except Exception as exc:
            self._show_message(
                f"Could not open the {label}.\n\nReason: {exc}",
                "Open Failed",
                wx.OK,
            )
            self._set_status(f"Could not open {label}")
            return False

    def _reset_saved_settings(self) -> None:
        """Rewrites the active config with current plugin defaults."""
        if self._show_message(
            "Reset all Dark Mode UI settings to their defaults?\n\n"
            "This replaces the settings in your saved file.",
            "Reset saved settings?",
            wx.YES_NO | wx.NO_DEFAULT,
        ) != wx.ID_YES:
            return

        defaults = _default_config()
        ok, detail = _save_config(defaults)
        if not ok:
            self._show_message(
                f"The settings could not be reset.\n\nReason: {detail}",
                "Reset Failed",
                wx.OK,
            )
            self._set_status("Settings reset failed")
            return

        self._apply_config_data(defaults, resize_window=True)
        self._log("Reset settings.")
        self._set_status("Settings reset to defaults")
        self._show_message(
            "Dark Mode UI settings were reset successfully.",
            "Dark Mode UI",
            wx.OK,
        )

    def _repair_existing_config(self) -> None:
        """Repairs supported errors in the active config and checks the resulting settings."""
        path = _config_path()
        if not path.is_file():
            self._show_message(
                "No active Dark Mode UI settings file was found.",
                "Dark Mode UI",
                wx.OK,
            )
            return

        try:
            content = _read_config_text(path)
        except Exception as exc:
            self._show_message(
                f"The settings file could not be read.\n\nReason: {exc}",
                "Repair Failed",
                wx.OK,
            )
            return

        recovered, repairs = self._attempt_parse_repaired_config(content)
        if (
            recovered is None
            or not self._config_has_recognized_structure(recovered)
        ):
            self._show_message(
                "The settings file could not be repaired safely.\n\n"
                "No changes were made. Check the file for typing errors or import a saved backup.",
                "Repair Failed",
                wx.OK,
            )
            return

        lines = [
            "Repair the Dark Mode UI settings file?",
            "",
            "The plugin checks the settings it recognizes before applying them.",
            "Other entries stay in the file.",
            "Missing settings return to their defaults.",
            "The original file changes only after the repaired file is complete.",
        ]
        if repairs:
            lines.extend(
                ["", "Detected repairs:", *[f"• {item}" for item in repairs]]
            )
        else:
            lines.extend(
                [
                    "",
                    "The file is readable. The plugin can check the values and fill in missing settings.",
                ]
            )

        if self._show_message(
            "\n".join(lines),
            "Repair settings file?",
            wx.YES_NO | wx.NO_DEFAULT,
        ) != wx.ID_YES:
            return

        normalized = _normalize_config_data(recovered)
        try:
            _write_config_atomically(path, normalized)
        except Exception as exc:
            self._show_message(
                f"The repaired settings file could not be written.\n\n"
                f"Reason: {exc}",
                "Repair Failed",
                wx.OK,
            )
            return

        self._apply_config_data(normalized, resize_window=True)
        self._log("Repaired settings file.")
        self._set_status("Settings file repaired")
        self._show_message(
            "The settings file was repaired and reloaded successfully.",
            "Dark Mode UI",
            wx.OK,
        )

    def _choose_config_path(self, *, export: bool) -> Optional[Path]:
        """Import requires an existing file. Export asks before replacing a backup."""
        dialog = wx.FileDialog(
            self._plugin_window,
            "Export Dark Mode UI settings" if export else "Import Dark Mode UI settings",
            defaultFile=CONFIG_FILE_NAME if export else "",
            wildcard="Dark Mode UI config (*.config)|*.config|All files (*.*)|*.*",
            style=(wx.FD_SAVE | wx.FD_OVERWRITE_PROMPT) if export else (wx.FD_OPEN | wx.FD_FILE_MUST_EXIST),
        )
        try:
            if dialog.ShowModal() != wx.ID_OK:
                return None
            return Path(dialog.GetPath())
        finally:
            dialog.Destroy()

    def _import_settings_config(self) -> None:
        """Checks a settings backup before saving it and applying the options the plugin recognizes."""
        source_path = self._choose_config_path(export=False)
        if source_path is None:
            return

        data, error = self._read_config_file(source_path)
        if data is None:
            self._show_message(
                f"The selected settings file could not be imported.\n\n"
                f"Reason: {error or 'Invalid file'}",
                "Import Failed",
                wx.OK,
            )
            return

        normalized = _normalize_config_data(data)
        try:
            _write_config_atomically(_config_path(), normalized)
        except Exception as exc:
            self._show_message(
                "The selected settings were valid, but the active settings file "
                f"could not be written. The visible settings were not changed.\n\nReason: {exc}",
                "Import Failed",
                wx.OK,
            )
            return

        self._apply_config_data(normalized, resize_window=True)
        self._log("Imported settings.")
        self._set_status("Settings imported")
        self._show_message(
            "Settings imported successfully.",
            "Dark Mode UI",
            wx.OK,
        )

    def _export_settings_config(self) -> None:
        """Saves a backup of the current settings without changing which file the plugin uses."""
        active_path = _config_path()
        existing = None
        if active_path.is_file():
            existing, error = self._read_config_file(active_path)
            if existing is None:
                self._show_message(
                    "The active settings file could not be read. Exporting now could leave "
                    "saved settings out of your backup.\n\n"
                    "Check that the file is accessible or try Repair settings file before exporting again."
                    f"\n\nReason: {error}",
                    "Export Failed",
                    wx.OK,
                )
                return

        destination = self._choose_config_path(export=True)
        if destination is None:
            return

        export_data = dict(existing) if isinstance(existing, dict) else {}
        export_data.update(self._current_config())
        export_data = _normalize_config_data(export_data)
        try:
            _write_config_atomically(destination, export_data)
        except Exception as exc:
            self._show_message(
                f"Could not export the settings file.\n\nReason: {exc}",
                "Export Failed",
                wx.OK,
            )
            return

        self._log("Exported settings.")
        self._set_status("Settings exported")
        self._show_message(
            "Settings exported successfully.",
            "Dark Mode UI",
            wx.OK,
        )

    def _delete_settings_config(self) -> None:
        """Deletes the active config and restores visible defaults."""
        if self._show_message(
            "Delete Dark Mode UI.config?\n\n"
            "The plugin will use its default settings. Your worlds and the plugin stay in place.",
            "Delete Dark Mode UI settings?",
            wx.YES_NO | wx.NO_DEFAULT,
        ) != wx.ID_YES:
            return

        path = _config_path()
        try:
            if path.is_file():
                path.unlink()
        except Exception as exc:
            self._show_message(
                f"The settings file could not be deleted.\n\nReason: {exc}",
                "Delete Failed",
                wx.OK,
            )
            return

        defaults = _default_config()
        self._apply_config_data(defaults, resize_window=True)
        self._log("Deleted settings file.")
        self._set_status("Settings file deleted and defaults restored")
        self._show_message(
            "Dark Mode UI.config was deleted. The plugin is using its default settings.",
            "Dark Mode UI",
            wx.OK,
        )

    def _manage_plugin_files(self, _event) -> None:
        """Returns to Manage Plugin Files after each action until the user closes it."""
        save_size = True
        while True:
            action = self._show_manage_plugin_files_dialog(save_size)
            if action is None:
                return
            self._run_file_action(action)
            # Showing the menu again must not recreate a settings file the user just deleted.
            try:
                save_size = _config_path().is_file()
            except OSError:
                save_size = False

    def _run_file_action(self, action):
        """Runs one choice. Cancelling a prompt ends only that action."""
        if action == "save":
            if self._on_save_settings(None):
                self._show_message("Current settings were saved successfully.", "Dark Mode UI")
        elif action == "plugin":
            self._open_directory(Path(__file__).resolve().parent, "plugin folder")
        elif action == "settings":
            self._open_directory(_config_path().parent, "settings folder")
        elif action == "reset":
            self._reset_saved_settings()
        elif action == "repair":
            self._repair_existing_config()
        elif action == "import":
            self._import_settings_config()
        elif action == "export":
            self._export_settings_config()
        elif action == "delete":
            self._delete_settings_config()

    def _on_save_report(self, _event) -> None:
        """Saves the current log to a text file the user chooses."""
        report = "\n".join(self._report_lines).strip()
        if not report:
            self._show_message(
                "No log is available yet.",
                "No Log",
                wx.OK,
            )
            return

        default_name = (
            "Dark Mode UI; "
            + datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
            + ".txt"
        )
        with wx.FileDialog(
            self._plugin_window,
            message="Save Dark Mode UI log",
            defaultFile=default_name,
            wildcard=(
                "Text files (*.txt)|*.txt|All files (*.*)|*.*"
            ),
            style=wx.FD_SAVE | wx.FD_OVERWRITE_PROMPT,
        ) as dialog:
            if dialog.ShowModal() != wx.ID_OK:
                return
            try:
                Path(dialog.GetPath()).write_text(
                    report + "\n",
                    encoding="utf-8",
                    newline="\n",
                )
                self._log("Saved log.")
                self._set_status("Log saved")
            except Exception as exc:
                self._show_message(
                    f"Failed to save log:\n{exc}",
                    "Save Failed",
                    wx.OK,
                )
                self._set_status("Log save failed")

    def _show_message(self, message, caption, style=wx.OK):
        """Shows a message with the plugin's colors and returns the button the user chose."""
        dialog = DarkMessageDialog(
            self._plugin_window,
            message,
            caption,
            style,
        )
        try:
            return dialog.ShowModal()
        finally:
            try:
                dialog.Destroy()
            except Exception:
                pass

    def _on_host_destroy(self, event) -> None:
        """Closes the floating window and detaches host-owned state safely."""
        try:
            if event.GetEventObject() is not self:
                event.Skip()
                return
        except Exception:
            pass

        self._destroying = True
        self._hide_control_help()
        self._hide_console_help()
        self._remember_window_size()
        try:
            self._save_current_config()
        except Exception:
            pass

        for help_name in (
            "_control_help_window",
            "_console_help_window",
        ):
            window = getattr(self, help_name, None)
            setattr(self, help_name, None)
            if window is not None:
                try:
                    window.Destroy()
                except Exception:
                    pass

        window = self._plugin_window
        self._plugin_window = None
        if window is not None:
            window.destroy_for_host()
        event.Skip()


# Amulet discovers this module-level operation registration directly.
export = dict(name="Dark Mode UI", operation=PluginClassName)

# Editor-load theming is scheduled independently of opening the operation panel.
_schedule_editor_load_apply()
