"""GPU architecture list and detail pages."""

from typing import List, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QHBoxLayout, QLabel, QListWidget, QPushButton, QVBoxLayout, QWidget,
)

from drstool_core.models import GPUArch

from .i18n import tr
from .favorites import FAVS
from .lookup import arch_by_code, arch_rank, detect_real_arch
from .setting_editor import EDITOR_TITLE_SS
from .theme import BODY_SS, btn_ss, HINT_SS, LABEL_SS, PATH_SS
from .widgets import make_header_item, make_list_item, Notice, setup_sidebar_list


# ============================================================================
# Arch List - Same style as Settings List
# ============================================================================

class ArchListWidget(QListWidget):
    """List of GPU architectures, drawn by the shared SidebarDelegate."""
    arch_selected = Signal(object)  # emits GPUArch

    def __init__(self):
        super().__init__()
        self.setSelectionMode(QListWidget.SingleSelection)
        # Selecting an arch APPLIES the spoof, so only explicit actions may do it:
        # a click, or Enter / double-click. currentItemChanged also fires when the
        # list merely gets focus (Qt makes the first row - Kepler - current) or on
        # arrow keys, which silently replaced e.g. an RTX 50 spoof with GK100.
        self.itemClicked.connect(self._on_item_clicked)
        self.itemActivated.connect(self._on_item_clicked)
        setup_sidebar_list(self)

    def populate(self, archs: List[GPUArch], selected_arch: Optional[GPUArch],
                 only_set: bool = False, only_fav: bool = False):
        """Fill the list with architecture items, highlighting the selected one."""
        # Block currentItemChanged for the rebuild - clear()+re-add can fire
        # spurious selection-changed signals we don't want driving navigation.
        self.blockSignals(True)
        self.clear()
        self.addItem(make_header_item(tr("GPU architectures"), 1 if selected_arch else 0))
        real = detect_real_arch()
        for arch in archs:
            is_sel = bool(selected_arch and arch.code == selected_arch.code)
            if only_set and not is_sel:
                continue
            if only_fav and not FAVS.is_fav("arch", arch.code):
                continue
            mine = arch.code == real
            item = make_list_item(f"{arch.name}  ·  {arch.arch}" + (tr("  (your GPU)") if mine else ""), arch,
                                  is_set=is_sel, value=arch.code,
                                  fav=FAVS.is_fav("arch", arch.code))
            if mine:
                item.setToolTip(tr("This is the generation of the NVIDIA card in this machine — "
                                "spoofing it changes nothing."))
            self.addItem(item)
            if is_sel:
                self.setCurrentItem(item)   # keyboard focus starts here, not on the first row
        self.blockSignals(False)

    def _on_item_clicked(self, item):
        arch = item.data(Qt.UserRole)
        if arch:
            self.arch_selected.emit(arch)


# ============================================================================
# Arch Detail - Shows info and a Clear button (similar to SettingEditor)
# ============================================================================

class ArchDetailWidget(QWidget):
    """Detail view for a selected architecture, with a Clear button."""
    clear_requested = Signal()

    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setSpacing(10)
        layout.setContentsMargins(0, 0, 0, 0)

        crumb = QLabel(tr("GPU Arch") + "  \u203a  DXVK_NVAPI_GPU_ARCH")
        crumb.setStyleSheet(HINT_SS)
        layout.addWidget(crumb)

        head = QHBoxLayout()
        self._name_label = QLabel()
        self._name_label.setStyleSheet(EDITOR_TITLE_SS)
        self._name_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        head.addWidget(self._name_label, 1)
        self._clear_btn = QPushButton(tr("Clear"))
        self._clear_btn.setToolTip(tr("Stop spoofing — report the real GPU"))
        self._clear_btn.setCursor(Qt.PointingHandCursor)
        self._clear_btn.clicked.connect(self.clear_requested)
        self._clear_btn.setStyleSheet(btn_ss("danger", "sm"))
        head.addWidget(self._clear_btn, 0, Qt.AlignVCenter)
        layout.addLayout(head)

        spec = QHBoxLayout()
        spec.setSpacing(16)
        self._arch_label = QLabel()
        self._arch_label.setStyleSheet(LABEL_SS)
        self._code_label = QLabel()
        self._code_label.setStyleSheet(PATH_SS)
        for lab in (self._arch_label, self._code_label):
            lab.setTextInteractionFlags(Qt.TextSelectableByMouse)
            spec.addWidget(lab)
        spec.addStretch(1)
        layout.addLayout(spec)
        layout.addSpacing(4)

        self._desc_label = QLabel(
            tr("Makes DXVK-NVAPI report this architecture instead of your real "
            "GPU's (DXVK_NVAPI_GPU_ARCH). It is a spoof meant for "
            "troubleshooting or unlocking features a game gates on a newer "
            "generation — leave it unset to report the real card.")
        )
        self._desc_label.setWordWrap(True)
        self._desc_label.setStyleSheet(BODY_SS)
        layout.addWidget(self._desc_label)

        # how the spoof compares with the card in this machine
        self._rel = Notice()
        self._rel.hide()
        layout.addSpacing(4)
        layout.addWidget(self._rel)

        layout.addStretch()

    def set_arch(self, arch: Optional[GPUArch]):
        """Update the detail view with the given architecture (or clear it)."""
        if arch:
            self._name_label.setText(arch.name)
            self._arch_label.setText(tr('Architecture: {value_1}').format(value_1=arch.arch))
            self._code_label.setText(tr('Code: {value_1}  ·  Example: {value_2}').format(value_1=arch.code,
                                        value_2=arch.example))
            self._clear_btn.show()
            real = detect_real_arch()
            ra = arch_by_code(real)
            if ra is None:
                self._rel.hide()
            else:
                card = f"{ra.name} ({ra.arch})"
                if real == arch.code:
                    self._rel.set_notice("info", tr("Your card is {card}: this spoof is identical to what "
                                                    "dxvk-nvapi already reports.").format(card=card))
                elif arch_rank(arch.code) > arch_rank(real):
                    self._rel.set_notice("warn", tr("Newer than your {card}. Games may switch on features this "
                                                    "hardware lacks (frame generation, newer DLSS paths) and "
                                                    "crash or render black.").format(card=card))
                else:
                    self._rel.set_notice("info", tr("Older than your {card}. Games may hide DLSS / Frame "
                                                    "Generation / Reflex: a workaround for titles that misbehave "
                                                    "on new generations.").format(card=card))
                self._rel.show()
        else:
            self._name_label.setText("")
            self._arch_label.setText("")
            self._code_label.setText("")
            self._clear_btn.hide()
            self._rel.hide()
