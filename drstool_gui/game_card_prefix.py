"""Game card: winetricks and the prefix tools (winecfg, stop, back up, reset)."""

import re
import time
from pathlib import Path

from .base import winetricks
from .i18n import tr
from .toasts import toast


class PrefixMixin:
    """Prefix actions of GameCardWidget."""

    def _open_tricks(self, suggest=None):
        if self.game is None or self.game.prefix is None or winetricks is None:
            return
        from .winetricks_dialog import WinetricksDialog
        from drstool_core.prefix_map import other_games
        games = getattr(getattr(self._win(), "_games_list", None), "games", None) or []
        shared = [g["name"] for g in other_games(games, self.game)]
        WinetricksDialog(self.game.prefix, self.game.name, self, suggest=suggest, game=self.game,
                         shared_with=shared).exec()
        self.reload()                      # the log / DLL tiles may have changed

    def _prefix_menu(self):
        from PySide6.QtGui import QCursor
        from PySide6.QtWidgets import QMenu
        if self.game is None or self.game.prefix is None:
            toast(tr("This game has no Wine prefix"), "info")
            return
        m = QMenu(self)
        for label, act in (("winecfg", "winecfg"), ("Registry editor (regedit)", "regedit"),
                           ("Stop wineserver (wineserver -k)", "kill")):
            m.addAction(tr(label)).triggered.connect(lambda _c=False, a=act: self._prefix_run(a))
        m.addSeparator()
        m.addAction(tr("Back up prefix (.tar.gz)…")).triggered.connect(self._prefix_backup)
        m.addAction(tr("Reset prefix…")).triggered.connect(self._prefix_reset)
        m.exec(QCursor.pos())

    def _prefix_run(self, action: str, then=None):
        """Start a prefix tool; `then` is called once it has ended (not when the user cancels or
        the tool cannot be started; the latter is reported)."""
        from PySide6.QtCore import QProcess, QProcessEnvironment
        from .winetricks_dialog import choose_prefix_runner
        accepted, runner = choose_prefix_runner(self.game, self)
        if not accepted:
            return
        try:
            plan = winetricks.prefix_command(self.game.prefix, action, runner=runner)
        except (RuntimeError, ValueError) as ex:
            toast(str(ex), "error")
            return
        proc = QProcess(self)
        env = QProcessEnvironment.systemEnvironment()
        for k, v in plan.env.items():
            env.insert(k, v)
        proc.setProcessEnvironment(env)
        name = self.game.name

        def failed(err):
            if err == QProcess.FailedToStart:       # finished() never comes in this case
                toast(tr("Could not start {value_1}").format(value_1=plan.argv[0]), "error")
                proc.deleteLater()
        proc.errorOccurred.connect(failed)
        proc.finished.connect(proc.deleteLater)
        if then is not None:
            proc.finished.connect(lambda *_: then())
        proc.started.connect(lambda: toast(tr('{value_1}: {value_2} started').format(
            value_1=name, value_2=' '.join(plan.argv[1:]) or action), "info"))
        proc.start(plan.argv[0], plan.argv[1:])

    def _prefix_backup(self):
        from PySide6.QtCore import QProcess
        pfx = self.game.prefix
        dest = Path.home() / ".local/share/drstool/prefix-backups"
        try:
            dest.mkdir(parents=True, exist_ok=True)
        except OSError as ex:
            toast(tr('Prefix backup failed: {value_1}').format(value_1=ex), "error", 8000)
            return
        out = dest / f"{re.sub(r'[^A-Za-z0-9._-]+', '_', self.game.name)}-{time.strftime('%Y%m%d-%H%M%S')}.tar.gz"
        proc = QProcess(self)

        def ended(code, status):
            if code == 0 and status == QProcess.NormalExit:
                toast(tr('Prefix backed up to {value_1}').format(value_1=out), "ok", 8000)
            elif code == 1 and status == QProcess.NormalExit:     # tar: a file changed while read
                toast(tr('Prefix backed up to {value_1}, but some files changed meanwhile. Close the game and '
                         'repeat it to be sure.').format(value_1=out), "warn", 9000)
            else:
                out.unlink(missing_ok=True)         # a cut-off archive must not pass for a backup
                toast(tr('Prefix backup failed (tar exit {value_1})').format(value_1=code), "error", 8000)

        def failed(err):
            if err == QProcess.FailedToStart:
                toast(tr("Could not start {value_1}").format(value_1="tar"), "error")
                proc.deleteLater()
        proc.errorOccurred.connect(failed)
        proc.finished.connect(ended)
        proc.finished.connect(proc.deleteLater)
        proc.start("tar", ["-czf", str(out), "-C", str(pfx.parent), pfx.name])
        toast(tr('Backing up {value_1} …').format(value_1=pfx), "info")

    def _prefix_reset(self):
        from PySide6.QtWidgets import QMessageBox
        pfx = self.game.prefix
        aside = pfx.with_name(f"{pfx.name}.drstool-reset-{time.strftime('%Y%m%d-%H%M%S')}")
        if QMessageBox.question(
                self, tr("Reset prefix"),
                tr('Move the prefix aside so the launcher creates a fresh one on the next start?\n\n{value_1}\n→ {value_2}\n\nSaves inside the prefix stay in the moved folder; rename it back to undo.').format(value_1=pfx,
                   value_2=aside.name), QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return

        def move():
            try:
                pfx.rename(aside)
            except OSError as ex:
                toast(tr('Reset failed: {value_1}').format(value_1=ex), "error")
                return
            toast(tr('Prefix moved to {value_1}').format(value_1=aside), "ok", 8000)
            self.reload()
        # Only once wineserver is gone: moving a prefix that is still in use splits it in two.
        self._prefix_run("kill", then=move)

    def _fixes(self) -> list:
        """Libraries the last log asks for that the prefix does not have yet -> [(verb, why)]."""
        pfx = self.game.prefix if self.game is not None else None
        if pfx is None or winetricks is None:
            return []
        have = winetricks.installed_verbs(pfx)
        return [(v, w) for v, w in (self._info.get("log") or {}).get("fixes", []) if v not in have]
