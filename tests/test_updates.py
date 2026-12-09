# SPDX-FileCopyrightText: 2026 R89 Repairs and contributors
# SPDX-License-Identifier: GPL-2.0-or-later

"""Portable update offers, using a local HTTP server and isolated Qt settings."""

import json
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

from PySide6.QtCore import QCoreApplication, QEvent, QSettings, Qt, QTimer
from PySide6.QtNetwork import QHostAddress, QTcpServer
from PySide6.QtWidgets import QApplication, QDialog

from app.gui import Window
from app.updates import MAX_RESPONSE_BYTES, UpdateChecker, available_update


def release(version="0.9.0"):
    tag = "v" + version
    name = f"Spark-{tag}.zip"
    return {
        "tag_name": tag, "draft": False, "prerelease": False,
        "zipball_url": "https://api.github.com/repos/raczzoli/spark/zipball/" + tag,
        "assets": [{"name": name, "state": "uploaded", "size": 50_000_000,
                    "browser_download_url": f"https://github.com/raczzoli/spark/releases/download/{tag}/{name}"}],
    }


class ReleaseSelectionTests(unittest.TestCase):
    def test_numeric_version_order_and_no_downgrades(self):
        for latest, current, expected in (
                ("0.9.0", "0.8.0", True), ("0.10.0", "0.9.0", True),
                ("1.0.0", "0.99.99", True), ("0.8.1", "0.8.0", True),
                ("0.8.0", "0.8.0", False), ("0.8.0", "0.10.0", False)):
            with self.subTest(latest=latest, current=current):
                self.assertEqual(available_update(release(latest), current) is not None, expected)

    def test_drafts_prereleases_and_invalid_versions_are_ignored(self):
        for field in ("draft", "prerelease"):
            data = release()
            data[field] = True
            self.assertIsNone(available_update(data, "0.8.0"))
        for version in ("0.9.0-rc.1", "0.9", "latest", "00.9.0", "0.9.0/evil", "<b>1.0.0</b>"):
            self.assertIsNone(available_update(release(version), "0.8.0"))
        self.assertIsNone(available_update(release(), "unknown"))

    def test_only_the_complete_uploaded_spark_zip_is_offered(self):
        data = release()
        data["assets"].insert(0, {"name": "Pico-RP2040.uf2", "state": "uploaded", "size": 500,
                                  "browser_download_url": "https://github.com/raczzoli/spark/firmware.uf2"})
        update = available_update(data, "0.8.0")
        self.assertEqual(update.version, "0.9.0")
        self.assertEqual(update.download_url, release()["assets"][0]["browser_download_url"])
        for changes in ({"name": "Source.zip"}, {"state": "starter"}, {"size": 0}, {"size": True},
                        {"browser_download_url": "https://example.com/Spark-v0.9.0.zip"},
                        {"browser_download_url": "file:///C:/Spark.exe"},
                        {"browser_download_url": "https://github.com/other/spark/releases/download/v0.9.0/Spark-v0.9.0.zip"}):
            broken = release()
            broken["assets"][0].update(changes)
            self.assertIsNone(available_update(broken, "0.8.0"))
        data["assets"] = []
        self.assertIsNone(available_update(data, "0.8.0"))

    def test_malformed_api_data_is_ignored(self):
        for data in (None, [], "error", {"message": "API rate limit exceeded"},
                     dict(release(), assets=None), dict(release(), assets=[None, "zip"]),
                     dict(release(), tag_name=9)):
            self.assertIsNone(available_update(data, "0.8.0"))


class NetworkCheckTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.server = QTcpServer()
        self.assertTrue(self.server.listen(QHostAddress.SpecialAddress.LocalHost, 0))
        self.sockets = []
        self.requests = []
        self.response = None
        self.server.newConnection.connect(self.accept_connection)
        self.checkers = []
        self.endpoint = patch("app.updates.LATEST_RELEASE_URL",
                              f"http://127.0.0.1:{self.server.serverPort()}/releases/latest")
        self.endpoint.start()

    def tearDown(self):
        for checker in self.checkers:
            checker.cancel()
            checker.deleteLater()
        for socket in self.sockets:
            socket.abort()
        self.server.close()
        self.server.deleteLater()
        self.endpoint.stop()
        self.app.processEvents()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def accept_connection(self):
        socket = self.server.nextPendingConnection()
        self.sockets.append(socket)
        request = bytearray()

        def received():
            request.extend(bytes(socket.readAll()))
            if b"\r\n\r\n" in request:
                self.requests.append(bytes(request))
                request.clear()
                if self.response is not None:
                    socket.write(self.response)
                    socket.disconnectFromHost()

        socket.readyRead.connect(received)

    def wait_for(self, condition, timeout=3):
        deadline = time.monotonic() + timeout
        while not condition() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(.001)
        self.assertTrue(condition(), "Qt operation did not complete")

    def start_check(self, body=None, status=200, extra_headers=b""):
        if body is not None:
            payload = body if isinstance(body, bytes) else json.dumps(body).encode()
            self.response = (f"HTTP/1.1 {status} Response\r\nContent-Type: application/json\r\n"
                             f"Content-Length: {len(payload)}\r\nConnection: close\r\n".encode()
                             + extra_headers + b"\r\n" + payload)
        checker = UpdateChecker("0.8.0")
        self.checkers.append(checker)
        found, finished = [], []
        checker.available.connect(found.append)
        checker.finished.connect(lambda: finished.append(True))
        checker.start()
        return checker, found, finished

    def test_async_check_offers_zip_once_and_keeps_event_loop_responsive(self):
        checker, found, finished = self.start_check(release())
        heartbeat = []
        QTimer.singleShot(0, lambda: heartbeat.append(True))
        checker.start()
        self.wait_for(lambda: bool(finished))
        self.assertEqual(len(found), 1)
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(heartbeat, [True])
        self.assertEqual(finished, [True])
        self.assertTrue(self.requests[0].startswith(b"GET /releases/latest "))

    def test_equal_or_older_version_is_silent(self):
        for version in ("0.8.0", "0.7.0"):
            _, found, finished = self.start_check(release(version))
            self.wait_for(lambda: bool(finished))
            self.assertEqual(found, [])

    def test_http_errors_and_rate_limits_are_silent(self):
        for status in (403, 404, 429, 500):
            _, found, finished = self.start_check(release(), status=status)
            self.wait_for(lambda: bool(finished))
            self.assertEqual(found, [])

    def test_invalid_or_oversized_response_is_silent(self):
        for payload in (b"not JSON", b"\xff", b"[" * 2000, b" " * (MAX_RESPONSE_BYTES + 1)):
            _, found, finished = self.start_check(payload)
            self.wait_for(lambda: bool(finished))
            self.assertEqual(found, [])
            self.assertEqual(finished, [True])

    def test_timeout_does_not_retry_or_hold_up_the_application(self):
        checker, found, finished = self.start_check()
        checker._deadline.start(50)
        self.wait_for(lambda: bool(finished))
        checker.start()
        self.assertEqual(found, [])
        self.assertEqual(finished, [True])
        self.assertLessEqual(len(self.requests), 1)

    def test_close_cancels_pending_request_without_late_offer(self):
        checker, found, finished = self.start_check()
        self.wait_for(lambda: bool(self.requests))
        checker.cancel()
        self.app.processEvents()
        self.assertEqual(found, [])
        self.assertEqual(finished, [True])
        self.assertIsNone(checker._reply)

    def test_external_redirect_is_not_followed(self):
        _, found, finished = self.start_check(b"", status=302,
                                             extra_headers=b"Location: https://example.invalid/update\r\n")
        self.wait_for(lambda: bool(finished))
        self.assertEqual(found, [])

    def test_connection_refused_is_silent(self):
        self.server.close()
        _, found, finished = self.start_check()
        self.wait_for(lambda: bool(finished), timeout=12)
        self.assertEqual(found, [])


class UpdateNoticeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.settings = QSettings(str(Path(self.temp.name) / "updates.ini"), QSettings.Format.IniFormat)
        self.window = Window(self.settings, auto_discovery=False)
        self.window.show()
        self.app.processEvents()
        self.update = available_update(release(), "0.8.0")
        self.browser = patch("app.gui.QDesktopServices.openUrl", return_value=True)
        self.open_url = self.browser.start()

    def tearDown(self):
        self.window.controller.thread = self.window.controller.worker = None
        self.window.battery.monitoring = False
        self.window._pending_operation = None
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.browser.stop()

    def show_offer(self):
        self.window.update_checker.available.emit(self.update)
        self.assertIsNotNone(self.window.update_notice)
        return self.window.update_notice

    def test_download_opens_exact_release_zip_without_closing_spark(self):
        notice = self.show_offer()
        self.assertEqual(notice.windowModality(), Qt.WindowModality.NonModal)
        self.assertIn("extract", notice.informativeText())
        next(button for button in notice.buttons() if button.text() == "Download ZIP").click()
        self.open_url.assert_called_once()
        self.assertEqual(self.open_url.call_args.args[0].toString(), self.update.download_url)
        self.assertIsNone(self.window.update_notice)
        self.assertTrue(self.window.isVisible())

    def test_later_keeps_settings_and_dismisses_for_this_session(self):
        before = {key: self.settings.value(key) for key in self.settings.allKeys()}
        notice = self.show_offer()
        self.assertEqual(notice.defaultButton().text(), "Later")
        notice.defaultButton().click()
        self.window.show_update_notice()
        self.assertIsNone(self.window.update_notice)
        self.assertFalse(self.window.update_notice_timer.isActive())
        self.open_url.assert_not_called()
        self.assertEqual({key: self.settings.value(key) for key in self.settings.allKeys()}, before)
        other = Window(self.settings, auto_discovery=False)
        try:
            other.show()
            other.update_checker.available.emit(self.update)
            self.assertIsNotNone(other.update_notice)
            self.assertIsNone(other.battery.snapshot)
        finally:
            other.close()
            other.deleteLater()

    def test_notification_waits_until_device_operation_finishes(self):
        self.window.controller.thread = Mock()
        self.window.controller.worker = Mock(action="write")
        self.window.update_checker.available.emit(self.update)
        self.assertIsNone(self.window.update_notice)
        self.assertTrue(self.window.update_notice_timer.isActive())
        self.window.controller.thread = self.window.controller.worker = None
        self.window.show_update_notice()
        self.assertIsNotNone(self.window.update_notice)
        self.open_url.assert_not_called()

    def test_monitoring_and_confirmation_dialogs_defer_notification(self):
        self.window.battery.monitoring = True
        self.window.update_checker.available.emit(self.update)
        self.assertIsNone(self.window.update_notice)
        self.window.battery.monitoring = False
        dialog = QDialog(self.window)
        dialog.setWindowModality(Qt.WindowModality.WindowModal)
        dialog.show()
        self.app.processEvents()
        self.window.show_update_notice()
        self.assertIsNone(self.window.update_notice)
        dialog.close()
        dialog.deleteLater()
        self.app.processEvents()
        self.window.show_update_notice()
        self.assertIsNotNone(self.window.update_notice)

    def test_closing_spark_cancels_check_and_pending_notice(self):
        self.window._pending_operation = ("read", None)
        self.window.update_checker.available.emit(self.update)
        with patch.object(self.window.update_checker, "cancel") as cancel:
            self.window.close()
        cancel.assert_called_once_with()
        self.assertIsNone(self.window._pending_update)
        self.assertFalse(self.window.update_notice_timer.isActive())
        self.open_url.assert_not_called()

    def test_browser_launch_failure_shows_the_download_address(self):
        self.open_url.return_value = False
        notice = self.show_offer()
        with patch("app.gui.QMessageBox.warning") as message:
            next(button for button in notice.buttons() if button.text() == "Download ZIP").click()
        self.assertIn(self.update.download_url, message.call_args.args[2])


class StartupUpdateTests(unittest.TestCase):
    def test_normal_start_checks_after_show_and_smoke_test_stays_offline(self):
        script = """
import json, sys, tempfile
from pathlib import Path
from unittest.mock import patch
from app import gui
events = []
OriginalWindow = gui.Window
with tempfile.TemporaryDirectory() as directory:
    class ObservedWindow(OriginalWindow):
        def __init__(self, **kwargs):
            kwargs['settings'] = gui.QSettings(str(Path(directory) / 'startup.ini'), gui.QSettings.Format.IniFormat)
            kwargs['auto_discovery'] = False
            super().__init__(**kwargs)
    def check(checker):
        events.append({'visible': checker.parent().isVisible()})
        gui.QTimer.singleShot(0, checker.parent().close)
    with patch.object(gui, 'Window', ObservedWindow), patch.object(gui.UpdateChecker, 'start', check):
        result = gui.main()
print(json.dumps({'result': result, 'checks': events}))
"""
        for args, checks in (([], [{"visible": True}]), (["--smoke-test"], [])):
            result = subprocess.run([sys.executable, "-X", "faulthandler", "-c", script, *args],
                                    cwd=Path(__file__).resolve().parents[1],
                                    env=dict(os.environ, QT_QPA_PLATFORM="offscreen"),
                                    capture_output=True, text=True, timeout=20)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout.strip()), {"result": 0, "checks": checks})


if __name__ == "__main__":
    unittest.main()
