"""Shared pieces of the Extra Tools pages: button factory, group styles, navigation list."""

from typing import Dict, Optional, TYPE_CHECKING

from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QColor, QFontMetrics, QPainter
from PySide6.QtWidgets import QListWidget, QListWidgetItem, QPushButton, QStyle

from .theme import APPEARANCE, btn_ss, DENSITY_ROWS, T
from .i18n import tr
from .icons import paint_icon
from .widgets import (
    make_header_item, make_list_item, ROLE_KIND, setup_sidebar_list, SidebarDelegate,
)

if TYPE_CHECKING:
    from .extra_tools import ExtraToolsWidget


# Shared button factory. The colour arguments are kept for the many existing
# call sites; they are mapped onto the design system's roles.
def _tool_btn(label: str, bg="", border="", fg="", bold=False) -> QPushButton:
    btn = QPushButton(label)
    btn.setCursor(Qt.PointingHandCursor)
    blob = f"{bg}{border}{fg}".lower()
    if any(k in blob for k in ("#26330f", "#76b900", "#4a7300", "#1d2a10")):
        btn.setStyleSheet(btn_ss("primary"))
    elif any(k in blob for k in ("#3a1010", "#7a2020", "#e07070", T["danger"])):
        btn.setStyleSheet(btn_ss("danger"))
    elif any(k in blob for k in ("#33270f", T["warn"].lower())):
        btn.setStyleSheet(btn_ss("warn"))
    else:
        btn.setStyleSheet(btn_ss("default"))
    return btn


# Extra Tools navigation: (section, tab title, icon, what it does)
TOOL_NAV = [
    ("Build & install", "vk_flip_meter", "timer", "Frame-pacing Vulkan layer · build + live tuning"),
    ("Build & install", "lutris-game-tune", "gauge", "System tuner: governor, ASPM, C-states, CCD"),
    ("Build & install", "DLL Manager", "package", "DLSS / Streamline / DXVK / vkd3d / nvapi in every game"),
    ("Build & install", "Tool Manager", "download", "Download Proton / Wine / DXVK / vkd3d"),
    ("Diagnose", "Linter", "check-circle", "Contradictions in the current config"),
    ("Diagnose", "System", "monitor", "Driver, session, Vulkan extensions"),
    ("Diagnose", "Diagnostics", "report", "Read-only platform and transaction status"),
    ("Diagnose", "Recovery Center", "restore", "Inventory and safe recovery workflows"),
    ("Diagnose", "Live process", "eye", "Did the env / DLLs reach the game?"),
    ("Diagnose", "Logs", "lines", "Proton / DXVK logs, known failures"),
    ("Diagnose", "Frametime", "wave", "MangoHud / FLM CSV, A/B compare"),
    ("Diagnose", "Cache", "database", "Shader & pipeline caches"),
    ("Overlays", "MangoHud", "layout", "HUD config builder"),
    ("Overlays", "vkBasalt", "contrast", "Post-processing effect chain"),
    ("Knowledge", "Game hints", "book", "ProtonDB + PCGamingWiki per game"),
    ("Knowledge", "Community tips", "users", "User-reported settings (at own risk)"),
    ("Knowledge", "Upstream drift", "compare", "Catalog vs. upstream sources"),
]
ROLE_ICON = Qt.UserRole + 31
ROLE_ALERT = Qt.UserRole + 32


class ToolNavDelegate(SidebarDelegate):
    """Icon + title, one line per tool; what the tool does is in the tooltip."""

    def paint(self, p: QPainter, option, index):
        if (index.data(ROLE_KIND) or "item") == "header":
            return super().paint(p, option, index)
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        selected = bool(option.state & QStyle.State_Selected)
        hovered = bool(option.state & QStyle.State_MouseOver)
        r = self.paint_row(p, option)
        paint_icon(p, index.data(ROLE_ICON) or "dot", QRect(r.left() + 10, r.center().y() - 7, 16, 16),
                   T["accent"] if selected else T["muted"], 1.9)
        tx = r.left() + 36
        tw = r.right() - tx - 22
        p.setFont(option.font)
        p.setPen(QColor(T["text"] if selected or hovered else T["text2"]))
        p.drawText(QRect(tx, r.top(), tw, r.height()), Qt.AlignLeft | Qt.AlignVCenter,
                   QFontMetrics(option.font).elidedText(index.data(Qt.DisplayRole) or "", Qt.ElideRight, tw))
        if index.data(ROLE_ALERT):
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(T["warn"]))
            p.drawEllipse(QRect(r.right() - 16, r.center().y() - 3, 7, 7))
        p.restore()


def make_tool_item(title: str, icon: str, sub: str = "") -> QListWidgetItem:
    it = make_list_item(tr(title), title)
    it.setData(ROLE_ICON, icon)
    it.setToolTip(tr(sub) if sub else "")
    return it


class ExtraToolsSidebarWidget(QListWidget):
    """Left-sidebar navigation for the Extra Tools tab (replaces the old
    13-tab strip and the static text column next to it)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        setup_sidebar_list(self)
        self.setItemDelegate(ToolNavDelegate(self))
        self._tools: Optional["ExtraToolsWidget"] = None
        self._by_title: Dict[str, QListWidgetItem] = {}
        section = None
        for sec, title, icon, sub in TOOL_NAV:
            if sec != section:
                section = sec
                self.addItem(make_header_item(tr(sec)))
            it = make_tool_item(title, icon, sub)
            self.addItem(it)
            self._by_title[title] = it
        self.currentItemChanged.connect(self._go)

    def bind(self, tools: "ExtraToolsWidget"):
        self._tools = tools
        # Any tool tab not listed above still gets an entry, so nothing is unreachable.
        extra = [t for t in tools.tab_titles() if t not in self._by_title]
        if extra:
            self.addItem(make_header_item(tr("More")))
            for t in extra:
                it = make_tool_item(t, "dot")
                self.addItem(it)
                self._by_title[t] = it
        tools._tabs.currentChanged.connect(self._sync)
        tools.cache.stale_changed.connect(lambda st: self.set_alert("Cache", st))
        self._sync(tools._tabs.currentIndex())

    def set_alert(self, title: str, on: bool):
        it = self._by_title.get(title)
        if it is not None:
            it.setData(ROLE_ALERT, on)

    def _go(self, cur, _prev=None):
        if cur is not None and self._tools is not None and cur.data(Qt.UserRole):
            self._tools.show_tab(cur.data(Qt.UserRole))

    def _sync(self, idx: int):
        if self._tools is None:
            return
        title = self._tools._tabs.tabText(idx).replace(" \u26a0", "")
        it = self._by_title.get(title)
        if it is not None and it is not self.currentItem():
            self.blockSignals(True)
            self.setCurrentItem(it)
            self.blockSignals(False)


ToolNavDelegate.ITEM_H = DENSITY_ROWS[APPEARANCE["density"]][2]
