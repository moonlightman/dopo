# -*- coding: utf-8 -*-
"""主页（正在播放 + 快捷操作 + 同步歌词）与消息页（QQ / 微信 / 邮件提醒）。"""
from __future__ import annotations

import math
import time

from PySide6 import QtCore, QtGui, QtWidgets

from ...core.config import cfg, expand
from ..anim import Spring, clamp, smooth
from ..theme import KIND_COLORS, G, W, icon_font, theme, ui_font
from ..widgets import (Card, Hoverable, IconButton, Label, PillButton, ScrollArea, Themed, fmt_time, hbox,
                       painter, rounded_pixmap, vbox)
from .base import Page

Qt = QtCore.Qt


# ======================================================================== 播放卡片
class Progress(QtWidgets.QWidget, Themed):
    seek = QtCore.Signal(float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(22)
        self.pos_ = 0.0
        self.dur = 0.0
        self.stamp = 0.0
        self.playing = False
        self.hover = 0.0
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._hook_theme()

    def set_state(self, m: dict):
        self.pos_ = float(m.get("position") or 0)
        self.dur = float(m.get("duration") or 0)
        self.stamp = float(m.get("stamp") or time.monotonic())
        self.playing = bool(m.get("playing"))
        self.update()

    def current(self) -> float:
        p = self.pos_ + ((time.monotonic() - self.stamp) if self.playing else 0)
        return clamp(p, 0, self.dur) if self.dur else p

    def mouseReleaseEvent(self, e):
        if self.dur > 0:
            self.seek.emit(clamp(e.position().x() / max(1, self.width()), 0, 1) * self.dur)

    def paintEvent(self, e):
        p = painter(self)
        r = QtCore.QRectF(self.rect())
        y = 6
        th = 4 + 3 * self.hover
        tr = QtCore.QRectF(0, y - th / 2, r.width(), th)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.track())
        p.drawRoundedRect(tr, th / 2, th / 2)
        cur = self.current()
        if self.dur > 0:
            p.setBrush(theme.text(0.85 + 0.15 * self.hover))
            p.drawRoundedRect(QtCore.QRectF(0, y - th / 2, max(th, r.width() * cur / self.dur), th), th / 2, th / 2)
        p.setFont(ui_font(10.5, num=True))
        p.setPen(theme.text3())
        p.drawText(QtCore.QRectF(0, 10, 60, 12), Qt.AlignmentFlag.AlignLeft, fmt_time(cur))
        if self.dur > 0:
            p.drawText(QtCore.QRectF(r.width() - 60, 10, 60, 12), Qt.AlignmentFlag.AlignRight, fmt_time(self.dur))


class CoverView(QtWidgets.QWidget):
    """封面：悬停时轻微放大上浮，并在身后透出封面主色的柔光。"""
    def __init__(self, size: int, parent=None):
        super().__init__(parent)
        self.size_ = size
        self.pm: QtGui.QPixmap | None = None
        self.glow = QtGui.QColor(255, 255, 255, 0)
        self.h = 0.0
        self.setFixedSize(size + 12, size + 12)

    def set_pixmap(self, pm, glow: QtGui.QColor | None):
        self.pm = pm
        self.glow = glow or QtGui.QColor(255, 255, 255, 0)
        self.update()

    def paintEvent(self, e):
        p = painter(self)
        c = QtCore.QRectF(self.rect()).center()
        s = 1.0 + 0.07 * self.h
        r = QtCore.QRectF(0, 0, self.size_ * s, self.size_ * s)
        r.moveCenter(c - QtCore.QPointF(0, 2.5 * self.h))
        if self.h > 0.01 and self.glow.alpha():
            g = QtGui.QRadialGradient(r.center() + QtCore.QPointF(0, 6), r.width() * 0.75)
            col = QtGui.QColor(self.glow)
            col.setAlpha(round(150 * self.h))
            g.setColorAt(0, col)
            col2 = QtGui.QColor(self.glow)
            col2.setAlpha(0)
            g.setColorAt(1, col2)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(g)
            p.drawEllipse(r.adjusted(-8, -4, 8, 14))
        if self.pm is not None:
            p.drawPixmap(r.toRect(), self.pm)


class MediaCard(Card):
    def __init__(self, ctx, parent=None):
        super().__init__(parent, 20)
        self.ctx = ctx
        self.cover_px: QtGui.QPixmap | None = None
        self.cover = CoverView(58, self)
        self._hov = Spring(0, 260, 0.6, 0.004)
        self._ht = QtCore.QTimer(self, interval=16, timeout=self._hover_tick)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.title = Label("未在播放", 13.5, W.DemiBold, align=Qt.AlignmentFlag.AlignCenter)
        self.prog = Progress()
        self.prev = IconButton(G.PREV, 34, 15, "上一首")
        self.play = IconButton(G.PLAY, 40, 18, "播放 / 暂停", filled=True)
        self.next = IconButton(G.NEXT, 34, 15, "下一首")
        self.open_btn = PillButton("打开网易云", G.MUSIC, height=28)
        self.prev.clicked.connect(lambda: ctx.media.prev())
        self.next.clicked.connect(lambda: ctx.media.next())
        self.play.clicked.connect(lambda: ctx.media.play_pause())
        self.prog.seek.connect(lambda s: ctx.media.seek(s))
        self.open_btn.clicked.connect(self._open_player)
        self.open_btn.hide()
        ctrls = hbox(None, self.prev, self.play, self.next, None, spacing=8)   # 播放键正对封面
        artwork = hbox(None, self.cover, None, spacing=0)
        self.setLayout(vbox(artwork, self.title, self.prog, ctrls, spacing=0, margins=(10, 6, 10, 6)))
        self._tick = QtCore.QTimer(self, interval=500, timeout=self.prog.update)
        self._set_cover(None)

    # --- 悬停动画 ---
    def enterEvent(self, e):
        self._hov.to(1.0, 260, 0.6)
        self._ht.start()

    def leaveEvent(self, e):
        self._hov.to(0.0, 220, 0.8)
        self._ht.start()

    def _hover_tick(self):
        self._hov.step(0.016)
        h = max(0.0, self._hov.x)
        self.cover.h = h
        self.cover.update()
        self.prog.hover = h
        self.prog.update()
        self.update()
        if self._hov.rest:
            self._ht.stop()

    def paintEvent(self, e):
        """不画独立背景，直接嵌在灵动岛玻璃上（悬停时封面 / 进度条有动画）。"""
        return

    def _open_player(self):
        items = cfg.get("launcher") or []
        it = next((i for i in items if "cloudmusic" in str(i.get("path", "")).lower()), items[0] if items else None)
        if it:
            self.ctx.windows.open_or_focus(expand(it["path"]), it.get("exe"))

    def _set_cover(self, img):
        px = rounded_pixmap(img, 58, 13) if img is not None else None
        glow = None
        if img is not None:
            q = img if isinstance(img, QtGui.QImage) else img.toImage()
            glow = q.scaled(1, 1, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation).pixelColor(0, 0)
            h, s_, v, _ = glow.getHsv()
            glow = QtGui.QColor.fromHsv(max(0, h), min(255, int(s_ * 1.4) + 40), max(170, v))
        if px is None:
            pm = QtGui.QPixmap(116, 116)
            pm.fill(Qt.GlobalColor.transparent)
            p = QtGui.QPainter(pm)
            p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(theme.card(1.6))
            p.drawRoundedRect(QtCore.QRectF(0, 0, 116, 116), 26, 26)
            p.setFont(icon_font(44))
            p.setPen(theme.text(0.6))
            p.drawText(pm.rect(), Qt.AlignmentFlag.AlignCenter, G.MUSIC)
            p.end()
            pm.setDevicePixelRatio(2)
            px = pm
        self.cover.set_pixmap(px, glow)

    def set_cover(self, img):
        self._set_cover(img)

    def set_media(self, m: dict):
        has = bool(m.get("has_session") and m.get("title"))
        title = m.get("title") or "未在播放"
        artist = m.get("artist")
        self.title.setText(f"{title}  ·  {artist}" if artist else title)
        self.play.set_glyph(G.PAUSE if m.get("playing") else G.PLAY)
        self.prog.set_state(m)
        self.prog.setVisible(True)
        self.prog.setEnabled(has and (m.get("duration") or 0) > 0)
        # 按钮始终可用：没有媒体会话（播放器没接入系统媒体控件）时会改发键盘媒体键

        if m.get("playing"):
            self._tick.start()
        else:
            self._tick.stop()


# ======================================================================== 快捷操作
class Action(Hoverable):
    def __init__(self, glyph: str, title: str, parent=None):
        super().__init__(parent)
        self.glyph = glyph
        self.title = title
        self.on = False
        self.setFixedHeight(58)

    def set_on(self, on: bool, glyph: str | None = None, title: str | None = None):
        self.on = on
        if glyph:
            self.glyph = glyph
        if title:
            self.title = title
        self.update()

    def paintEvent(self, e):
        p = painter(self)
        r = QtCore.QRectF(self.rect()).adjusted(1, 1, -1, -1)
        sc = self.press_scale()
        p.translate(r.center())
        p.scale(sc, sc)
        p.translate(-r.center())
        if self._hover.x > 0.01:
            c = theme.hover()
            c.setAlphaF(c.alphaF() * self._hover.x)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(c)
            p.drawRoundedRect(r, 16, 16)
        col = theme.on_color() if self.on else theme.text(0.9)
        p.setFont(icon_font(18))
        p.setPen(col)
        p.drawText(QtCore.QRectF(r.x(), r.y() + 6, r.width(), 26), Qt.AlignmentFlag.AlignCenter, self.glyph)
        p.setFont(ui_font(11.5, W.DemiBold if self.on else W.Medium))
        p.setPen(theme.on_color() if self.on else theme.text2())
        p.drawText(QtCore.QRectF(r.x(), r.y() + 32, r.width(), 18), Qt.AlignmentFlag.AlignCenter, self.title)


class PetWidget(QtWidgets.QWidget):
    """主页中间的大号小形象：眼睛跟随光标，鼠标靠近时开心。"""
    def __init__(self, parent=None, scale: float = 2.3):
        super().__init__(parent)
        from ..compact import PetFace
        self.face = PetFace()
        self.scale = scale
        self.playing = False
        self.setMinimumWidth(round(64 * scale))
        self._t = QtCore.QTimer(self, interval=16, timeout=self.update)
        self._t.setTimerType(Qt.TimerType.PreciseTimer)
        theme.changed.connect(self.update)

    def showEvent(self, e):
        self._t.start()

    def hideEvent(self, e):
        self._t.stop()

    def paintEvent(self, e):
        p = painter(self)
        c = QtCore.QRectF(self.rect()).center()
        gc = QtCore.QPointF(self.mapToGlobal(c.toPoint()))
        look = QtCore.QPointF(QtGui.QCursor.pos()) - gc
        near = self.rect().adjusted(-24, -24, 24, 24).contains(self.mapFromGlobal(QtGui.QCursor.pos()))
        self.face.paint(p, c.x(), c.y() - 4, self.scale, 1.0, look, near)
        if self.playing:
            self._paint_notes(p, c)

    def _paint_notes(self, p, center):
        now = time.monotonic()
        accent = theme.accent
        for i, glyph in enumerate(("♪", "♫", "♫", "♪")):
            phase = (now / 3.4 + i / 4) % 1.0
            side = -1 if i % 2 == 0 else 1
            sway = math.sin(phase * math.tau + i)
            distance = min(center.x() - 12, (27 + 6 * phase) * self.scale + 3 * sway)
            x = center.x() + side * distance
            y = center.y() + 6 - phase * (center.y() - 6)
            p.save()
            p.translate(x, y)
            p.rotate(side * (10 + 9 * sway))
            p.setOpacity(0.82 * math.sin(math.pi * phase))
            p.setPen(accent)
            p.setFont(ui_font(16 if glyph == "♪" else 19, W.Medium))
            p.drawText(QtCore.QRectF(-13, -13, 26, 26), Qt.AlignmentFlag.AlignCenter, glyph)
            p.restore()


class LyricStrip(QtWidgets.QWidget):
    """按播放器的时间轴逐句上移，超宽的单行在自己的播放时段内横向滚动。"""
    def __init__(self, progress):
        super().__init__()
        self.progress = progress
        self.lyrics = None
        self.setFixedHeight(46)
        policy = self.sizePolicy()
        policy.setRetainSizeWhenHidden(True)
        self.setSizePolicy(policy)
        self.setFont(ui_font(17, W.Normal))
        self.timer = QtCore.QTimer(self, interval=16, timeout=self.update)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.hide()

    def showEvent(self, event):
        self.timer.start()

    def hideEvent(self, event):
        self.timer.stop()

    def paintEvent(self, event):
        if not self.lyrics:
            return
        position = self.progress.current()
        index, _, _ = self.lyrics.at(position)
        if index < 0:
            return
        frame = QtCore.QRectF(self.rect()).adjusted(6, 0, -6, 0)
        if frame.width() <= 0:
            return
        p = painter(self)
        p.setFont(self.font())
        p.setClipRect(frame)
        p.setRenderHint(QtGui.QPainter.RenderHint.VerticalSubpixelPositioning)
        metrics = QtGui.QFontMetricsF(p.font(), self)
        times = self.lyrics.times
        transition = smooth((position - times[index]) / 0.32)

        def draw_line(row, dy, opacity):
            text = self.lyrics.lines[row]
            width = metrics.horizontalAdvance(text)
            x = frame.center().x() - width / 2
            if width > frame.width():
                end = times[row + 1] if row + 1 < len(times) else self.progress.dur
                span = max(0.35, end - times[row] - 1) if end > times[row] else (width - frame.width()) / 34
                fraction = clamp((position - times[row] - 0.5) / span, 0, 1)
                x = frame.left() - fraction * (width - frame.width())
            p.setPen(theme.text(opacity))
            p.drawText(QtCore.QRectF(x, dy, width + 1, frame.height()),
                       Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, text)

        if index > 0 and transition < 1:
            draw_line(index - 1, -18 * transition, 1 - transition)
        draw_line(index, 18 * (1 - transition), transition)


class HomePage(Page):
    key, glyph, title, height = "home", G.HOME, "主页", 240

    def __init__(self, ctx):
        super().__init__(ctx)
        self.media = MediaCard(ctx)
        self.media.setSizePolicy(QtWidgets.QSizePolicy.Policy.Fixed, QtWidgets.QSizePolicy.Policy.Fixed)
        self.a_pin = Action(G.UNPIN, "保持展开")
        self.a_pt = Action(G.POINTER, "可穿透")
        self.a_mute = Action(G.VOLUME, "静音")
        self.a_live = Action(G.LIVE, "实时字幕")
        self.a_mute.clicked.connect(lambda: ctx.audio.toggle_mute())
        self.a_live.clicked.connect(self._toggle_live)
        ctx.live.running_changed.connect(lambda on: self.a_live.set_on(on, None, "聆听中" if on else "实时字幕"))
        grid = QtWidgets.QGridLayout()
        grid.setSpacing(8)
        grid.addWidget(self.a_pin, 0, 0)
        grid.addWidget(self.a_pt, 0, 1)
        grid.addWidget(self.a_mute, 1, 0)
        grid.addWidget(self.a_live, 1, 1)
        gw = QtWidgets.QWidget()
        gw.setLayout(grid)
        gw.setFixedWidth(150)
        self.lyric_strip = LyricStrip(self.media.prog)
        self.pet = PetWidget()
        # 播放卡贴左、四个按钮贴右，各自收窄；中间整块留给小形象
        self.media.setFixedWidth(200)
        lay = vbox(hbox(self.media, (self.pet, 1), gw, spacing=12), self.lyric_strip, spacing=8)
        self.setLayout(lay)

    def set_music_effects(self, playing, lyrics):
        self.pet.playing = playing
        self.lyric_strip.lyrics = lyrics
        self.lyric_strip.setVisible(playing and bool(lyrics))
        self.lyric_strip.update()

    def _toggle_live(self):
        self.ctx.live.toggle()
        if self.ctx.live.running and self.island:
            self.ctx.pages["trans"].show_live()
            self.island.show_page("trans")

    def set_muted(self, muted: bool):
        self.a_mute.set_on(muted, G.MUTE if muted else G.VOLUME, "已静音" if muted else "静音")


def cfg_path():
    from ...core.config import CONFIG_PATH
    return CONFIG_PATH


# ======================================================================== 消息
class AppTile(Hoverable):
    def __init__(self, kind: str, name: str, glyph: str, parent=None):
        super().__init__(parent)
        self.kind, self.name, self.glyph = kind, name, glyph
        self.count = 0
        self.last = ""
        self.setFixedHeight(84)

    def set_count(self, n: int, last: str = ""):
        self.count, self.last = n, last
        self.update()

    def paintEvent(self, e):
        p = painter(self)
        r = QtCore.QRectF(self.rect()).adjusted(1, 1, -1, -1)
        s = self.press_scale()
        p.translate(r.center())
        p.scale(s, s)
        p.translate(-r.center())
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.card(1.0 + 0.6 * self._hover.x))
        p.drawRoundedRect(r, 18, 18)
        col = KIND_COLORS.get(self.kind, KIND_COLORS["other"])
        cr = QtCore.QRectF(r.x() + 12, r.y() + 12, 30, 30)
        p.setBrush(col)
        p.drawEllipse(cr)
        p.setFont(icon_font(14))
        p.setPen(QtGui.QColor("white"))
        p.drawText(cr, Qt.AlignmentFlag.AlignCenter, self.glyph)
        p.setFont(ui_font(13, W.DemiBold))
        p.setPen(theme.text())
        p.drawText(QtCore.QRectF(cr.right() + 8, cr.y(), 120, 30), Qt.AlignmentFlag.AlignVCenter, self.name)
        p.setFont(ui_font(22, W.Bold, num=True))
        p.setPen(col if self.count else theme.text3())
        p.drawText(QtCore.QRectF(r.x() + 14, r.y() + 46, r.width() - 28, 30), Qt.AlignmentFlag.AlignVCenter,
                   str(self.count) if self.count else "0")
        p.setFont(ui_font(11))
        p.setPen(theme.text3())
        p.drawText(QtCore.QRectF(r.x() + 14, r.y() + 46, r.width() - 26, 30),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                   self.last or "")


KIND_GLYPHS = {"qq": G.CHAT, "wechat": G.MESSAGE, "mail": G.MAIL, "phone": G.PHONE}


class HistoryList(QtWidgets.QWidget, Themed):
    """通知列表：手机通知栏那种卡片样式——圆角卡片 + 应用图标 + 应用名/时间 + 标题/正文。"""

    ROW_H = 68
    GAP = 8
    ICON = 36

    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows: list[dict] = []
        self._icons: dict[str, QtGui.QPixmap] = {}
        self._hook_theme()

    def set_rows(self, rows):
        self.rows = rows[:20]
        self.setFixedHeight(max(self.ROW_H, len(self.rows) * (self.ROW_H + self.GAP)))
        self.update()

    # --- 应用图标：手机通知带原 App 图标就画图标，否则用品牌色 + 字形 ---
    def _icon(self, r: dict) -> QtGui.QPixmap | None:
        path = r.get("icon")
        if not path:
            return None
        if path not in self._icons:
            img = QtGui.QPixmap(path)
            self._icons[path] = rounded_pixmap(img, self.ICON, 10) if not img.isNull() else QtGui.QPixmap()
        pm = self._icons[path]
        return pm if not pm.isNull() else None

    def paintEvent(self, e):
        p = painter(self)
        if not self.rows:
            p.setFont(ui_font(12))
            p.setPen(theme.text3())
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "暂无通知")
            return
        w = self.width()
        for i, r in enumerate(self.rows):
            y = i * (self.ROW_H + self.GAP)
            card = QtCore.QRectF(0, y, w, self.ROW_H)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(theme.card(0.92))
            p.drawRoundedRect(card, 16, 16)

            kind = r.get("kind") or "other"
            ib = QtCore.QRectF(12, y + (self.ROW_H - self.ICON) / 2, self.ICON, self.ICON)
            pm = self._icon(r)
            if pm is not None:
                p.drawPixmap(ib, pm, QtCore.QRectF(pm.rect()))
            else:
                p.setBrush(KIND_COLORS.get(kind, KIND_COLORS["other"]))
                p.drawRoundedRect(ib, 10, 10)
                p.setFont(icon_font(17))
                p.setPen(QtGui.QColor("#ffffff"))
                p.drawText(ib, Qt.AlignmentFlag.AlignCenter, KIND_GLYPHS.get(kind, G.BELL))

            tx = ib.right() + 12
            tw = max(40.0, w - tx - 74)

            # 先把要显示的行算出来，再整体垂直居中（原来固定从顶部排，两行时会偏上）
            if kind == "phone":
                title = (r.get("title") or "").strip()
                if not title or title.casefold() == (r.get("name") or "").strip().casefold():
                    title = ""          # 和上面的应用名重复，这行不要
            elif kind == "mail":
                title = "新邮件"
            else:
                title = f"{r['sender']} 发来消息" if r.get("sender") else ""
            lines = [t for t in (title, r.get("text") or "") if t][:2]

            NAME_H, LINE_H = 18.0, 18.0
            block = NAME_H + LINE_H * len(lines)
            ty = y + max(0.0, (self.ROW_H - block) / 2)

            # 应用名 + 时间
            p.setFont(ui_font(12, W.DemiBold))
            p.setPen(theme.text())
            name = r.get("name") or kind
            p.drawText(QtCore.QRectF(tx, ty, tw, NAME_H),
                       Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                       QtGui.QFontMetrics(p.font()).elidedText(name, Qt.TextElideMode.ElideRight, tw))
            p.setFont(ui_font(10.5, num=True))
            p.setPen(theme.text3())
            p.drawText(QtCore.QRectF(w - 74, ty, 62, NAME_H),
                       Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                       time.strftime("%H:%M", time.localtime(r.get("time", 0))))

            # 标题 / 正文
            for j, line in enumerate(lines):
                first = j == 0
                p.setFont(ui_font(12.5) if first else ui_font(11.5))
                p.setPen(theme.text() if first else theme.text3())
                p.drawText(QtCore.QRectF(tx, ty + NAME_H + j * LINE_H, tw, LINE_H),
                           Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                           QtGui.QFontMetrics(p.font()).elidedText(line, Qt.TextElideMode.ElideRight, tw))


class MessagesPage(Page):
    key, glyph, title, height = "msg", G.MESSAGE, "消息", 270

    def __init__(self, ctx):
        super().__init__(ctx)
        self.tiles = {
            "qq": AppTile("qq", "QQ", G.CHAT),
            "wechat": AppTile("wechat", "微信", G.MESSAGE),
            "mail": AppTile("mail", "邮件", G.MAIL),
            "phone": AppTile("phone", "手机", G.PHONE),
        }
        for k, t in self.tiles.items():
            t.clicked.connect(lambda k=k: self._open(k))
        self.hist = HistoryList()
        sc = ScrollArea()
        lay = QtWidgets.QVBoxLayout(sc.inner)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.hist)
        lay.addStretch(1)
        clear = PillButton("全部已读", G.CHECK, height=26)
        clear.clicked.connect(self._clear_all)
        head = hbox(None, clear)
        self.setLayout(vbox(hbox(*self.tiles.values(), spacing=8), head, (sc, 1), spacing=8))

    def _open(self, kind):
        self.ctx.notify.open(kind)
        if self.island:
            self.island.collapse()

    def _clear_all(self):
        for k in list(self.ctx.notify.counts):
            self.ctx.notify.clear(k)
        self.ctx.notify.clear_history()      # 已读 = 计数归零 + 列表清空
        self.refresh()

    def refresh(self):
        counts = self.ctx.notify.counts
        hist = list(self.ctx.notify.history)
        for k, t in self.tiles.items():
            last = next((h for h in hist if h.get("kind") == k), None)
            t.set_count(counts.get(k, 0), time.strftime("%H:%M", time.localtime(last["time"])) if last else "")
        self.hist.set_rows(hist)

    def on_show(self):
        super().on_show()
        self.refresh()
