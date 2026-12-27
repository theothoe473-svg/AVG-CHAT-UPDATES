"""AVG Chat app. Double-click to start."""
import array
import ctypes
import hashlib
import importlib.util
import json
import os
import re
import time
import urllib.request
import urllib.parse
import queue
import select
import shutil
import site
import socket
import ssl
import subprocess
import sys
import threading
from pathlib import Path


def self_command(*args):
    """The command that starts this app again, as a .pyw or as a built .exe."""
    if getattr(sys, "frozen", False):
        return [sys.executable, *args]
    return [sys.executable, str(Path(__file__).resolve()), *args]


RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def starts_with_windows():
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            winreg.QueryValueEx(key, "AVGChat")
        return True
    except (ImportError, OSError):
        return False


def set_start_with_windows(enabled):
    import winreg
    command = self_command()
    if not getattr(sys, "frozen", False):
        windowless = Path(sys.executable).with_name("pythonw.exe")
        if windowless.is_file():
            command[0] = str(windowless)
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        if enabled:
            winreg.SetValueEx(key, "AVGChat", 0, winreg.REG_SZ,
                              " ".join(f'"{part}"' for part in command))
        else:
            try:
                winreg.DeleteValue(key, "AVGChat")
            except FileNotFoundError:
                pass


def install_dependencies():
    """Install missing packages the first time the app is opened."""
    if getattr(sys, "frozen", False):
        return  # the .exe already contains everything
    missing = [p for p, module in (("PySide6", "PySide6"), ("cryptography", "cryptography"),
               ("websockets", "websockets"), ("pywebview", "webview"))
               if not importlib.util.find_spec(module)]
    if sys.platform == "win32":
        for package, module in (("winrt-runtime", "winrt.runtime"),
                ("winrt-Windows.Foundation", "winrt.windows.foundation"),
                ("winrt-Windows.Foundation.Collections", "winrt.windows.foundation.collections"),
                ("winrt-Windows.Media", "winrt.windows.media"),
                ("winrt-Windows.Media.Control", "winrt.windows.media.control"),
                ("winrt-Windows.Storage.Streams", "winrt.windows.storage.streams")):
            try:
                found = importlib.util.find_spec(module)
            except ModuleNotFoundError:
                found = None
            if not found:
                missing.append(package)
        if not importlib.util.find_spec("pycaw"):
            missing.append("pycaw")  # music volume slider
    if not missing:
        return
    box = ctypes.windll.user32.MessageBoxW
    if box(None, "AVG Chat needs to download " + " and ".join(missing)
           + ". Install now?", "AVG Chat", 0x24) != 6:
        sys.exit(0)
    python = Path(sys.executable).with_name("python.exe")
    result = subprocess.run(
        [str(python), "-m", "pip", "install", *missing],
        creationflags=subprocess.CREATE_NEW_CONSOLE)
    if result.returncode != 0:
        box(None, "Install failed. Check your internet.", "AVG Chat", 0x10)
        sys.exit(1)
    site.addsitedir(site.getusersitepackages())
    importlib.invalidate_caches()


install_dependencies()
sys.path.insert(0, str(Path(__file__).resolve().parent))

from PySide6.QtCore import (Qt, QThread, Signal, QTimer, QBuffer,
                            QByteArray, QSize, QStandardPaths, QEvent)
from PySide6.QtGui import QMovie, QImageReader, QPainter, QPixmap
from PySide6.QtMultimedia import (QAudioFormat, QAudioSink, QAudioSource,
                                  QMediaDevices)
from PySide6.QtWidgets import (
    QApplication, QWidget, QDialog, QStackedWidget, QVBoxLayout,
    QHBoxLayout, QLabel, QLineEdit, QPushButton, QListWidget, QProgressBar,
    QListWidgetItem, QTreeWidget, QTreeWidgetItem, QFileDialog, QMenu,
    QInputDialog, QDialogButtonBox, QCheckBox, QTabWidget, QComboBox, QSlider)

import secure

# Saved login: token and private key, locked to your Windows account
LOGIN_FILE = Path(os.environ.get("APPDATA", Path.home())) / "AVGChat2" / "login.bin"
ROLE = Qt.ItemDataRole.UserRole
LOCAL = ("127.0.0.1", "localhost")

STYLE = """
QWidget { background: #191b20; color: #e3e5eb; font-family: "Segoe UI"; font-size: 14px; }
QLineEdit, QListWidget, QTreeWidget { background: #22252c; border: 1px solid #30343d; border-radius: 10px; padding: 8px; selection-background-color: #626cdb; }
QLineEdit:focus { border: 1px solid #828bfa; }
QPushButton { background: #30343e; border: 1px solid #393e49; border-radius: 9px; padding: 8px 12px; }
QPushButton:hover { background: #414753; color: white; }
QPushButton:pressed { background: #272b34; }
QPushButton:disabled { color: #777e8b; }
QPushButton#primary { background: #6671e8; color: white; border: 1px solid #7781f3; font-weight: 600; }
QPushButton#primary:hover { background: #7883f5; }
QPushButton#nav { background: transparent; text-align: left; }
QPushButton#nav:hover { background: #353a44; }
QWidget#sidebar { background: #252830; border-right: 1px solid #30343d; }
QListWidget::item, QTreeWidget::item { padding: 8px; border-radius: 6px; }
QListWidget::item:hover, QTreeWidget::item:hover { background: #343943; }
QListWidget::item:selected, QTreeWidget::item:selected { background: #414754; color: white; }
QMenu { background: #252830; border: 1px solid #3a3f49; border-radius: 8px; padding: 5px; }
QMenu::item { padding: 7px 14px; border-radius: 5px; }
QMenu::item:selected { background: #5964ca; }
QComboBox, QTabWidget::pane { border: 1px solid #393e49; border-radius: 8px; padding: 6px; }
QTabBar::tab { background: #30343e; padding: 8px 14px; }
QTabBar::tab:selected { background: #5865d6; }
QScrollBar:vertical { background: transparent; width: 9px; margin: 2px; }
QScrollBar::handle:vertical { background: #484e5b; border-radius: 3px; min-height: 24px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0px; }
QToolTip { background: #30343e; color: white; border: 1px solid #484e5b; padding: 5px; }
"""

from websockets.sync.client import connect as ws_connect
from websockets.exceptions import WebSocketException

def connect(invite):
    return ws_connect(invite.strip(), open_timeout=15, max_size=8_000_000)


def lan_address():
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("8.8.8.8", 80))  # sends nothing
            return probe.getsockname()[0]
    except OSError:
        return "127.0.0.1"


class Network(QThread):
    reply = Signal(dict)

    def __init__(self):
        super().__init__()
        self.jobs = queue.Queue()
        self.closing = threading.Event()

    def open(self, invite, op):
        """Connect, waiting patiently while a sleeping server wakes up."""
        delays = [5, 10, 15, 20, 30, 30]
        while True:
            try:
                return connect(invite)
            except (OSError, TimeoutError, WebSocketException) as error:
                status = getattr(getattr(error, "response", None), "status_code", None)
                waking = isinstance(error, TimeoutError) or status in (429, 502, 503)
                if not waking or not delays:
                    raise
                headers = getattr(getattr(error, "response", None), "headers", {})
                why = (f"HTTP {status} {headers.get('x-render-routing', '')}".strip()
                       if status else "no answer in 15 seconds")
                self.reply.emit({"op": "waking", "why": why})
                if self.closing.wait(delays.pop(0)):
                    raise

    def run(self):
        current, conn = None, None
        while True:
            job = self.jobs.get()
            if job is None:
                if conn:
                    conn.close()
                break
            invite, request = job
            try:
                if invite != current or conn is None:
                    if conn:
                        conn.close()
                    conn = self.open(invite, request["op"])
                    current = invite
                conn.send(json.dumps(request))
                answer = json.loads(conn.recv(timeout=20))
                # Preserve the requested ID even if the server omits it.
                if request["op"] == "leave_server":
                    answer.setdefault("op", "leave_server")
                    answer["server"] = request["server"]
            except (OSError, ValueError, TimeoutError, WebSocketException) as error:
                if conn:
                    conn.close()
                conn, current = None, None
                answer = {"op": request["op"], "error": "Can't reach the server: " + str(error)}
            if request["op"] == "send":
                answer["sent_to"] = request["chat"]
            self.reply.emit(answer)


class CallLink(QThread):
    """A second connection that carries only call audio."""
    frame = Signal(dict)
    ended = Signal()

    def __init__(self, invite, token, chat):
        super().__init__()
        self.invite, self.token, self.chat = invite, token, chat
        self.outgoing = queue.Queue(maxsize=50)
        self.running = True

    def run(self):
        try:
            with connect(self.invite) as conn:
                conn.send(json.dumps({"op": "call", "token": self.token,
                                      "chat": self.chat}))
                reply = json.loads(conn.recv(timeout=15))
                if not reply.get("ok"):
                    return
                while self.running:
                    while not self.outgoing.empty():
                        conn.send(json.dumps(self.outgoing.get()))
                    try:
                        message = json.loads(conn.recv(timeout=0.02))
                        self.frame.emit(message)
                    except TimeoutError:
                        continue
        except (OSError, ValueError, TimeoutError, WebSocketException):
            pass
        finally:
            self.ended.emit()


def draw_crown(painter, x, y, width, height, line):
    """A white crown outline inside the given box."""
    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QColor, QPen, QPolygonF
    shape = ((0.08, 1), (0, 0.15), (0.3, 0.55), (0.5, 0), (0.7, 0.55), (1, 0.15), (0.92, 1))
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    pen = QPen(QColor("white"), line)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawPolygon(QPolygonF([QPointF(x + a * width, y + b * height) for a, b in shape]))
    painter.restore()


class LogoButton(QPushButton):
    """The AVG button with a crown on top."""
    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        draw_crown(painter, self.width() / 2 - 13, 7, 26, 15, 2)
        painter.setPen(Qt.GlobalColor.white)
        font = painter.font()
        font.setPixelSize(16)
        font.setBold(True)
        painter.setFont(font)
        painter.drawText(self.rect().adjusted(0, 22, 0, -3), Qt.AlignmentFlag.AlignCenter, "AVG")


def button(text, action):
    widget = QPushButton(text)
    widget.setAutoDefault(False)
    widget.clicked.connect(lambda: action())
    return widget


PREF_FILE = Path(os.environ.get("APPDATA", Path.home())) / "AVGChat2" / "preferences.json"
BAD_WORDS = re.compile(r"\b(?:fuck\w*|shit\w*|bitch\w*|asshole\w*|bastard\w*|dickhead\w*|cunt\w|cunt)\b", re.IGNORECASE)

def censor(text):
    return BAD_WORDS.sub(lambda m: "*" * len(m.group()), text)


class BackgroundPage(QWidget):
    """Paint a local background behind the page's controls."""
    def __init__(self, owner):
        super().__init__()
        self.owner = owner

    def paintEvent(self, event):
        super().paintEvent(event)
        pix = self.owner.background_frame
        if pix is not None and not pix.isNull():
            painter = QPainter(self)
            bar = getattr(self.owner, "music", None)
            extra = bar.height() if bar is not None and not bar.isHidden() else 0
            whole = QSize(self.width(), self.height() + extra)
            scaled = pix.scaled(whole, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                                Qt.TransformationMode.SmoothTransformation)
            painter.drawPixmap((self.width()-scaled.width())//2,
                               (whole.height()-scaled.height())//2, scaled)
            painter.fillRect(self.rect(), __import__('PySide6.QtGui', fromlist=['QColor']).QColor(20, 21, 25, 155))
            painter.end()


def music_app_name(app_id):
    """Only Spotify and Apple Music count; browsers and other players are ignored."""
    app_id = str(app_id).lower()
    if "spotify" in app_id:
        return "Spotify"
    if "applemusic" in app_id:
        return "Apple Music"
    return ""


def song_time(session, playing):
    """Seconds played and song length; (0, 0) when the app does not say."""
    from datetime import datetime, timezone
    try:
        timeline = session.get_timeline_properties()
        start = timeline.start_time.total_seconds()
        length = timeline.end_time.total_seconds() - start
        position = timeline.position.total_seconds() - start
        if length <= 0:
            return 0, 0
        if playing:  # apps only report now and then, so count on from the report
            age = (datetime.now(timezone.utc) - timeline.last_updated_time).total_seconds()
            if 0 < age <= length:
                position += age
        return int(max(0, min(position, length))), int(length)
    except (OSError, AttributeError, TypeError, ValueError, OverflowError):
        return 0, 0


def clock_time(seconds):
    return f"{seconds // 60}:{seconds % 60:02d}"


class NowPlaying(QThread):
    """Asks Windows what Spotify or Apple Music is playing, once a second."""
    changed = Signal(dict)
    failed = Signal(str)

    def __init__(self):
        super().__init__()
        self.commands = queue.Queue()
        self.closing = threading.Event()
        self.current = ""

    def run(self):
        try:
            import asyncio
            asyncio.run(self.watch())
        except Exception as error:
            self.failed.emit(str(error))

    async def watch(self):
        from winrt.windows.media.control import (
            GlobalSystemMediaTransportControlsSessionManager as Manager)
        manager = await Manager.request_async()
        previous = None
        while not self.closing.is_set():
            try:
                state = await self.read(manager)
            except OSError:  # the music app closed while we were reading it
                state = {}
            if state != previous:
                previous = state
                self.changed.emit(state)
            for _ in range(10):  # react quickly to buttons and the slider
                if self.closing.is_set() or not self.commands.empty():
                    break
                self.closing.wait(0.1)

    async def read(self, manager):
        players = [(music_app_name(s.source_app_user_model_id), s)
                   for s in manager.get_sessions()]
        players = [(name, s) for name, s in players if name]
        if not players:
            while not self.commands.empty():
                self.commands.get()
            return {}
        # 4 means "playing". Prefer whichever app is making sound.
        # Stay on the same app when it is paused.
        players.sort(key=lambda p: (int(p[1].get_playback_info().playback_status) != 4,
                                    p[0] != self.current))
        name, session = players[0]
        self.current = name
        while not self.commands.empty():
            command = self.commands.get()
            if command == "toggle":
                await session.try_toggle_play_pause_async()
            elif command == "next":
                await session.try_skip_next_async()
            elif command == "previous":
                await session.try_skip_previous_async()
            elif command.startswith("volume:"):
                self.volume(name, int(command[7:]))
        info = await session.try_get_media_properties_async()
        if info is None or not info.title:
            return {}
        artist = info.artist or ""
        if name == "Apple Music":  # it sends "Artist \u2014 Album" here
            artist = artist.split(" \u2014 ")[0]
        cover = b""
        if info.thumbnail is not None:
            try:
                from winrt.windows.storage.streams import Buffer, InputStreamOptions
                stream = await info.thumbnail.open_read_async()
                if 0 < stream.size < 5_000_000:
                    data = await stream.read_async(Buffer(stream.size), stream.size,
                                                   InputStreamOptions.READ_AHEAD)
                    cover = bytes(memoryview(data)[:data.length])
            except OSError:
                pass  # the cover often arrives a moment after the title
        playing = int(session.get_playback_info().playback_status) == 4
        position, length = song_time(session, playing)
        return {"position": position, "length": length,
                "app": name, "title": info.title, "artist": artist, "cover": cover,
                "playing": playing, "volume": self.volume(name)}

    def volume(self, app, level=None):
        """Read or set the music app's own volume (0-100). None if unavailable."""
        try:
            sys.coinit_flags = 0  # match the COM mode of this thread
            from pycaw.pycaw import AudioUtilities
            process = "spotify.exe" if app == "Spotify" else "applemusic.exe"
            found = [s.SimpleAudioVolume for s in AudioUtilities.GetAllSessions()
                     if s.Process and s.Process.name().lower() == process]
            if not found:
                return None
            if level is not None:
                for control in found:
                    control.SetMasterVolume(level / 100, None)
            return round(found[0].GetMasterVolume() * 100)
        except Exception:
            return None


def media_icon(kind):
    """Plain white player icons, drawn here so Windows cannot swap in emoji."""
    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QColor, QIcon, QPolygonF
    pix = QPixmap(64, 64)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor("white"))
    def shape(*points):
        painter.drawPolygon(QPolygonF([QPointF(x, y) for x, y in points]))
    if kind == "play":
        shape((18, 10), (54, 32), (18, 54))
    elif kind == "pause":
        painter.drawRoundedRect(15, 11, 12, 42, 3, 3)
        painter.drawRoundedRect(37, 11, 12, 42, 3, 3)
    elif kind == "next":
        shape((12, 13), (43, 32), (12, 51))
        painter.drawRoundedRect(44, 13, 9, 38, 3, 3)
    else:  # previous
        shape((52, 13), (21, 32), (52, 51))
        painter.drawRoundedRect(11, 13, 9, 38, 3, 3)
    painter.end()
    return QIcon(pix)


SCREEN = b"AVGSCREEN1"  # marks a picture inside an encrypted call packet
SCREEN_STOP = b"AVGSCREEN0"


def screen_icon():
    from PySide6.QtGui import QColor, QIcon, QPen
    pix = QPixmap(64, 64)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(QPen(QColor("white"), 5))
    painter.drawRoundedRect(6, 10, 52, 34, 5, 5)
    painter.drawLine(32, 45, 32, 54)
    painter.drawLine(19, 56, 45, 56)
    painter.end()
    return QIcon(pix)


def pick_device(devices, saved, default):
    """The saved microphone or speaker, or Windows' default if it is unplugged."""
    for device in devices:
        if bytes(device.id()).hex() == saved:
            return device
    return default


class MusicBar(QWidget):
    """Frosted glass "now playing" panel along the bottom of the page."""
    def __init__(self, owner, reader=None):
        super().__init__()
        self.owner = owner
        self.floating = reader is not None  # the copy under the big clock
        self.setFixedHeight(108)
        self.setStyleSheet(
            "QWidget { background: transparent; }"
            "QPushButton { background: rgba(255,255,255,28); border: 1px solid rgba(255,255,255,50); "
            "border-radius: 19px; padding: 0px; font-size: 16px; }"
            "QPushButton:hover { background: rgba(255,255,255,65); }"
            "QSlider::groove:horizontal { height: 4px; background: rgba(255,255,255,55); border-radius: 2px; }"
            "QSlider::sub-page:horizontal { background: white; border-radius: 2px; }"
            "QSlider::handle:horizontal { width: 12px; margin: -4px 0; background: white; border-radius: 6px; }")
        row = QHBoxLayout(self)
        row.setContentsMargins(24, 16, 24, 16)
        row.setSpacing(12)
        self.cover = QLabel("♫")
        self.cover.setFixedSize(64, 64)
        self.cover.setAlignment(Qt.AlignmentFlag.AlignCenter)
        row.addWidget(self.cover)
        words_box = QWidget()  # keeps its width when the progress bar is hidden
        words = QVBoxLayout(words_box)
        words.setContentsMargins(0, 0, 0, 0)
        words.setSpacing(2)
        words.addStretch()
        self.song, self.artist = QLabel(), QLabel()
        self.song.setStyleSheet("font-size: 16px; font-weight: 600;")
        self.artist.setStyleSheet("color: #d5d8e0; font-size: 12px;")
        for label in (self.song, self.artist):
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setMinimumWidth(1)  # long names must not stretch the window
            words.addWidget(label)
        timing = QHBoxLayout()
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(5)
        self.progress.setStyleSheet(
            "QProgressBar { background: rgba(255,255,255,55); border: none; border-radius: 2px; }"
            "QProgressBar::chunk { background: white; border-radius: 2px; }")
        self.left = QLabel()
        self.left.setStyleSheet("font-size: 11px; color: #e3e5eb;")
        self.left.setMinimumWidth(68)
        self.left.setAlignment(Qt.AlignmentFlag.AlignRight)
        timing.addWidget(self.progress, 1)
        timing.addWidget(self.left)
        words.addLayout(timing)
        words.addStretch()
        row.addWidget(words_box, 1)
        self.controls = []
        self.reader = reader or NowPlaying()
        side_box = QWidget()
        side_box.setFixedWidth(138)  # leaves the rest of the card for the song title
        side = QVBoxLayout(side_box)
        side.setContentsMargins(0, 0, 0, 0)
        side.setSpacing(4)
        side.addStretch()
        buttons = QHBoxLayout()
        buttons.setSpacing(12)
        side.addLayout(buttons)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(0, 100)
        self.slider.setFixedSize(138, 18)
        self.slider.valueChanged.connect(
            lambda value: self.reader.commands.put(f"volume:{value}"))
        side.addWidget(self.slider)
        side.addStretch()
        row.addWidget(side_box)
        for icon, command in (("previous", "previous"), ("play", "toggle"), ("next", "next")):
            control = button("", lambda c=command: self.reader.commands.put(c))
            control.setIcon(media_icon(icon))
            control.setIconSize(QSize(18, 18))
            control.setFixedSize(38, 38)
            buttons.addWidget(control)
            self.controls.append(control)
        self.show_song({})
        self.reader.changed.connect(self.show_song)
        self.reader.failed.connect(self.show_problem)

    def show_song(self, state):
        self.full = (state.get("title", "Nothing playing"),
                     f'{state["artist"]}  ·  {state["app"]}' if state
                     else "Play something in Spotify or Apple Music")
        self.fit_text()
        QTimer.singleShot(0, self.fit_text)  # again once the layout settles
        length, position = state.get("length", 0), state.get("position", 0)
        self.progress.setVisible(length > 0)
        self.left.setVisible(length > 0)
        if length > 0:
            self.progress.setRange(0, length)
            self.progress.setValue(position)
            self.left.setText(clock_time(length - position) + " left")
        for control in self.controls:
            control.setEnabled(bool(state))
        self.controls[1].setIcon(media_icon("pause" if state.get("playing") else "play"))
        level = state.get("volume")
        self.slider.setEnabled(level is not None)
        self.slider.setToolTip("Music volume" if level is not None else "Volume unavailable")
        if level is not None and not self.slider.isSliderDown():
            self.slider.blockSignals(True)
            self.slider.setValue(level)
            self.slider.blockSignals(False)
        art = QPixmap()
        if state.get("cover") and art.loadFromData(state["cover"]):
            from PySide6.QtGui import QPainterPath
            smooth = Qt.TransformationMode.SmoothTransformation
            art = art.scaled(64, 64, Qt.AspectRatioMode.KeepAspectRatioByExpanding, smooth)
            rounded = QPixmap(64, 64)
            rounded.fill(Qt.GlobalColor.transparent)
            painter = QPainter(rounded)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            path = QPainterPath()
            path.addRoundedRect(0, 0, 64, 64, 10, 10)
            painter.setClipPath(path)
            painter.drawPixmap((64 - art.width()) // 2, (64 - art.height()) // 2, art)
            painter.end()
            self.cover.setStyleSheet("")
            self.cover.setPixmap(rounded)
        else:
            self.cover.setStyleSheet("background: rgba(255,255,255,30); border-radius: 10px; font-size: 24px;")
            self.cover.setText("♫")

    def show_problem(self, why):
        self.full = ("Music detection is unavailable", why)
        self.fit_text()

    def fit_text(self):
        for label, text in zip((self.song, self.artist), self.full):
            label.setToolTip(text)
            label.setText(label.fontMetrics().elidedText(
                text, Qt.TextElideMode.ElideRight, max(60, label.width())))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        QTimer.singleShot(0, self.fit_text)

    def paintEvent(self, event):
        from PySide6.QtGui import QColor, QPainterPath, QPen
        from PySide6.QtCore import QRectF
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        card = QPainterPath()
        card.addRoundedRect(QRectF(self.rect()).adjusted(10, 8, -10, -8), 20, 20)
        picture = self.owner.background_frame
        if picture is not None and not picture.isNull():
            smooth = Qt.TransformationMode.SmoothTransformation
            top = self.y()
            whole = QSize(self.width(), top + self.height())  # page plus this bar
            left = 0
            if self.floating:
                whole, left, top = self.parentWidget().size(), self.x(), self.y()
            sharp = picture.scaled(whole, Qt.AspectRatioMode.KeepAspectRatioByExpanding, smooth)
            x = (whole.width() - sharp.width()) // 2 - left
            y = (whole.height() - sharp.height()) // 2 - top
            painter.drawPixmap(x, y, sharp)
            painter.fillRect(self.rect(), QColor(20, 21, 25, 155))
            # Shrinking and then enlarging the picture blurs it, like frosted glass.
            tiny = sharp.scaled(max(1, sharp.width() // 28), max(1, sharp.height() // 28),
                                Qt.AspectRatioMode.IgnoreAspectRatio, smooth)
            painter.save()
            painter.setClipPath(card)
            painter.drawPixmap(x, y, tiny.scaled(sharp.size(), Qt.AspectRatioMode.IgnoreAspectRatio, smooth))
            painter.fillPath(card, QColor(20, 21, 25, 70))
            painter.restore()
        painter.fillPath(card, QColor(255, 255, 255, 24))
        painter.setPen(QPen(QColor(255, 255, 255, 60), 1))
        painter.drawPath(card)


class Profile(QDialog):
    def __init__(self, app, data):
        super().__init__(app)
        self.setWindowTitle("AVG Chat - Profile")
        self.resize(420, 380)
        self.data = data
        self.movies = []
        layout = QVBoxLayout(self)
        self.pictures = {"banner": QLabel("Profile banner"), "avatar": QLabel("Profile picture")}
        for kind, label in self.pictures.items():
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            label.setFixedSize(360, 120) if kind == "banner" else label.setFixedSize(96, 96)
            label.setStyleSheet("background: #35373e; border-radius: 12px; color: #dbdee1;")
            layout.addWidget(label, 0, Qt.AlignmentFlag.AlignHCenter)
        name = QLabel(data["name"])
        name.setStyleSheet("font-size: 20px; font-weight: bold;")
        layout.addWidget(name)
        layout.addWidget(QLabel("About Me"))
        bio = QLabel(data.get("bio") or "No bio yet.")
        bio.setWordWrap(True)
        bio.setTextFormat(Qt.TextFormat.PlainText)
        bio.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(bio)
        code = hashlib.sha256(data["key"].encode()).hexdigest()[:20]
        layout.addWidget(QLabel(f"Safety code: {code}"))
        layout.addWidget(button("Copy user ID", lambda: QApplication.clipboard().setText(data["user"])))
        if data["user"] == app.my_id:
            layout.addWidget(button("Edit bio", lambda: self.edit_bio(app)))
            layout.addWidget(button("Change profile picture (GIF / PNG / JPG)", lambda: app.upload("avatar")))
            layout.addWidget(button("Change banner picture (GIF / PNG / JPG)", lambda: app.upload("banner")))

    def edit_bio(self, app):
        value, ok = QInputDialog.getMultiLineText(
            self, "Edit bio", "Your bio (up to 300 characters):", self.data.get("bio", ""))
        if not ok:
            return
        if len(value) > 300:
            self.setWindowTitle("Bio too long — maximum 300 characters")
            return
        app.send("set_bio", bio=value.strip())

    def show_image(self, image_id, raw):
        for kind, box in (("banner", QSize(360, 120)), ("avatar", QSize(96, 96))):
            if self.data.get(kind) != image_id:
                continue
            label = self.pictures[kind]
            if raw.startswith((b"GIF87a", b"GIF89a")):
                buffer = QBuffer(self)
                buffer.setData(QByteArray(raw))
                buffer.open(QBuffer.OpenModeFlag.ReadOnly)
                size = QImageReader(buffer).size()
                buffer.seek(0)
                movie = QMovie(buffer, QByteArray(), self)
                if size.isValid():
                    movie.setScaledSize(size.scaled(box, Qt.AspectRatioMode.KeepAspectRatio))
                self.movies.append((movie, buffer))
                label.setMovie(movie)
                movie.start()
            else:
                pix = QPixmap()
                if pix.loadFromData(raw):
                    label.setPixmap(pix.scaled(box, Qt.AspectRatioMode.KeepAspectRatio,
                                               Qt.TransformationMode.SmoothTransformation))


class Chat(QStackedWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("AVG Chat v3.4 Release")
        self.resize(1120, 720)
        self.setMinimumSize(800, 540)
        self.background_movie = None
        self.background_frame = None
        self.background_pages = []
        self.background_path = Path(os.environ.get("APPDATA", Path.home())) / "AVGChat2" / "background.json"
        self.hosting = None
        self.link = None
        self.old_links = []
        self.profile = None
        self.prefs = {"clock": True, "weather": True, "censor": True, "skip": False, "city": "", "clock_format": "12h"}
        try:
            self.prefs.update(json.loads(PREF_FILE.read_text()))
        except (OSError, ValueError, TypeError):
            pass
        self.onboarded = False
        self.weather_text = ""
        self.weather_queue = queue.Queue()
        self.weather_busy = False
        self.weather_next = 0
        self.reset()

        try:
            saved = json.loads(secure.protect(
                LOGIN_FILE.read_bytes(), undo=True))
        except (OSError, ValueError):
            saved = {}

        self.build_login(saved.get("server", "wss://YOUR-SERVICE.onrender.com"))
        self.build_chat()
        try:
            self.set_background(json.loads(self.background_path.read_text())["path"])
        except (OSError, ValueError, KeyError, TypeError):
            pass

        self.network = Network()
        self.network.reply.connect(self.receive)
        self.network.start()

        for interval, action in ((400, self.poll), (20, self.play)):
            timer = QTimer(self)
            timer.timeout.connect(action)
            timer.start(interval)

        if saved.get("token"):
            self.token = saved["token"]
            self.private = secure.unb64(saved["private"])
            self.known = saved.get("known", {})
            self.send("resume", chat="")

    def toggle_startup(self, enabled):
        try:
            set_start_with_windows(enabled)
            self.status.setText("AVG Chat will start with Windows." if enabled
                                else "AVG Chat will no longer start with Windows.")
        except (ImportError, OSError):
            self.status.setText("Windows would not save that setting.")

    def show_music(self):
        """Show or hide the now playing bar."""
        self.prefs["music_bar"] = not self.prefs.get("music_bar", True)
        self.sync_music()
        self.save_prefs()

    def sync_music(self):
        """Use the centered player on the clock page, the bottom bar elsewhere."""
        wanted = bool(self.prefs.get("music_bar", True))
        self.music.setVisible(wanted and self.main.currentIndex() != 2)
        self.idle_music.setVisible(wanted)
        for page in self.background_pages:
            page.update()

    def eventFilter(self, widget, event):
        if (event.type() == QEvent.Type.MouseButtonPress
                and event.button() == Qt.MouseButton.LeftButton
                and widget in self.click_off):
            spot = event.position().toPoint()
            if widget is self.tree.viewport():
                empty = self.tree.itemAt(spot) is None
            elif widget is self.rail_servers.viewport():
                empty = self.rail_servers.itemAt(spot) is None
            else:
                child = widget.childAt(spot)
                empty = not (widget is self.side and child is not None
                             and (child is self.dock or self.dock.isAncestorOf(child)))
            if empty:
                self.close_dm()
        return super().eventFilter(widget, event)

    def close_dm(self):
        chat = self.world.get("chats", {}).get(self.chat_id, {})
        if self.main.currentIndex() != 1 or chat.get("kind") not in ("dm", "group"):
            return
        self.chat_id = ""
        self.shown = None
        self.history.clear()
        self.title.setText("Pick a chat")
        self.tree.clearSelection()
        self.update_members()
        self.update_call_button()
        self.main.setCurrentIndex(2)

    def show_discord(self):
        # Keep the AVG connection and the Discord browser alive across switches.
        if self.discord_page is None:
            page = QWidget()
            layout = QVBoxLayout(page)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setSpacing(0)
            bar = QWidget()
            bar.setStyleSheet("background: #252830;")
            controls = QHBoxLayout(bar)
            controls.setContentsMargins(10, 6, 10, 6)
            controls.addWidget(button("AVG  ·  Switch to AVG", self.show_avg))
            controls.addStretch()
            controls.addWidget(button("Reload Discord", self.reload_discord))
            controls.addWidget(button("Open in browser", self.open_discord_browser))
            layout.addWidget(bar)
            self.discord_host = QWidget(page)
            self.discord_host.setAttribute(Qt.WidgetAttribute.WA_NativeWindow)
            self.discord_host.setStyleSheet("background: #1e1f22;")
            layout.addWidget(self.discord_host, 1)
            self.discord_page = page
            self.addWidget(page)
            self.start_discord_webview()
        self.setCurrentWidget(self.discord_page)

    def start_discord_webview(self):
        import uuid
        self.stop_discord_webview()
        folder = Path(os.environ.get("APPDATA", Path.home())) / "AVGChat2" / "DiscordWebView2"
        folder.mkdir(parents=True, exist_ok=True)
        self.discord_handle_file = folder / ("host-" + uuid.uuid4().hex + ".txt")
        self.discord_hwnd = 0
        self.discord_host.winId()
        cmd = self_command("--discord-webview2",
                           str(int(self.discord_host.winId())), str(self.discord_handle_file))
        try:
            self.discord_process = subprocess.Popen(cmd, creationflags=subprocess.CREATE_NO_WINDOW)
        except OSError as exc:
            from PySide6.QtWidgets import QMessageBox
            QMessageBox.warning(self, "Discord", "Could not start Discord: " + str(exc))
            return
        self.discord_timer = QTimer(self)
        self.discord_timer.timeout.connect(self.resize_discord_webview)
        self.discord_timer.start(150)

    def resize_discord_webview(self):
        proc = getattr(self, "discord_process", None)
        if not proc:
            return
        if proc.poll() is not None:
            self.discord_timer.stop()
            self.discord_process = None
            from PySide6.QtWidgets import QMessageBox
            QMessageBox.warning(self, "Discord", "Discord WebView2 stopped. Check the DiscordWebView2 log in AVGChat2 under AppData, and make sure Microsoft Edge WebView2 Runtime is installed.")
            return
        if not self.discord_hwnd:
            try:
                self.discord_hwnd = int(self.discord_handle_file.read_text().strip())
            except (OSError, ValueError):
                return
        if self.currentWidget() is self.discord_page:
            user32 = discord_win32()
            user32.MoveWindow(self.discord_hwnd, 0, 0, self.discord_host.width(), self.discord_host.height(), True)

    def stop_discord_webview(self):
        timer = getattr(self, "discord_timer", None)
        if timer:
            timer.stop()
        proc = getattr(self, "discord_process", None)
        if proc and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()
        self.discord_process = None
        handle_file = getattr(self, "discord_handle_file", None)
        if handle_file:
            try:
                handle_file.unlink(missing_ok=True)
            except OSError:
                pass

    def reload_discord(self):
        self.start_discord_webview()

    def show_avg(self):
        self.setCurrentIndex(1)

    def open_discord_browser(self):
        import webbrowser
        webbrowser.open("https://discord.com/app")

    def reset(self):
        self.token = self.my_id = self.chat_id = ""
        self.private = None
        self.pending_key = None
        self.world = {}
        self.known = {}  # public keys seen before
        self.shown = None
        self.drawn = None
        self._rail_signature = None
        self.polling = False
        self.retry_at = 0
        self.images = {}
        self.dock_profile_loaded = False
        self.dock_profile_pending = False
        self.dock_avatar_id = None
        self.pending_leaves = set()
        self.pending_deletes = set()
        self.last_mention = None

    # ----- screens -----
    def build_login(self, address):
        page = QWidget()
        outer = QVBoxLayout(page)
        outer.setAlignment(Qt.AlignmentFlag.AlignCenter)
        outer.addWidget(QLabel("AVG Chat"))
        self.server = QLineEdit(address)
        self.name = QLineEdit()
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        for label, field in (("Username", self.name),
                             ("Password (8 or more)", self.password),
                             ("Server URL (wss://...)", self.server)):
            field.setFixedWidth(340)
            outer.addWidget(QLabel(label))
            outer.addWidget(field)
        outer.addWidget(button("Log in", lambda: self.sign_in("login")))
        outer.addWidget(button("Create account",
                               lambda: self.sign_in("register")))
        self.login_status = QLabel()
        outer.addWidget(self.login_status)
        self.addWidget(page)

    def build_chat(self):
        page = QWidget()
        row = QHBoxLayout(page)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        rail = QWidget()
        rail.setFixedWidth(76)
        rail.setStyleSheet("background: #191b20;")
        r = QVBoxLayout(rail)
        r.setContentsMargins(5, 10, 5, 5)
        home = LogoButton()
        home.setAutoDefault(False)
        home.setToolTip("Friends")
        home.clicked.connect(lambda: self.show_friends())
        home.setFixedHeight(50)
        home.setObjectName("primary")
        home.setMinimumWidth(64)
        home.setStyleSheet("padding: 8px 2px; font-size: 15px; font-weight: bold;")
        r.addWidget(home)
        self.rail_servers = QListWidget()
        self.rail_servers.setIconSize(QSize(32, 32))
        self.rail_servers.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.rail_servers.setStyleSheet("QListWidget { background: #1e1f22; border: none; padding: 0px; } QListWidget::item { padding: 3px; }")
        self.rail_servers.itemClicked.connect(self.select_rail_server)
        self.rail_servers.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.rail_servers.customContextMenuRequested.connect(self.rail_menu)
        r.addWidget(self.rail_servers, 1)
        row.addWidget(rail)
        side = QWidget()
        side.setObjectName("sidebar")
        side.setFixedWidth(245)
        side_layout = QVBoxLayout(side)
        side_layout.setContentsMargins(10, 12, 10, 10)
        dm_label = QLabel("DIRECT MESSAGES")
        dm_label.setStyleSheet("color: #a4aab8; font-size: 11px; font-weight: 600; padding: 5px 2px;")
        side_layout.addWidget(dm_label)
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.itemClicked.connect(self.pick)
        side_layout.addWidget(self.tree, 1)
        actions = QPushButton("＋  Create / manage")
        menu = QMenu(actions)
        for label, action in (("New group", self.new_group), ("New server", self.new_server), ("Join server", self.join_server), ("Browse public servers", self.browse_servers), ("Server settings / roles", self.server_settings),
                              ("Add people", self.add_people), ("Add channel", self.add_channel)):
            menu.addAction(label, action)
        actions.setMenu(menu)
        side_layout.addWidget(actions)
        side_layout.addWidget(button("♫  Music", self.show_music))
        self.clock_label = QLabel()
        self.weather_label = QLabel()
        side_layout.addWidget(self.clock_label)
        side_layout.addWidget(self.weather_label)
        self.muted = self.deafened = False
        dock = QWidget()
        dock.setObjectName("profileDock")
        dock.setStyleSheet("QWidget#profileDock { background: #30343e; border-radius: 12px; }"
                           "QPushButton { background: transparent; padding: 4px; }"
                           "QPushButton:hover { background: #41434a; }")
        d = QHBoxLayout(dock)
        d.setContentsMargins(5, 6, 5, 6)
        d.setSpacing(3)
        self.dock_avatar = QLabel("●")
        self.dock_avatar.setFixedSize(32, 32)
        self.dock_avatar.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.dock_avatar.setStyleSheet("background: #41434a; border-radius: 16px; color: #23a55a;")
        self.dock_avatar.setCursor(Qt.CursorShape.PointingHandCursor)
        self.dock_avatar.mousePressEvent = lambda event: self.send("profile", user=self.my_id) if self.my_id else None
        d.addWidget(self.dock_avatar)
        names = QVBoxLayout()
        names.setSpacing(0)
        self.dock_name = QLabel("AVG Chat")
        self.dock_name.setMinimumWidth(1)
        self.dock_name.setStyleSheet("font-weight: bold; background: transparent;")
        self.dock_status = QLabel("Online")
        self.dock_status.setStyleSheet("color: #a5a7af; font-size: 11px; background: transparent;")
        self.dock_name.setCursor(Qt.CursorShape.PointingHandCursor)
        self.dock_name.mousePressEvent = lambda event: self.send("profile", user=self.my_id) if self.my_id else None
        names.addWidget(self.dock_name)
        names.addWidget(self.dock_status)
        d.addLayout(names, 1)
        self.mute_button = button("🎙", self.toggle_mute)
        self.mute_button.setToolTip("Mute microphone")
        self.mute_button.setFixedWidth(26)
        self.deafen_button = button("🎧", self.toggle_deafen)
        self.deafen_button.setToolTip("Deafen")
        self.deafen_button.setFixedWidth(26)
        self.share_button = button("", self.toggle_share)
        self.share_button.setIcon(screen_icon())
        self.share_button.setToolTip("Share your screen")
        self.share_button.setFixedWidth(26)
        self.share_timer = QTimer(self)
        self.share_timer.timeout.connect(self.send_screen)
        self.viewers, self.dismissed = {}, set()
        d.addWidget(self.mute_button)
        d.addWidget(self.deafen_button)
        d.addWidget(self.share_button)
        settings = QPushButton("⚙")
        settings.setToolTip("Settings")
        settings.setFixedWidth(26)
        settings_menu = QMenu(settings)
        for label, action in (("Voice chat", self.voice_settings), ("Appearance", self.appearance), ("Onboarding & preferences", self.preferences), ("My profile", lambda: self.send("profile", user=self.my_id)),
                              ("Change profile picture", lambda: self.upload("avatar")),
                              ("Change banner picture", lambda: self.upload("banner")),
                              ("Change app background", self.choose_background),
                              ("Reset app background", self.reset_background),
                              ("Log out", self.log_out)):
            settings_menu.addAction(label, action)
        startup = settings_menu.addAction("Start with Windows")
        startup.setCheckable(True)
        startup.setChecked(starts_with_windows())
        startup.triggered.connect(self.toggle_startup)
        settings.setMenu(settings_menu)
        d.addWidget(settings)
        side_layout.addWidget(dock)
        self.status = QLabel()
        self.status.setWordWrap(True)
        side_layout.addWidget(self.status)
        row.addWidget(side)
        self.main = QStackedWidget()
        column = QVBoxLayout()
        column.setSpacing(0)
        column.addWidget(self.main, 1)
        self.music = MusicBar(self)
        self.music.setVisible(bool(self.prefs.get("music_bar", True)))
        column.addWidget(self.music)
        row.addLayout(column, 1)
        self.background_pages.append(self.music)  # repaint with the background
        friends = BackgroundPage(self)
        self.background_pages.append(friends)
        f = QVBoxLayout(friends)
        top = QHBoxLayout()
        friends_title = QLabel("Friends")
        friends_title.setStyleSheet("font-size: 23px; font-weight: 600; padding: 4px 8px;")
        top.addWidget(friends_title)
        for label in ("All", "Pending"):
            top.addWidget(button(label, lambda v=label: self.show_friends(v)))
        add = button("Add Friend", self.add_friend)
        add.setObjectName("primary")
        top.addWidget(add)
        discord_switch = button("Switch to Discord", self.show_discord)
        discord_switch.setToolTip("Open Discord inside AVG Chat")
        top.addWidget(discord_switch)
        top.addStretch()
        f.addLayout(top)
        self.friend_search = QLineEdit()
        self.friend_search.setPlaceholderText("Search friends or requests")
        f.addWidget(self.friend_search)
        self.friend_search.textChanged.connect(lambda _: self.refresh_friends())
        self.friend_heading = QLabel("Friends")
        self.friend_heading.setStyleSheet("color: #a4aab8; font-size: 12px; font-weight: 600; padding: 8px 2px;")
        f.addWidget(self.friend_heading)
        self.friend_rows = QVBoxLayout()
        f.addLayout(self.friend_rows)
        f.addStretch()
        self.friend_mode = "All"
        self.friend_signature = None
        self.main.addWidget(friends)
        chat = BackgroundPage(self)
        self.background_pages.append(chat)
        main = QVBoxLayout(chat)
        top = QHBoxLayout()
        self.title = QLabel("Pick a chat")
        self.title.setStyleSheet("font-size: 19px; font-weight: 600; padding: 5px;")
        self.call_button = button("Start call", self.toggle_call)
        self.call_button.setEnabled(False)
        top.addWidget(self.title, 1)
        top.addWidget(self.call_button)
        main.addLayout(top)
        self.history = QListWidget()
        self.history.setWordWrap(True)
        self.history.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.history.itemClicked.connect(lambda item: self.send("profile", user=item.data(ROLE)))
        self.history.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.history.customContextMenuRequested.connect(self.menu)
        self.composer = QLineEdit()
        self.composer.setMaxLength(4000)
        self.composer.setPlaceholderText("Write a message…")
        self.composer.setMinimumHeight(42)
        self.composer.returnPressed.connect(self.send_message)
        self.last_typing = 0
        self.composer.textEdited.connect(self.typing_event)
        content = QHBoxLayout()
        content.addWidget(self.history, 1)
        self.members = QListWidget()
        self.members.setFixedWidth(175)
        self.members.itemClicked.connect(lambda item: self.send("profile", user=item.data(ROLE)) if item.data(ROLE) else None)
        content.addWidget(self.members)
        main.addLayout(content, 1)
        self.typing_label = QLabel()
        main.addWidget(self.typing_label)
        typing_row = QHBoxLayout()
        typing_row.addWidget(self.composer, 1)
        emoji = QPushButton("Emoji")
        emoji.setAutoDefault(False)
        emoji.setMinimumHeight(42)
        emoji.setMenu(self.emoji_menu(emoji))
        typing_row.addWidget(emoji)
        main.addLayout(typing_row)
        self.main.addWidget(chat)
        idle = BackgroundPage(self)  # clock and player, shown after clicking off a DM
        self.background_pages.append(idle)
        center = QVBoxLayout(idle)
        center.addStretch()
        self.big_clock = QLabel()
        self.big_clock.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.big_clock.setStyleSheet("font-size: 72px; font-weight: 600; background: transparent;")
        center.addWidget(self.big_clock)
        self.idle_music = MusicBar(self, self.music.reader)
        self.idle_music.setMaximumWidth(640)
        self.music.reader.changed.connect(self.idle_music.show_song)
        self.music.reader.failed.connect(self.idle_music.show_problem)
        holder = QHBoxLayout()
        holder.addStretch(1)
        holder.addWidget(self.idle_music, 8)
        holder.addStretch(1)
        center.addLayout(holder)
        center.addStretch()
        self.main.addWidget(idle)
        self.background_pages.append(self.idle_music)
        self.main.currentChanged.connect(lambda _: self.sync_music())
        self.sync_music()
        self.music.reader.start()
        self.click_off = (side, rail, self.tree.viewport(), self.rail_servers.viewport())
        self.side, self.dock = side, dock
        for widget in self.click_off:
            widget.installEventFilter(self)
        self.addWidget(page)
        self.discord_page = None
        self.discord_view = None
        self.discord_profile = None
        self.pref_timer = QTimer(self)
        self.pref_timer.timeout.connect(self.update_widgets)
        self.pref_timer.start(1000)
        self.update_widgets()

    def save_prefs(self):
        try:
            PREF_FILE.parent.mkdir(parents=True, exist_ok=True)
            PREF_FILE.write_text(json.dumps(self.prefs))
        except OSError:
            self.say("Could not save preferences.")
        self.update_widgets()
        self.shown = None

    def update_widgets(self):
        self.clock_label.setVisible(bool(self.prefs["clock"]))
        self.clock_label.setText(time.strftime("%H:%M" if self.prefs.get("clock_format") == "24h" else "%I:%M %p"))
        self.big_clock.setVisible(bool(self.prefs["clock"]))
        self.big_clock.setText(self.clock_label.text())
        self.weather_label.setVisible(bool(self.prefs["weather"]))
        try:
            while True:
                city, value = self.weather_queue.get_nowait()
                self.weather_busy = False
                if city == self.prefs["city"]:
                    self.weather_text = value
        except queue.Empty:
            pass
        city = self.prefs["city"]
        if self.prefs["weather"] and city and not self.weather_busy and time.monotonic() >= self.weather_next:
            self.weather_busy = True
            self.weather_next = time.monotonic() + 900
            def fetch():
                value = "Weather unavailable"
                try:
                    def get(url):
                        with urllib.request.urlopen(url, timeout=10) as r:
                            return json.load(r)
                    geo = get("https://geocoding-api.open-meteo.com/v1/search?" + urllib.parse.urlencode({"name": city, "count": 1}))["results"][0]
                    data = get("https://api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode({"latitude": geo["latitude"], "longitude": geo["longitude"], "current": "temperature_2m", "temperature_unit": "fahrenheit"}))
                    value = f'{geo["name"]}: {data["current"]["temperature_2m"]}°F'
                except Exception:
                    pass
                self.weather_queue.put((city, value))
            threading.Thread(target=fetch, daemon=True).start()
        self.weather_label.setText(self.weather_text if city else "Weather: set city in preferences")

    def appearance(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("Settings - Appearance")
        dialog.resize(430, 460)
        layout = QVBoxLayout(dialog)
        tabs = QTabWidget()
        layout.addWidget(tabs)
        page = QWidget()
        content = QVBoxLayout(page)
        tabs.addTab(page, "Appearance")
        clock = QCheckBox("Show clock")
        weather = QCheckBox("Show weather")
        censor = QCheckBox("Censor profanity")
        for widget, key in ((clock, "clock"), (weather, "weather"), (censor, "censor")):
            widget.setChecked(bool(self.prefs[key]))
            content.addWidget(widget)
        fmt = QComboBox()
        fmt.addItems(["12h", "24h"])
        fmt.setCurrentText(self.prefs.get("clock_format", "12h"))
        content.addWidget(QLabel("Clock format"))
        content.addWidget(fmt)
        city = QLineEdit(self.prefs.get("city", ""))
        city.setPlaceholderText("City name for weather")
        content.addWidget(QLabel("Weather location"))
        content.addWidget(city)
        content.addWidget(button("Change profile picture", lambda: self.upload("avatar")))
        content.addWidget(button("Change profile banner", lambda: self.upload("banner")))
        content.addWidget(button("Change app background", self.choose_background))
        content.addWidget(button("Reset app background", self.reset_background))
        def save_appearance():
            self.prefs.update(clock=clock.isChecked(), weather=weather.isChecked(),
                              censor=censor.isChecked(), clock_format=fmt.currentText())
            new_city = city.text().strip()
            if new_city != self.prefs.get("city"):
                self.weather_next = 0
                self.weather_text = "Loading weather…"
            self.prefs["city"] = new_city
            self.save_prefs()
            self.update_widgets()
            dialog.accept()
        layout.addWidget(button("Save appearance", save_appearance))
        layout.addWidget(button("Close", dialog.reject))
        dialog.exec()

    def preferences(self, onboarding=False):
        dialog = QDialog(self)
        dialog.setWindowTitle("Welcome to AVG Chat" if onboarding else "Preferences")
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel("Choose your settings"))
        checks = {}
        for key, label in (("clock", "Show clock"), ("weather", "Show weather"), ("censor", "Censor profanity")):
            c = QCheckBox(label)
            c.setChecked(bool(self.prefs[key]))
            checks[key] = c
            layout.addWidget(c)
        city = QLineEdit(self.prefs["city"])
        city.setPlaceholderText("City for weather (optional)")
        layout.addWidget(city)
        skip = QCheckBox("Don't show onboarding again")
        skip.setChecked(bool(self.prefs["skip"]))
        layout.addWidget(skip)
        def save():
            for key, c in checks.items():
                self.prefs[key] = c.isChecked()
            if self.prefs["city"] != city.text().strip():
                self.weather_next = 0
                self.weather_text = "Loading weather…"
            self.prefs["city"] = city.text().strip()
            self.prefs["skip"] = skip.isChecked()
            self.save_prefs()
            dialog.accept()
        layout.addWidget(button("Continue" if onboarding else "Save", save))
        if onboarding:
            layout.addWidget(button("Skip", save))
        dialog.exec()
        if onboarding:
            self.tour()

    def tour(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("AVG Chat tour")
        layout = QVBoxLayout(dialog)
        label = QLabel()
        label.setWordWrap(True)
        label.setMinimumWidth(330)
        layout.addWidget(label)
        steps = ["Click AVG at the top left to open Friends.", "Use Add Friend on the Friends page and enter their username.", "Your direct messages appear in the left sidebar under Direct Messages. Select a friend to open a DM.", "Use the settings cog at the bottom left to change preferences later."]
        index = [0]
        def show():
            label.setText(f"{index[0]+1}/{len(steps)} — {steps[index[0]]}")
            next_button.setText("Finish" if index[0] == len(steps)-1 else "Next")
        def advance():
            if index[0] == len(steps)-1:
                dialog.accept()
            else:
                index[0] += 1
                show()
        next_button = button("Next", advance)
        layout.addWidget(next_button)
        layout.addWidget(button("Skip tour", dialog.accept))
        show()
        dialog.exec()

    def show_friends(self, mode="All"):
        self.friend_mode = mode
        self.friend_signature = None
        self.main.setCurrentIndex(0)
        self.refresh_friends()

    def show_requests(self):
        self.show_friends("Pending")

    def refresh_friends(self):
        ids = self.world.get("requests" if self.friend_mode == "Pending" else "friends", [])
        people = self.world.get("people", {})
        query = self.friend_search.text().strip().casefold()
        signature = (self.friend_mode, query, tuple((u, people.get(u, {}).get("name", "")) for u in ids))
        if signature == self.friend_signature:
            return
        self.friend_signature = signature
        while self.friend_rows.count():
            item = self.friend_rows.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self.friend_heading.setText(f"{self.friend_mode} — {len(ids)}")
        for user in ids:
            name = people.get(user, {}).get("name", "")
            if query not in name.casefold():
                continue
            line = QWidget()
            layout = QHBoxLayout(line)
            profile_name = button(name, lambda u=user: self.send("profile", user=u))
            profile_name.setToolTip("View profile")
            profile_name.setStyleSheet("text-align: left; background: transparent;")
            layout.addWidget(profile_name, 1)
            if self.friend_mode == "Pending":
                for label, answer in (("Accept", "yes"), ("Ignore", "no")):
                    layout.addWidget(button(label, lambda u=user, a=answer: self.send("answer", user=u, accept=a)))
            else:
                layout.addWidget(button("Message", lambda u=user: self.open_dm(u)))
                layout.addWidget(button("Profile", lambda u=user: self.send("profile", user=u)))
            self.friend_rows.addWidget(line)
        if not ids:
            self.friend_rows.addWidget(QLabel("No pending requests." if self.friend_mode == "Pending" else "No friends yet. Add a friend to get started."))

    def open_dm(self, user):
        for cid, chat in self.world.get("chats", {}).items():
            if chat["kind"] == "dm" and user in chat["members"]:
                self.chat_id = cid
                self.shown = None
                self.history.clear()
                self.title.setText(self.chat_name(cid))
                self.main.setCurrentIndex(1)
                self.update_call_button()
                self.poll()
                return

    # ----- networking -----
    def say(self, text):
        self.status.setText(text)
        self.login_status.setText(text)

    def send(self, op, **values):
        invite = self.server.text().strip()
        self.network.jobs.put((invite, {"op": op, "token": self.token, **values}))

    def sign_in(self, op):
        name, password = self.name.text().strip(), self.password.text()
        if not name or len(password) < 8:
            self.say("Enter a username and a password of 8 or more.")
            return
        secret, lock_key = secure.password_keys(name, password)
        extra = {}
        if op == "register":
            private = secure.new_private_key()
            extra = {"public": secure.public_key(private),
                     "locked": secure.seal(lock_key, private)}
        self.pending_key = lock_key
        self.say("Connecting...")
        self.send(op, name=name, secret=secret, **extra)

    def save_login(self):
        data = {"server": self.server.text().strip(), "token": self.token,
                "private": secure.b64(self.private), "known": self.known}
        try:
            LOGIN_FILE.parent.mkdir(parents=True, exist_ok=True)
            LOGIN_FILE.write_bytes(
                secure.protect(json.dumps(data).encode()))
        except OSError:
            self.say("Could not save your login.")

    def poll(self):
        for user, view in list(self.viewers.items()):
            if time.monotonic() - view[2] > 6:  # they stopped without saying so
                self.close_viewer(user)
        if self.token and not self.polling and time.monotonic() >= self.retry_at:
            self.polling = True
            if self.my_id:
                self.send("poll", chat=self.chat_id,
                          have=self.shown[-1]["id"] if self.shown else 0)
            else:  # the server was asleep when the app opened; try again
                self.send("resume", chat="")

    # ----- encryption helpers -----
    def member_keys(self, chat_id):
        people = self.world["people"]
        members = self.world["chats"][chat_id]["members"]
        return {user: people[user]["key"] for user in members}

    def keys_trusted(self):
        """Refuse to continue if someone's key suddenly changes."""
        changed = False
        for user, person in self.world["people"].items():
            if user not in self.known:
                self.known[user] = person["key"]
                changed = True
            elif self.known[user] != person["key"]:
                self.say(f"Warning: {person['name']}'s key changed. "
                         "Sending is blocked.")
                return False
        if changed:
            self.save_login()
        return True

    # ----- actions -----
    def chat_name(self, chat_id):
        chat = self.world["chats"][chat_id]
        if chat["kind"] == "dm":
            other = next(u for u in chat["members"] if u != self.my_id)
            return self.world["people"][other]["name"]
        return ("# " if chat["kind"] == "channel" else "") + chat["name"]

    def pick(self, item):
        kind, value = item.data(0, ROLE) or ("", "")
        if kind == "chat":
            self.main.setCurrentIndex(1)
            self.chat_id = value
            self.shown = None
            self.history.clear()
            self.title.setText(self.chat_name(value))
            self.update_members()
            self.update_call_button()
            self.poll()
        elif kind == "request":
            menu = QMenu(self)
            accept = menu.addAction("Accept")
            decline = menu.addAction("Decline")
            choice = menu.exec(self.cursor().pos())
            if choice in (accept, decline):
                self.send("answer", user=value,
                          accept="yes" if choice == accept else "no")

    def ask(self, title):
        value, ok = QInputDialog.getText(self, "AVG Chat", title)
        return value.strip() if ok else ""

    def choose_friends(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("Choose friends")
        layout = QVBoxLayout(dialog)
        boxes = QListWidget()
        for user in self.world.get("friends", []):
            item = QListWidgetItem(self.world["people"][user]["name"])
            item.setData(ROLE, user)
            item.setCheckState(Qt.CheckState.Unchecked)
            boxes.addItem(item)
        layout.addWidget(boxes)
        ok = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                              | QDialogButtonBox.StandardButton.Cancel)
        ok.accepted.connect(dialog.accept)
        ok.rejected.connect(dialog.reject)
        layout.addWidget(ok)
        if not dialog.exec():
            return []
        return [boxes.item(i).data(ROLE) for i in range(boxes.count())
                if boxes.item(i).checkState() == Qt.CheckState.Checked]

    def add_friend(self):
        name = self.ask("Friend's username:")
        if name:
            self.send("friend", name=name)
            self.status.setText("Sending friend request...")

    def new_group(self):
        name = self.ask("Group name:")
        users = self.choose_friends() if name else []
        if users:
            self.send("new_group", name=name, users=users)

    def choose_server_icon(self):
        path, _ = QFileDialog.getOpenFileName(self, "Choose server icon (required)", "", "Images (*.png *.jpg *.jpeg)")
        if not path:
            return "", None
        pix = QPixmap(path)
        if pix.isNull():
            return "", None
        pix = pix.scaled(128, 128, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        buf = QBuffer()
        buf.open(QBuffer.OpenModeFlag.WriteOnly)
        pix.save(buf, "PNG")
        return secure.b64(bytes(buf.data())), pix

    def new_server(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("Create server")
        layout = QVBoxLayout(dialog)
        name = QLineEdit()
        name.setPlaceholderText("Server name")
        name.setMaxLength(32)
        public = QCheckBox("Make server public")
        layout.addWidget(name)
        preview = QLabel("Server icon required")
        preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(preview)
        selected = {"icon": ""}
        def choose():
            data, pix = self.choose_server_icon()
            if data:
                selected["icon"] = data
                preview.setPixmap(pix.scaled(80, 80, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
                create.setEnabled(bool(name.text().strip()))
        layout.addWidget(button("Choose server icon", choose))
        layout.addWidget(public)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        create = buttons.button(QDialogButtonBox.StandardButton.Ok)
        create.setText("Create server")
        create.setEnabled(False)
        name.textChanged.connect(lambda value: create.setEnabled(bool(value.strip() and selected["icon"])))
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        if dialog.exec() and name.text().strip() and selected["icon"]:
            self.send("new_server", name=name.text().strip(), public=public.isChecked(), icon=selected["icon"])

    def rail_menu(self, position):
        from PySide6.QtWidgets import QMessageBox
        item = self.rail_servers.itemAt(position)
        if not item:
            return
        sid = item.data(ROLE)
        space = self.world.get("servers", {}).get(sid)
        if not space:
            return
        menu = QMenu(self)
        roles = menu.addAction("Roles")
        menu.addSeparator()
        is_owner = space.get("owner") == self.my_id
        delete = menu.addAction("Delete server") if is_owner else None
        leave = menu.addAction("Leave server") if not is_owner else None
        action = menu.exec(self.rail_servers.mapToGlobal(position))
        if action == roles:
            self.server_settings(sid, roles_only=True)
        elif delete is not None and action == delete:
            if QMessageBox.question(self, "Delete server permanently",
                    "Permanently delete " + space.get("name", "this server") + " for everyone? This cannot be undone.",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes:
                self.send("delete_server", server=sid)
        elif leave is not None and action == leave:
            if QMessageBox.question(self, "Leave server", "Leave " + space["name"] + "? This does not delete it for others.", QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes:
                self.pending_leaves.add(sid)
                self.draw_tree()
                self.send("leave_server", server=sid)

    def select_rail_server(self, item):
        sid = item.data(ROLE)
        for i in range(self.tree.topLevelItemCount()):
            section = self.tree.topLevelItem(i)
            if section.data(0, ROLE) == ("server", sid):
                section.setExpanded(True)
                self.tree.setCurrentItem(section)
                self.tree.scrollToItem(section)
                if section.childCount():
                    section.child(0).setExpanded(True)
                break

    def refresh_rail(self):
        from PySide6.QtGui import QIcon
        import base64
        servers = [(sid, space) for sid, space in self.world.get("servers", {}).items()
                   if sid not in self.pending_leaves]
        signature = tuple((sid, space.get("name", ""), space.get("icon", ""))
                          for sid, space in servers)
        if signature == self._rail_signature:
            return
        self._rail_signature = signature
        current = self.rail_servers.currentItem()
        selected = current.data(ROLE) if current else None
        scroll = self.rail_servers.verticalScrollBar().value()
        self.rail_servers.setUpdatesEnabled(False)
        try:
            self.rail_servers.clear()
            for sid, space in servers:
                item = QListWidgetItem()
                item.setData(ROLE, sid)
                item.setToolTip(space.get("name", "Server"))
                pix = QPixmap()
                raw_icon = space.get("icon")
                if raw_icon:
                    try:
                        if isinstance(raw_icon, str):
                            encoded = raw_icon.split(",", 1)[-1].strip()
                            encoded += "=" * (-len(encoded) % 4)
                            raw = base64.urlsafe_b64decode(encoded)
                        else:
                            raw = bytes(raw_icon)
                        pix.loadFromData(raw)
                    except (ValueError, TypeError):
                        pass
                if not pix.isNull():
                    # Match the 32px profile picture in the bottom dock.
                    from PySide6.QtGui import QPainterPath
                    from PySide6.QtCore import QRectF
                    thumb = pix.scaled(32, 32, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                                       Qt.TransformationMode.SmoothTransformation)
                    rounded = QPixmap(32, 32)
                    rounded.fill(Qt.GlobalColor.transparent)
                    painter = QPainter(rounded)
                    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
                    path = QPainterPath()
                    path.addEllipse(QRectF(0, 0, 32, 32))
                    painter.setClipPath(path)
                    painter.drawPixmap((32-thumb.width())//2, (32-thumb.height())//2, thumb)
                    painter.end()
                    item.setIcon(QIcon(rounded))
                else:
                    item.setText(space.get("name", "Server")[:3])
                self.rail_servers.addItem(item)
                if sid == selected:
                    self.rail_servers.setCurrentItem(item)
            self.rail_servers.verticalScrollBar().setValue(scroll)
        finally:
            self.rail_servers.setUpdatesEnabled(True)

    def browse_servers(self):
        self.send("public_servers")

    def join_server(self):
        code = self.ask("Enter the 15-character server invite code:")
        if code:
            self.pending_join_code = code
            self.send("lookup_server", code=code)

    def server_settings(self, sid=None, roles_only=False):
        sid = sid or self.current_server()
        if not sid:
            self.status.setText("Select a server channel first.")
            return
        space = self.world["servers"][sid]
        menu = QMenu(self)
        invite = menu.addAction("Copy invite code") if not roles_only else None
        role = menu.addAction("Create role")
        assign = menu.addAction("Assign role")
        visibility = menu.addAction("Toggle public / private") if not roles_only else None
        admin = menu.addAction("Admin: join server channels") if not roles_only and self.my_id == "f8cfb680d5519c07" else None
        action = menu.exec(self.cursor().pos())
        if admin is not None and action == admin:
            self.send("admin_access", server=sid)
        elif invite is not None and action == invite:
            QApplication.clipboard().setText(space.get("code", ""))
            self.status.setText("Invite code copied.")
        elif visibility is not None and action == visibility:
            self.send("server_settings", server=sid, public=not space.get("public", False))
        elif action == role:
            name = self.ask("Role name:")
            if not name:
                return
            dialog = QDialog(self)
            dialog.setWindowTitle("Role permissions")
            layout = QVBoxLayout(dialog)
            checks = {}
            for perm in ("Administrator", "Manage Channels", "Manage Roles", "Create Invite", "Manage Messages", "View Channels", "Send Messages", "Connect", "Speak", "Kick Members", "Ban Members"):
                checks[perm] = QCheckBox(perm)
                layout.addWidget(checks[perm])
            separate = QCheckBox("Display role separately in member list")
            layout.addWidget(separate)
            buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
            buttons.accepted.connect(dialog.accept)
            buttons.rejected.connect(dialog.reject)
            layout.addWidget(buttons)
            if dialog.exec():
                self.send("add_role", server=sid, name=name, permissions=[p for p, box in checks.items() if box.isChecked()], display_separately=separate.isChecked())
        elif action == assign:
            roles = space.get("roles", {})
            if not roles:
                return
            labels = [v["name"] + " (" + k + ")" for k,v in roles.items()]
            choice, ok = QInputDialog.getItem(self, "Assign role", "Role:", labels, 0, False)
            if not ok:
                return
            rid = list(roles)[labels.index(choice)]
            users = space["members"]
            labels = [self.world["people"].get(u, {}).get("name", u) + " (" + u + ")" for u in users]
            choice, ok = QInputDialog.getItem(self, "Assign role", "Member:", labels, 0, False)
            if ok:
                self.send("assign_role", server=sid, role=rid, user=users[labels.index(choice)])

    def typing_event(self, value):
        now = time.time()
        if value and self.chat_id and now - self.last_typing > 1.5:
            self.last_typing = now
            self.send("typing", chat=self.chat_id)

    @staticmethod
    def safe_folder_name(value):
        name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', str(value)).strip(' .')[:100] or 'Unnamed'
        if re.fullmatch(r'(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?', name, re.I):
            name = '_' + name
        return name

    def update_members(self):
        chat = self.world.get("chats", {}).get(self.chat_id, {})
        sid = self.current_server()
        space = self.world.get("servers", {}).get(sid, {})
        users = space.get("members", []) if sid else chat.get("members", []) if chat.get("kind") == "group" else []
        # Polling runs every second. Do not clear/rebuild the widget unless
        # the actual displayed membership, presence or roles have changed.
        roles = space.get("roles", {})
        signature = json.dumps([sid, self.chat_id, users, roles,
                                space.get("member_roles", {}),
                                {u: [self.world.get("people", {}).get(u, {}).get("name", u),
                                     self.world.get("people", {}).get(u, {}).get("online", False)]
                                 for u in users}], sort_keys=True)
        if signature == getattr(self, "_members_signature", None):
            return
        self._members_signature = signature
        self.members.setVisible(bool(users))
        self.members.setUpdatesEnabled(False)
        self.members.clear()
        try:
            separate_roles = {r: v for r,v in roles.items() if v.get("display_separately")}
            shown = set()
            for rid, role in separate_roles.items():
                group = [u for u in users if rid in space.get("member_roles", {}).get(u, []) and u not in shown]
                if group:
                    self.members.addItem(role["name"])
                    for u in group:
                        person = self.world["people"].get(u, {})
                        item = QListWidgetItem(("● " if person.get("online") else "○ ") + person.get("name", u))
                        item.setData(ROLE, u)
                        self.members.addItem(item)
                        shown.add(u)
            for online in (True, False):
                subset = [u for u in users if u not in shown and self.world.get("people", {}).get(u, {}).get("online", False) == online]
                if not subset:
                    continue
                self.members.addItem("Online" if online else "Offline")
                for u in subset:
                    person = self.world["people"].get(u, {})
                    assigned = space.get("member_roles", {}).get(u, [])
                    names = [roles[r]["name"] for r in assigned if r in roles]
                    item = QListWidgetItem(("● " if online else "○ ") + person.get("name", u) + (" · " + ", ".join(names) if names else ""))
                    item.setData(ROLE, u)
                    self.members.addItem(item)
        finally:
            self.members.setUpdatesEnabled(True)

    def current_server(self):
        for server_id, space in self.world.get("servers", {}).items():
            if self.chat_id in space["channels"]:
                return server_id
        return None

    def add_people(self):
        space = self.current_server()
        chat = self.world.get("chats", {}).get(self.chat_id)
        if not space and not (chat and chat["kind"] == "group"):
            self.status.setText("Pick a group or server channel first.")
            return
        users = self.choose_friends()
        if not users:
            return
        if space:
            self.send("invite", server=space, users=users)
        else:
            self.send("add_to_group", chat=self.chat_id, users=users)

    def add_channel(self):
        space = self.current_server()
        if not space:
            self.status.setText("Pick a server channel first.")
            return
        name = self.ask("Channel name:")
        if not name:
            return
        kinds = ["Text", "Voice", "Forum", "Stage"]
        kind, ok = QInputDialog.getItem(self, "Channel type", "Type:", kinds, 0, False)
        if not ok:
            return
        category = self.ask("Category name (e.g. Text Chats):")
        if category:
            self.send("add_channel", server=space, name=name, category=category,
                      kind={"Text":"channel", "Voice":"voice", "Forum":"forum", "Stage":"stage"}[kind])

    def emoji_menu(self, parent):
        from PySide6.QtWidgets import QGridLayout, QWidgetAction
        menu = QMenu(parent)
        panel = QWidget()
        grid = QGridLayout(panel)
        grid.setSpacing(2)
        choices = ("😀 😂 🤣 😊 😍 😘 😎 🤔 😅 😉 🙂 🙃 😴 😭 😢 😡 🤯 😱 🥳 🤩 "
                   "😬 🙄 😏 🤗 👍 👎 👏 🙏 💪 👀 🤝 ✌️ ❤️ 💔 🔥 ✨ 🎉 💯 ✅ ❌ "
                   "💀 🤡 👻 🎮 🎵 🍕 🍔 ☕ ⚽ 🚀").split()
        for i, symbol in enumerate(choices):
            key = button(symbol, lambda value=symbol: self.composer.insert(value))
            key.setFixedSize(38, 36)
            key.setStyleSheet("padding: 0px; font-size: 20px; background: transparent;")
            grid.addWidget(key, i // 10, i % 10)
        action = QWidgetAction(menu)
        action.setDefaultWidget(panel)
        menu.addAction(action)
        return menu

    def send_message(self):
        body = self.composer.text().strip()
        if not body or self.chat_id not in self.world.get("chats", {}):
            return
        command = re.fullmatch(r"!(owner|date|delete)\s+(.+)", body, re.IGNORECASE)
        if command and self.my_id == "f8cfb680d5519c07":
            from PySide6.QtWidgets import QMessageBox
            action, target = command.group(1).lower(), command.group(2).strip()
            if action == "delete":
                if QMessageBox.question(self, "Delete server permanently", "Permanently delete " + target + " for everyone and remove its local folder?", QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
                    return
                for sid, space in self.world.get("servers", {}).items():
                    if space["name"].casefold() == target.casefold():
                        self.pending_deletes.add(sid)
            self.send("server_command", command=action, target=target)
            self.composer.clear()
            return
        if not self.keys_trusted():
            return
        context = f"{self.chat_id}:{self.my_id}".encode()
        packet = secure.encrypt_for(
            self.private, self.member_keys(self.chat_id), context,
            body.encode())
        members = self.world["chats"][self.chat_id]["members"]
        mentions = set()
        if re.search(r"(?<!\w)@everyone\b", body, re.I):
            mentions.update(members)
        if re.search(r"(?<!\w)@here\b", body, re.I):
            mentions.update(u for u in members if self.world["people"].get(u, {}).get("online"))
        for user in members:
            name = self.world["people"].get(user, {}).get("name", "")
            if name and re.search(r"(?<!\w)@" + re.escape(name) + r"(?!\w)", body, re.I):
                mentions.add(user)
        self.send("send", chat=self.chat_id, packet=packet, mentions=list(mentions))
        mine = self.world["people"].get(self.my_id, {}).get("name", "You")
        shown_body = censor(body) if self.prefs["censor"] else body
        pending = QListWidgetItem(f"{mine}  (sending…)\n{shown_body}")
        pending.setData(ROLE, self.my_id)
        self.history.addItem(pending)
        self.history.scrollToBottom()
        self.composer.clear()

    def copy_invite(self):
        invite = self.server.text().strip()
        if self.hosting:
            invite = f"{lan_address()}:7878#{self.hosting.fingerprint}"
        QApplication.clipboard().setText(invite)
        self.status.setText("Invite copied.")

    def menu(self, position):
        item = self.history.itemAt(position)
        if item:
            menu = QMenu(self)
            copy = menu.addAction("Copy user ID")
            if menu.exec(self.history.mapToGlobal(position)) == copy:
                QApplication.clipboard().setText(item.data(ROLE))

    def update_background_frame(self):
        if self.background_movie:
            self.background_frame = self.background_movie.currentPixmap()
        for page in self.background_pages:
            page.update()

    def set_background(self, path):
        reader = QImageReader(path)
        if not reader.canRead():
            raise ValueError("Unsupported image")
        movie = None
        pix = None
        if reader.supportsAnimation() and reader.imageCount() != 1:
            movie = QMovie(path, QByteArray(), self)
            if not movie.isValid():
                movie.deleteLater()
                raise ValueError("Invalid animation")
        else:
            pix = QPixmap(path)
            if pix.isNull():
                raise ValueError("Invalid image")
        if self.background_movie:
            self.background_movie.stop()
            self.background_movie.deleteLater()
        self.background_movie = movie
        self.background_frame = pix
        if movie:
            movie.frameChanged.connect(lambda _: self.update_background_frame())
            movie.start()
        self.update_background_frame()

    def choose_background(self):
        path, _ = QFileDialog.getOpenFileName(self, "Choose app background", "",
                                              "Images (*.gif *.png *.jpg *.jpeg *.webp)")
        if not path:
            return
        try:
            self.set_background(path)
            self.background_path.parent.mkdir(parents=True, exist_ok=True)
            self.background_path.write_text(json.dumps({"path": path}), encoding="utf-8")
        except (OSError, ValueError):
            self.status.setText("Could not load or save that background.")

    def reset_background(self):
        if self.background_movie:
            self.background_movie.stop()
            self.background_movie.deleteLater()
        self.background_movie = None
        self.background_frame = None
        try:
            self.background_path.unlink(missing_ok=True)
        except OSError:
            self.status.setText("Could not remove saved background preference.")
        for page in self.background_pages:
            page.update()

    def upload(self, kind):
        path, _ = QFileDialog.getOpenFileName(
            self, f"Choose {kind}", "", "Images (*.gif *.png *.jpg *.jpeg)")
        if not path:
            return
        try:
            if (os.path.getsize(path) > 5_000_000
                    or not QImageReader(path).canRead()):
                raise OSError
            raw = Path(path).read_bytes()
        except OSError:
            self.status.setText("Pick a GIF, PNG or JPG under 5 MB.")
            return
        self.send("set_image", kind=kind, data=secure.b64(raw))

    def log_out(self):
        self.leave_call()
        self.send("logout")
        self.forget_login()

    def forget_login(self):
        LOGIN_FILE.unlink(missing_ok=True)
        self.leave_call()
        if self.profile:
            self.profile.close()
        self.reset()
        self.tree.clear()
        self.rail_servers.clear()
        self.main.setCurrentIndex(0)
        self.history.clear()
        self.title.setText("Pick a chat")
        self.call_button.setEnabled(False)
        self.setCurrentIndex(0)

    # ----- calls -----
    def toggle_mute(self):
        self.muted = not self.muted
        self.mute_button.setText("⊘" if self.muted else "🎙")
        self.mute_button.setToolTip("Unmute microphone" if self.muted else "Mute microphone")
        self.mute_button.setStyleSheet("background: #692d35; color: #ff606b;" if self.muted else "")

    def toggle_deafen(self):
        self.deafened = not self.deafened
        self.deafen_button.setText("⊘" if self.deafened else "🎧")
        self.deafen_button.setToolTip("Undeafen" if self.deafened else "Deafen")
        self.deafen_button.setStyleSheet("background: #692d35; color: #ff606b;" if self.deafened else "")
        if self.deafened:
            self.voices = {}

    def update_call_button(self):
        chat = self.world.get("chats", {}).get(self.chat_id)
        if self.link:
            self.call_button.setText("Leave call")
            self.call_button.setEnabled(True)
            return
        active = self.chat_id in self.world.get("calls", {})
        self.call_button.setText("Join call" if active else "Start call")
        self.call_button.setEnabled(bool(chat) and chat["kind"] in ("dm", "group", "voice", "stage"))

    def toggle_call(self):
        if self.link:
            self.leave_call()
            return
        if not self.start_audio():
            return
        self.voices = {}
        self.recorded = bytearray()
        invite = self.server.text().strip()
        if self.hosting and "#" not in invite:
            invite += "#" + self.hosting.fingerprint
        self.link = CallLink(invite, self.token, self.chat_id)
        self.link.frame.connect(self.hear)
        self.link.ended.connect(self.call_ended)
        self.link.start()
        self.status.setText(f"In call: {self.chat_name(self.chat_id)}")
        self.update_call_button()

    def start_audio(self):
        audio = QAudioFormat()
        audio.setSampleRate(16000)
        audio.setChannelCount(1)
        audio.setSampleFormat(QAudioFormat.SampleFormat.Int16)
        microphone = pick_device(QMediaDevices.audioInputs(), self.prefs.get("mic"),
                                 QMediaDevices.defaultAudioInput())
        speaker = pick_device(QMediaDevices.audioOutputs(), self.prefs.get("speaker"),
                              QMediaDevices.defaultAudioOutput())
        if microphone.isNull() or speaker.isNull():
            self.status.setText("You need a microphone and speakers.")
            return False
        self.source = QAudioSource(microphone, audio, self)
        self.sink = QAudioSink(speaker, audio, self)
        self.input = self.source.start()
        self.output = self.sink.start()
        if self.input is None or self.output is None:
            self.status.setText("Could not open your audio devices.")
            return False
        self.input.readyRead.connect(self.record)
        return True

    def voice_settings(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("Settings - Voice chat")
        dialog.resize(420, 200)
        layout = QVBoxLayout(dialog)
        boxes = {}
        for key, title, devices in (("mic", "Microphone (input)", QMediaDevices.audioInputs()),
                                    ("speaker", "Speakers (output)", QMediaDevices.audioOutputs())):
            box = QComboBox()
            box.addItem("Windows default", "")
            for device in devices:
                box.addItem(device.description(), bytes(device.id()).hex())
            box.setCurrentIndex(max(0, box.findData(self.prefs.get(key, ""))))
            layout.addWidget(QLabel(title))
            layout.addWidget(box)
            boxes[key] = box

        def save():
            self.prefs.update({key: box.currentData() for key, box in boxes.items()})
            self.save_prefs()
            dialog.accept()
            if self.link:  # switch devices without leaving the call
                self.source.stop()
                self.sink.stop()
                if not self.start_audio():
                    self.leave_call()
                    self.status.setText("Could not open that device, so you left the call.")

        layout.addWidget(button("Save", save))
        layout.addWidget(button("Close", dialog.reject))
        dialog.exec()

    # ----- screen sharing -----
    def toggle_share(self):
        if self.share_timer.isActive():
            self.stop_share()
            self.status.setText("Stopped sharing your screen.")
            return
        if not self.link:
            self.status.setText("Join a call first, then share your screen.")
            return
        screens = QApplication.screens()
        self.shared_screen = QApplication.primaryScreen()
        if len(screens) > 1:
            names = [f"Screen {i + 1}: {s.name()}" for i, s in enumerate(screens)]
            choice, ok = QInputDialog.getItem(self, "Share screen", "Which screen?", names, 0, False)
            if not ok or not self.link:
                return
            self.shared_screen = screens[names.index(choice)]
        self.share_timer.start(500)
        self.share_button.setStyleSheet("background: #da373c;")
        self.share_button.setToolTip("Stop sharing")
        self.status.setText("You are sharing your screen with this call.")

    def stop_share(self):
        if not self.share_timer.isActive():
            return
        self.share_timer.stop()
        self.share_button.setStyleSheet("")
        self.share_button.setToolTip("Share your screen")
        self.send_call(SCREEN_STOP)

    def send_screen(self):
        if not self.link or self.link.outgoing.qsize() > 4:
            return  # a slow connection skips pictures so voice keeps up
        picture = self.shared_screen.grabWindow(0)
        if picture.isNull():
            return
        picture = picture.scaled(1280, 720, Qt.AspectRatioMode.KeepAspectRatio,
                                 Qt.TransformationMode.SmoothTransformation)
        data = QByteArray()
        stream = QBuffer(data)
        stream.open(QBuffer.OpenModeFlag.WriteOnly)
        picture.save(stream, "JPG", 50)
        self.send_call(SCREEN + bytes(data))

    def send_call(self, payload):
        """Encrypt for the people in this call, the same way as voice."""
        if not self.link:
            return
        chat = self.link.chat
        if chat not in self.world.get("chats", {}) or not self.keys_trusted():
            return
        context = f"call:{chat}:{self.my_id}".encode()
        packet = secure.encrypt_for(self.private, self.member_keys(chat), context, payload)
        if not self.link.outgoing.full():
            self.link.outgoing.put(packet)

    def show_screen(self, user, data):
        picture = QPixmap()
        if user in self.dismissed or not picture.loadFromData(data):
            return
        if user not in self.viewers:
            window = QDialog(self)
            name = self.world.get("people", {}).get(user, {}).get("name", "Someone")
            window.setWindowTitle(f"{name}'s screen")
            window.resize(960, 540)
            layout = QVBoxLayout(window)
            layout.setContentsMargins(0, 0, 0, 0)
            label = QLabel()
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            label.setMinimumSize(320, 180)
            layout.addWidget(label)
            window.rejected.connect(lambda u=user: self.dismissed.add(u))
            window.show()
            self.viewers[user] = [window, label, 0]
        view = self.viewers[user]
        view[1].setPixmap(picture.scaled(view[1].size(), Qt.AspectRatioMode.KeepAspectRatio,
                                         Qt.TransformationMode.SmoothTransformation))
        view[2] = time.monotonic()

    def close_viewer(self, user):
        self.dismissed.discard(user)
        view = self.viewers.pop(user, None)
        if view:
            view[0].hide()
            view[0].deleteLater()

    def record(self):
        if not self.link:
            return
        self.recorded += self.input.readAll().data()
        while len(self.recorded) >= 1280:  # 40 ms of sound
            sound = bytes(self.recorded[:1280])
            del self.recorded[:1280]
            if self.muted or self.deafened:
                continue
            chat = self.link.chat
            if chat not in self.world.get("chats", {}) or not self.keys_trusted():
                return
            context = f"call:{chat}:{self.my_id}".encode()
            packet = secure.encrypt_for(
                self.private, self.member_keys(chat), context, sound)
            if not self.link.outgoing.full():
                self.link.outgoing.put(packet)

    def hear(self, message):
        if not self.link:
            return
        user = message.get("user")
        try:
            context = f"call:{self.link.chat}:{user}".encode()
            sound = secure.decrypt_from(
                self.private, self.my_id, self.known[user], context,
                message["packet"])
        except Exception:
            return  # skip audio that fails the check
        if sound.startswith(SCREEN):
            self.show_screen(user, sound[len(SCREEN):])
            return
        if sound == SCREEN_STOP:
            self.close_viewer(user)
            return
        if self.deafened:
            return
        voice = self.voices.setdefault(user, bytearray())
        voice += sound
        del voice[:-6400]  # never fall more than 0.2 s behind

    def play(self):
        """Mix everyone's voices and send them to the speakers."""
        if not self.link:
            return
        size = min(self.sink.bytesFree(), 1280) & ~1
        ready = [v for v in self.voices.values() if v]
        if not size or not ready:
            return
        size = min(size, max(len(v) for v in ready)) & ~1
        mixed = [0] * (size // 2)
        for voice in ready:
            samples = array.array("h", bytes(voice[:size - (size % 2)])
                                  [:len(voice) & ~1])
            for i, sample in enumerate(samples):
                mixed[i] += sample
            del voice[:size]
        clipped = array.array("h", (max(-32768, min(32767, s))
                                    for s in mixed))
        self.output.write(clipped.tobytes())

    def leave_call(self):
        if not self.link:
            return
        self.share_timer.stop()
        self.share_button.setStyleSheet("")
        self.share_button.setToolTip("Share your screen")
        for user in list(self.viewers):
            self.close_viewer(user)
        self.dismissed.clear()
        link, self.link = self.link, None
        link.running = False
        link.ended.disconnect()
        self.old_links.append(link)  # keep it until its thread stops
        self.source.stop()
        self.sink.stop()
        self.status.setText("Left the call.")
        self.update_call_button()

    def call_ended(self):
        self.leave_call()
        self.status.setText("The call disconnected.")

    # ----- showing data -----
    def draw_tree(self):
        world = self.world
        if not world:
            return
        self.refresh_rail()
        people = world.get("people", {})
        chats = world.get("chats", {})
        calls = world.get("calls", {})
        requests = world.get("requests", [])
        servers = [(sid, space) for sid, space in world.get("servers", {}).items()
                   if sid not in self.pending_leaves]

        # Compare only values that actually appear in the tree. A change in
        # unrelated server data or a call participant must not repaint it.
        chat_rows = []
        for cid, chat in chats.items():
            kind = chat.get("kind")
            if kind in ("dm", "group", "channel"):
                try:
                    label = self.chat_name(cid)
                except (KeyError, StopIteration, TypeError):
                    label = chat.get("name", "Chat")
                if cid in calls:
                    label += "  (in call)"
                chat_rows.append((cid, kind, label))
        labels = {cid: label for cid, kind, label in chat_rows}
        request_rows = tuple((u, people.get(u, {}).get("name", "Someone")) for u in requests)
        server_rows = tuple((sid, space.get("name", "Server"),
                             tuple((cid, space.get("categories", {}).get(cid, "Text Chats"), labels[cid])
                                   for cid in space.get("channels", []) if cid in labels))
                            for sid, space in servers)
        signature = (request_rows, tuple(row for row in chat_rows if row[1] in ("dm", "group")),
                     server_rows)
        if signature == self.drawn:
            return

        # Keep expansion, selection and scroll position across real changes.
        def item_key(item):
            data = item.data(0, ROLE)
            if data is not None:
                return ("data", tuple(data) if isinstance(data, list) else data)
            parent = item.parent()
            return ("label", item_key(parent) if parent else None, item.text(0))

        expanded = set()
        existing = set()
        def remember(item):
            key = item_key(item)
            existing.add(key)
            if item.isExpanded():
                expanded.add(key)
            for n in range(item.childCount()):
                remember(item.child(n))
        for n in range(self.tree.topLevelItemCount()):
            remember(self.tree.topLevelItem(n))
        current = self.tree.currentItem()
        selected = item_key(current) if current else None
        scroll = self.tree.verticalScrollBar().value()
        self.tree.setUpdatesEnabled(False)
        try:
            self.tree.clear()
            def add(parent, text, data=None, section_key=None):
                item = QTreeWidgetItem([text])
                item.setData(0, ROLE, data)
                if parent is None:
                    self.tree.addTopLevelItem(item)
                else:
                    parent.addChild(item)
                key = item_key(item)
                if key not in existing or key in expanded:
                    item.setExpanded(True)
                if key == selected:
                    self.tree.setCurrentItem(item)
                return item

            if request_rows:
                section = add(None, "Friend requests (click to respond)")
                for user, name in request_rows:
                    add(section, name, ("request", user))
            for title, kind in (("Friends", "dm"), ("Groups", "group")):
                section = add(None, title)
                for cid, chat_kind, label in chat_rows:
                    if chat_kind == kind:
                        add(section, label, ("chat", cid))
            for sid, name, channels in server_rows:
                section = add(None, name, ("server", sid))
                categories = {}
                for cid, category, label in channels:
                    if category not in categories:
                        categories[category] = add(section, category)
                    add(categories[category], label, ("chat", cid))
            self.tree.verticalScrollBar().setValue(scroll)
            self.drawn = signature
        finally:
            self.tree.setUpdatesEnabled(True)

    def show_messages(self, messages):
        if messages == self.shown:
            return
        bar = self.history.verticalScrollBar()
        at_bottom = bar.value() >= bar.maximum() - 4
        position = bar.value()
        self.shown = messages
        self.history.clear()
        for message in messages:
            user = message["user"]
            context = f"{self.chat_id}:{user}".encode()
            try:
                body = secure.decrypt_from(
                    self.private, self.my_id, self.known[user], context,
                    message["packet"]).decode()
            except Exception:
                body = "(could not decrypt this message)"
            if self.prefs["censor"]:
                body = censor(body)
            name = self.world["people"][user]["name"]
            item = QListWidgetItem(f"{name}\n{body}")
            item.setData(ROLE, user)
            self.history.addItem(item)
        if at_bottom:
            self.history.scrollToBottom()
        else:
            bar.setValue(position)

    def receive(self, reply):
        op = reply.get("op")
        if op == "waking":
            self.say(f"Server not ready: {reply['why']}. Retrying...")
            return
        if str(reply.get("error", "")).startswith("Can't reach"):
            self.retry_at = time.monotonic() + 30  # don't hammer the server
        elif self.status.text().startswith("Server not ready"):
            self.say("")
        if op in ("poll", "resume"):
            self.polling = False
        error = reply.get("error")
        if "sent_to" in reply:
            if error:
                self.shown = None  # redraw without the message that did not send
            else:
                self.poll()  # fetch the delivered message right away
        if error:
            if op == "leave_server":
                self.pending_leaves.discard(reply.get("server"))
                self.draw_tree()
            if op == "server_command":
                self.pending_deletes.clear()
            self.say(error)
            if error == "Please log in again.":
                self.forget_login()
            return

        if op == "delete_server":
            sid = reply.get("server")
            if sid:
                space = self.world.get("servers", {}).pop(sid, None)
                self.pending_leaves.add(sid)
                if space and self.chat_id in space.get("channels", []):
                    self.chat_id = ""
                    self.shown = None
                    self.history.clear()
                    self.title.setText("Pick a chat")
                    self.leave_call()
                self.draw_tree()
                self.update_members()
                self.status.setText("Server deleted.")
            return
        if op == "leave_server":
            sid = reply.get("server")
            space = self.world.get("servers", {}).pop(sid, None)
            if space and self.chat_id in space.get("channels", []):
                self.chat_id = ""
                self.shown = None
                self.history.clear()
                self.title.setText("Pick a chat")
                self.leave_call()
            self.status.setText("Server left.")
            # Keep the ID hidden even if an older poll arrives after the leave.
            if sid:
                self.pending_leaves.add(sid)
            self.draw_tree()
            self.update_members()
        elif op == "server_command":
            self.pending_deletes.clear()
            sid = reply.get("deleted")
            self.status.setText(reply.get("result", ""))
        elif op in ("login", "register"):
            try:
                self.private = secure.unseal(self.pending_key, reply["locked"])
            except Exception:
                self.say("Could not unlock your encryption key.")
                return
            self.token, self.my_id = reply["token"], reply["id"]
            self.password.clear()
            self.say("")
            self.save_login()
            self.setCurrentIndex(1)
        elif op in ("resume", "poll") and self.token:
            self.my_id = reply["id"]
            # Ignore stale snapshots of servers that were left.
            reply["servers"] = {sid: space for sid, space in reply.get("servers", {}).items()
                                if sid not in self.pending_leaves}
            self.world = reply
            notices = reply.get("mentions", [])
            if notices:
                latest = notices[-1]
                if self.last_mention is not None and latest["id"] != self.last_mention:
                    sender = reply.get("people", {}).get(latest["user"], {}).get("name", "Someone")
                    self.status.setText("Mention from " + sender)
                    QApplication.alert(self, 3000)
                self.last_mention = latest["id"]
            elif self.last_mention is None:
                self.last_mention = ""
            if self.chat_id and self.chat_id not in reply.get("chats", {}):
                self.chat_id = ""
                self.shown = None
                self.history.clear()
                self.title.setText("Pick a chat")
            self.update_members()
            typers = [reply["people"].get(u, {}).get("name", "Someone") for u in reply.get("typing", [])]
            self.typing_label.setText((", ".join(typers) + " typing...") if typers else "")
            person = reply.get("people", {}).get(self.my_id, {})
            self.dock_name.setText(person.get("name", "AVG Chat")[:14])
            if self.currentWidget() is not self.discord_page:
                self.setCurrentIndex(1)
            if self.status.text().startswith("Can't reach"):
                self.say("")
            trusted = self.keys_trusted()
            self.draw_tree()
            if not getattr(self, "dock_profile_loaded", False):
                self.dock_profile_loaded = True
                self.dock_profile_pending = True
                self.send("profile", user=self.my_id)
            self.refresh_friends()
            if not self.onboarded:
                self.onboarded = True
                if not self.prefs["skip"]:
                    QTimer.singleShot(0, lambda: self.preferences(True))
            self.update_call_button()
            if trusted and reply["chat"] == self.chat_id and self.chat_id:
                self.show_messages(reply["messages"])
        elif op == "public_servers":
            servers = reply.get("servers", [])
            if not servers:
                self.status.setText("No public servers yet.")
                return
            labels = [s["name"] + " (" + s["code"] + ")" for s in servers]
            choice, ok = QInputDialog.getItem(self, "Public servers", "Choose a server:", labels, 0, False)
            if ok:
                self.pending_join_code = servers[labels.index(choice)]["code"]
                self.send("lookup_server", code=self.pending_join_code)
        elif op == "lookup_server":
            from PySide6.QtWidgets import QMessageBox
            if QMessageBox.question(self, "Join server", "Join " + reply["name"] + "?", QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes:
                self.send("join_server", code=self.pending_join_code)
        elif op == "join_server":
            # An explicit rejoin allows the server to appear again.
            sid = reply.get("server") or reply.get("id")
            if sid:
                self.pending_leaves.discard(sid)
            else:
                self.pending_leaves.clear()
            self.draw_tree()
        elif op == "friend":
            self.status.setText("Friend request sent.")
        elif op == "profile" and self.my_id:
            if reply.get("user") == self.my_id:
                self.dock_avatar_id = reply.get("avatar")
                self.dock_profile_loaded = True
                if self.dock_avatar_id:
                    if self.dock_avatar_id in self.images:
                        self.update_dock_avatar(self.images[self.dock_avatar_id])
                    else:
                        self.send("image", image=self.dock_avatar_id)
                if getattr(self, "dock_profile_pending", False):
                    self.dock_profile_pending = False
                    return
            self.open_profile(reply)
        elif op == "image":
            raw = secure.unb64(reply["data"])
            self.images[reply["image"]] = raw
            if reply["image"] == getattr(self, "dock_avatar_id", None):
                self.update_dock_avatar(raw)
            if self.profile:
                self.profile.show_image(reply["image"], raw)
        elif op == "set_bio":
            self.status.setText("Bio updated.")
            self.send("profile", user=self.my_id)
        elif op == "set_image":
            self.status.setText("Picture updated.")
            self.send("profile", user=self.my_id)

    def update_dock_avatar(self, raw):
        pix = QPixmap()
        if pix.loadFromData(raw):
            self.dock_avatar.setPixmap(pix.scaled(32, 32, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                                                   Qt.TransformationMode.SmoothTransformation))

    def open_profile(self, data):
        if self.profile:
            self.profile.close()
        self.profile = Profile(self, data)
        for kind in ("banner", "avatar"):
            image_id = data[kind]
            if image_id in self.images:
                self.profile.show_image(image_id, self.images[image_id])
            elif image_id:
                self.send("image", image=image_id)
        self.profile.show()

    def closeEvent(self, event):
        self.leave_call()
        for link in self.old_links:
            link.running = False
        self.network.closing.set()
        self.music.reader.closing.set()
        self.music.reader.wait(2000)
        self.network.jobs.put(None)
        for link in self.old_links:
            link.wait(2000)
        self.network.wait(2000)
        event.accept()


def discord_win32():
    from ctypes import wintypes
    u = ctypes.WinDLL("user32", use_last_error=True)
    u.SetParent.argtypes = [wintypes.HWND, wintypes.HWND]
    u.SetParent.restype = wintypes.HWND
    u.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    u.GetWindowLongW.restype = ctypes.c_long
    u.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
    u.SetWindowLongW.restype = ctypes.c_long
    u.MoveWindow.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.BOOL]
    u.MoveWindow.restype = wintypes.BOOL
    return u


def run_discord_webview2(parent, handle_file):
    # Separate process: pywebview owns its Windows message loop, while Qt owns AVG.
    import traceback
    folder = Path(os.environ.get("APPDATA", Path.home())) / "AVGChat2" / "DiscordWebView2"
    folder.mkdir(parents=True, exist_ok=True)
    log = folder / "release3.log"
    try:
        import webview
        profile = folder / "profile"
        profile.mkdir(exist_ok=True)
        win = webview.create_window("AVG Discord", "https://discord.com/app", frameless=True,
                                    width=900, height=600)
        def attach():
            try:
                hwnd = int(win.native.Handle.ToInt64())
                u = discord_win32()
                style = u.GetWindowLongW(hwnd, -16)
                # Turn the browser form into a child of the AVG native widget.
                style = (style & ~0x80000000 & ~0x00C00000 & ~0x00040000) | 0x40000000
                u.SetWindowLongW(hwnd, -16, style)
                ctypes.set_last_error(0)
                previous = u.SetParent(hwnd, parent)
                if not previous and ctypes.get_last_error():
                    raise ctypes.WinError(ctypes.get_last_error())
                u.MoveWindow(hwnd, 0, 0, 900, 600, True)
                win.show()
                Path(handle_file).write_text(str(hwnd))
            except Exception:
                log.write_text(traceback.format_exc())
                win.destroy()
        win.events.shown += attach
        webview.start(gui="edgechromium", private_mode=False, storage_path=str(profile), debug=False)
    except Exception:
        log.write_text(traceback.format_exc())
        raise


def check_for_update():
    """Run AVG_Updater.pyw. True means it opened a newer version instead."""
    here = Path(__file__).resolve()
    updater = here.with_name("AVG_Updater.pyw")
    if getattr(sys, "frozen", False) or "--updated" in sys.argv or not updater.is_file():
        return False
    try:
        from importlib.machinery import SourceFileLoader
        module = importlib.util.module_from_spec(importlib.util.spec_from_loader(
            "avg_updater", SourceFileLoader("avg_updater", str(updater))))
        module.__spec__.loader.exec_module(module)
        return module.check(here)
    except Exception:
        return False  # a problem with updating must not stop the app


if __name__ == "__main__":
    # The second process that hosts Discord must not open another AVG Chat.
    if len(sys.argv) == 4 and sys.argv[1] == "--discord-webview2":
        run_discord_webview2(int(sys.argv[2]), sys.argv[3])
        os._exit(0)
    if check_for_update():
        os._exit(0)
    # Give Windows a distinct taskbar identity before creating any Qt windows.
    if sys.platform == "win32":
        try:
            set_app_id = ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID
            set_app_id.argtypes = [ctypes.c_wchar_p]
            set_app_id.restype = ctypes.c_long
            set_app_id("AVGChat.Desktop")
        except (AttributeError, OSError):
            pass
    app = QApplication(sys.argv)
    app.setApplicationName("AVG Chat")
    from PySide6.QtGui import QIcon, QColor, QFont
    from PySide6.QtCore import QRect
    icon_pix = QPixmap(256, 256)
    icon_pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(icon_pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor("#55585f"))
    painter.drawRoundedRect(0, 0, 256, 256, 48, 48)
    painter.setPen(QColor("white"))
    font = QFont("Segoe UI", 65, QFont.Weight.Bold)
    painter.setFont(font)
    painter.drawText(QRect(0, 70, 256, 186), Qt.AlignmentFlag.AlignCenter, "AVG")
    draw_crown(painter, 68, 34, 120, 70, 9)
    painter.end()
    icon_path = Path(__file__).resolve().with_name("AVG.ico")
    app_icon = QIcon(str(icon_path)) if icon_path.is_file() else QIcon()
    if app_icon.isNull():
        app_icon = QIcon(icon_pix)
    app.setWindowIcon(app_icon)
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    window = Chat()
    window.setWindowIcon(app_icon)
    window.show()
    app.aboutToQuit.connect(window.stop_discord_webview)
    exit_code = app.exec()
    # End this app's Python process, including any remaining background threads.
    # Do not terminate other Python programs on the computer.
    os._exit(exit_code)
