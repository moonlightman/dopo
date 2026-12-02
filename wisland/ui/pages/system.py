# -*- coding: utf-8 -*-
"""控制中心（音量 / 亮度 / WiFi / 蓝牙 / Clash Verge）、窗口切换、性能监控。"""
from __future__ import annotations

from PySide6 import QtCore, QtGui, QtWidgets

from ...core.bg import run_bg
from ...core.config import cfg
from ..anim import clamp
from ..theme import G, W, icon_font, theme, ui_font
from ..widgets import (Card, Hoverable, IconButton, Label, PillButton, ScrollArea, Segmented, Slider, Sparkline,
                       Themed, Tile, fmt_bytes, hbox, painter, vbox)
from .base import Page
from .mihome import HOLD_MS, HideBadge
from ...services.display_hdr import hdr_state as _hdr_state, set_hdr as _set_hdr

Qt = QtCore.Qt
MODES = [("rule", "规则"), ("global", "全局"), ("direct", "直连")]
GLYPH_BY_KIND = {"light": G.SUN, "plug": G.BOLT, "ac": G.CLOUD, "fan": G.SPEED, "sensor": G.PULSE}


class MiTile(Tile):
    """米家设备磁贴：单击开关，滚轮调亮度 / 温度，长按出现红色删除点。"""
    adjust = QtCore.Signal(int)

    def __init__(self, glyph: str, title: str, page, ip: str, idx: int):
        super().__init__(glyph, title)
        self.page, self.ip, self.idx = page, ip, idx
        self.badge = HideBadge(self)
        self.badge.clicked.connect(lambda: page.hide_device(ip))
        self._hold = QtCore.QTimer(self, singleShot=True, interval=HOLD_MS)
        self._hold.timeout.connect(page.enter_edit)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.badge.move(self.width() - self.badge.width() - 2, 2)

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self._hold.start()
        super().mousePressEvent(e)

    def mouseReleaseEvent(self, e):
        self._hold.stop()
        super().mouseReleaseEvent(e)

    def wheelEvent(self, e):
        dy = e.angleDelta().y()
        if dy:
            self.adjust.emit(1 if dy > 0 else -1)
            e.accept()
            return
        super().wheelEvent(e)


def short_node(name: str) -> str:
    """"JMS-1411881@c51s2.xxx:443" -> "c51s2"（@ 后面 5 个字符）。"""
    if "@" in name:
        return name.split("@", 1)[1][:5]
    return name


def _close_on_outside_click(m: QtWidgets.QMenu):
    """灵动岛不抢焦点，Qt 的"点外面关闭菜单"不会触发；这里轮询鼠标键，点到菜单外就关闭。"""
    import ctypes
    u32 = ctypes.WinDLL("user32")
    st = {"armed": False}
    t = QtCore.QTimer(m)
    t.setInterval(25)

    def down() -> bool:
        return any(u32.GetAsyncKeyState(k) & 0x8000 for k in (0x01, 0x02, 0x04))

    def tick():
        if not m.isVisible():
            t.stop()
            return
        if not st["armed"]:
            st["armed"] = not down()          # 先等打开菜单的那次按键松开
            return
        if down():
            pos = QtGui.QCursor.pos()
            menus = [w for w in QtWidgets.QApplication.topLevelWidgets()
                     if isinstance(w, QtWidgets.QMenu) and w.isVisible()]
            if not any(w.geometry().contains(pos) for w in menus):
                m.close()
                t.stop()
    t.timeout.connect(tick)
    m.aboutToShow.connect(lambda: (st.update(armed=False), t.start()))
    m.aboutToHide.connect(t.stop)


def styled_menu(parent=None) -> QtWidgets.QMenu:
    m = QtWidgets.QMenu(parent)
    _close_on_outside_click(m)
    m.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
    m.setWindowFlag(Qt.WindowType.FramelessWindowHint)
    m.setWindowFlag(Qt.WindowType.NoDropShadowWindowHint)
    bg, fg, sel = theme.menu_qss()
    m.setStyleSheet(
        f"QMenu{{background:{bg};border-radius:14px;padding:6px;color:{fg};font-family:'HarmonyOS Sans','Microsoft YaHei UI';font-size:13px}}"
        f"QMenu::item{{padding:6px 22px 6px 14px;border-radius:9px}}"
        f"QMenu::item:selected{{background:{sel}}}"
        f"QMenu::item:disabled{{color:gray}}"
        "QMenu::separator{height:6px;background:transparent}"
        "QMenu::indicator{width:0}")
    return m


class AppVolumeMixer(ScrollArea):
    height_changed = QtCore.Signal()

    def __init__(self, audio):
        super().__init__()
        self.audio = audio
        self.rows = {}
        self.listing = vbox(spacing=4, margins=(6, 3, 6, 3))
        self.listing.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.inner.setLayout(self.listing)
        self.status = Label("暂无应用音频会话", 12, level=2)
        self.listing.addWidget(self.status)
        self.setFixedHeight(36)
        self.timer = QtCore.QTimer(self, interval=1000, timeout=self.refresh)

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()
        self.timer.start()

    def hideEvent(self, event):
        self.timer.stop()
        self.audio.close_mixer()
        super().hideEvent(event)

    def refresh(self):
        groups = self.audio.app_volumes()
        self.status.setText("播放设备暂不可用" if groups is None else "暂无应用音频会话")
        groups = groups or {}
        self.status.setVisible(not groups)
        for key in self.rows.keys() - groups.keys():
            row, _, _ = self.rows.pop(key)
            self.listing.removeWidget(row)
            row.hide()
            row.deleteLater()
        for index, (key, (name, level, muted)) in enumerate(
                sorted(groups.items(), key=lambda item: (item[1][0].casefold(), item[0]))):
            if key not in self.rows:
                row = QtWidgets.QWidget()
                label = Label(name, 12, W.Medium)
                label.setFixedWidth(88)
                slider = Slider(G.VOLUME, height=28)
                slider.moved.connect(lambda value, k=key: self.audio.set_app_volume(k, value))
                slider.icon_clicked.connect(lambda k=key, s=slider: self._mute(k, s))
                row.setLayout(hbox(label, (slider, 1), spacing=5))
                self.rows[key] = row, label, slider
            row, label, slider = self.rows[key]
            if self.listing.indexOf(row) != index:
                self.listing.insertWidget(index, row)
            label.setText(name)
            label.setToolTip(name)
            slider.setAccessibleName(f"{name} 音量")
            slider.glyph = G.MUTE if muted else G.VOLUME
            slider.label = "静音" if muted else ""
            if not slider.dragging:
                slider.set_value(level, animate=False)
        # 最多展开四行，更多应用在列表内滚动。
        count = max(1, len(groups))
        self.inner.setMinimumHeight(6 + count * 28 + (count - 1) * 4)
        height = 6 + min(count, 4) * 32 - 4
        if height != self.height():
            self.setFixedHeight(height)
            self.height_changed.emit()

    def _mute(self, key, slider):
        self.audio.set_app_volume(key, muted=slider.glyph != G.MUTE)
        self.refresh()


class ControlsPage(Page):
    key, glyph, title, height = "ctl", G.SLIDERS, "控制", 180

    def __init__(self, ctx):
        super().__init__(ctx)
        self.vol = Slider(G.VOLUME)
        self.mixer_button = IconButton("\uE70D", 32, 13, "展开应用音量", filled=True)
        self.mixer_button.setAccessibleName("展开应用音量")
        self.mixer = AppVolumeMixer(ctx.audio)
        self.mixer.hide()
        self.mixer_button.clicked.connect(self._toggle_mixer)
        self.mixer.height_changed.connect(self._update_height)
        self.bri = Slider(G.SUN)
        self.screen_button = IconButton("\uE70D", 32, 13, "展开分屏亮度", filled=True)
        self.screen_button.setAccessibleName("展开分屏亮度")
        self.screen_button.hide()
        self.screen_panel = ScrollArea()
        self.screen_panel.hide()
        self.screen_layout = vbox(spacing=4, margins=(6, 3, 6, 3))
        self.screen_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.screen_panel.inner.setLayout(self.screen_layout)
        self.screen_rows = {}
        self.screen_button.clicked.connect(lambda: self._set_disclosure(
            self.screen_button, self.screen_panel, "分屏亮度", self.screen_panel.isHidden()))
        self.vol.moved.connect(self._set_vol)
        self.vol.icon_clicked.connect(lambda: ctx.audio.toggle_mute())
        self.bri.moved.connect(lambda v: ctx.brightness.set(None, round(v * 100)))
        self.wifi = Tile(G.WIFI, "WLAN")
        self.bt = Tile(G.BT, "蓝牙")
        self.proxy = Tile(G.GLOBE, "系统代理")
        self.tun = Tile(G.BOLT, "TUN 模式")
        self.hdr = Tile("\uE7F4", "HDR")
        self._radio = {}
        self._clash = {}
        self.wifi.clicked.connect(lambda: self._toggle("wifi"))
        self.bt.clicked.connect(lambda: self._toggle("bt"))
        self.proxy.clicked.connect(lambda: ctx.clash.set_sysproxy(not self._clash.get("sysproxy")))
        self.tun.clicked.connect(lambda: ctx.clash.set_tun(not self._clash.get("tun")))
        self.hdr.clicked.connect(self._toggle_hdr)
        self._grid = QtWidgets.QGridLayout()
        self._grid.setSpacing(8)
        for i, t in enumerate((self.wifi, self.bt, self.proxy, self.tun, self.hdr)):
            self._grid.addWidget(t, i // 2, i % 2)

        # 米家设备磁贴：按服务里的设备列表（已过滤被隐藏的）生成，顺序与米家页一致
        self.mi_tiles: list[MiTile] = []
        self._rebuild_mi()

        # Clash 卡片
        self.card = Card(radius=18)
        self.mode = Segmented([n for _, n in MODES])
        self.mode.setFixedWidth(168)
        self.mode.changed.connect(lambda i: ctx.clash.set_mode(MODES[i][0]))
        self.node = PillButton("节点", G.GLOBE, height=28)   # 超长时尾部省略成 ⋯
        self.node.clicked.connect(self._node_menu)
        self.node.setMaximumWidth(190)
        self.speed = Label("", 11.5, level=2, num=True)
        self.clash_state = Label("Clash Verge", 13, W.DemiBold)
        openv = IconButton(G.OPEN, 28, 12, "打开 Clash Verge")
        openv.clicked.connect(lambda: ctx.clash.open_app())
        self.card.setLayout(vbox(hbox(self.clash_state, None, self.speed, openv, spacing=6),
                                 hbox(self.mode, None, self.node, spacing=8), spacing=6, margins=(14, 10, 10, 10)))
        # 系统信息卡片：CPU / 内存 / GPU（温度、风扇、显存）
        self.sys_card = Card(radius=18)
        self.sys_head = Label("系统", 13, W.DemiBold)
        self.sys_cpu = Label("", 11.5, level=2, num=True)
        self.sys_mem = Label("—", 11.5, level=2, num=True)
        self.sys_gpu = Label("—", 11.5, level=2, num=True)
        self.sys_vram = Label("—", 11.5, level=2, num=True)
        self.sys_fans = Label("", 11, level=3)
        self.sys_fans.hide()
        # 标题单独一行；内存配 CPU、显存配 GPU，同类的放一起
        self.sys_card.setLayout(vbox(
            hbox(self.sys_head, None, spacing=6),
            hbox(self.sys_mem, None, self.sys_cpu, spacing=8),
            hbox(self.sys_vram, None, self.sys_gpu, spacing=8),
            self.sys_fans,
            spacing=5, margins=(14, 10, 14, 10)))
        volume_row = hbox((self.vol, 1), self.mixer_button, spacing=4)
        brightness_row = hbox((self.bri, 1), self.screen_button, spacing=4)
        left = vbox(volume_row, self.mixer, brightness_row, self.screen_panel, self.card, self.sys_card, None, spacing=8)
        for w in (self.card, self.proxy, self.tun):
            w.hide()
        gw = QtWidgets.QWidget()
        gw.setLayout(self._grid)
        gw.setFixedWidth(270)
        self.setLayout(hbox((left, 1), vbox(None, gw, None), spacing=10))

    # --- 米家磁贴 ---
    def _rebuild_mi(self):
        for t in self.mi_tiles:
            self._grid.removeWidget(t)
            t.setParent(None)
            t.deleteLater()
        self.mi_tiles = []
        svc = self.ctx.mihome
        for i in svc.visible("tile")[:6]:
            dev = svc.devices[i]
            tile = MiTile(GLYPH_BY_KIND.get(dev.kind, G.BOLT), dev.name, self, dev.ip, i)
            tile.clicked.connect(lambda _=False, i=i: self.ctx.mihome.toggle(i))
            tile.adjust.connect(lambda d, i=i: self._mi_wheel(i, d))
            self._grid.addWidget(tile, 3 + i // 2, i % 2)
            self.mi_tiles.append(tile)
        self._update_height()
        if self.ctx.mihome.state:
            self.set_mihome({"devices": self.ctx.mihome.state})

    def enter_edit(self):
        for t in self.mi_tiles:
            t.badge.show()

    def exit_edit(self):
        for t in self.mi_tiles:
            t.badge.hide()

    def hide_device(self, ip: str):
        self.exit_edit()
        self.ctx.mihome.hide(ip, "tile")

    def _toggle_hdr(self):
        state = _hdr_state()
        if not any(v["supported"] for v in state.values()):
            import os
            os.startfile("ms-settings:display")  # noqa: S606
            if self.island:
                self.island.collapse()
            return
        want = not any(v["enabled"] for v in state.values())
        _set_hdr(want)
        QtCore.QTimer.singleShot(900, self._sync_hdr)     # 系统切换有延迟，稍后再读一次

    def _sync_hdr(self):
        state = _hdr_state()
        sup = any(v["supported"] for v in state.values())
        on = any(v["enabled"] for v in state.values())
        self.hdr.set_state(on, "已开启" if on else ("已关闭" if sup else "不支持"), sup)
        self.hdr.setVisible(True)

    def set_sys(self, d: dict):
        cpu, mem_pct = d.get("cpu"), d.get("mem_pct")
        self.sys_cpu.setText(f"CPU {cpu}%" if cpu is not None else "")
        if d.get("mem_used") is not None:
            self.sys_mem.setText(f"内存 {d['mem_used']:.1f} / {d['mem_total']:.0f} GB")
        g = d.get("gpu") or {}
        if g:
            bits = [f"{g['temp']}°C"] if g.get("temp") is not None else []
            if g.get("fan") is not None:
                bits.append(f"风扇 {g['fan']}%")
            self.sys_gpu.setText("GPU " + " · ".join(bits))
            if g.get("vram_total"):
                self.sys_vram.setText(f"显存 {g['vram_used'] / 1024:.1f} / {g['vram_total'] / 1024:.0f} GB"
                                      + (f" · 占用 {g['util']}%" if g.get("util") is not None else ""))
        else:
            self.sys_gpu.setText("GPU 不可用")
        fans = d.get("fans") or []
        if fans:
            self.sys_fans.setText(" · ".join(f"{f['name']} {f['rpm']}RPM" for f in fans[:3]))
            self.sys_fans.show()
        else:
            self.sys_fans.hide()
        if self.active:                 # 面板没打开时不必每 2 秒查一次显示配置
            self._sync_hdr()

    def _toggle(self, kind: str):
        """可用就切换开关；检测不到（台式机没蓝牙 / 驱动不支持）时打开对应的系统设置页。"""
        import os
        if not self._radio.get(f"{kind}_available", False):
            os.startfile("ms-settings:" + ("bluetooth" if kind == "bt" else "network-wifi"))  # noqa: S606
            if self.island:
                self.island.collapse()
            return
        if kind == "bt":
            self.ctx.radio.set_bluetooth(not self._radio.get("bt_on"))
        else:
            self.ctx.radio.set_wifi(not self._radio.get("wifi_on"))

    def _set_vol(self, v: float):
        a = self.ctx.audio
        a.set_volume(v)
        if v > 0.001 and a.muted():
            a.set_muted(False)          # 调大音量时顺便取消静音（否则看起来"没反应"）

    def _toggle_mixer(self):
        self._set_disclosure(self.mixer_button, self.mixer, "应用音量", self.mixer.isHidden())

    def _set_disclosure(self, button, panel, title, opening):
        panel.setVisible(opening)
        button.set_glyph("\uE70E" if opening else "\uE70D")
        label = ("收起" if opening else "展开") + title
        button.setToolTip(label)
        button.setAccessibleName(label)
        self._update_height()

    def _update_height(self):
        tiles_height = 60 * ((len(self.mi_tiles) + 1) // 2)
        mixer_height = 0 if self.mixer.isHidden() else self.mixer.height() + 8
        screens_height = 0 if self.screen_panel.isHidden() else self.screen_panel.height() + 8
        self.set_height(286 + max(tiles_height, mixer_height + screens_height))

    # --- 数据 ---
    def set_volume(self, v: float, muted: bool):
        self.vol.glyph = G.MUTE if muted else (G.VOLUME_LOW if v < 0.34 else G.VOLUME)
        self.vol.label = "静音" if muted else ""
        self.vol.set_value(v)

    def set_brightness(self, mons: list):
        vals = [m.get("brightness") for m in mons if m.get("brightness") is not None]
        self.bri.label = "" if vals else "不支持"
        self.bri.set_value(sum(vals) / len(vals) / 100 if vals else 0)
        multiple = len(mons) > 1
        self.screen_button.setVisible(multiple)
        if not multiple and not self.screen_panel.isHidden():
            self._set_disclosure(self.screen_button, self.screen_panel, "分屏亮度", False)
        screens = mons if multiple else []
        keys = {m["id"] for m in screens}
        for key in self.screen_rows.keys() - keys:
            row, _, _ = self.screen_rows.pop(key)
            self.screen_layout.removeWidget(row)
            row.hide()
            row.deleteLater()
        for index, m in enumerate(screens):
            key = m["id"]
            name = f"显示器 {m.get('num', index + 1)}"
            if key not in self.screen_rows:
                row = QtWidgets.QWidget()
                label = Label(name, 12, W.Medium)
                label.setFixedWidth(88)
                slider = Slider(G.SUN, height=28)
                slider.moved.connect(lambda v, mid=key: self.ctx.brightness.set(mid, round(v * 100)))
                row.setLayout(hbox(label, (slider, 1), spacing=5))
                self.screen_rows[key] = row, label, slider
            row, label, slider = self.screen_rows[key]
            if self.screen_layout.indexOf(row) != index:
                self.screen_layout.insertWidget(index, row)
            label.setText(name)
            label.setToolTip(m.get("name") or name)
            slider.setAccessibleName(f"{name} 亮度")
            level = m.get("brightness")
            slider.setEnabled(level is not None)
            slider.label = "" if level is not None else "不支持"
            slider.set_value((level or 0) / 100, animate=False)
        if screens:
            self.screen_panel.inner.setMinimumHeight(2 + len(screens) * 32)
            self.screen_panel.setFixedHeight(2 + min(3, len(screens)) * 32)
            self._update_height()

    def set_radio(self, d: dict):
        self._radio = d
        self.wifi.set_state(bool(d.get("wifi_on")),
                            (d.get("wifi_ssid") or ("已开启" if d.get("wifi_on") else "已关闭"))
                            + (f" · {d['wifi_signal']}%" if d.get("wifi_signal") and d.get("wifi_ssid") else ""),
                            d.get("wifi_available", True))
        bt_ok = d.get("bt_available", True)
        self.bt.set_state(bool(d.get("bt_on")),
                          ("已开启" if d.get("bt_on") else "已关闭") if bt_ok else "未检测到 · 点击打开设置", bt_ok)

    def set_clash(self, d: dict):
        self._clash = d
        ok = d.get("ok")
        # 只有检测到 Clash Verge 在运行时才显示代理相关的卡片和磁贴（没装的用户看不到无用的面板）
        for w in (self.card, self.proxy, self.tun):
            w.setVisible(bool(ok))
        self.proxy.set_state(bool(d.get("sysproxy")), "127.0.0.1" if d.get("sysproxy") else "已关闭")
        self.tun.set_state(bool(d.get("tun")), "已开启" if d.get("tun") else "已关闭", bool(ok))
        if ok:
            self.clash_state.setText("Clash Verge")
            self.speed.setText(f"↑ {fmt_bytes(d.get('up', 0), True)}   ↓ {fmt_bytes(d.get('down', 0), True)}")
            keys = [k for k, _ in MODES]
            if d.get("mode") in keys:
                self.mode.set_index(keys.index(d["mode"]))
            delay = d.get("delay")
            node = short_node(d.get("node") or "—")
            self.node.set_text(f"{node}" + (f"  {delay}ms" if delay else ""))
            self.node.setToolTip(d.get("node") or node)     # 省略号截断后，悬停看完整节点名
        else:
            self.clash_state.setText("Clash 未运行")
            self.speed.setText(d.get("error") or "")
            self.node.set_text("—")

    # --- 米家 ---
    def set_mihome(self, d: dict):
        rows = d.get("devices") or []
        for i, t in enumerate(self.mi_tiles):
            st = rows[i] if i < len(rows) else {}
            if not st.get("online"):
                t.set_state(False, st.get("error") or "离线", False)
                continue
            kind, on = st.get("kind"), bool(st.get("on"))
            if kind == "sensor":
                t.set_state(False, st.get("extra") or "在线")
            elif kind == "ac":
                sub = f"开 · {st['temp']}°C" if on and st.get("temp") else ("开" if on else "关")
                t.set_state(on, sub)
            elif st.get("level") is not None:
                t.set_state(on, f"{'开' if on else '关'} · {st['level']}%")
            else:
                t.set_state(on, "开" if on else "关")

    def _mi_wheel(self, i: int, delta: int):
        st = self.ctx.mihome.state
        if not (0 <= i < len(st)):
            return
        s = st[i]
        if s.get("kind") == "ac" and s.get("temp") is not None:
            self.ctx.mihome.set_temp(i, s["temp"] + delta)
        elif s.get("level") is not None:
            self.ctx.mihome.set_level(i, s["level"] + delta * 5)

    def _node_menu(self):
        d = self._clash
        nodes = d.get("nodes") or []
        if not nodes:
            return
        m = styled_menu(self)
        group = d.get("group")
        for n in nodes[:60]:
            a = m.addAction(("✓  " if n == d.get("node") else "    ") + short_node(n) + ("" if "@" not in n else f"    {n.split('@')[0]}"))
            a.triggered.connect(lambda _=False, n=n: self.ctx.clash.select(group, n))
        m.addSeparator()
        t = m.addAction("    测试当前节点延迟")
        t.triggered.connect(lambda: self.ctx.clash.test_delay(d.get("node"), lambda ms: self.node.set_text(
            f"{short_node(d.get('node') or '')}  {ms}ms" if ms else f"{short_node(d.get('node') or '')}  超时")))
        if self.island:
            self.island.locks.add("menu")
            m.aboutToHide.connect(lambda: self.island.locks.discard("menu"))
        m.popup(QtGui.QCursor.pos())

    def on_show(self):
        super().on_show()
        self.ctx.brightness.refresh()
        self.ctx.radio.refresh()


# ======================================================================== 窗口切换
class WinCard(Hoverable):
    closed = QtCore.Signal()

    def __init__(self, info: dict, parent=None):
        super().__init__(parent)
        self.info = info
        img = info.get("icon")
        self.pm = QtGui.QPixmap.fromImage(img) if isinstance(img, QtGui.QImage) and not img.isNull() else None
        self.setFixedHeight(54)
        self.setToolTip(f"{info.get('title')}\n{info.get('exe')}")

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.MiddleButton or (
                e.button() == Qt.MouseButton.LeftButton and self._close_rect().contains(e.position())):
            self.closed.emit()
            return
        super().mouseReleaseEvent(e)

    def _close_rect(self):
        return QtCore.QRectF(self.width() - 26, 6, 20, 20)

    def paintEvent(self, e):
        p = painter(self)
        r = QtCore.QRectF(self.rect()).adjusted(1, 1, -1, -1)
        s = self.press_scale()
        p.translate(r.center())
        p.scale(s, s)
        p.translate(-r.center())
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.card(1.0 + 0.7 * self._hover.x) if not self.info.get("active") else theme.active_pill())
        p.drawRoundedRect(r, 14, 14)
        ir = QtCore.QRectF(r.x() + 10, r.center().y() - 14, 28, 28)
        if self.pm is not None:
            p.drawPixmap(ir.toRect(), self.pm)
        else:
            p.setFont(icon_font(18))
            p.setPen(theme.text(0.8))
            p.drawText(ir, Qt.AlignmentFlag.AlignCenter, G.APPS)
        tx = ir.right() + 9
        tw = r.right() - tx - (26 if self._hover.x > 0.3 else 8)
        p.setFont(ui_font(12.5, W.Medium))
        p.setPen(theme.text())
        fm = QtGui.QFontMetrics(p.font())
        p.drawText(QtCore.QRectF(tx, r.y() + 8, tw, 20), Qt.AlignmentFlag.AlignVCenter,
                   fm.elidedText(self.info.get("title", ""), Qt.TextElideMode.ElideRight, int(tw)))
        p.setFont(ui_font(10.5))
        p.setPen(theme.text3())
        p.drawText(QtCore.QRectF(tx, r.y() + 27, tw, 18), Qt.AlignmentFlag.AlignVCenter,
                   (self.info.get("exe") or "").removesuffix(".exe"))
        if self._hover.x > 0.05:
            cr = self._close_rect()
            c = theme.text(0.55 * self._hover.x)
            p.setFont(icon_font(10))
            p.setPen(c)
            p.drawText(cr, Qt.AlignmentFlag.AlignCenter, G.CLOSE)


class TasksPage(Page):
    key, glyph, title, height = "tasks", G.WINDOWS, "窗口", 300

    def __init__(self, ctx):
        super().__init__(ctx)
        self.sc = ScrollArea()
        self.grid = QtWidgets.QGridLayout(self.sc.inner)
        self.grid.setContentsMargins(0, 0, 4, 0)
        self.grid.setSpacing(8)
        self.count = Label("", 12, level=3)
        self.setLayout(vbox(hbox(Label("点击切换 · 中键或 × 关闭", 12, level=2), None, self.count), (self.sc, 1), spacing=8))
        self.timer = QtCore.QTimer(self, interval=2000, timeout=self.refresh)
        self._sig = None

    def refresh(self):
        wins = self.ctx.windows.list_windows()
        sig = tuple((w["hwnd"], w["title"], w.get("active")) for w in wins)
        if sig == self._sig:
            return
        self._sig = sig
        while self.grid.count():
            it = self.grid.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        cols = 3
        for i, w in enumerate(wins):
            c = WinCard(w)
            c.clicked.connect(lambda h=w["hwnd"]: self._activate(h))
            c.closed.connect(lambda h=w["hwnd"]: self._close(h))
            self.grid.addWidget(c, i // cols, i % cols)
        for k in range(cols):
            self.grid.setColumnStretch(k, 1)
        self.grid.setRowStretch(len(wins) // cols + 1, 1)
        self.count.setText(f"{len(wins)} 个窗口")
        rows = (len(wins) + cols - 1) // cols
        self.set_height(int(clamp(30 + rows * 62, 120, 330)))

    def _activate(self, hwnd):
        if self.island:
            self.island.collapse()
        QtCore.QTimer.singleShot(60, lambda: self.ctx.windows.activate(hwnd))

    def _close(self, hwnd):
        self.ctx.windows.close(hwnd)
        QtCore.QTimer.singleShot(400, self.refresh)

    def on_show(self):
        super().on_show()
        self._sig = None
        self.refresh()
        self.timer.start()

    def on_hide(self):
        super().on_hide()
        self.timer.stop()


# ======================================================================== 性能
class Meter(Card):
    def __init__(self, title: str, color: str, parent=None):
        super().__init__(parent, 18)
        self.t = Label(title, 12, W.DemiBold, level=2)
        self.v = Label("--", 22, W.DemiBold, num=True)
        self.v.setFixedHeight(30)
        self.sub = Label("", 10.5, level=3)
        self.spark = Sparkline(color=QtGui.QColor(color), fixed_max=100)
        self.spark.setFixedHeight(40)
        self.setLayout(vbox(hbox(self.t, None, self.sub), self.v, self.spark, spacing=0, margins=(12, 8, 12, 8)))


class PerfPage(Page):
    key, glyph, title, height = "perf", G.PULSE, "性能", 296

    def __init__(self, ctx):
        super().__init__(ctx)
        self.cpu = Meter("CPU", "#4f8cff")
        self.gpu = Meter("GPU", "#bf5af2")
        self.mem = Meter("内存", "#30d158")
        self.net = Card(radius=18)
        self.net_up = Label("", 12, W.Medium, num=True)
        self.net_dn = Label("", 12, W.Medium, num=True)
        self.disk = Label("", 11, level=3, num=True)
        self.sp_up = Sparkline(color=QtGui.QColor("#ff9f0a"))
        self.sp_dn = Sparkline(color=QtGui.QColor("#64d2ff"))
        for s in (self.sp_up, self.sp_dn):
            s.setFixedHeight(28)
        self.net.setLayout(vbox(hbox(Label("网络", 12, W.DemiBold, level=2), None, self.disk),
                                hbox(self.net_up, (self.sp_up, 1), spacing=6),
                                hbox(self.net_dn, (self.sp_dn, 1), spacing=6), spacing=2, margins=(12, 8, 12, 8)))
        self.top = Label("", 11.5, level=2, wrap=True)
        self.top.setFixedHeight(84)
        topcard = Card(radius=18)
        topcard.setLayout(vbox(Label("占用最高", 12, W.DemiBold, level=2), self.top, spacing=2, margins=(12, 8, 12, 8)))
        self.setLayout(vbox(hbox(self.cpu, self.gpu, self.mem, spacing=8),
                            hbox((self.net, 3), (topcard, 2), spacing=8), spacing=8))
        self.ttimer = QtCore.QTimer(self, interval=3000, timeout=self._top)
        for l in (self.net_up, self.net_dn):
            l.setFixedWidth(84)

    def set_data(self, d: dict):
        if not self.active:
            return
        h = d.get("history") or {}
        self.cpu.v.setText(f"{d.get('cpu', 0):.0f}%")
        self.cpu.spark.set_values(h.get("cpu") or [])
        cores = d.get("cpu_per_core") or []
        self.cpu.sub.setText(f"{len(cores)} 线程" if cores else "")
        g = d.get("gpu")
        self.gpu.v.setText("--" if g is None else f"{g:.0f}%")
        self.gpu.spark.set_values([x for x in (h.get("gpu") or []) if x is not None])
        gm = d.get("gpu_mem")
        self.gpu.sub.setText(f"显存 {fmt_bytes(gm)}" if gm else "")
        self.mem.v.setText(f"{d.get('mem_pct', 0):.0f}%")
        self.mem.spark.set_values(h.get("mem") or [])
        self.mem.sub.setText(f"{fmt_bytes(d.get('mem_used', 0))} / {fmt_bytes(d.get('mem_total', 0))}")
        self.net_up.setText(f"↑ {fmt_bytes(d.get('net_up', 0), True)}")
        self.net_dn.setText(f"↓ {fmt_bytes(d.get('net_down', 0), True)}")
        self.sp_up.set_values(h.get("net_up") or [])
        self.sp_dn.set_values(h.get("net_down") or [])
        self.disk.setText(f"磁盘 读 {fmt_bytes(d.get('disk_r', 0), True)} · 写 {fmt_bytes(d.get('disk_w', 0), True)}")

    def _top(self):
        def done(rows):
            if rows:
                self.top.setText("\n".join(f"{r['name'].removesuffix('.exe')[:18]:<18}  {r['cpu']:.1f}%  {fmt_bytes(r['mem'])}"
                                           for r in rows[:4]))
        run_bg(self.ctx.perf.top_processes, 4, on_done=done)

    def on_show(self):
        super().on_show()
        st = getattr(self.ctx.perf, "state", None)
        if st:
            self.set_data(st)
        self._top()
        self.ttimer.start()

    def on_hide(self):
        super().on_hide()
        self.ttimer.stop()
