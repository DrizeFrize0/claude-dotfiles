"""App Store: the store is its own app now (lennox-store). This page opens it."""

from gi.repository import Adw

from .. import rows
from ..util import lennox_bin, run_async


class Page:
    def __init__(self, ctx):
        self.ctx = ctx
        page = Adw.PreferencesPage()
        store = Adw.PreferencesGroup(
            title="App Store",
            description="Browse apps by category, see screenshots, and install, update or remove them. Flathub, Arch "
                        "and the AUR in one place. Also in the app menu (SUPER) as App Store.")
        store.add(rows.button_row("Explore apps", "Today's pick, categories and hand-picked apps", "Open",
                                  lambda: self._open(), "system-software-install-symbolic", suggested=True))
        store.add(rows.button_row("Your apps", "Everything installed, with Open and Remove", "Show",
                                  lambda: self._open("--page", "installed"), "view-grid-symbolic"))
        store.add(rows.button_row("Updates", "What's waiting, and Update everything", "Show",
                                  lambda: self._open("--page", "updates"), "software-update-available-symbolic"))
        page.add(store)
        self.widget = page

    def _open(self, *args):
        run_async([lennox_bin("lennox-store"), *args])

    def refresh(self):
        pass
