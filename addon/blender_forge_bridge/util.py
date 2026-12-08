"""Small bpy utilities shared by commands and helpers."""
import contextlib

import bpy


def find_ui(area_type="VIEW_3D"):
    """Return (window, area, region) for the first matching area, or None."""
    for win in bpy.context.window_manager.windows:
        for area in win.screen.areas:
            if area_type is None or area.type == area_type:
                region = next((r for r in area.regions if r.type == "WINDOW"), None)
                if region:
                    return win, area, region
    return None


@contextlib.contextmanager
def ui_override(area_type="VIEW_3D"):
    """Run operators that need UI context: `with ui_override('VIEW_3D') as ui:`.

    Yields (window, area, region), or None if no such area exists (then the
    body still runs without an override).
    """
    found = find_ui(area_type)
    if found is None:
        wins = list(bpy.context.window_manager.windows)
        if wins:
            with bpy.context.temp_override(window=wins[0]):
                yield None
            return
        yield None
        return
    win, area, region = found
    with bpy.context.temp_override(window=win, area=area, region=region):
        yield found


def version():
    return tuple(bpy.app.version)
