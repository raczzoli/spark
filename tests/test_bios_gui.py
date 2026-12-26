# SPDX-License-Identifier: GPL-2.0-or-later
import json
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
import zipfile

from PySide6.QtCore import QEvent, QProcess, QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton

from app.gui import Window
from tests.bios_fixtures import (firmware_file, hp_ec_image, ite_image, section, volume,
                                microchip_v0_image, tagged_microchip_image)
from tests.test_bios_programming import ccg_flash


class BiosGuiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.settings = QSettings(str(self.root / "settings.ini"), QSettings.Format.IniFormat)
        self.w = Window(self.settings, auto_discovery=False)
        self.w.workspaces.setCurrentIndex(2)
        self.b = self.w.bios.extractor
        self.source = self.root / "firmware.bin"
        self.data = volume([firmware_file([section(b"BINARY CONTENT")])])
        self.source.write_bytes(self.data)

    def tearDown(self):
        self.w.close()
        self.w.deleteLater()
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()
        self.temp.cleanup()

    def finish(self):
        end = time.monotonic() + 15
        while self.b.busy and time.monotonic() < end:
            QTest.qWait(10)
        self.assertFalse(self.b.busy, self.b.status.text())
        self.assertEqual(self.b.process.state(), QProcess.ProcessState.NotRunning)

    def load(self):
        with patch.object(self.w.controller, "start") as hardware:
            self.b.load_file(self.source)
            self.finish()
            hardware.assert_not_called()
        self.assertIsNotNone(self.b.tree, self.b.status.text())

    def test_tab_order_load_worker_tree_search_and_isolated_settings(self):
        self.assertEqual([self.w.workspaces.tabText(i) for i in range(self.w.workspaces.count())],
                         ["EC Programmer", "PD Controller", "BIOS Utils"])
        before = self.settings.allKeys()
        self.load()
        self.assertEqual(self.settings.allKeys(), before)
        self.assertEqual(self.b.pages.currentIndex(), 1)
        self.assertTrue(self.b.all_button.isEnabled())
        self.assertEqual(self.b.proxy.rowCount(), 1)
        self.assertEqual(self.b.proxy.index(0, 0).data(), "BIOS")
        self.assertFalse(self.b.proxy.hasChildren(self.b.proxy.index(0, 0)))
        self.b.search.setText("ExampleDriver")
        self.assertEqual(self.b.proxy.rowCount(), 0)
        self.b.search.setText("BIOS")
        self.assertEqual(self.b.proxy.rowCount(), 1)
        self.b.search.setText("no such component")
        self.assertEqual(self.b.proxy.rowCount(), 0)
        self.b.select_root()
        self.assertIsNone(self.b.selected_node())
        self.assertFalse(self.b.bin_button.isEnabled())
        self.assertIn(self.b.tree.sha256, self.b.details.toPlainText())

    def test_build_with_chip_dump_uses_worker_and_preserves_input(self):
        component = microchip_v0_image()
        self.source.write_bytes(component)
        before = self.settings.allKeys()
        self.load()
        self.assertTrue(self.b.rebuild_button.isVisibleTo(self.b.detail_panel))
        self.assertFalse(self.b.bin_button.isEnabled())
        dump, target = self.root / 'base.bin', self.root / 'rebuilt.bin'
        base = tagged_microchip_image(component, offset=0x1700)
        dump.write_bytes(base)
        with patch('app.bios_gui.QFileDialog.getOpenFileName', return_value=(str(dump), '')), \
             patch('app.bios_gui.QFileDialog.getSaveFileName', return_value=(str(target), '')), \
             patch.object(self.w.controller, 'start') as hardware:
            self.b.rebuild_button.click()
            self.finish()
            hardware.assert_not_called()
        self.assertEqual(target.read_bytes(), base)
        self.assertEqual(dump.read_bytes(), base)
        self.assertEqual(self.source.read_bytes(), component)
        self.assertEqual(self.settings.allKeys(), before)
        self.b.start_export('rebuild_bin', self.b.selected_node().id, dump, base=dump)
        self.assertFalse(self.b.busy)
        self.assertIn('preserve', self.b.status.text())
        dump.write_bytes(b'INVALID BASE')
        self.b.start_export('rebuild_bin', self.b.selected_node().id, target, base=dump)
        self.finish()
        self.assertEqual(target.read_bytes(), base)
        self.assertFalse(list(self.root.glob('.spark-export-*')))

    def test_ccg_and_v3_reconstruction_buttons_use_the_file_worker(self):
        from tests.bios_fixtures import ccg_update_payload
        from tests.test_bios_microchip_v3 import microchip_v3_image
        from tests.test_bios_round3 import v1_image
        v3 = microchip_v3_image()
        v1 = v1_image(True)
        mirror = ite_image(127 * 1024, mirror_kib=127)
        for component, base in ((ccg_update_payload(), ccg_flash()),
                                (v1, tagged_microchip_image(v1, size=256 * 1024)),
                                (mirror, mirror + bytes(range(256)) * 4),
                                (v3, tagged_microchip_image(v3, size=512 * 1024))):
            with self.subTest(header=component[:8].hex()):
                before = self.settings.allKeys()
                self.source.write_bytes(component)
                self.load()
                self.assertTrue(self.b.rebuild_button.isVisibleTo(self.b.detail_panel))
                self.assertFalse(self.b.bin_button.isEnabled())
                dump, target = self.root / 'base.bin', self.root / 'rebuilt.bin'
                dump.write_bytes(base)
                with patch('app.bios_gui.QFileDialog.getOpenFileName', return_value=(str(dump), '')), \
                     patch('app.bios_gui.QFileDialog.getSaveFileName', return_value=(str(target), '')), \
                     patch.object(self.w.controller, 'start') as hardware:
                    self.b.rebuild_button.click()
                    self.finish()
                    hardware.assert_not_called()
                self.assertEqual(target.read_bytes(), base)
                self.assertEqual(dump.read_bytes(), base)
                self.assertEqual(self.source.read_bytes(), component)
                self.assertEqual(self.settings.allKeys(), before)

    def test_ec_pd_bin_and_global_zip_exports_through_worker(self):
        images = {"EC": ite_image(), "USB-PD": ccg_flash()}
        self.data = b"".join(images.values())
        self.source.write_bytes(self.data)
        self.load()
        self.assertEqual(self.b.proxy.rowCount(), 2)
        regions = [self.b.tree.nodes[i] for i in self.b.tree.regions]
        self.assertEqual([n.name for n in regions], list(images))
        self.w.show()
        for node in regions:
            self.b.search.setText(node.name)
            self.app.processEvents()
            self.assertEqual(self.b.proxy.rowCount(), 1)
            button = self.b.view.indexWidget(self.b.proxy.index(0, 3)).findChild(QPushButton, 'biosDownload')
            self.assertTrue(button.isVisible())
            self.assertEqual(button.text(), 'Download BIN')
            output = self.root / (node.name + ".bin")
            with patch("app.bios_gui.QFileDialog.getSaveFileName", return_value=(str(output), "")):
                QTest.mouseClick(button, Qt.MouseButton.LeftButton)
            self.assertFalse(button.isEnabled())
            self.finish()
            self.assertEqual(output.read_bytes(), images[node.name])
            self.assertTrue(button.isEnabled())
        self.b.search.clear()
        self.assertEqual(self.b.proxy.rowCount(), 2)
        output = self.root / "regions.zip"
        with patch("app.bios_gui.QFileDialog.getSaveFileName", return_value=(str(output), "")):
            self.b.all_button.click()
        self.finish()
        with zipfile.ZipFile(output) as archive:
            self.assertIsNone(archive.testzip())
            manifest = json.loads(archive.read("tree.json"))
            self.assertEqual(manifest["scope"], "regions")
            self.assertEqual([n["name"] for n in manifest["nodes"]], list(images))
            self.assertEqual(set(archive.namelist()), {"EC/EC.bin", "USB-PD/USB-PD.bin", "tree.json", "EXPORT.txt"})
            for name, expected in images.items():
                self.assertEqual(archive.read(f"{name}/{name}.bin"), expected)
        self.assertEqual(self.source.read_bytes(), self.data)
        self.assertEqual(list(self.root.glob(".spark-export-*")), [])

    def test_signed_hp_component_is_not_offered_as_a_programming_bin(self):
        self.data = hp_ec_image()
        self.source.write_bytes(self.data)
        self.load()
        node = self.b.selected_node()
        self.assertEqual(node.name, "EC")
        self.assertFalse(self.b.bin_button.isEnabled())
        self.assertFalse(node.programming)
        self.assertIn("not a chip BIN", self.b.programming_label.text())
        with patch("app.bios_gui.QFileDialog.getSaveFileName") as dialog:
            self.b.choose_export('bin', node.id)
            dialog.assert_not_called()
        button = self.b.view.indexWidget(self.b.proxy.index(0, 3)).findChild(QPushButton, 'biosDownload')
        self.assertEqual(button.text(), 'Component BIN')
        self.assertIn('not a complete chip BIN', button.toolTip())
        output = self.root / "EC-component.bin"
        with patch("app.bios_gui.QFileDialog.getSaveFileName", return_value=(str(output), "")) as dialog:
            button.click()
            self.assertIn("not a chip BIN", dialog.call_args.args[1])
            self.assertIn("-component.bin", dialog.call_args.args[2])
        self.finish()
        self.assertEqual(output.read_bytes(), self.data)
        archive = self.root / "hp.zip"
        self.b.start_export("program_zip", 0, archive)
        self.finish()
        with zipfile.ZipFile(archive) as result:
            self.assertEqual(set(result.namelist()), {"tree.json", "EXPORT.txt"})
            self.assertIn("signed HP", result.read("EXPORT.txt").decode())

    def test_cancelled_analysis_retains_previous_tree_and_removes_cache(self):
        self.load()
        old_tree, old_session = self.b.tree, self.b.session.name
        self.b.load_file(self.source)
        job = Path(self.b.job.name)
        self.b.cancel()
        self.finish()
        self.assertIs(self.b.tree, old_tree)
        self.assertEqual(self.b.session.name, old_session)
        self.assertFalse(job.exists())
        self.assertIn("cancelled", self.b.status.text())

    def test_cancelled_export_preserves_existing_destination(self):
        self.load()
        output = self.root / "existing.bin"
        output.write_bytes(b"DO NOT REPLACE")
        self.b.start_export("bin", 0, output)
        self.b.cancel()
        self.finish()
        self.assertEqual(output.read_bytes(), b"DO NOT REPLACE")
        self.assertEqual(list(self.root.glob(".spark-export-*")), [])

    def test_original_file_cannot_be_overwritten(self):
        self.load()
        self.b.start_export("bin", 0, self.source)
        self.assertFalse(self.b.busy)
        self.assertIn("different destination", self.b.status.text())
        self.assertEqual(self.source.read_bytes(), self.data)

    def test_timeout_failed_start_and_close_leave_no_running_worker(self):
        self.b.load_file(self.source)
        job = Path(self.b.job.name)
        self.b._timeout()
        self.finish()
        self.assertFalse(job.exists())
        self.assertIn("time limit", self.b.status.text())
        with patch("app.bios_gui.sys.executable", str(self.root / "missing.exe")):
            self.b.load_file(self.source)
            self.finish()
        self.assertIn("Could not start", self.b.status.text())
        self.b.load_file(self.source)
        job = Path(self.b.job.name)
        self.b.shutdown()
        self.assertEqual(self.b.process.state(), QProcess.ProcessState.NotRunning)
        self.assertFalse(job.exists())

    def test_empty_invalid_inputs_keep_previous_results(self):
        self.load()
        old_tree = self.b.tree
        empty = self.root / "empty.bin"
        empty.touch()
        self.b.load_file(empty)
        self.assertIs(self.b.tree, old_tree)
        self.assertFalse(self.b.busy)
        self.b.load_file(self.root / "missing.bin")
        self.assertIs(self.b.tree, old_tree)

    @unittest.skipUnless(os.name == "nt", "Windows launcher process tree")
    def test_cancel_stops_running_child_before_removing_locked_cache(self):
        self.b.job = tempfile.TemporaryDirectory(prefix="spark-bios-test-")
        job = Path(self.b.job.name)
        marker = job / "ready"
        child = ("import os, time\nfrom pathlib import Path\n"
                 f"with open({str(job / 'locked.bin')!r}, 'wb') as stream:\n"
                 f"    Path({str(marker)!r}).write_text(str(os.getpid()))\n"
                 "    time.sleep(30)\n")
        parent = ("import subprocess, sys\n"
                  f"subprocess.run([sys.executable, '-c', {child!r}])\n")
        self.b.action = "analyze"
        self.b.failure = ""
        self.b.process.start(sys.executable, ["-c", parent])
        deadline = time.monotonic() + 5
        while not marker.exists() and time.monotonic() < deadline:
            QTest.qWait(10)
        self.assertTrue(marker.exists(), "Child did not start")
        self.b.cancel()
        self.finish()
        self.assertFalse(job.exists())
        self.assertIn("cancelled", self.b.status.text())


if __name__ == "__main__":
    unittest.main()
