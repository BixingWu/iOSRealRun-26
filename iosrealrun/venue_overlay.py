"""Map styles and venue outlines shared by the route editor and replay map."""

from pathlib import Path

from PySide6.QtCore import Signal
from PySide6.QtGui import QActionGroup
from PySide6.QtWidgets import QApplication, QMenu, QPushButton, QFileDialog

from iosrealrun.map_picker import TILE_SIZE, _project, _wrapped_delta
from iosrealrun.map_styles import MAP_STYLES
from iosrealrun.venue_registration import Registration, load_venues, merge_venues, read_locations


class VenueOverlay(QPushButton):
    alignmentChanged = Signal(str)
    mapStyleChanged = Signal(str)
    visibilityChanged = Signal(bool)

    def __init__(self, canvas, venues=None, alignment_dir=None):
        super().__init__()
        self.canvas = canvas
        self.alignment_dir = alignment_dir
        self.entries = {v.title: v for v in (load_venues() if venues is None else venues)}
        self.selected = None
        self.show_outline = True
        self.ring = []
        self.note = ""
        self.setAccessibleName("地图与红框")
        self.setAutoDefault(False)
        self._style_actions = QActionGroup(self)
        menu = QMenu(self)
        menu.setFont(QApplication.font())
        menu.aboutToShow.connect(self._build_menu)
        self.setMenu(menu)
        self.refresh()

    @property
    def title(self):
        return self.selected.title if self.selected else ""

    def _geometry(self, venue):
        if len(venue.outline) < 3:
            return [], "待补场地轮廓"
        try:
            locations = read_locations(venue, self.alignment_dir)
            fit = Registration(venue.landmarks, locations)
            ring = fit.ring(venue)
        except ValueError:
            return [], "地标待对齐"
        count = sum(p is not None for p in locations)
        return ring, f"图上估测 · {count} 个地标 · 拟合差 {fit.rms_metres:.1f} 米"

    def refresh(self, *, fit=False):
        self.ring, self.note = self._geometry(self.selected) if self.selected else ([], "请选择场地")
        self.canvas.set_venue_outline(self.ring if self.show_outline else [], fit=fit)
        self.setText(MAP_STYLES[self.canvas.map_style])
        self.setToolTip("切换地图样式，显示或隐藏场地红框")

    def set_map_style(self, style):
        if style == self.canvas.map_style:
            return
        self.canvas.set_map_style(style)
        self.setText(MAP_STYLES[style])
        self.mapStyleChanged.emit(style)

    def select_route(self, name, points=(), *, fit=False):
        self.selected = next((v for v in self.entries.values() if name == v.title or name in v.routes), None)
        if not self.selected and points:
            # Restore the visual layer for a named drawing after restarting the app.
            first_x, first_y = _project(points[0], 0)
            for venue in self.entries.values():
                ring, _ = self._geometry(venue)
                if ring:
                    offsets = [(_wrapped_delta(x, first_x, TILE_SIZE), y - first_y)
                               for x, y in (_project(point, 0) for point in ring)]
                    xs, ys = zip(*offsets)
                    if min(xs) <= 0 <= max(xs) and min(ys) <= 0 <= max(ys):
                        self.selected = venue
                        break
        self.refresh(fit=fit)

    def copy_view(self, other, *, focus_venue=False):
        self.entries.update(other.entries)
        self.selected, self.show_outline = other.selected, other.show_outline
        self.refresh(fit=not focus_venue)
        if focus_venue and self.show_outline and self.ring:
            self.canvas.frame_landmarks(self.ring)

    def _choose(self, venue):
        self.selected = venue
        was_visible = self.show_outline
        self.show_outline = True
        self.refresh()
        if not was_visible:
            self.visibilityChanged.emit(True)
        if self.ring:
            self.canvas.frame_landmarks(self.ring)
        elif venue.center:
            self.canvas.center_on(venue.center)

    def _visible(self, value):
        if value == self.show_outline:
            return
        self.show_outline = value
        self.refresh()
        self.visibilityChanged.emit(value)

    def _build_menu(self):
        menu = self.menu()
        # Submenus own their menu actions, so QMenu.clear() leaves them alive.
        for action in menu.actions():
            submenu = action.menu()
            if submenu is not None:
                submenu.deleteLater()
        menu.clear()
        for style, title in MAP_STYLES.items():
            action = menu.addAction(title)
            self._style_actions.addAction(action)
            action.setCheckable(True)
            action.setChecked(style == self.canvas.map_style)
            action.triggered.connect(lambda checked=False, value=style: self.set_map_style(value))
        menu.addSeparator()
        if self.ring:
            visible = menu.addAction("显示红框")
            visible.setCheckable(True)
            visible.setChecked(self.show_outline)
            visible.setToolTip(" · ".join(filter(None, (self.title, self.note, self.selected.credit))))
            visible.triggered.connect(self._visible)
        available = [v for v in self.entries.values() if len(v.outline) >= 3 and len(v.landmarks) >= 3]
        settings = menu.addMenu("红框设置") if available else menu
        choose = settings.addMenu("选择场地") if available else None
        for venue in available:
            action = choose.addAction(venue.title)
            action.setCheckable(True)
            action.setChecked(venue == self.selected)
            action.triggered.connect(lambda checked=False, v=venue: self._choose(v))
        if self.selected in available:
            settings.addAction("对齐地标…").triggered.connect(self.open_alignment)
        if available:
            settings.addSeparator()
        settings.addAction("导入场地红框…").triggered.connect(self._import_folder)

    def _import_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "选择含 boundaries.json 的场地目录")
        if folder:
            available = load_venues(Path(folder))
            self.entries = {v.title: v for v in merge_venues(self.entries.values(), available, self.alignment_dir)}
            complete = [self.entries[v.title] for v in available
                        if len(self.entries[v.title].outline) >= 3 and len(self.entries[v.title].landmarks) >= 3]
            if complete:
                self._choose(complete[0])

    def open_alignment(self):
        from iosrealrun.venue_alignment import AlignmentDialog

        venue = self.selected
        if not venue or not venue.outline or len(venue.landmarks) < 3:
            return
        dialog = AlignmentDialog(self.window(), venue, self.canvas, self.alignment_dir)
        dialog.accepted.connect(lambda: self.reload_alignment(venue.title))
        dialog.accepted.connect(lambda: self.alignmentChanged.emit(venue.title))
        dialog.open()
        return dialog

    def reload_alignment(self, title):
        if title == self.title:
            self.refresh()
