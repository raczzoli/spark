# SPDX-License-Identifier: GPL-2.0-or-later
"""BIOS utilities workspace: identified firmware regions and BIN/ZIP exports."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from PySide6.QtCore import (
    QAbstractItemModel, QModelIndex, QProcess, QSize, QSortFilterProxyModel, Qt, QTimer,
)
from PySide6.QtWidgets import (
    QAbstractItemView, QFileDialog, QFrame, QHBoxLayout, QHeaderView, QLabel,
    QLineEdit, QListWidget, QMenu, QPlainTextEdit, QProgressBar, QPushButton,
    QSizePolicy, QSplitter, QStackedWidget, QTabWidget, QTreeView, QVBoxLayout, QWidget,
)

from .bios import BiosTree, MAX_INPUT, hex_preview, read_span, safe_name, size_text
from .bios_programming import controller_role
from .gui_layout import label

SEARCH_ROLE = Qt.ItemDataRole.UserRole + 1


class BiosTreeModel(QAbstractItemModel):
    def __init__(self, tree, parent=None):
        super().__init__(parent)
        self.tree = tree
        self.ids = tree.regions if tree.regions is not None else [0]
        self.rows = {node_id: row for row, node_id in enumerate(self.ids)}

    def index(self, row, column, parent=QModelIndex()):
        if parent.isValid() or not self.hasIndex(row, column, parent):
            return QModelIndex()
        return self.createIndex(row, column, self.tree.nodes[self.ids[row]])

    def parent(self, index):
        return QModelIndex()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.ids)

    def columnCount(self, parent=QModelIndex()):
        return 4

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return ("Region", "Format / controller", "Size", "Download")[section]

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        node = index.internalPointer()
        if role == Qt.ItemDataRole.DisplayRole:
            return (node.display_name or node.name, node.kind,
                    size_text(node.span.size) if node.span else "—", "")[index.column()]
        if role == Qt.ItemDataRole.SizeHintRole and index.column() == 3:
            return QSize(156, 38)
        if role == Qt.ItemDataRole.UserRole:
            return node.id
        if role == SEARCH_ROLE:
            return f"{node.name} {node.display_name} {node.kind} {node.guid}".casefold()
        if role == Qt.ItemDataRole.ToolTipRole:
            if index.column() == 3:
                return node.programming_note or "Export the identified firmware region as BIN"
            return "\n".join(text for text in (node.display_name or node.name, node.kind, node.guid, node.note) if text)
        if role == Qt.ItemDataRole.TextAlignmentRole and index.column() in (2, 3):
            return Qt.AlignmentFlag.AlignCenter

    def node_index(self, node_id):
        return self.createIndex(self.rows[node_id], 0, self.tree.nodes[node_id]) if node_id in self.rows else QModelIndex()


class BiosFilter(QSortFilterProxyModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setRecursiveFilteringEnabled(True)
        self.setAutoAcceptChildRows(True)
        self.setFilterRole(SEARCH_ROLE)
        self.setFilterKeyColumn(0)
        self.setFilterCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)

    def set_query(self, query):
        self.setFilterFixedString(query.strip())


class BiosExtractor(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("biosExtractor")
        self.setAcceptDrops(True)
        self.tree = None
        self.model = None
        self.session = None
        self.job = None
        self.source_path = None
        self.export_temp = None
        self.export_destination = None
        self.action = None
        self.cancelled = False
        self.closing = False
        self.details_auto = True
        self.process = QProcess(self)
        self.process.setStandardOutputFile(QProcess.nullDevice())
        self.process.setStandardErrorFile(QProcess.nullDevice())
        self.process.finished.connect(self._finished)
        self.process.errorOccurred.connect(self._process_error)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._timeout)
        self._layout()
        self._buttons()

    @property
    def busy(self):
        return self.action is not None

    def _layout(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 14)
        layout.setSpacing(10)
        header = QHBoxLayout()
        titles = QVBoxLayout()
        titles.setSpacing(4)
        titles.addWidget(label("BIOS Extractor", "workspaceTitle"))
        description = label("Extract BIOS regions and EC / USB-PD flash images for programming.")
        description.setWordWrap(True)
        titles.addWidget(description)
        header.addLayout(titles, 1)
        self.browse_button = QPushButton("Browse…")
        self.browse_button.setObjectName("primary")
        self.browse_button.clicked.connect(self.browse)
        header.addWidget(self.browse_button)
        layout.addLayout(header)
        file_row = QHBoxLayout()
        self.file_label = label("No file loaded")
        self.file_label.setMinimumWidth(0)
        self.file_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        file_row.addWidget(self.file_label, 1)
        self.all_button = QPushButton("Export all ZIP")
        self.all_button.setObjectName("small")
        self.all_button.setToolTip("Export regions and available EC/PD flash BINs. Components without a complete flash layout are listed in EXPORT.txt.")
        self.all_button.clicked.connect(lambda: self.choose_export("program_zip", 0))
        file_row.addWidget(self.all_button)
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.setObjectName("small")
        self.cancel_button.clicked.connect(self.cancel)
        file_row.addWidget(self.cancel_button)
        layout.addLayout(file_row)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        layout.addWidget(self.progress)
        self.pages = QStackedWidget()
        empty = QFrame()
        empty.setObjectName("biosDropZone")
        empty_layout = QVBoxLayout(empty)
        empty_layout.addStretch()
        title = label("Drop a BIOS file here", "biosEmptyTitle")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_layout.addWidget(title)
        hint = label("or use Browse to open an image\nBIN · ROM · CAP · FD · HDR and other binary files")
        hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hint.setWordWrap(True)
        empty_layout.addWidget(hint)
        empty_layout.addSpacing(12)
        note = label("EC / USB-PD flash BINs require a recognized complete image layout.\nComponent-only results explain what is missing for chip programming.")
        note.setAlignment(Qt.AlignmentFlag.AlignCenter)
        note.setWordWrap(True)
        empty_layout.addWidget(note)
        empty_layout.addStretch()
        self.pages.addWidget(empty)
        results = QWidget()
        result_layout = QVBoxLayout(results)
        result_layout.setContentsMargins(0, 0, 0, 0)
        result_layout.setSpacing(8)
        tools_row = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search regions…")
        self.search.setAccessibleName("Search firmware regions")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        tools_row.addWidget(self.search, 1)
        self.image_button = QPushButton("Image details")
        self.image_button.setObjectName("small")
        self.image_button.clicked.connect(lambda: self.select_root())
        tools_row.addWidget(self.image_button)
        self.details_toggle = QPushButton("Details")
        self.details_toggle.setObjectName("small")
        self.details_toggle.setCheckable(True)
        self.details_toggle.setChecked(True)
        self.details_toggle.setToolTip("Show or hide details and the binary preview")
        self.details_toggle.clicked.connect(self._details_clicked)
        tools_row.addWidget(self.details_toggle)
        result_layout.addLayout(tools_row)
        self.splitter = QSplitter(Qt.Orientation.Vertical)
        self.splitter.setChildrenCollapsible(False)
        self.view = QTreeView()
        self.view.setObjectName("biosTree")
        self.view.setMinimumHeight(110)
        self.view.setUniformRowHeights(True)
        self.view.setRootIsDecorated(False)
        self.view.setItemsExpandable(False)
        self.view.setAlternatingRowColors(True)
        self.view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.view.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.view.customContextMenuRequested.connect(self.context_menu)
        self.proxy = BiosFilter(self)
        self.view.setModel(self.proxy)
        self.view.selectionModel().currentChanged.connect(self._selection)
        self.splitter.addWidget(self.view)
        detail = QWidget()
        self.detail_panel = detail
        self.details_toggle.toggled.connect(detail.setVisible)
        detail.setMinimumHeight(150)
        detail_layout = QVBoxLayout(detail)
        detail_layout.setContentsMargins(0, 2, 0, 0)
        detail_layout.setSpacing(6)
        actions = QHBoxLayout()
        self.selected_label = label("Select a region", "biosSelected")
        self.selected_label.setTextFormat(Qt.TextFormat.PlainText)
        self.selected_label.setMinimumWidth(0)
        self.selected_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        actions.addWidget(self.selected_label, 1)
        self.bin_button = QPushButton("Export BIN")
        self.bin_button.setObjectName("small")
        self.bin_button.clicked.connect(lambda: self.choose_export("bin"))
        actions.addWidget(self.bin_button)
        self.component_button = QPushButton("Export component…")
        self.component_button.setObjectName("small")
        self.component_button.setToolTip("Save the original component for a format-aware tool; this is not a complete chip BIN.")
        self.component_button.clicked.connect(lambda: self.choose_export("component"))
        actions.addWidget(self.component_button)
        self.rebuild_button = QPushButton("Build with chip dump…")
        self.rebuild_button.setObjectName("small")
        self.rebuild_button.setToolTip("Select a complete controller dump from the same board. Boot data and bytes outside the matched firmware are preserved.")
        self.rebuild_button.clicked.connect(self.choose_rebuild)
        actions.addWidget(self.rebuild_button)
        detail_layout.addLayout(actions)
        self.programming_label = label("")
        self.programming_label.setWordWrap(True)
        detail_layout.addWidget(self.programming_label)
        self.details_tabs = QTabWidget()
        self.details_tabs.setObjectName("biosDetails")
        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        self.details.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        self.preview.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.preview.setAccessibleName("Binary preview, first 4096 bytes of selected region")
        self.details_tabs.addTab(self.details, "Details")
        self.details_tabs.addTab(self.preview, "Hex / ASCII · first 4 KiB")
        detail_layout.addWidget(self.details_tabs, 1)
        self.splitter.addWidget(detail)
        self.splitter.setStretchFactor(0, 3)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setSizes([350, 180])
        result_layout.addWidget(self.splitter, 1)
        self.pages.addWidget(results)
        layout.addWidget(self.pages, 1)
        self.status = label("Local file analysis · maximum image size 128 MiB", "biosStatus")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)

    def browse(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Open BIOS image", "", "Firmware images (*.bin *.rom *.cap *.fd *.bio *.hdr);;All files (*)")
        if path:
            self.load_file(path)

    def load_file(self, path):
        if self.busy or self.closing:
            return
        path = Path(path).resolve()
        try:
            if not path.is_file() or path.stat().st_size == 0:
                raise ValueError("Select a non-empty local BIOS file.")
            if path.stat().st_size > MAX_INPUT:
                raise ValueError("The file exceeds 128 MiB. Load a smaller image or region.")
            self.pending_source = path
            self.status.setText(f"Analyzing {path.name}…")
            self._start("analyze", {"source": str(path)})
        except (OSError, ValueError) as error:
            self.status.setText(str(error))

    def _start(self, action, request):
        self.job = tempfile.TemporaryDirectory(prefix="spark-bios-")
        directory = Path(self.job.name)
        request.update(action=action, directory=str(directory if action == "analyze" else Path(self.session.name)))
        request_path = directory / "request.json"
        request_path.write_text(json.dumps(request), encoding="utf-8")
        self.action = action
        self.cancelled = False
        self.failure = ""
        self._buttons()
        if getattr(sys, "frozen", False):
            args = ["--bios-worker", str(request_path)]
        else:
            args = ["-m", "app.bios_worker", str(request_path)]
            self.process.setWorkingDirectory(str(Path(__file__).resolve().parents[1]))
        self.timer.start(120000 if action == "analyze" else 180000)
        self.process.start(sys.executable, args)

    def _process_error(self, error):
        if error == QProcess.ProcessError.FailedToStart and self.busy:
            self.failure = "Could not start the file worker: " + self.process.errorString()
            self._finished(-1, QProcess.ExitStatus.CrashExit)

    def _timeout(self):
        self.failure = "The operation reached its time limit. Try a smaller image or export one region."
        self.cancel()

    def cancel(self):
        if self.busy:
            self.cancelled = True
            self._terminate_worker()

    def _terminate_worker(self):
        # Windows venv launchers and PyInstaller one-file bootloaders spawn a
        # child. Killing only the QProcess launcher would leave analysis alive.
        pid = self.process.processId()
        if os.name == "nt" and pid and self.process.state() != QProcess.ProcessState.NotRunning:
            try:
                subprocess.run([str(Path(os.environ["SystemRoot"]) / "System32/taskkill.exe"),
                                "/PID", str(pid), "/T", "/F"],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               creationflags=subprocess.CREATE_NO_WINDOW, timeout=5, check=False)
            except (OSError, subprocess.TimeoutExpired):
                pass
        self.process.kill()

    def _finished(self, exit_code, exit_status):
        if self.closing or self.job is None or not self.busy:
            return
        self.timer.stop()
        action, job = self.action, self.job
        self.job = None
        self.action = None
        try:
            if self.cancelled:
                raise ValueError(self.failure or "Operation cancelled.")
            result_path = Path(job.name) / "result.json"
            if not result_path.exists():
                raise ValueError(self.failure or "The file worker stopped before finishing. Try a smaller image or region.")
            result = json.loads(result_path.read_text(encoding="utf-8"))
            if exit_code or exit_status != QProcess.ExitStatus.NormalExit or not result.get("ok"):
                raise ValueError(result.get("error") or "The file operation could not finish.")
            if action == "analyze":
                tree = BiosTree.load(Path(job.name))
                old_session = self.session
                self.session, job = job, None
                self.source_path = self.pending_source
                self.set_tree(tree)
                if old_session:
                    old_session.cleanup()
            else:
                os.replace(self.export_temp, self.export_destination)
                self.export_temp = None
                self.status.setText(f"Saved {self.export_destination.name}")
        except (OSError, ValueError, KeyError) as error:
            self.status.setText(str(error))
        finally:
            if job:
                job.cleanup()
            self._discard_export()
            self._buttons()

    def set_tree(self, tree):
        self.tree = tree
        previous = self.model
        self.model = BiosTreeModel(tree, self)
        self.proxy.setSourceModel(self.model)
        if previous:
            previous.deleteLater()
        self.search.clear()
        header = self.view.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for col, width in ((1, 205), (2, 82)):
            header.setSectionResizeMode(col, QHeaderView.ResizeMode.Interactive)
            header.resizeSection(col, width)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        header.resizeSection(3, 156)
        self._download_widgets()
        self.file_label.setText(f"{tree.source_name}  ·  {size_text(tree.source_size)}")
        self.file_label.setToolTip(str(self.source_path))
        self.pages.setCurrentIndex(1)
        regions = [tree.nodes[i] for i in self.model.ids]
        summary = f"{len(regions)} firmware {'region' if len(regions) == 1 else 'regions'} available"
        controllers = [n for n in regions if controller_role(n.name)]
        if controllers:
            ready = sum(n.programming for n in controllers)
            summary += f" · {ready} EC/PD flash BINs · {len(controllers) - ready} components without a chip BIN"
        if regions and regions[0].name == "Unidentified image":
            summary = "No supported firmware region identified. The original image is available as raw BIN."
        else:
            missing = [role for role in ("EC", "USB-PD") if not any(
                n.name == role or n.name.startswith(role + " ") for n in regions)]
            if missing:
                summary += " · " + " / ".join(missing) + " not identified"
        self.status.setText(summary)
        if self.model.ids:
            self.view.setCurrentIndex(self.proxy.mapFromSource(self.model.node_index(self.model.ids[0])))

    def select_root(self, show_details=True):
        if self.model:
            self.view.setCurrentIndex(QModelIndex())
            self.selected_label.setText("Image details")
            self.details.setPlainText("\n".join([
                self.tree.source_name, f"Input size: {self.tree.source_size:,} bytes",
                f"SHA-256: {self.tree.sha256}", *self.tree.warnings]))
            self.preview.clear()
            self.details_tabs.setCurrentIndex(0)
            if show_details:
                self.details_auto = False
                self.details_toggle.setChecked(True)

    def _details_clicked(self):
        self.details_auto = False

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.details_auto:
            self.details_toggle.setChecked(self.height() >= 480)

    def _filter(self, text):
        self.proxy.set_query(text)
        self._download_widgets()
        self._selection()

    def _download_widgets(self):
        for row in range(self.proxy.rowCount()):
            index = self.proxy.index(row, 3)
            node = self.tree.nodes[index.data(Qt.ItemDataRole.UserRole)]
            cell = self.view.indexWidget(index)
            if cell is not None and cell.property("nodeId") == node.id:
                continue
            cell = QWidget(self.view)
            cell.setProperty("nodeId", node.id)
            layout = QHBoxLayout(cell)
            layout.setContentsMargins(6, 3, 6, 3)
            component = bool(controller_role(node.name)) and not node.programming
            button = QPushButton("Component BIN" if component else "Download BIN")
            button.setObjectName("biosDownload")
            button.setProperty("component", component)
            button.setAccessibleName(f"{button.text()}: {node.display_name or node.name}")
            button.setToolTip(("Original component only; not a complete chip BIN.\n" if component else "")
                              + (node.programming_note or "Save this firmware region as a BIN file."))
            button.setEnabled(not self.busy and node.span is not None)
            button.clicked.connect(lambda checked=False, node_id=node.id: self._download(node_id))
            layout.addWidget(button)
            self.view.setIndexWidget(index, cell)
        width = max(156, self.view.header().sectionSize(3))
        for row in range(self.proxy.rowCount()):
            cell = self.view.indexWidget(self.proxy.index(row, 3))
            cell.ensurePolished()
            cell.findChild(QPushButton, "biosDownload").ensurePolished()
            width = max(width, cell.sizeHint().width() + 8)
        self.view.header().resizeSection(3, width)

    def selected_node(self):
        index = self.view.currentIndex()
        node_id = index.data(Qt.ItemDataRole.UserRole) if index.isValid() else None
        return self.tree.nodes[node_id] if node_id is not None and self.tree else None

    def _selection(self, *args):
        node = self.selected_node()
        self.selected_label.setText((node.display_name or node.name) if node else "Select a region")
        self.selected_label.setToolTip((node.display_name or node.name) if node else "")
        self.details.clear()
        self.preview.clear()
        if node:
            lines = [node.kind]
            if controller_role(node.name):
                lines += ["Chip BIN: " + ("available" if node.programming else "unavailable"), node.programming_note]
            if node.span:
                span = node.span
                lines += [f"Size: {span.size:,} bytes ({size_text(span.size)})", f"Data: {span.space}"]
                lines += [f"Input offset: 0x{span.source_offset:X}" if span.source_offset is not None
                          else "Input offset: not mapped; hex offsets are relative to this region"]
                if self.session:
                    try:
                        data = read_span(Path(self.session.name), span, 4096)
                        self.preview.setPlainText(hex_preview(data, span.source_offset or 0))
                    except (OSError, ValueError) as error:
                        self.preview.setPlainText(str(error))
            if node.note:
                lines.append(node.note)
            self.details.setPlainText("\n".join(lines))
        self._buttons()

    def _download(self, node_id):
        if self.busy or self.tree is None:
            return
        node = self.tree.nodes[node_id]
        self.view.setCurrentIndex(self.proxy.mapFromSource(self.model.node_index(node_id)))
        component = bool(controller_role(node.name)) and not node.programming
        if component:
            self.details_toggle.setChecked(True)
            self.details_tabs.setCurrentIndex(0)
        self.choose_export("component" if component else "bin", node_id)

    def _buttons(self):
        busy = self.busy
        node = self.selected_node()
        self.browse_button.setEnabled(not busy)
        self.all_button.setEnabled(not busy and self.tree is not None)
        self.cancel_button.setVisible(busy)
        self.progress.setVisible(busy)
        for row in range(self.proxy.rowCount()):
            index = self.proxy.index(row, 3)
            cell = self.view.indexWidget(index)
            if cell is not None:
                button = cell.findChild(QPushButton, "biosDownload")
                button.setEnabled(not busy and self.tree.nodes[index.data(Qt.ItemDataRole.UserRole)].span is not None)
        controller = node is not None and bool(controller_role(node.name))
        available = node is not None and node.span is not None and (not controller or node.programming)
        self.bin_button.setText("Export flash BIN" if controller and node.programming else
                                "Chip BIN unavailable" if controller else "Export BIN")
        self.bin_button.setEnabled(not busy and available)
        self.bin_button.setToolTip(node.programming_note if controller else "Export the selected region")
        self.component_button.setVisible(controller and not node.programming)
        self.component_button.setEnabled(not busy)
        self.rebuild_button.setVisible(self._can_rebuild(node))
        self.rebuild_button.setEnabled(not busy)
        self.programming_label.setVisible(controller)
        self.programming_label.setText(node.programming_note if controller else "")

    def _can_rebuild(self, node):
        if node is None or not node.span or node.programming or not self.session:
            return False
        from .bios_rebuild import can_rebuild
        try:
            return (node.span.size <= 1024 * 1024 and
                    can_rebuild(read_span(Path(self.session.name), node.span), controller_role(node.name)))
        except (OSError, ValueError):
            return False

    def choose_rebuild(self):
        node = self.selected_node()
        if self.busy or not self._can_rebuild(node):
            return
        base, _ = QFileDialog.getOpenFileName(
            self, "Select a complete controller chip dump from the same board", "", "Binary file (*.bin);;All files (*)")
        if not base:
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "Save reconstructed chip BIN — preserve the base dump",
            f"{safe_name(node.display_name or node.name, 70)}-rebuilt.bin", "Binary file (*.bin)")
        if path:
            self.start_export('rebuild_bin', node.id, Path(path), base=Path(base))

    def choose_export(self, action, node_id=None):
        if self.busy or self.tree is None:
            return
        node = self.tree.nodes[node_id] if node_id is not None else self.selected_node()
        if node is None or (action == "bin" and node.span is None) or (action == "body" and node.body is None):
            return
        if action == "bin" and controller_role(node.name):
            if not node.programming:
                self.status.setText(node.programming_note)
                return
            action = "program_bin"
        extension = "zip" if action in ("zip", "program_zip") else "bin"
        suffix = "-component" if action == "component" else "-body" if action == "body" else ""
        title = ("Export original component — not a chip BIN" if action == "component" else
                 "Export flash image — match the controller and chip capacity" if action == "program_bin" else
                 "Export firmware regions" if extension == "zip" else "Export firmware region")
        path, _ = QFileDialog.getSaveFileName(
            self, title,
            f"{safe_name(node.display_name or node.name, 70)}{suffix}.{extension}",
            "ZIP archive (*.zip)" if extension == "zip" else "Binary file (*.bin)")
        if path:
            self.start_export("bin" if action == "component" else action, node.id, Path(path))

    def start_export(self, action, node_id, path, *, base=None):
        if self.busy or self.tree is None or self.session is None:
            return
        try:
            path = Path(path).resolve()
            if self.source_path and (path == self.source_path or (
                    path.exists() and self.source_path.exists() and path.samefile(self.source_path))):
                raise ValueError("Choose a different destination to preserve the input BIOS file.")
            if path.is_relative_to(Path(self.session.name)):
                raise ValueError("Choose a destination outside the analysis cache.")
            if base is not None:
                base = Path(base).resolve()
                if path == base or (path.exists() and base.exists() and path.samefile(base)):
                    raise ValueError("Choose a different destination to preserve the base chip dump.")
            # Only replace the approved destination once the worker has fully succeeded.
            fd, name = tempfile.mkstemp(prefix=".spark-export-", suffix=".tmp", dir=path.parent)
            os.close(fd)
            self.export_temp, self.export_destination = Path(name), path
            self.status.setText(f"Exporting {path.name}…")
            request = {"node": node_id, "destination": name}
            if base is not None:
                request['base'] = str(base)
            self._start(action, request)
        except (OSError, ValueError) as error:
            self._discard_export()
            self.status.setText(str(error))

    def _discard_export(self):
        if self.export_temp is not None:
            self.export_temp.unlink(missing_ok=True)
            self.export_temp = None

    def context_menu(self, position):
        index = self.view.indexAt(position)
        if not index.isValid() or self.busy:
            return
        self.view.setCurrentIndex(index)
        node = self.selected_node()
        menu = QMenu(self)
        if node.span:
            if controller_role(node.name):
                action = menu.addAction("Export flash BIN", lambda: self.choose_export("bin", node.id))
                action.setEnabled(node.programming)
                menu.addAction("Export original component…", lambda: self.choose_export("component", node.id))
                if self._can_rebuild(node):
                    menu.addAction("Build with chip dump…", self.choose_rebuild)
            else:
                menu.addAction("Export BIN", lambda: self.choose_export("bin", node.id))
        menu.exec(self.view.viewport().mapToGlobal(position))

    def dragEnterEvent(self, event):
        urls = event.mimeData().urls()
        if not self.busy and len(urls) == 1 and urls[0].isLocalFile():
            event.acceptProposedAction()

    def dropEvent(self, event):
        urls = event.mimeData().urls()
        if not self.busy and len(urls) == 1 and urls[0].isLocalFile():
            event.acceptProposedAction()
            self.load_file(urls[0].toLocalFile())

    def shutdown(self):
        self.closing = True
        self.timer.stop()
        if self.process.state() != QProcess.ProcessState.NotRunning:
            self._terminate_worker()
            self.process.waitForFinished(3000)
        self.action = None
        self._discard_export()
        for temp in (self.job, self.session):
            if temp:
                temp.cleanup()
        self.job = self.session = None


class BiosUtilsPage(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("biosWorkspace")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setChildrenCollapsible(False)
        sidebar = QFrame()
        sidebar.setObjectName("biosSidebar")
        sidebar.setMinimumWidth(148)
        sidebar.setMaximumWidth(220)
        sidebar_layout = QVBoxLayout(sidebar)
        sidebar_layout.setContentsMargins(12, 22, 10, 12)
        sidebar_layout.setSpacing(12)
        sidebar_layout.addWidget(label("UTILITIES", "fieldLabel"))
        self.navigation = QListWidget()
        self.navigation.setObjectName("biosNavigation")
        self.navigation.setAccessibleName("BIOS utilities")
        self.navigation.addItem("BIOS Extractor")
        sidebar_layout.addWidget(self.navigation, 1)
        splitter.addWidget(sidebar)
        self.pages = QStackedWidget()
        self.extractor = BiosExtractor()
        self.pages.addWidget(self.extractor)
        splitter.addWidget(self.pages)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([166, 850])
        self.navigation.currentRowChanged.connect(self.pages.setCurrentIndex)
        self.navigation.setCurrentRow(0)
        layout.addWidget(splitter)

    def shutdown(self):
        self.extractor.shutdown()
