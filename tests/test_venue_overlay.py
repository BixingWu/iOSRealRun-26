import json
import os
import tempfile
import unittest
from pathlib import Path
from dataclasses import replace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QEvent, QPoint, QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QApplication, QMenu

from iosrealrun.map_picker import _project, _unproject
from iosrealrun.paths import BUNDLED_ROUTES, RESOURCE_ROOT
from iosrealrun.qt_desktop import Desktop
from iosrealrun.qt_map_picker import MapPreview
from iosrealrun.venue_overlay import VenueOverlay
from iosrealrun.venue_registration import (Landmark, Registration, Venue, alignment_path, load_venues,
                                           read_locations, save_locations)


def example(*, dateline=False):
    center = {"lat": 30.3078, "lng": 179.9999 if dateline else 120.0783}
    x, y = _project(center, 0)
    outline = ((-80, -60), (80, -60), (80, 60), (12, 60), (12, 8), (-12, 8), (-12, 60), (-80, 60))
    anchors = ((-60, -40), (60, -40), (60, 40), (-60, 40))
    locations = [_unproject(x + .000006*s - .000002*t, y + .000002*s + .000006*t, 0) for s, t in anchors]
    marks = tuple(Landmark(str(i), p, loc) for i, (p, loc) in enumerate(zip(anchors, locations)))
    return Venue("示例场地", ("紫金港东操场", "紫金港西操场"), outline, marks, center)


class VenueOverlayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setStyle("Fusion")

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)

    def test_clean_install_has_boundaries_for_all_bundled_routes(self):
        with patch("iosrealrun.venue_registration.config_directory", return_value=self.folder):
            venues = load_venues()
        self.assertEqual(len(venues), 6)
        for name in BUNDLED_ROUTES:
            with self.subTest(route=name):
                venue = next(v for v in venues if name in v.routes)
                self.assertGreaterEqual(len(Registration(venue.landmarks, venue.base_locations()).ring(venue)), 4)

    def test_local_catalog_does_not_erase_bundled_geometry_or_route_aliases(self):
        with patch("iosrealrun.venue_registration.config_directory", return_value=self.folder):
            original = load_venues()[0]
            local = self.folder / "场地参考"
            local.mkdir()
            (local / "index.json").write_text(json.dumps([{"title": original.title}]), encoding="utf-8")
            self.assertEqual(load_venues()[0], original)
            venue = example()
            row = {"title": original.title, "outline": venue.outline, "landmarks": [
                {"name": m.name, "pixel": m.pixel, "wgs84": [m.location["lng"], m.location["lat"]]}
                for m in venue.landmarks]}
            (local / "boundaries.json").write_text(json.dumps([row]), encoding="utf-8")
            overridden = load_venues()[0]
            self.assertEqual(overridden.routes, original.routes)
            self.assertEqual(overridden.outline, venue.outline)

    def test_incomplete_local_catalog_keeps_builtin_boundaries(self):
        original = load_venues(RESOURCE_ROOT / "assets" / "venues")[0]
        local = self.folder / "场地参考"
        local.mkdir()
        marks = [{"name": m.name, "pixel": m.pixel,
                  "wgs84": [m.location["lng"], m.location["lat"]]} for m in original.landmarks]
        unplaced = [{**m, "wgs84": None} for m in marks]
        for outline, landmarks in ((original.outline[:2], marks), (original.outline, marks[:2]),
                                   (original.outline, []), (original.outline, unplaced)):
            with self.subTest(outline=len(outline), landmarks=len(landmarks)):
                row = {"title": original.title, "outline": outline, "landmarks": landmarks}
                (local / "boundaries.json").write_text(json.dumps([row]), encoding="utf-8")
                with (patch("iosrealrun.venue_registration.config_directory", return_value=self.folder),
                      patch("iosrealrun.venue_registration.last_route_path", return_value=self.folder / "last-route.json")):
                    loaded = next(v for v in load_venues() if v.title == original.title)
                self.assertEqual(loaded, original)

    def test_import_keeps_complete_boundaries_and_route_aliases(self):
        venue = example()
        preview = MapPreview(load_tiles=False)
        self.addCleanup(preview.close)
        layer = VenueOverlay(preview, (venue,), self.folder)
        self.addCleanup(layer.close)
        layer.select_route(venue.title)
        ring = list(preview.venue_outline)
        rows = [{"title": "未完成场地", "outline": [[0, 0], [1, 1]]},
                {"title": venue.title, "outline": [[0, 0], [1, 1]]},
                {"title": venue.title, "outline": venue.outline, "landmarks": [
                    {"name": m.name, "pixel": m.pixel,
                     "wgs84": [m.location["lng"] + .001, m.location["lat"]]} for m in venue.landmarks]}]
        for index, row in enumerate(rows):
            with self.subTest(index=index):
                (self.folder / "boundaries.json").write_text(json.dumps([row]), encoding="utf-8")
                with patch("iosrealrun.venue_overlay.QFileDialog.getExistingDirectory", return_value=str(self.folder)):
                    layer._import_folder()
                self.assertEqual(layer.title, venue.title)
                self.assertEqual(layer.entries[venue.title].routes, venue.routes)
                if index < 2:
                    self.assertEqual(preview.venue_outline, ring)
                else:
                    self.assertNotEqual(preview.venue_outline, ring)
                    self.assertTrue(preview.venue_outline)
        # Earlier local catalogues can store their positions in a separate alignment file.
        unplaced = replace(venue, landmarks=tuple(replace(m, location=None) for m in venue.landmarks))
        save_locations(unplaced, venue.base_locations(), self.folder)
        row = {"title": venue.title, "outline": venue.outline,
               "landmarks": [{"name": m.name, "pixel": m.pixel} for m in venue.landmarks]}
        (self.folder / "boundaries.json").write_text(json.dumps([row]), encoding="utf-8")
        with patch("iosrealrun.venue_overlay.QFileDialog.getExistingDirectory", return_value=str(self.folder)):
            layer._import_folder()
        self.assertEqual(layer.entries[venue.title].landmarks, unplaced.landmarks)
        self.assertEqual(layer.entries[venue.title].routes, venue.routes)
        self.assertEqual(preview.venue_outline, ring)

    def test_import_can_complete_a_placeholder_venue_and_align_it(self):
        venue = example()
        preview = MapPreview(load_tiles=False)
        self.addCleanup(preview.close)
        layer = VenueOverlay(preview, (Venue(venue.title, venue.routes),), self.folder)
        self.addCleanup(layer.close)
        row = {"title": venue.title, "outline": venue.outline,
               "landmarks": [{"name": m.name, "pixel": m.pixel} for m in venue.landmarks]}
        (self.folder / "boundaries.json").write_text(json.dumps([row]), encoding="utf-8")
        with patch("iosrealrun.venue_overlay.QFileDialog.getExistingDirectory", return_value=str(self.folder)):
            layer._import_folder()
        self.assertEqual(layer.title, venue.title)
        self.assertEqual(layer.selected.outline, venue.outline)
        self.assertEqual(layer.selected.routes, venue.routes)
        self.assertFalse(preview.venue_outline)
        dialog = layer.open_alignment()
        self.app.processEvents()
        for point in venue.base_locations():
            dialog.place(point)
        self.assertTrue(dialog.save_button.isEnabled())
        dialog.save()
        self.assertEqual(preview.venue_outline, Registration(venue.landmarks, venue.base_locations()).ring(venue))
        self.app.processEvents()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def test_registration_is_independent_of_pixel_scale(self):
        venue = example(dateline=True)
        expected = Registration(venue.landmarks, venue.base_locations()).ring(venue)
        for scale in (1e-200, 1e200):
            with self.subTest(scale=scale):
                resized = replace(venue,
                    outline=tuple(tuple(v * scale for v in p) for p in venue.outline),
                    landmarks=tuple(replace(m, pixel=tuple(v * scale for v in m.pixel)) for m in venue.landmarks))
                fit = Registration(resized.landmarks, resized.base_locations())
                self.assertLess(fit.rms_metres, .00001)
                for actual, point in zip(fit.ring(resized), expected):
                    self.assertAlmostEqual(actual["lat"], point["lat"], places=8)
                    self.assertAlmostEqual(actual["lng"], point["lng"], places=8)

    def test_unrepresentable_outline_does_not_break_map_or_alignment_dialog(self):
        venue = example()
        invalid = replace(venue, outline=((1e308, 1e308), (-1e308, 1e308), (1e308, -1e308)),
                          landmarks=tuple(replace(m, pixel=tuple(v * 1e-200 for v in m.pixel))
                                          for m in venue.landmarks))
        preview = MapPreview(load_tiles=False)
        self.addCleanup(preview.close)
        layer = VenueOverlay(preview, (invalid,), self.folder)
        self.addCleanup(layer.close)
        layer.select_route(invalid.title)
        self.assertFalse(preview.venue_outline)
        dialog = layer.open_alignment()
        self.addCleanup(dialog.reject)
        self.assertFalse(dialog.save_button.isEnabled())
        self.assertIn("坐标", dialog.summary.text())

    def click_menu_item(self, layer, text):
        menu = layer.menu()
        menu.popup(layer.mapToGlobal(QPoint(0, layer.height())))
        self.app.processEvents()
        action = next(a for a in menu.actions() if a.text() == text)
        self.assertTrue(action.isEnabled())
        QTest.mouseClick(menu, Qt.MouseButton.LeftButton, pos=menu.actionGeometry(action).center())
        self.app.processEvents()

    def test_map_menu_toggles_red_frame_and_keeps_both_windows_in_sync(self):
        venue = example()
        with (patch("iosrealrun.venue_overlay.load_venues", return_value=(venue, Venue("待补"))),
              patch("iosrealrun.qt_desktop.read_settings", return_value=({}, RESOURCE_ROOT, ""))):
            window = Desktop(discover=False)
        self.addCleanup(window.close)
        window.venues.alignment_dir = self.folder
        window.show()
        self.app.processEvents()
        route = list(window.display_points)
        ring = list(window.canvas.venue_outline)
        self.assertTrue(ring)
        self.assertEqual(window.venues.text(), "城市街图")
        self.click_menu_item(window.venues, "夜色")
        self.assertEqual(window.canvas.map_style, "dark")
        self.assertEqual(window.canvas.venue_outline, ring)
        self.click_menu_item(window.venues, "显示红框")
        self.assertFalse(window.canvas.venue_outline)
        self.assertEqual(window.canvas.map_style, "dark")
        editor = window.pick_route()
        self.app.processEvents()
        self.assertFalse(editor.canvas.venue_outline)
        self.click_menu_item(editor.venues, "显示红框")
        self.assertEqual(editor.canvas.venue_outline, ring)
        self.assertEqual(window.canvas.venue_outline, ring)
        self.click_menu_item(editor.venues, "街道")
        self.assertEqual(window.canvas.map_style, "street")
        self.assertEqual(window.venues.text(), "街道")
        editor.venues._build_menu()
        settings = next(a.menu() for a in editor.venues.menu().actions() if a.text() == "红框设置")
        choose = next(a.menu() for a in settings.actions() if a.text() == "选择场地")
        self.assertEqual([a.text() for a in choose.actions()], [venue.title])
        self.click_menu_item(editor.venues, "显示红框")
        editor.reject()
        self.app.processEvents()
        self.assertFalse(window.canvas.venue_outline)
        self.assertEqual(window.display_points, route)

    def test_rebuilding_map_menu_releases_old_submenus_and_actions(self):
        venue = example()
        preview = MapPreview(load_tiles=False)
        self.addCleanup(preview.close)
        layer = VenueOverlay(preview, (venue,), self.folder)
        self.addCleanup(layer.close)
        layer.select_route(venue.title)
        layer._build_menu()
        menu = layer.menu()
        menus_before = len(menu.findChildren(QMenu))
        actions_before = len(menu.findChildren(QAction))
        self.assertGreater(menus_before, 0)
        for _ in range(30):
            layer._build_menu()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            self.app.processEvents()
            self.assertEqual(len(menu.findChildren(QMenu)), menus_before)
            self.assertEqual(len(menu.findChildren(QAction)), actions_before)
        settings = next(a.menu() for a in menu.actions() if a.text() == "红框设置")
        choose = next(a.menu() for a in settings.actions() if a.text() == "选择场地")
        choose.actions()[0].trigger()
        self.assertEqual(layer.selected, venue)
        self.assertTrue(preview.venue_outline)

    def test_missing_venue_data_offers_import_without_disabled_controls(self):
        preview = MapPreview(load_tiles=False, style="plain")
        self.addCleanup(preview.close)
        layer = VenueOverlay(preview, (Venue("待补"),), self.folder)
        self.addCleanup(layer.close)
        layer._build_menu()
        actions = [a for a in layer.menu().actions() if not a.isSeparator()]
        self.assertTrue(all(a.isEnabled() for a in actions))
        self.assertNotIn("显示红框", [a.text() for a in actions])
        self.assertNotIn("红框设置", [a.text() for a in actions])
        with patch("iosrealrun.venue_overlay.QFileDialog.getExistingDirectory", return_value="") as choose:
            next(a for a in actions if a.text() == "导入场地红框…").trigger()
        choose.assert_called_once()

    def test_registration_preserves_notches_across_the_date_line(self):
        venue = example(dateline=True)
        locations = venue.base_locations()
        fit = Registration(venue.landmarks, locations)
        self.assertLess(fit.rms_metres, .00001)
        for i, mark in enumerate(venue.landmarks):
            estimate = fit.project(mark.pixel)
            self.assertAlmostEqual(estimate["lng"], locations[i]["lng"], places=8)
            self.assertAlmostEqual(estimate["lat"], locations[i]["lat"], places=8)
        ring = fit.ring(venue)
        self.assertEqual(len(ring), 8)
        self.assertLess(min(p["lng"] for p in ring), -179)
        self.assertGreater(max(p["lng"] for p in ring), 179)
        with self.assertRaises(ValueError):
            Registration(venue.landmarks, [None, None, *locations[2:]])
        with self.assertRaises(ValueError):
            Registration(venue.landmarks, [locations[0]]*4)
        with self.assertRaises(ValueError):
            Registration([Landmark("路口", (i, 0), p) for i,p in enumerate(locations)], locations)
        with self.assertRaises(ValueError):
            Registration([Landmark("路口", (1, i * 1e-200), p) for i,p in enumerate(locations)], locations)

    def test_catalog_merges_aliases_and_keeps_unregistered_sites_empty(self):
        (self.folder / "index.json").write_text(json.dumps([
            {"title":"操场", "image":"图.jpg", "routes":["东", "西"]}, {"title":"待补场地"}]), encoding="utf-8")
        v = example()
        marks = [{"name":m.name, "pixel":m.pixel, "wgs84":[m.location["lng"], m.location["lat"]]} for m in v.landmarks]
        (self.folder / "boundaries.json").write_text(json.dumps([
            {"title":"操场","outline":v.outline,"landmarks":marks},
            {"title":"坏坐标","outline":[[0,0]],"landmarks":[{"name":"角","pixel":[1,1],"wgs84":[300,99]}]}]),
            encoding="utf-8")
        ready, pending, bad = load_venues(self.folder)
        self.assertEqual(ready.routes, ("东","西"))
        self.assertEqual(ready.outline, v.outline)
        self.assertFalse(pending.outline or bad.outline)
        original = ready.base_locations()
        save_locations(ready, original, self.folder)
        file = alignment_path(ready, self.folder)
        self.assertTrue(file.is_file())
        file.write_text("corrupt", encoding="utf-8")
        self.assertEqual(read_locations(ready, self.folder), original)
        self.assertFalse(load_venues(self.folder / "missing"))

    def test_red_edge_follows_zoom_and_pan_without_changing_route(self):
        preview = MapPreview(load_tiles=False, style="plain")
        self.addCleanup(preview.close)
        preview.resize(530, 390)
        preview.show()
        self.app.processEvents()
        venue = example(dateline=True)
        layer = VenueOverlay(preview, (venue,), self.folder)
        self.addCleanup(layer.close)
        layer._choose(venue)
        before = preview._screen_path(preview.venue_outline)[0]
        original = preview.venue_outline.copy()
        preview._set_center(preview._x+16, preview._y+5)
        after = preview._screen_path(preview.venue_outline)[0]
        self.assertLess((before-after-QPointF(16,5)).manhattanLength(), .001)
        preview.zoom(-1)
        line = preview._screen_path(original)
        mid = (line[0]+line[1])/2
        def edge_is_red():
            im = preview.grab().toImage()
            x, y = round(mid.x()*im.devicePixelRatio()), round(mid.y()*im.devicePixelRatio())
            pixels = [im.pixelColor(x+dx,y+dy) for dx in (-1,0,1) for dy in (-1,0,1)]
            return any(p.red() > p.green()+70 and p.red() > p.blue()+60 for p in pixels)
        self.assertTrue(edge_is_red())
        layer._visible(False)
        self.assertFalse(edge_is_red())
        layer._visible(True)
        self.assertEqual(preview.venue_outline, original)
        self.assertEqual(preview.points, [])

    def test_saved_landmark_edits_update_both_views_and_survive_reopening(self):
        venue = example()
        with (patch("iosrealrun.venue_overlay.load_venues", return_value=(venue, Venue("待补"))),
              patch("iosrealrun.qt_desktop.read_settings", return_value=({}, RESOURCE_ROOT, ""))):
            window = Desktop(discover=False)
        self.addCleanup(window.close)
        window.venues.alignment_dir = self.folder
        window.show()
        editor = window.pick_route()
        self.addCleanup(editor.reject)
        self.app.processEvents()
        original = window.canvas.venue_outline.copy()
        original_route = window.display_points.copy()
        self.assertEqual(editor.canvas.venue_outline, original)
        dialog = editor.venues.open_alignment()
        self.app.processEvents()
        for index, point in enumerate(venue.base_locations()):
            dialog.selector.setCurrentIndex(index)
            screen = dialog.canvas._screen_path([point])[0]+QPointF(13, 7)
            QTest.mouseClick(dialog.canvas, Qt.MouseButton.LeftButton, pos=screen.toPoint())
        dialog.save_button.click()
        self.assertNotEqual(window.canvas.venue_outline, original)
        self.assertEqual(editor.canvas.venue_outline, window.canvas.venue_outline)
        self.assertEqual(window.display_points, original_route)
        saved = read_locations(venue, self.folder)
        self.assertEqual(Registration(venue.landmarks, saved).ring(venue), window.canvas.venue_outline)
        retry = editor.venues.open_alignment()
        retry.reset_positions()
        retry.reject()
        self.assertEqual(read_locations(venue, self.folder), saved)
        editor.venues.select_route("待补")
        self.assertFalse(editor.canvas.venue_outline)
        self.assertEqual(window.display_points, original_route)
