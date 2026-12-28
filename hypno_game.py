"""Hypno Game: random image/GIF popups with audio (Windows).

Install:  py -m pip install PySide6
Run:      py hypno_game.py
Stop:     Ctrl+Shift+Q (works even when another app has focus)
"""
import ctypes
import json
import math
import random
import sys
import time
from ctypes import wintypes
from pathlib import Path

from PySide6.QtCore import QAbstractNativeEventFilter, QPointF, QPropertyAnimation, QRect, QSettings, QSize, Qt, QTimer, QUrl
from PySide6.QtGui import (QColor, QCursor, QImageReader, QMovie, QPainter, QPainterPath,
                           QPen, QPixmap)
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer, QVideoSink
from PySide6.QtWidgets import (QColorDialog, QComboBox, QHBoxLayout, QRadioButton,
                               QTabWidget, QVBoxLayout, QAbstractSpinBox, QApplication, QCheckBox,
                               QDoubleSpinBox, QFileDialog, QFormLayout,
                               QLabel, QLineEdit, QMenu, QMessageBox, QPushButton, QSpinBox,
                               QStyle, QSystemTrayIcon, QWidget)

IMAGES = {".png", ".jpg", ".jpeg", ".bmp", ".webp", ".gif", ".mp4"}
SOUNDS = {".mp3", ".wav"}
WM_HOTKEY, HOTKEY_ID = 0x0312, 1
MOD_CONTROL, MOD_SHIFT, MOD_NOREPEAT, VK_Q = 0x0002, 0x0004, 0x4000, 0x51


def files_in(folder, types):
    if not folder or not Path(folder).is_dir():
        return []
    return [str(p) for p in Path(folder).iterdir() if p.suffix.lower() in types]


def make_player(parent, path, volume, loop):
    player, output = QMediaPlayer(parent), QAudioOutput(parent)
    output.setVolume(volume / 100)
    player.setAudioOutput(output)
    player.setSource(QUrl.fromLocalFile(path))
    if loop:
        player.setLoops(-1)
    player.play()
    return player


class Popup(QLabel):
    def __init__(self, path, long_side, screen, click_through, games):
        flags = Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
        if not games:  # the typing game needs keyboard focus
            flags |= Qt.WindowDoesNotAcceptFocus
        if click_through:
            flags |= Qt.WindowTransparentForInput
        super().__init__(None, flags)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.player = self.video = self.mover = self.game = None
        self.on_drop = self.on_click = self.grab = self.zone = None
        area = screen.availableGeometry()

        if path.lower().endswith(".mp4"):
            size = QSize(long_side, long_side * 9 // 16)
            if games:
                size = size.expandedTo(QSize(260, 260))
            size = size.boundedTo(area.size())
            self.ok = True
            self.setAlignment(Qt.AlignCenter)
            self.setFixedSize(size)
            self.move(area.x() + random.randint(0, area.width() - size.width()),
                      area.y() + random.randint(0, area.height() - size.height()))
            self.video, self.sink = QMediaPlayer(self), QVideoSink(self)
            self.sink.videoFrameChanged.connect(self.show_frame)
            self.video.setVideoSink(self.sink)
            self.video.setSource(QUrl.fromLocalFile(path))
            self.video.setLoops(-1)
            self.video.play()
            return
        reader = QImageReader(path)
        reader.setAutoTransform(True)
        animated = path.lower().endswith((".gif", ".webp")) and reader.supportsAnimation()
        image = None if animated else reader.read()
        original = reader.size() if animated else image.size()
        self.ok = not original.isEmpty()
        if not self.ok:
            return
        size = original.scaled(long_side, long_side, Qt.KeepAspectRatio)
        if size.width() > area.width() or size.height() > area.height():
            size = original.scaled(area.size(), Qt.KeepAspectRatio)

        if animated:
            movie = QMovie(path, parent=self)
            movie.setScaledSize(size)
            self.setMovie(movie)
            movie.start()
        else:
            self.setPixmap(QPixmap.fromImage(image).scaled(
                size, Qt.IgnoreAspectRatio, Qt.SmoothTransformation))
        if games:
            size = size.expandedTo(QSize(260, 260))
        self.setAlignment(Qt.AlignCenter)
        self.setFixedSize(size)
        self.move(area.x() + random.randint(0, area.width() - size.width()),
                  area.y() + random.randint(0, area.height() - size.height()))

    def drift(self, speed, area):
        """Glide around the screen, bouncing off the edges."""
        step = speed * 0.03  # pixels per 30 ms tick
        v = [random.choice((-step, step)), random.choice((-step, step))]
        at = [float(self.x()), float(self.y())]
        low = (area.x(), area.y())
        high = (area.x() + area.width() - self.width(), area.y() + area.height() - self.height())

        def tick():
            for i in (0, 1):
                at[i] += v[i]
                if not low[i] <= at[i] <= high[i]:
                    v[i] = -v[i]
                    at[i] = min(max(at[i], low[i]), high[i])
            self.move(round(at[0]), round(at[1]))

        self.mover = QTimer(self)
        self.mover.timeout.connect(tick)
        self.mover.start(30)

    def mousePressEvent(self, event):
        if self.on_click:
            self.on_click()
        elif self.on_drop:
            if self.mover:
                self.mover.stop()
                self.mover = None
            self.grab = event.globalPosition().toPoint() - self.pos()
            screen = QApplication.screenAt(event.globalPosition().toPoint()) or self.screen()
            self.zone = QLabel("DROP HERE", self, Qt.Tool | Qt.FramelessWindowHint
                               | Qt.WindowStaysOnTopHint | Qt.WindowTransparentForInput)
            self.zone.setAlignment(Qt.AlignCenter)
            self.zone.setStyleSheet("background: #5a008c; color: white; font-size: 24px;")
            self.zone.setGeometry(drop_zone(screen.availableGeometry()))
            self.zone.setWindowOpacity(0.6)
            self.zone.show()

    def mouseMoveEvent(self, event):
        if self.grab is not None:
            self.move(event.globalPosition().toPoint() - self.grab)

    def mouseReleaseEvent(self, event):
        if self.grab is None:
            return
        self.grab = None
        hit = self.zone.geometry().contains(event.globalPosition().toPoint())
        self.zone.close()
        if hit:
            self.on_drop()

    def enterEvent(self, event):  # hold still while the mouse is over it
        if self.mover:
            self.mover.stop()

    def leaveEvent(self, event):
        if self.mover and self.isVisible():
            self.mover.start()

    def show_frame(self, frame):
        image = frame.toImage()
        if not image.isNull():
            self.setPixmap(QPixmap.fromImage(image).scaled(self.size(), Qt.KeepAspectRatio))

    def closeEvent(self, event):
        if self.video:
            self.video.stop()
        if self.player:
            self.player.stop()
        super().closeEvent(event)


class Maze(QWidget):
    """Click or drag from the top-left square to the green one."""
    def __init__(self, parent, cells, side, done):
        super().__init__(parent)
        self.n, self.done, self.at = cells, done, (0, 0)
        self.setFixedSize(side, side)
        self.links, stack, seen = set(), [(0, 0)], {(0, 0)}
        while stack:  # carve passages, so there is always a way through
            x, y = stack[-1]
            options = [c for c in ((x+1, y), (x-1, y), (x, y+1), (x, y-1))
                       if 0 <= c[0] < cells and 0 <= c[1] < cells and c not in seen]
            if not options:
                stack.pop()
                continue
            nxt = random.choice(options)
            self.links.add(frozenset(((x, y), nxt)))
            seen.add(nxt)
            stack.append(nxt)

    def mousePressEvent(self, event):
        size = self.width() / self.n
        cell = (int(event.position().x() // size), int(event.position().y() // size))
        if frozenset((self.at, cell)) in self.links:
            self.at = cell
            self.update()
            if cell == (self.n - 1, self.n - 1):
                self.done()

    mouseMoveEvent = mousePressEvent

    def paintEvent(self, event):
        painter, c = QPainter(self), self.width() / self.n
        painter.fillRect(self.rect(), QColor(255, 255, 255, 90))  # see-through
        def box(cell, color):
            painter.fillRect(int((cell[0]+.25)*c), int((cell[1]+.25)*c), int(c/2), int(c/2), QColor(color))
        box((self.n - 1, self.n - 1), "green")
        box(self.at, "magenta")
        painter.setPen(QPen(QColor("black"), 3))
        painter.drawRect(self.rect().adjusted(1, 1, -2, -2))
        for x in range(self.n):
            for y in range(self.n):
                if x + 1 < self.n and frozenset(((x, y), (x+1, y))) not in self.links:
                    painter.drawLine(int((x+1)*c), int(y*c), int((x+1)*c), int((y+1)*c))
                if y + 1 < self.n and frozenset(((x, y), (x, y+1))) not in self.links:
                    painter.drawLine(int(x*c), int((y+1)*c), int((x+1)*c), int((y+1)*c))


def add_minigame(popup, done, level, phrases, miss):
    """Put a random game on a popup. Higher level (0 to 1) means harder."""
    def button(text):
        b = QPushButton(text, popup)
        b.setStyleSheet("background: white; color: black; font-weight: bold; padding: 6px;")
        b.setFocusPolicy(Qt.NoFocus)
        b.adjustSize()
        return b

    def scatter(b):
        b.move(random.randint(0, max(0, popup.width() - b.width())),
               random.randint(0, max(0, popup.height() - b.height())))

    def sequence(order):
        """Buttons in shuffled grid slots that must be pressed in this order."""
        left = list(order)
        def press(b, number):
            if number != left[0]:
                miss()
                return
            b.hide()
            left.pop(0)
            if not left:
                done()
        for slot, number in zip(random.sample(range(9), len(order)), order):
            b = button(str(number))
            b.move(slot % 3 * popup.width() // 3 + 10, slot // 3 * popup.height() // 4 + popup.height() // 4)
            b.clicked.connect(lambda _=False, b=b, n=number: press(b, n))
            b.show()

    game = random.choice(["mash", "catch", "order", "typing", "memory", "maze", "hold", "drag"])
    popup.game = game
    count = 3 + round(3 * level)
    if game == "hold":
        ring = HoldRing(popup, 3 + 3 * level, done)
        ring.move((popup.width() - 70) // 2, popup.height() - 78)
    elif game == "drag":
        popup.on_drop = done
        button("Drag me to the corner").setAttribute(Qt.WA_TransparentForMouseEvents)
    elif game == "order":
        sequence(range(1, count + 1))
    elif game == "memory":
        order = random.sample(range(1, 10), count)
        note = button("Remember: " + " ".join(map(str, order)))
        def hide_note():
            note.hide()
            sequence(order)
        QTimer.singleShot(3000, note, hide_note)
    elif game == "typing":
        phrase = random.choice(phrases)
        note, entry = button("Type: " + phrase), QLineEdit(popup)
        entry.setStyleSheet("background: white; color: black;")
        entry.setGeometry(10, popup.height() - 40, popup.width() - 20, 30)
        note.move(0, popup.height() - 80)
        entry.textChanged.connect(
            lambda t: done() if t.strip().lower() == phrase.lower() else None)
    elif game == "maze":
        side = min(200, min(popup.width(), popup.height()) * 3 // 5)
        maze = Maze(popup, 4 + round(4 * level), side, done)
        maze.move(popup.width() - side - 8, popup.height() - side - 8)  # bottom-right corner
    else:
        left = [5 + round(10 * level) if game == "mash" else 3 + round(4 * level)]
        label = "Click x{}" if game == "mash" else "Catch x{}"
        b = button(label.format(left[0]))
        def hit():
            left[0] -= 1
            if left[0] <= 0:
                done()
                return
            b.setText(label.format(left[0]))
            if game == "catch":
                scatter(b)
        b.clicked.connect(hit)
        scatter(b)


class HoldRing(QWidget):
    """Keep the mouse button down until the ring fills."""
    def __init__(self, parent, seconds, done):
        super().__init__(parent)
        self.setFixedSize(70, 70)
        self.seconds, self.done, self.since = seconds, done, None
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)

    def mousePressEvent(self, event):
        self.since = time.monotonic()
        self.timer.start(30)

    def mouseReleaseEvent(self, event):
        self.timer.stop()
        self.since = None
        self.update()

    def tick(self):
        self.update()
        if time.monotonic() - self.since >= self.seconds:
            self.timer.stop()
            self.done()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(0, 0, 0, 120))
        painter.drawEllipse(self.rect())
        part = min(1.0, (time.monotonic() - self.since) / self.seconds) if self.since else 0
        painter.setPen(QPen(QColor("magenta"), 8))
        painter.drawArc(self.rect().adjusted(6, 6, -6, -6), 90 * 16, -int(part * 360 * 16))
        painter.setPen(QColor("white"))
        painter.drawText(self.rect(), Qt.AlignCenter, "HOLD")


def drop_zone(area):
    return QRect(area.right() - 220, area.bottom() - 220, 220, 220)


class Flash(QLabel):
    """A phrase that fades in and out; clicks pass through it."""
    def __init__(self, text, screen, on_click=None):
        self.on_click = on_click
        super().__init__(f"★ {text} ★" if on_click else text, None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
                         | Qt.WindowDoesNotAcceptFocus
                         | (Qt.WindowType(0) if on_click else Qt.WindowTransparentForInput))
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAlignment(Qt.AlignCenter)
        self.setWordWrap(True)
        self.setStyleSheet("color: white; background: rgba(60, 0, 90, 150); font-size: 48px; font-weight: bold;")
        area = screen.availableGeometry()
        width = min(700, area.width()) if on_click else area.width()  # don't block the screen
        self.setGeometry(area.center().x() - width // 2, area.center().y() - 80, width, 160)
        self.setWindowOpacity(0)
        self.fade = QPropertyAnimation(self, b"windowOpacity", self)
        self.fade.setDuration(3000)
        self.fade.setStartValue(0.0)
        self.fade.setKeyValueAt(0.5, 0.9)
        self.fade.setEndValue(0.0)
        self.fade.finished.connect(self.close)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.show()
        self.fade.start()

    def mousePressEvent(self, event):
        if self.on_click:
            self.on_click()
            self.close()


def make_pattern(size, style, color):
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(QPen(QColor(color), size / 40, Qt.SolidLine, Qt.RoundCap))
    mid = size / 2
    if style == "Rings":
        for i in range(1, 11):
            painter.drawEllipse(QPointF(mid, mid), mid * i / 10.5, mid * i / 10.5)
    elif style == "Waves":
        for row in range(0, size, max(1, size // 14)):
            path = QPainterPath(QPointF(0, row))
            for x in range(0, size + 1, 10):
                path.lineTo(x, row + math.sin(x / size * 12 * math.pi) * size / 50)
            painter.drawPath(path)
    else:
        for arm in (0.0, math.pi):
            path = QPainterPath(QPointF(mid, mid))
            for step in range(1, 601):
                t = step / 600
                angle = arm + t * 10 * math.pi
                path.lineTo(mid + math.cos(angle) * t * mid, mid + math.sin(angle) * t * mid)
            painter.drawPath(path)
    painter.end()
    return pixmap


class Overlay(QWidget):
    """See-through, click-through spiral covering one screen."""
    def __init__(self, screen, style, color):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
                         | Qt.WindowDoesNotAcceptFocus | Qt.WindowTransparentForInput)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setGeometry(screen.geometry())
        self.style = style
        self.spiral = make_pattern(int(math.hypot(self.width(), self.height())), style, color)
        self.angle, self.alpha = 0.0, 0.0

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setOpacity(self.alpha)
        painter.fillRect(self.rect(), QColor(90, 0, 140, 90))  # color wash
        painter.translate(self.width() / 2, self.height() / 2)
        if self.style == "Spiral":
            painter.rotate(self.angle)
        elif self.style == "Rings":
            zoom = 1 + (self.angle % 60) / 300  # tunnel effect
            painter.scale(zoom, zoom)
        else:
            painter.translate(0, self.angle % 60 - 30)
        half = self.spiral.width() // 2
        painter.drawPixmap(-half, -half, self.spiral)


class HotkeyFilter(QAbstractNativeEventFilter):
    def __init__(self, callback):
        super().__init__()
        self.callback = callback

    def nativeEventFilter(self, event_type, message):
        if event_type == b"windows_generic_MSG":
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == WM_HOTKEY and msg.wParam == HOTKEY_ID:
                self.callback()
        return False, 0


class Control(QWidget):
    NUMBERS = [  # key, label, default, min, max
        ("interval", "Seconds between popups", 3.0, 0.1, 600.0),
        ("lifetime", "Seconds each popup stays", 8.0, 0.1, 600.0),
        ("max_open", "Max popups open (type any number)", 8, 1, 100000),
        ("min_size", "Min size (% of screen height)", 15, 5, 100),
        ("max_size", "Max size (% of screen height)", 45, 5, 100),
        ("music_vol", "Background volume", 40, 0, 100),
        ("sound_vol", "Popup sound volume", 60, 0, 100),
        ("max_sounds", "Max popup sounds at once", 2, 0, 10),
        ("ramp", "Minutes to reach full intensity", 10.0, 0.1, 120.0),
        ("peak", "Overlay max strength (%)", 35, 5, 70),
        ("pulse", "Seconds per overlay pulse", 6.0, 2.0, 60.0),
        ("full_at", "Popups for full vividness", 8, 1, 1000),
        ("flash_every", "Seconds between text flashes", 12.0, 3.0, 600.0),
        ("session_min", "Session length (minutes)", 15.0, 1.0, 240.0),
    ]

    def __init__(self):
        super().__init__()
        self.setWindowTitle("Hypno Game")
        self.setMinimumWidth(460)
        self.store = QSettings("HypnoGame", "HypnoGame")
        self.popups, self.overlays, self.music = [], [], None
        self.running = self.focusing = self.paused = False
        self.paths, self.buttons, self.spins = {}, {}, {}
        self.record = int(self.store.value("record", 0))
        self.color = self.store.value("color", "#dc28ff")
        self.timer, self.animator = QTimer(self), QTimer(self)
        self.flasher, self.focus_timer = QTimer(self), QTimer(self)
        self.focus_end = QTimer(self, singleShot=True)
        self.timer.timeout.connect(self.spawn)
        self.animator.timeout.connect(self.animate)
        self.flasher.timeout.connect(self.flash)
        self.focus_timer.timeout.connect(self.start_focus)
        self.focus_end.timeout.connect(self.end_focus)

        layout, tabs = QVBoxLayout(self), QTabWidget()

        theme_row = QHBoxLayout()
        self.theme = QComboBox(editable=True)
        self.theme.addItems(sorted(self.themes()))
        self.theme.setCurrentText("")
        self.theme.lineEdit().setPlaceholderText("Pick a theme, or type a new name")
        self.theme.textActivated.connect(self.load_theme)
        save = QPushButton("Save theme")
        save.clicked.connect(self.save_theme)
        theme_row.addWidget(QLabel("Theme"))
        theme_row.addWidget(self.theme, 1)
        theme_row.addWidget(save)
        layout.addLayout(theme_row)
        layout.addWidget(tabs)

        def tab(title):
            page = QWidget()
            tabs.addTab(page, title)
            return QFormLayout(page)

        numbers = {entry[0]: entry[1:] for entry in self.NUMBERS}

        def number(form, key):
            label, default, low, high = numbers[key]
            if isinstance(default, float):
                spin = QDoubleSpinBox(minimum=low, maximum=high, decimals=1, singleStep=0.1)
                spin.setValue(float(self.store.value(key, default)))
            else:
                spin = QSpinBox(minimum=low, maximum=high)
                spin.setValue(int(self.store.value(key, default)))
            if key == "max_open":
                spin.setButtonSymbols(QAbstractSpinBox.NoButtons)
            self.spins[key] = spin
            form.addRow(label, spin)

        def check(form, key, label, default):
            box = QCheckBox(label)
            box.setChecked(self.store.value(key, default) == "true")
            form.addRow(box)
            return box

        media = tab("Media")
        self.add_picker(media, "images", "Images / GIFs / MP4 folder", folder=True)
        self.add_picker(media, "sounds", "Popup sound folder", folder=True)
        self.add_picker(media, "music", "Background audio", folder=False)
        self.add_picker(media, "phrases", "Phrase file (.txt)", folder=False, kind="Text (*.txt)")
        number(media, "music_vol")
        number(media, "sound_vol")
        number(media, "max_sounds")

        popups = tab("Popups")
        for key in ("interval", "lifetime", "max_open", "min_size", "max_size"):
            number(popups, key)
        self.click_through = check(popups, "click_through", "Clicks pass through popups", "true")

        intensity = tab("Intensity")
        steady = QRadioButton("Steady (no build-up)")
        self.escalate = QRadioButton("Escalate over time (builds, then stays at peak)")
        self.session = QRadioButton("Session (warm-up, peak, wind-down, auto stop)")
        for button in (steady, self.escalate, self.session):
            intensity.addRow(button)
        steady.setChecked(True)
        if self.store.value("escalate", "false") == "true":
            self.escalate.setChecked(True)
        if self.store.value("session", "false") == "true":
            self.session.setChecked(True)
        number(intensity, "ramp")
        number(intensity, "session_min")
        for mode, key in ((self.escalate, "ramp"), (self.session, "session_min")):
            self.spins[key].setEnabled(mode.isChecked())
            mode.toggled.connect(self.spins[key].setEnabled)
        self.moving = check(intensity, "moving", "Moving popups at higher intensity", "true")

        visuals = tab("Visuals")
        self.use_overlay = check(visuals, "overlay", "Pulsing overlay", "true")
        self.style_box = QComboBox()
        self.fill_styles(self.store.value("style", "Spiral"))
        visuals.addRow("Overlay style", self.style_box)
        color = QPushButton("Choose…")
        color.clicked.connect(self.pick_color)
        visuals.addRow("Overlay color", color)
        for key in ("peak", "pulse", "full_at", "flash_every"):
            number(visuals, key)
        self.focus = check(visuals, "focus", "Focus moments", "false")

        game = tab("Game")
        self.games = check(game, "games", "Minigames to close popups", "false")
        self.overflow = check(game, "overflow", "Fail when popups reach the cap", "false")
        history = QPushButton("Best runs")
        history.clicked.connect(self.show_history)
        game.addRow(history)

        row = QHBoxLayout()
        for text, action in (("Start", self.start), ("Stop", self.stop)):
            button = QPushButton(text)
            button.setMinimumHeight(36)
            button.clicked.connect(action)
            row.addWidget(button)
        layout.addLayout(row)
        self.score = QLabel("")
        layout.addWidget(self.score)
        layout.addWidget(QLabel("Panic key: Ctrl+Shift+Q"))

        self.tray = QSystemTrayIcon(self.style().standardIcon(QStyle.SP_MediaPlay), self)
        menu = QMenu(self)
        menu.addAction("Pause / Resume", lambda: None if self.focusing else self.toggle_pause())
        menu.addAction("Show settings", self.show)
        menu.addAction("Stop", self.stop)
        menu.addAction("Quit", self.close_all)
        self.tray.setContextMenu(menu)
        self.tray.show()
        self.hotkey_ok = bool(ctypes.windll.user32.RegisterHotKey(
            wintypes.HWND(int(self.winId())), HOTKEY_ID,
            MOD_CONTROL | MOD_SHIFT | MOD_NOREPEAT, VK_Q))

    def add_picker(self, form, key, label, folder, kind="Audio (*.mp3 *.wav)"):
        button = QPushButton()
        self.buttons[key] = button
        self.paths[key] = self.store.value(key, "")
        button.setText(Path(self.paths[key]).name or "Choose…")

        def pick():
            if folder:
                path = QFileDialog.getExistingDirectory(self, label)
            else:
                path, _ = QFileDialog.getOpenFileName(self, label, "", kind)
            self.paths[key] = path  # cancelling clears the choice
            button.setText(Path(path).name or "Choose…")

        button.clicked.connect(pick)
        form.addRow(label, button)

    def fill_styles(self, current):
        self.style_box.clear()
        for name, need in (("Spiral", 0), ("Rings", 5), ("Waves", 10)):
            if self.record >= need:
                self.style_box.addItem(name, name)
            else:
                self.style_box.addItem(f"{name} (streak of {need} unlocks)", None)
                self.style_box.model().item(self.style_box.count() - 1).setEnabled(False)
        self.style_box.setCurrentIndex(max(0, self.style_box.findData(current)))

    def pick_color(self):
        color = QColorDialog.getColor(QColor(self.color), self)
        if color.isValid():
            self.color = color.name()
            self.store.setValue("color", self.color)

    def themes(self):
        return json.loads(self.store.value("themes", "{}"))

    def save_theme(self):
        name = self.theme.currentText().strip()
        if not name:
            return
        themes = self.themes()
        themes[name] = {"paths": self.paths, "color": self.color, "style": self.style_box.currentData()}
        self.store.setValue("themes", json.dumps(themes))
        if self.theme.findText(name) < 0:
            self.theme.addItem(name)

    def load_theme(self, name):
        data = self.themes().get(name)
        if not data:
            return
        self.paths.update(data["paths"])
        for key, button in self.buttons.items():
            button.setText(Path(self.paths[key]).name or "Choose…")
        self.color = data["color"]
        self.fill_styles(data["style"])

    def show_history(self):
        runs = sorted(json.loads(self.store.value("history", "[]")),
                      key=lambda r: (r[2], r[1]), reverse=True)[:5]
        text = "\n".join(f"{d}: {c} cleared, streak {b}, {m} min" for d, c, b, m in runs)
        QMessageBox.information(self, "Best runs", text or "No runs yet.")

    def start_focus(self):
        if self.paused:
            return
        self.focusing = True
        self.toggle_pause(focus=True)
        self.flash()
        self.dot = QLabel("FOLLOW", None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
                          | Qt.WindowDoesNotAcceptFocus | Qt.WindowTransparentForInput)
        self.dot.setAttribute(Qt.WA_TranslucentBackground)
        self.dot.setFixedSize(90, 90)
        self.dot.setAlignment(Qt.AlignCenter)
        self.dot.setStyleSheet("background: rgba(255, 255, 255, 220); color: black; border-radius: 45px;")
        self.dot_screen = QApplication.primaryScreen().availableGeometry()
        self.dot_since, self.on_dot = time.monotonic(), 0.0
        self.follower = QTimer(self.dot)
        self.follower.timeout.connect(self.follow)
        self.follow()
        self.dot.show()
        self.follower.start(30)
        self.focus_end.start(6000)

    def end_focus(self):
        if self.focusing:
            self.toggle_pause(focus=True)
            self.focusing = False
            self.dot.close()
            self.follower.stop()
            self.add_bonus(round(self.on_dot * 5))

    def value(self, key):
        return self.spins[key].value()

    def start(self):
        self.stop()
        if not self.hotkey_ok:
            QMessageBox.critical(self, "Hypno Game",
                                 "Ctrl+Shift+Q is taken by another program. Close it and restart.")
            return
        self.images = files_in(self.paths["images"], IMAGES)
        if not self.images:
            QMessageBox.warning(self, "Hypno Game", "Choose a folder that contains images or GIFs.")
            return
        self.sounds = files_in(self.paths["sounds"], SOUNDS)
        for key, path in self.paths.items():
            self.store.setValue(key, path)
        for key, spin in self.spins.items():
            self.store.setValue(key, spin.value())
        self.store.setValue("click_through", "true" if self.click_through.isChecked() else "false")
        self.store.setValue("escalate", "true" if self.escalate.isChecked() else "false")
        self.store.setValue("games", "true" if self.games.isChecked() else "false")
        self.store.setValue("overlay", "true" if self.use_overlay.isChecked() else "false")
        self.store.setValue("session", "true" if self.session.isChecked() else "false")
        self.phrases = ["keep watching", "relax", "look closer"]
        if Path(self.paths["phrases"]).is_file():
            lines = Path(self.paths["phrases"]).read_text(encoding="utf-8-sig", errors="replace").splitlines()
            self.phrases = [t.strip() for t in lines if t.strip()] or self.phrases
            self.flasher.start(round(self.value("flash_every") * 1000))
        self.store.setValue("focus", "true" if self.focus.isChecked() else "false")
        self.store.setValue("style", self.style_box.currentData())
        self.running = True
        for key, box in (("overflow", self.overflow), ("moving", self.moving)):
            self.store.setValue(key, "true" if box.isChecked() else "false")
        if self.focus.isChecked():
            self.focus_timer.start(60000)
        self.cleared, self.streak, self.best, self.total_time = 0, 0, 0, 0.0
        self.bonus, self.picked = 0, None
        self.score.setText("")
        self.started = self.last_frame = time.monotonic()
        self.vivid, self.phase = 0.0, 0.0
        if self.use_overlay.isChecked():
            self.overlays = [Overlay(screen, self.style_box.currentData() or "Spiral", self.color) for screen in QApplication.screens()]
            for overlay in self.overlays:
                overlay.show()
            self.animator.start(50)
        if Path(self.paths["music"]).is_file():
            self.music = make_player(self, self.paths["music"], self.value("music_vol"), True)
        self.timer.start(round(self.value("interval") * 1000))
        self.spawn()
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.hide()

    def level(self):
        minutes = (time.monotonic() - self.started) / 60
        if self.session.isChecked():
            t = minutes / self.value("session_min")
            if t < 0.3:
                return t / 0.3 * 0.4  # warm-up
            if t < 0.8:
                return 0.4 + (t - 0.3) / 0.5 * 0.6  # build to peak
            return max(0.0, (1 - t) / 0.2)  # wind-down
        return min(1.0, minutes / self.value("ramp")) if self.escalate.isChecked() else 0.0

    def flash(self):
        bonus = (lambda: self.add_bonus(5)) if not self.focusing and random.random() < 0.35 else None
        self.current_flash = Flash(random.choice(self.phrases), random.choice(QApplication.screens()), bonus)

    def toggle_pause(self, focus=False):
        if not self.timer.isActive() and not self.paused:
            return
        self.paused = not self.paused
        if self.paused:
            self.paused_at = time.monotonic()
            self.timers = [t for t in (self.timer, self.animator, self.flasher, self.focus_timer)
                           if t.isActive() and not (focus and t is self.animator)]
            for t in self.timers:
                t.stop()
        else:
            gap = time.monotonic() - self.paused_at
            self.started += gap
            if self.animator in self.timers:
                self.last_frame += gap
            for t in self.timers:
                t.start()
        if self.music and not focus:
            self.music.pause() if self.paused else self.music.play()
        for popup in self.popups:
            popup.setVisible(not self.paused)
            if popup.mover:
                popup.mover.stop() if self.paused else popup.mover.start()
            for player in (popup.player, popup.video):
                if player:
                    player.pause() if self.paused else player.play()
            if self.paused:
                popup.hidden_at = time.monotonic()
                if popup.life:
                    popup.left = popup.life.remainingTime()
                    popup.life.stop()
            else:
                popup.born += time.monotonic() - popup.hidden_at
                if popup.life:
                    popup.life.start(popup.left)
        for overlay in self.overlays:
            overlay.setVisible(focus or not self.paused)

    def solved(self, popup):
        if popup not in self.popups:
            return
        seconds = time.monotonic() - popup.born
        self.cleared += 1
        self.total_time += seconds
        self.streak = self.streak + 1 if seconds <= 15 else 1
        self.best = max(self.best, self.streak)
        if self.best > self.record:
            self.record = self.best
            self.store.setValue("record", self.record)
            self.fill_styles(self.style_box.currentData())
        self.show_score()
        self.remove(popup)

    def match(self, popup):
        twins = [p for p in self.popups if p is not popup and getattr(p, "pair", None) == popup.pair]
        first = self.picked
        if first in twins:
            self.picked = None
            self.solved(first)
            self.solved(popup)
        elif not twins:
            self.solved(popup)
        else:
            self.picked = popup
            popup.setWindowOpacity(0.6)  # shows it is selected

    def add_bonus(self, points):
        self.bonus += points
        self.show_score()

    def show_score(self):
        average = self.total_time / self.cleared if self.cleared else 0
        self.score.setText(f"Cleared {self.cleared} | average {average:.1f} s"
                           f" | longest streak {self.best} | bonus {self.bonus}")

    def follow(self):
        t = time.monotonic() - self.dot_since
        center = self.dot_screen.center()
        radius = self.dot_screen.height() // 4
        self.dot.move(center.x() + int(radius * math.cos(t * 1.2)) - 45,
                      center.y() + int(radius * math.sin(t * 1.2)) - 45)
        if self.dot.geometry().contains(QCursor.pos()):
            self.on_dot += 0.03

    def miss(self):
        self.streak = 0

    def spawn(self, pair=None):
        if self.session.isChecked() and time.monotonic() - self.started >= self.value("session_min") * 60:
            self.stop()
            QMessageBox.information(self, "Session over", self.score.text() or "Session complete.")
            return
        level = self.level()
        # At full intensity: popups come over 3x as fast, twice as many, 50% bigger.
        self.timer.setInterval(max(100, round(self.value("interval") * 1000 * (1 - 0.7 * level))))
        growth = 0 if self.overflow.isChecked() else level  # a fail cap stays fixed
        if len(self.popups) >= round(self.value("max_open") * (1 + growth)):
            return
        games = self.games.isChecked()
        room = round(self.value("max_open") * (1 + growth)) - len(self.popups)
        if games and not pair and room >= 2 and random.random() < 0.12:
            path = random.choice(self.images)
            self.spawn(path)
            if self.running:
                self.spawn(path)
            return
        screen = random.choice(QApplication.screens())
        low, high = sorted((self.value("min_size"), self.value("max_size")))
        percent = min(100, random.randint(low, high) * (1 + 0.5 * level))
        long_side = int(percent * screen.availableGeometry().height() / 100)
        if games:
            long_side = max(long_side, 260)  # room for the buttons
        path = pair or random.choice(self.images)
        popup = Popup(path, long_side, screen,
                      self.click_through.isChecked() and not games, games)
        if not popup.ok:
            popup.deleteLater()
            return
        playing = sum(1 for p in self.popups if p.player)
        if self.sounds and playing < self.value("max_sounds"):
            popup.player = make_player(popup, random.choice(self.sounds),
                                       self.value("sound_vol"), False)
        self.popups.append(popup)
        popup.born, popup.life = time.monotonic(), None
        if pair:
            popup.game, popup.pair = "pair", path
            popup.on_click = lambda: self.match(popup)
            note = QLabel("MATCH: click me and my twin", popup)
            note.setStyleSheet("background: white; color: black; font-weight: bold; padding: 4px;")
            note.setAttribute(Qt.WA_TransparentForMouseEvents)
        elif games:  # stays open until solved
            add_minigame(popup, lambda: self.solved(popup), level, self.phrases, self.miss)
        else:
            popup.life = QTimer(popup, singleShot=True)
            popup.life.timeout.connect(lambda: self.remove(popup))
            popup.life.start(round(self.value("lifetime") * 1000))
        popup.show()
        # Above 40% intensity, more and more popups move. Typing and maze stay put.
        if (self.moving.isChecked() and popup.game not in ("typing", "maze")
                and random.random() < (level - 0.4) / 0.6):
            popup.drift(20 + 50 * level, screen.availableGeometry())
        for overlay in self.overlays:
            overlay.raise_()
        if self.overflow.isChecked() and len(self.popups) >= self.value("max_open"):
            summary = self.score.text()
            self.stop()
            QMessageBox.information(self, "Overflow!", "The popups won. " + summary)

    def animate(self):
        now = time.monotonic()
        step, self.last_frame = now - self.last_frame, now
        target = min(1.0, len(self.popups) / self.value("full_at"))
        self.vivid += (target - self.vivid) * min(1.0, step)  # ease, no sudden jumps
        self.phase += step * 2 * math.pi / self.value("pulse")
        pulse = 0.65 + 0.35 * math.sin(self.phase)
        for overlay in self.overlays:
            overlay.alpha = self.value("peak") / 100 * (0.2 + 0.8 * self.vivid) * pulse
            if self.focusing:
                overlay.alpha = self.value("peak") / 100
            overlay.angle = (overlay.angle + step * (15 + 60 * self.vivid)) % 360
            overlay.update()
            # Clicking a popup lifts it, so put the spiral back on top each frame.
            # -1 = topmost; 0x13 = don't move, resize or take focus.
            ctypes.windll.user32.SetWindowPos(wintypes.HWND(int(overlay.winId())),
                                              wintypes.HWND(-1), 0, 0, 0, 0, 0x13)

    def remove(self, popup):
        if popup in self.popups:
            self.popups.remove(popup)
            popup.close()

    def stop(self):
        self.timer.stop()
        self.animator.stop()
        self.flasher.stop()
        self.focus_timer.stop()
        self.focus_end.stop()
        if self.focusing:
            self.follower.stop()
            self.dot.close()
        if self.running:
            runs = json.loads(self.store.value("history", "[]"))
            runs.append([time.strftime("%Y-%m-%d %H:%M"), self.cleared, self.best,
                         round((time.monotonic() - self.started) / 60, 1)])
            self.store.setValue("history", json.dumps(runs[-200:]))
        self.running = self.focusing = False
        self.paused = False
        self.show()
        for overlay in self.overlays:
            overlay.close()
            overlay.deleteLater()
        self.overlays = []
        for popup in list(self.popups):
            self.remove(popup)
        if self.music:
            self.music.stop()
            self.music.deleteLater()
            self.music = None

    def close_all(self):
        self.stop()
        self.tray.hide()
        QApplication.quit()

    def closeEvent(self, event):
        self.close_all()


if __name__ == "__main__":
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    control = Control()
    hotkey = HotkeyFilter(control.stop)
    app.installNativeEventFilter(hotkey)
    control.show()
    QMessageBox.information(control, "Before you start",
                            "Flashing images can trigger seizures in people with photosensitive "
                            "epilepsy. Press Ctrl+Shift+Q at any time to stop.")
    sys.exit(app.exec())
