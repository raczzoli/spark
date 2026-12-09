# SPDX-FileCopyrightText: 2026 R89 Repairs and contributors
# SPDX-License-Identifier: GPL-2.0-or-later

"""One background release check per application session; downloads use the browser."""

from dataclasses import dataclass
import json
import re

from PySide6.QtCore import QObject, QTimer, QUrl, Signal
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest


LATEST_RELEASE_URL = "https://api.github.com/repos/raczzoli/spark/releases/latest"
RELEASES_URL = "https://github.com/raczzoli/spark/releases"
MAX_RESPONSE_BYTES = 1024 * 1024
CHECK_TIMEOUT_MS = 10_000
_VERSION = re.compile(r"v?(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")


@dataclass(frozen=True)
class AvailableUpdate:
    version: str
    download_url: str


def stable_version(value):
    """Only numbered stable releases participate in automatic notifications."""
    match = _VERSION.fullmatch(value) if isinstance(value, str) and len(value) < 80 else None
    return tuple(map(int, match.groups())) if match else None


def available_update(release, current_version):
    """Offer only a newer stable release with the published Spark ZIP asset."""
    if not isinstance(release, dict) or release.get("draft") is not False or release.get("prerelease") is not False:
        return None
    tag = release.get("tag_name")
    latest, current = stable_version(tag), stable_version(current_version)
    if latest is None or current is None or latest <= current:
        return None
    version = ".".join(map(str, latest))
    filename = f"Spark-v{version}.zip"
    download_url = f"{RELEASES_URL}/download/{tag}/{filename}"
    assets = release.get("assets")
    if not isinstance(assets, list):
        return None
    for asset in assets:
        if (isinstance(asset, dict) and asset.get("name") == filename
                and asset.get("state") == "uploaded"
                and type(asset.get("size")) is int and asset["size"] > 0
                and asset.get("browser_download_url") == download_url):
            # Never offer GitHub's source ZIP, a firmware asset, or an external URL.
            return AvailableUpdate(version, download_url)
    return None


class UpdateChecker(QObject):
    available = Signal(object)
    finished = Signal()

    def __init__(self, current_version, parent=None):
        super().__init__(parent)
        self.current_version = current_version
        self._started = False
        self._manager = None
        self._reply = None
        self._payload = bytearray()
        self._deadline = QTimer(self)
        self._deadline.setSingleShot(True)
        self._deadline.timeout.connect(self.cancel)

    def start(self):
        if self._started:
            return
        self._started = True
        self._manager = QNetworkAccessManager(self)
        request = QNetworkRequest(QUrl(LATEST_RELEASE_URL))
        request.setRawHeader(b"Accept", b"application/vnd.github+json")
        request.setRawHeader(b"User-Agent", f"Spark/{self.current_version}".encode("ascii"))
        request.setRawHeader(b"X-GitHub-Api-Version", b"2026-03-10")
        request.setAttribute(QNetworkRequest.Attribute.RedirectPolicyAttribute,
                             QNetworkRequest.RedirectPolicy.SameOriginRedirectPolicy)
        request.setMaximumRedirectsAllowed(3)
        self._reply = self._manager.get(request)
        self._reply.setReadBufferSize(MAX_RESPONSE_BYTES + 1)
        self._reply.readyRead.connect(self._read_available)
        self._reply.finished.connect(self._on_finished)
        self._deadline.start(CHECK_TIMEOUT_MS)

    def _read_available(self):
        if self._reply is None:
            return
        self._payload.extend(bytes(self._reply.read(MAX_RESPONSE_BYTES + 1 - len(self._payload))))
        if len(self._payload) > MAX_RESPONSE_BYTES:
            self.cancel()

    def _on_finished(self):
        reply = self._reply
        if reply is None:
            return
        update = None
        if (reply.error() == QNetworkReply.NetworkError.NoError
                and reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute) == 200):
            self._read_available()
            if self._reply is None:
                return
            try:
                update = available_update(json.loads(self._payload), self.current_version)
            except (ValueError, RecursionError):
                pass
        self._reply = None
        self._deadline.stop()
        self._payload.clear()
        reply.deleteLater()
        if update is not None:
            self.available.emit(update)
        self.finished.emit()

    def cancel(self):
        """Abort immediately on timeout or window close, without a late notification."""
        self._started = True
        self._deadline.stop()
        reply, self._reply = self._reply, None
        self._payload.clear()
        if reply is not None:
            reply.abort()
            reply.deleteLater()
            self.finished.emit()
