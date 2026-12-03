"""Features: turn off what you don't use. Helpers stop running, extras stop drawing; nothing is uninstalled."""

import json

from gi.repository import Adw

from ... import features as F
from .. import rows
from ..util import lennox_bin, run_async


class Page:
    def __init__(self, ctx):
        self.ctx = ctx
        store = ctx.store
        page = Adw.PreferencesPage()

        now = Adw.PreferencesGroup(
            title="Make Lennox lighter",
            description="Turn off what you don't use: less memory, a longer battery. Nothing is uninstalled, every "
                        "switch brings its feature back.")
        self.memory = rows.info_row("Lennox's helpers use", "…")
        now.add(self.memory)
        self.slim_row = rows.button_row("Slim mode", "Every extra off at once (heat alerts stay on). One click undoes it.",
                                        "Go slim", self._slim, "weather-few-clouds-symbolic")
        now.add(self.slim_row)
        page.add(now)

        helpers = Adw.PreferencesGroup(title="Background helpers",
                                       description="These run all the time while they are on.")
        self.helper_rows = {}
        for hid, (title, what, _paths, _cmd, _text) in F.HELPERS.items():
            row = Adw.SwitchRow(title=title, subtitle=what)
            row.set_active(F.helper_on(hid, store.data))
            row.connect("notify::active", self._toggle, hid)
            helpers.add(row)
            self.helper_rows[hid] = row
        store.connect("changed", lambda _s, _path: self._sync_rows())
        page.add(helpers)

        extras = Adw.PreferencesGroup(title="Desktop extras", description="How the desktop looks and greets you.")
        for path, title in F.EXTRAS:
            extras.add(rows.switch_row(store, path, title))
        page.add(extras)

        self.widget = page
        self.refresh()

    def _toggle(self, row, _param, hid):
        if row.get_active() == F.helper_on(hid, self.ctx.store.data):
            return
        for path, value in F.switch_values(hid, row.get_active()).items():
            self.ctx.store.set(path, value)

    def _sync_rows(self):
        for hid, row in self.helper_rows.items():
            on = F.helper_on(hid, self.ctx.store.data)
            if row.get_active() != on:
                row.set_active(on)

    def _slim(self):
        store = self.ctx.store
        store.flush_now()
        changed = F.unslim() if F.is_slim() else F.slim()
        store.reload()
        for path in F.SLIM:
            store.emit("changed", path)
        if changed:
            run_async([lennox_bin("lennox-apply"), *F.apply_parts(changed)])
        self.ctx.toast("Slim mode on" if F.is_slim() else "Back as it was before slim mode")
        self.refresh()

    def _got(self, ok, out, _err):
        try:
            data = json.loads(out)
        except ValueError:
            return
        self.memory.value_label.set_label(f"{data['memory_mb']}\u00a0MB")
        for h in data["helpers"]:
            row = self.helper_rows.get(h["id"])
            if row is None:
                continue
            what = F.HELPERS[h["id"]][1]
            if not h["available"]:
                row.set_sensitive(False)
                row.set_subtitle(what + " · not installed")
            else:
                row.set_subtitle(what + (f" · {h['memory_mb']} MB" if h["running"] and h["memory_mb"] else ""))

    def refresh(self):
        slim = F.is_slim()
        self.slim_row.set_title("Slim mode is on" if slim else "Slim mode")
        self.slim_row.button.set_label("Undo" if slim else "Go slim")
        run_async([lennox_bin("lennox-features"), "--json"], self._got)

