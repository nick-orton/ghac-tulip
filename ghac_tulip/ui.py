"""LVGL 9 touchscreen UI for ghac-tulip on Tulip Creative Computer (1024x600)."""

import time
import lvgl as lv
import tulip

from . import config as cfg_mod
from . import mpd_protocol as proto
from .mpd_client import MpdClient
from .snapcast_client import SnapcastClient
from .themes import THEME_ORDER, get_theme

SCREEN_W = 1024
SCREEN_H = 600
TOP_H = 80
NOW_H = 104
CONTENT_Y = TOP_H
CONTENT_H = SCREEN_H - TOP_H - NOW_H  # 416
PAGE_SIZE = 35


def _c(hex_val):
    return lv.color_hex(hex_val)


def _style_box(obj, bg=None, radius=0, pad=0, border_w=0, border_c=None):
    obj.set_style_border_width(border_w, 0)
    if border_c is not None:
        obj.set_style_border_color(_c(border_c), 0)
    obj.set_style_radius(radius, 0)
    obj.set_style_pad_all(pad, 0)
    if bg is not None:
        obj.set_style_bg_color(_c(bg), 0)
        obj.set_style_bg_opa(lv.OPA.COVER, 0)
    else:
        obj.set_style_bg_opa(lv.OPA.TRANSP, 0)


def _make_btn(parent, text, x, y, w, h, bg, fg, font, cb=None, radius=8):
    btn = lv.button(parent)
    btn.set_pos(x, y)
    btn.set_size(w, h)
    _style_box(btn, bg=bg, radius=radius, pad=0)
    btn.set_style_shadow_width(0, 0)
    lbl = lv.label(btn)
    lbl.set_text(text)
    lbl.set_style_text_color(_c(fg), 0)
    lbl.set_style_text_font(font, 0)
    lbl.center()
    if cb is not None:
        btn.add_event_cb(cb, lv.EVENT.CLICKED, None)
    return btn, lbl


def _make_label(parent, text, x, y, fg, font, w=None):
    lbl = lv.label(parent)
    lbl.set_pos(x, y)
    if w is not None:
        lbl.set_width(w)
        try:
            lbl.set_long_mode(lv.label.LONG.DOT)
        except Exception:
            pass
    lbl.set_text(text)
    lbl.set_style_text_color(_c(fg), 0)
    lbl.set_style_text_font(font, 0)
    return lbl


class GhacTulipApp:
    def __init__(self, screen):
        self.screen = screen
        self.root = screen.group
        self.cfg = cfg_mod.load_config()
        self.theme_name = self.cfg.get("theme", "Turquoise")
        self.theme = get_theme(self.theme_name)

        self.active_tab = "settings" if (not self.cfg["mpd_host"] and not self.cfg["snapcast_host"]) else "volume"
        self.queue_page = 0
        self.lib_page = 0
        self.radio_page = 0

        # Dirty flags set by client callbacks, consumed on timer tick
        self._dirty = {"connection": True, "player": True, "queue": True, "library": True, "radio": True, "clients": True}
        self._last_tick_sec = -1
        self._slider_drag_id = None
        self._slider_last_send_ms = 0
        self._kb = None
        self._active_ta = None
        self._last_poll_ms = 0
        self._closed = False

        # Clients
        self.mpd = MpdClient(on_change=self._on_mpd_change)
        self.snap = SnapcastClient(on_change=self._on_snap_change)

        # Build UI
        self._build_ui()
        self._select_tab(self.active_tab)

        # Configure clients
        self.mpd.configure(self.cfg["mpd_host"], self.cfg["mpd_port"])
        self.snap.configure(self.cfg["snapcast_host"], self.cfg["snapcast_port"])

        # Wire Tulip UIScreen lifecycle (use tulip.frame_callback, NOT lv.timer_create)
        self.screen.activate_callback = self.on_activate
        self.screen.deactivate_callback = self.on_deactivate
        self.screen.quit_callback = self.on_quit
        self.screen.handle_keyboard = True

    # ── Callbacks from network clients ───────────────────────────────────────

    def _on_mpd_change(self, kind):
        self._dirty[kind] = True
        if kind == "queue":
            self._dirty["library"] = True  # update checkmarks
        elif kind == "radio":
            self._dirty["player"] = True  # resolve station name in now playing

    def _on_snap_change(self, kind):
        self._dirty[kind] = True

    # ── UI Construction ──────────────────────────────────────────────────────

    def _build_ui(self):
        t = self.theme
        self.root.clean()
        _style_box(self.root, bg=t["background"])
        self.root.remove_flag(lv.obj.FLAG.SCROLLABLE)

        # Top bar
        self.top_bar = lv.obj(self.root)
        self.top_bar.set_pos(0, 0)
        self.top_bar.set_size(SCREEN_W, TOP_H)
        _style_box(self.top_bar, bg=t["bar_bg"])
        self.top_bar.remove_flag(lv.obj.FLAG.SCROLLABLE)

        _make_label(self.top_bar, "ghac", 14, 24, t["accent"], lv.font_montserrat_24)

        self.tab_buttons = {}
        tabs = [
            ("volume", lv.SYMBOL.VOLUME_MAX + " Volume"),
            ("queue", lv.SYMBOL.AUDIO + " Queue"),
            ("library", lv.SYMBOL.DIRECTORY + " Library"),
            ("radio", lv.SYMBOL.WIFI + " Radio"),
            ("settings", lv.SYMBOL.SETTINGS + " Settings"),
        ]
        tx = 96
        for key, label in tabs:
            btn, lbl = _make_btn(
                self.top_bar, label, tx, 11, 134, 58,
                t["surface"], t["foreground"], lv.font_montserrat_18,
                cb=lambda e, k=key: self._select_tab(k), radius=10,
            )
            self.tab_buttons[key] = (btn, lbl)
            tx += 140

        # Connection status badges (keep right ~110px clear for Tulip taskbar)
        self.lbl_mpd_dot = _make_label(self.top_bar, "MPD", 796, 14, t["secondary"], lv.font_montserrat_18)
        self.lbl_snap_dot = _make_label(self.top_bar, "SNAP", 796, 44, t["secondary"], lv.font_montserrat_18)
        self.lbl_wifi_dot = _make_label(self.top_bar, lv.SYMBOL.WIFI, 868, 26, t["secondary"], lv.font_montserrat_24)

        # Content panels
        self.panels = {}
        for key in ("volume", "queue", "library", "radio", "settings"):
            p = lv.obj(self.root)
            p.set_pos(0, CONTENT_Y)
            p.set_size(SCREEN_W, CONTENT_H)
            _style_box(p, bg=t["background"])
            p.remove_flag(lv.obj.FLAG.SCROLLABLE)
            self.panels[key] = p

        self._build_volume_panel(self.panels["volume"])
        self._build_queue_panel(self.panels["queue"])
        self._build_library_panel(self.panels["library"])
        self._build_radio_panel(self.panels["radio"])
        self._build_settings_panel(self.panels["settings"])

        # Bottom Now Playing bar
        self._build_now_playing_bar()

    def _build_volume_panel(self, panel):
        t = self.theme
        self.vol_banner = _make_label(panel, "", 16, 12, t["volume_muted"], lv.font_montserrat_18, w=990)
        self.vol_list = lv.obj(panel)
        self.vol_list.set_pos(12, 44)
        self.vol_list.set_size(SCREEN_W - 24, CONTENT_H - 52)
        _style_box(self.vol_list, bg=t["background"])
        self.vol_widgets = {}  # client_id -> dict of widgets

    def _build_queue_panel(self, panel):
        t = self.theme
        hdr = lv.obj(panel)
        hdr.set_pos(12, 6)
        hdr.set_size(SCREEN_W - 24, 42)
        _style_box(hdr, bg=t["surface"], radius=8)
        hdr.remove_flag(lv.obj.FLAG.SCROLLABLE)

        self.lbl_queue_info = _make_label(hdr, "Queue (0 tracks)", 14, 11, t["foreground"], lv.font_montserrat_18, w=420)
        _make_btn(hdr, "< Prev", 500, 5, 92, 32, t["bar_bg"], t["foreground"], lv.font_montserrat_12, cb=self._queue_prev_page, radius=6)
        _make_btn(hdr, "Next >", 600, 5, 92, 32, t["bar_bg"], t["foreground"], lv.font_montserrat_12, cb=self._queue_next_page, radius=6)
        _make_btn(hdr, lv.SYMBOL.REFRESH + " Refresh", 710, 5, 130, 32, t["bar_bg"], t["foreground"], lv.font_montserrat_12, cb=lambda e: self.mpd.refresh_queue(), radius=6)
        _make_btn(hdr, lv.SYMBOL.TRASH + " Clear", 852, 5, 132, 32, t["volume_muted"], t["on_accent"], lv.font_montserrat_12, cb=lambda e: self.mpd.clear(), radius=6)

        self.queue_list = lv.obj(panel)
        self.queue_list.set_pos(12, 54)
        self.queue_list.set_size(SCREEN_W - 24, CONTENT_H - 60)
        _style_box(self.queue_list, bg=t["background"])

    def _build_library_panel(self, panel):
        t = self.theme
        hdr = lv.obj(panel)
        hdr.set_pos(12, 6)
        hdr.set_size(SCREEN_W - 24, 42)
        _style_box(hdr, bg=t["surface"], radius=8)
        hdr.remove_flag(lv.obj.FLAG.SCROLLABLE)

        _make_btn(hdr, lv.SYMBOL.LEFT + " Up", 8, 5, 90, 32, t["bar_bg"], t["foreground"], lv.font_montserrat_18, cb=self._lib_up, radius=6)
        self.lbl_lib_path = _make_label(hdr, "/", 110, 11, t["accent"], lv.font_montserrat_18, w=680)
        _make_btn(hdr, "<", 804, 5, 48, 32, t["bar_bg"], t["foreground"], lv.font_montserrat_18, cb=self._lib_prev_page, radius=6)
        _make_btn(hdr, ">", 860, 5, 48, 32, t["bar_bg"], t["foreground"], lv.font_montserrat_18, cb=self._lib_next_page, radius=6)
        _make_btn(hdr, lv.SYMBOL.REFRESH, 916, 5, 76, 32, t["bar_bg"], t["foreground"], lv.font_montserrat_18, cb=lambda e: self.mpd.browse(self.mpd.library_path), radius=6)

        self.lib_list = lv.obj(panel)
        self.lib_list.set_pos(12, 54)
        self.lib_list.set_size(SCREEN_W - 24, CONTENT_H - 60)
        _style_box(self.lib_list, bg=t["background"])

    def _build_radio_panel(self, panel):
        t = self.theme
        hdr = lv.obj(panel)
        hdr.set_pos(12, 6)
        hdr.set_size(SCREEN_W - 24, 42)
        _style_box(hdr, bg=t["surface"], radius=8)
        hdr.remove_flag(lv.obj.FLAG.SCROLLABLE)

        self.lbl_radio_info = _make_label(hdr, "Radio (0 stations)", 14, 11, t["foreground"], lv.font_montserrat_18, w=560)
        _make_btn(hdr, "< Prev", 640, 5, 92, 32, t["bar_bg"], t["foreground"], lv.font_montserrat_12, cb=self._radio_prev_page, radius=6)
        _make_btn(hdr, "Next >", 740, 5, 92, 32, t["bar_bg"], t["foreground"], lv.font_montserrat_12, cb=self._radio_next_page, radius=6)
        _make_btn(hdr, lv.SYMBOL.REFRESH + " Refresh", 848, 5, 136, 32, t["bar_bg"], t["foreground"], lv.font_montserrat_12, cb=lambda e: self.mpd.refresh_radio_stations(), radius=6)

        self.radio_list = lv.obj(panel)
        self.radio_list.set_pos(12, 54)
        self.radio_list.set_size(SCREEN_W - 24, CONTENT_H - 60)
        _style_box(self.radio_list, bg=t["background"])

    def _make_textarea(self, parent, x, y, w, text, placeholder="", password=False):
        t = self.theme
        ta = lv.textarea(parent)
        ta.set_pos(x, y)
        ta.set_size(w, 40)
        ta.set_one_line(True)
        ta.set_text(str(text))
        if placeholder:
            ta.set_placeholder_text(placeholder)
        if password:
            ta.set_password_mode(True)
        _style_box(ta, bg=t["background"], radius=6, pad=6, border_w=1, border_c=t["progress_empty"])
        ta.set_style_text_color(_c(t["foreground"]), 0)
        ta.set_style_text_font(lv.font_montserrat_18, 0)
        ta.add_event_cb(self._on_ta_focus, lv.EVENT.FOCUSED, None)
        ta.add_event_cb(self._on_ta_focus, lv.EVENT.CLICKED, None)
        return ta

    def _build_settings_panel(self, panel):
        t = self.theme

        # Left card: MPD & SnapCast servers
        left = lv.obj(panel)
        left.set_pos(14, 12)
        left.set_size(490, CONTENT_H - 24)
        _style_box(left, bg=t["surface"], radius=10, pad=0)
        left.remove_flag(lv.obj.FLAG.SCROLLABLE)

        _make_label(left, "Server Configuration", 16, 12, t["accent"], lv.font_montserrat_24)

        _make_label(left, "MPD Host", 16, 52, t["secondary"], lv.font_montserrat_12)
        self.ta_mpd_host = self._make_textarea(left, 16, 70, 320, self.cfg["mpd_host"], "e.g. 192.168.1.10")
        _make_label(left, "Port", 348, 52, t["secondary"], lv.font_montserrat_12)
        self.ta_mpd_port = self._make_textarea(left, 348, 70, 124, self.cfg["mpd_port"], "6600")

        _make_label(left, "SnapCast Host", 16, 122, t["secondary"], lv.font_montserrat_12)
        self.ta_snap_host = self._make_textarea(left, 16, 140, 320, self.cfg["snapcast_host"], "e.g. 192.168.1.10")
        _make_label(left, "Port", 348, 122, t["secondary"], lv.font_montserrat_12)
        self.ta_snap_port = self._make_textarea(left, 348, 140, 124, self.cfg["snapcast_port"], "1705")

        _make_btn(
            left, "Save & Reconnect", 16, 196, 220, 44,
            t["accent"], t["on_accent"], lv.font_montserrat_18,
            cb=self._on_save_settings, radius=8,
        )
        _make_btn(
            left, "Hide Keyboard", 252, 196, 180, 44,
            t["bar_bg"], t["foreground"], lv.font_montserrat_18,
            cb=lambda e: self._hide_keyboard(), radius=8,
        )

        self.lbl_set_wifi = _make_label(left, "Wi-Fi: --", 16, 260, t["foreground"], lv.font_montserrat_18, w=456)
        self.lbl_set_mpd = _make_label(left, "MPD: --", 16, 296, t["secondary"], lv.font_montserrat_18, w=456)
        self.lbl_set_snap = _make_label(left, "SnapCast: --", 16, 332, t["secondary"], lv.font_montserrat_18, w=456)

        # Right card: Wi-Fi & Themes
        right = lv.obj(panel)
        right.set_pos(520, 12)
        right.set_size(490, CONTENT_H - 24)
        _style_box(right, bg=t["surface"], radius=10, pad=0)
        right.remove_flag(lv.obj.FLAG.SCROLLABLE)

        _make_label(right, "Wi-Fi", 16, 12, t["accent"], lv.font_montserrat_24)
        _make_label(right, "SSID", 16, 50, t["secondary"], lv.font_montserrat_12)
        self.ta_wifi_ssid = self._make_textarea(right, 16, 68, 215, self.cfg["wifi_ssid"], "Network name")
        _make_label(right, "Password", 242, 50, t["secondary"], lv.font_montserrat_12)
        self.ta_wifi_pass = self._make_textarea(right, 242, 68, 232, self.cfg["wifi_password"], "Password", password=True)
        _make_btn(
            right, lv.SYMBOL.WIFI + " Connect Wi-Fi", 16, 120, 210, 40,
            t["bar_bg"], t["foreground"], lv.font_montserrat_18,
            cb=self._on_connect_wifi, radius=8,
        )

        _make_label(right, "Theme", 16, 178, t["accent"], lv.font_montserrat_24)
        bx, by = 16, 218
        for idx, name in enumerate(THEME_ORDER):
            pal = get_theme(name)
            is_cur = (name == self.theme_name)
            btn_bg = pal["accent"] if is_cur else pal["bar_bg"]
            btn_fg = pal["on_accent"] if is_cur else pal["foreground"]
            _make_btn(
                right, name, bx, by, 146, 42,
                btn_bg, btn_fg, lv.font_montserrat_18,
                cb=lambda e, n=name: self._on_select_theme(n), radius=8,
            )
            bx += 156
            if (idx + 1) % 3 == 0:
                bx = 16
                by += 52

    def _build_now_playing_bar(self):
        t = self.theme
        bar = lv.obj(self.root)
        bar.set_pos(0, SCREEN_H - NOW_H)
        bar.set_size(SCREEN_W, NOW_H)
        _style_box(bar, bg=t["bar_bg"])
        bar.remove_flag(lv.obj.FLAG.SCROLLABLE)

        self.lbl_np_title = _make_label(bar, "Nothing playing", 18, 8, t["foreground"], lv.font_montserrat_24, w=620)
        self.lbl_np_sub = _make_label(bar, "", 18, 38, t["secondary"], lv.font_montserrat_18, w=620)

        # Transport controls
        self.btn_shuffle, self.lbl_shuffle = _make_btn(
            bar, lv.SYMBOL.SHUFFLE, 658, 10, 66, 48,
            t["surface"], t["secondary"], lv.font_montserrat_24,
            cb=lambda e: self.mpd.toggle_random(), radius=10,
        )
        _make_btn(
            bar, "<<", 734, 10, 68, 48,
            t["surface"], t["foreground"], lv.font_montserrat_24,
            cb=lambda e: self.mpd.previous_track(), radius=10,
        )
        self.btn_play, self.lbl_play = _make_btn(
            bar, lv.SYMBOL.PLAY, 812, 10, 114, 48,
            t["accent"], t["on_accent"], lv.font_montserrat_24,
            cb=lambda e: self.mpd.toggle_play_pause(), radius=10,
        )
        _make_btn(
            bar, ">>", 936, 10, 70, 48,
            t["surface"], t["foreground"], lv.font_montserrat_24,
            cb=lambda e: self.mpd.next_track(), radius=10,
        )

        # Progress bar row
        self.lbl_elapsed = _make_label(bar, "0:00", 18, 72, t["secondary"], lv.font_montserrat_18, w=72)
        self.progress_bar = lv.bar(bar)
        self.progress_bar.set_pos(96, 76)
        self.progress_bar.set_size(832, 14)
        self.progress_bar.set_range(0, 1000)
        self.progress_bar.set_value(0, lv.ANIM.OFF)
        self.progress_bar.set_style_bg_color(_c(t["progress_empty"]), lv.PART.MAIN)
        self.progress_bar.set_style_bg_opa(lv.OPA.COVER, lv.PART.MAIN)
        self.progress_bar.set_style_bg_color(_c(t["accent"]), lv.PART.INDICATOR)
        self.progress_bar.set_style_bg_opa(lv.OPA.COVER, lv.PART.INDICATOR)
        self.progress_bar.set_style_radius(7, lv.PART.MAIN)
        self.progress_bar.set_style_radius(7, lv.PART.INDICATOR)
        self.lbl_total = _make_label(bar, "0:00", 940, 72, t["secondary"], lv.font_montserrat_18, w=72)

    # ── On-screen touch keyboard for Settings ────────────────────────────────

    def _on_ta_focus(self, e):
        ta = e.get_target_obj()
        self._active_ta = ta
        if self._kb is None:
            self._kb = lv.keyboard(self.root)
            self._kb.set_size(SCREEN_W, 240)
            self._kb.align(lv.ALIGN.BOTTOM_MID, 0, 0)
            self._kb.add_event_cb(lambda ev: self._hide_keyboard(), lv.EVENT.READY, None)
            self._kb.add_event_cb(lambda ev: self._hide_keyboard(), lv.EVENT.CANCEL, None)
        self._kb.set_textarea(ta)
        self._kb.remove_flag(lv.obj.FLAG.HIDDEN)
        try:
            self._kb.move_foreground()
        except Exception:
            pass

    def _hide_keyboard(self):
        if self._kb is not None:
            self._kb.add_flag(lv.obj.FLAG.HIDDEN)
        self._active_ta = None

    # ── Navigation & Actions ─────────────────────────────────────────────────

    def _select_tab(self, key):
        self.active_tab = key
        self._hide_keyboard()
        t = self.theme
        for k, panel in self.panels.items():
            btn, lbl = self.tab_buttons[k]
            if k == key:
                panel.remove_flag(lv.obj.FLAG.HIDDEN)
                btn.set_style_bg_color(_c(t["accent"]), 0)
                lbl.set_style_text_color(_c(t["on_accent"]), 0)
            else:
                panel.add_flag(lv.obj.FLAG.HIDDEN)
                btn.set_style_bg_color(_c(t["surface"]), 0)
                lbl.set_style_text_color(_c(t["foreground"]), 0)

    def _on_save_settings(self, e=None):
        self._hide_keyboard()
        self.cfg["mpd_host"] = self.ta_mpd_host.get_text().strip()
        try:
            self.cfg["mpd_port"] = int(self.ta_mpd_port.get_text().strip() or "6600")
        except Exception:
            self.cfg["mpd_port"] = 6600
        self.cfg["snapcast_host"] = self.ta_snap_host.get_text().strip()
        try:
            self.cfg["snapcast_port"] = int(self.ta_snap_port.get_text().strip() or "1705")
        except Exception:
            self.cfg["snapcast_port"] = 1705
        self.cfg["wifi_ssid"] = self.ta_wifi_ssid.get_text().strip()
        self.cfg["wifi_password"] = self.ta_wifi_pass.get_text()
        self.cfg["theme"] = self.theme_name
        cfg_mod.save_config(self.cfg)
        self.mpd.configure(self.cfg["mpd_host"], self.cfg["mpd_port"])
        self.snap.configure(self.cfg["snapcast_host"], self.cfg["snapcast_port"])
        self._dirty["connection"] = True

    def _on_connect_wifi(self, e=None):
        self._hide_keyboard()
        ssid = self.ta_wifi_ssid.get_text().strip()
        pwd = self.ta_wifi_pass.get_text()
        if not ssid:
            return
        self.cfg["wifi_ssid"] = ssid
        self.cfg["wifi_password"] = pwd
        cfg_mod.save_config(self.cfg)
        self.lbl_set_wifi.set_text("Wi-Fi: connecting to %s..." % ssid)
        try:
            tulip.wifi(ssid, pwd)
        except Exception as ex:
            self.lbl_set_wifi.set_text("Wi-Fi error: %s" % ex)
        self._dirty["connection"] = True

    def _on_select_theme(self, name):
        if name == self.theme_name:
            return
        self.theme_name = name
        self.theme = get_theme(name)
        self.cfg["theme"] = name
        cfg_mod.save_config(self.cfg)
        self._kb = None
        self._build_ui()
        self._select_tab(self.active_tab)
        for k in self._dirty:
            self._dirty[k] = True

    def _queue_prev_page(self, e=None):
        if self.queue_page > 0:
            self.queue_page -= 1
            self._dirty["queue"] = True

    def _queue_next_page(self, e=None):
        if (self.queue_page + 1) * PAGE_SIZE < len(self.mpd.queue):
            self.queue_page += 1
            self._dirty["queue"] = True

    def _lib_up(self, e=None):
        self.lib_page = 0
        self.mpd.browse_up()

    def _lib_prev_page(self, e=None):
        if self.lib_page > 0:
            self.lib_page -= 1
            self._dirty["library"] = True

    def _lib_next_page(self, e=None):
        if (self.lib_page + 1) * PAGE_SIZE < len(self.mpd.library_entries):
            self.lib_page += 1
            self._dirty["library"] = True

    def _lib_add_folder(self, e=None):
        if self.mpd.library_path:
            self.mpd.add(self.mpd.library_path)

    def _radio_prev_page(self, e=None):
        if self.radio_page > 0:
            self.radio_page -= 1
            self._dirty["radio"] = True

    def _radio_next_page(self, e=None):
        if (self.radio_page + 1) * PAGE_SIZE < len(self.mpd.radio_stations):
            self.radio_page += 1
            self._dirty["radio"] = True

    # ── Periodic Poll & UI Rendering ─────────────────────────────────────────

    def on_activate(self, screen=None):
        if not self._closed:
            tulip.frame_callback(self._on_frame)

    def on_deactivate(self, screen=None):
        tulip.frame_callback()

    def _on_frame(self, x=None):
        if self._closed:
            return
        now = tulip.ticks_ms()
        if (now - self._last_poll_ms) < 50:
            return
        self._last_poll_ms = now
        self.mpd.poll()
        self.snap.poll()

        if self._dirty["connection"]:
            self._dirty["connection"] = False
            self._render_connection()
        if self._dirty["player"]:
            self._dirty["player"] = False
            self._render_player()
            self._dirty["queue"] = True  # highlight active song
            self._dirty["radio"] = True  # highlight active station
        if self._dirty["clients"]:
            self._dirty["clients"] = False
            self._render_volume()
        if self._dirty["queue"]:
            self._dirty["queue"] = False
            self._render_queue()
        if self._dirty["library"]:
            self._dirty["library"] = False
            self._render_library()
        if self._dirty["radio"]:
            self._dirty["radio"] = False
            self._render_radio()

        # Smoothly tick elapsed clock while playing
        if self.mpd.player_state["state"] == "play":
            elapsed = self.mpd.current_elapsed()
            sec = int(elapsed)
            if sec != self._last_tick_sec:
                self._last_tick_sec = sec
                self._update_progress(elapsed, self.mpd.player_state["total"])

    def _render_connection(self):
        t = self.theme
        ip = tulip.ip()
        wifi_c = t["accent"] if ip else t["volume_muted"]
        self.lbl_wifi_dot.set_style_text_color(_c(wifi_c), 0)

        def state_color(st, has_host):
            if not has_host:
                return t["secondary"]
            if st == "connected":
                return t["accent"]
            return t["volume_muted"]

        self.lbl_mpd_dot.set_style_text_color(_c(state_color(self.mpd.connection_state, self.cfg["mpd_host"])), 0)
        self.lbl_snap_dot.set_style_text_color(_c(state_color(self.snap.connection_state, self.cfg["snapcast_host"])), 0)

        self.lbl_set_wifi.set_text("Wi-Fi: %s" % (ip if ip else "Disconnected"))
        self.lbl_set_mpd.set_text("MPD: %s" % self.mpd.status_message)
        self.lbl_set_snap.set_text("SnapCast: %s" % self.snap.status_message)

        if self.snap.connection_state == "connected":
            self.vol_banner.set_text("SnapCast speakers (%d)" % len(self.snap.clients))
            self.vol_banner.set_style_text_color(_c(t["secondary"]), 0)
        else:
            self.vol_banner.set_text("SnapCast: %s" % self.snap.status_message)
            self.vol_banner.set_style_text_color(_c(t["volume_muted"]), 0)

    def _current_station_name(self, song):
        return self.mpd.station_name_for_url(song.get("file", "")) or song.get("name", "")

    def _render_player(self):
        t = self.theme
        ps = self.mpd.player_state
        song = ps["song"]
        station_name = self._current_station_name(song)
        if station_name:
            title = station_name
            if song["title"] and song["title"] != station_name:
                sub = song["title"]
            else:
                sub = song["file"]
        else:
            title = song["display_title"] or "Nothing playing"
            sub = " — ".join([x for x in (song["artist"], song["album"]) if x])
        self.lbl_np_title.set_text(title)
        self.lbl_np_sub.set_text(sub)

        if ps["state"] == "play":
            self.lbl_play.set_text(lv.SYMBOL.PAUSE)
        else:
            self.lbl_play.set_text(lv.SYMBOL.PLAY)

        if ps["random"]:
            self.btn_shuffle.set_style_bg_color(_c(t["accent"]), 0)
            self.lbl_shuffle.set_style_text_color(_c(t["on_accent"]), 0)
        else:
            self.btn_shuffle.set_style_bg_color(_c(t["surface"]), 0)
            self.lbl_shuffle.set_style_text_color(_c(t["secondary"]), 0)

        elapsed = self.mpd.current_elapsed()
        self._last_tick_sec = int(elapsed)
        self._update_progress(elapsed, ps["total"])

    def _update_progress(self, elapsed, total):
        ps = self.mpd.player_state
        song = ps["song"]
        station_name = self._current_station_name(song)
        self.lbl_elapsed.set_text(proto.format_clock(elapsed))
        if proto.is_live_stream(song, total, station_name):
            self.lbl_total.set_text("LIVE")
            self.progress_bar.set_value(1000 if ps["state"] == "play" else 0, lv.ANIM.OFF)
            return
        self.lbl_total.set_text(proto.format_clock(total))
        if total > 0:
            frac = int((elapsed / total) * 1000)
            if frac < 0:
                frac = 0
            elif frac > 1000:
                frac = 1000
        else:
            frac = 0
        self.progress_bar.set_value(frac, lv.ANIM.OFF)

    def _render_volume(self):
        t = self.theme
        self.vol_list.clean()
        self.vol_widgets = {}
        clients = self.snap.clients
        if not clients:
            _make_label(
                self.vol_list,
                "No SnapCast speakers found. Configure SnapCast host in Settings."
                if not self.cfg["snapcast_host"] else "Waiting for SnapCast speakers...",
                12, 16, t["secondary"], lv.font_montserrat_18, w=960,
            )
            return

        y = 4
        for c in clients:
            cid = c["id"]
            online = c["connected"]
            muted = c["muted"]
            vol = c["volume"]
            bar_color = t["volume_muted"] if muted else t["volume_unmuted"]
            if not online:
                bar_color = t["progress_empty"]

            row = lv.obj(self.vol_list)
            row.set_pos(0, y)
            row.set_size(SCREEN_W - 36, 76)
            _style_box(row, bg=t["surface"], radius=10)
            row.remove_flag(lv.obj.FLAG.SCROLLABLE)

            name_fg = t["foreground"] if online else t["secondary"]
            _make_label(row, c["name"], 16, 12, name_fg, lv.font_montserrat_24, w=235)
            status_txt = "Muted" if (online and muted) else ("Online" if online else "Offline")
            _make_label(row, status_txt, 16, 46, bar_color if online else t["secondary"], lv.font_montserrat_12, w=235)

            mute_txt = (lv.SYMBOL.MUTE + " Mute") if muted else (lv.SYMBOL.VOLUME_MAX + " On")
            mbtn, _ = _make_btn(
                row, mute_txt, 260, 14, 110, 48,
                bar_color, t["on_accent"] if online else t["secondary"],
                lv.font_montserrat_18,
                cb=(lambda e, i=cid: self.snap.toggle_mute(i)) if online else None,
                radius=8,
            )

            slider = lv.slider(row)
            slider.set_pos(396, 28)
            slider.set_size(470, 20)
            slider.set_range(0, 100)
            slider.set_value(vol, lv.ANIM.OFF)
            slider.set_style_bg_color(_c(t["progress_empty"]), lv.PART.MAIN)
            slider.set_style_bg_color(_c(bar_color), lv.PART.INDICATOR)
            slider.set_style_bg_color(_c(t["foreground"] if online else t["secondary"]), lv.PART.KNOB)
            slider.set_style_pad_all(8, lv.PART.KNOB)

            pct_lbl = _make_label(row, "%d%%" % vol, 892, 24, name_fg, lv.font_montserrat_24, w=84)

            if online:
                def on_val(e, i=cid, m=muted, pl=pct_lbl):
                    val = e.get_target_obj().get_value()
                    pl.set_text("%d%%" % val)
                    now = time.ticks_ms() if hasattr(time, "ticks_ms") else int(time.monotonic() * 1000)
                    if (now - self._slider_last_send_ms) > 120:
                        self._slider_last_send_ms = now
                        self.snap.set_volume(i, val, m)

                def on_rel(e, i=cid, m=muted, pl=pct_lbl):
                    val = e.get_target_obj().get_value()
                    pl.set_text("%d%%" % val)
                    self.snap.set_volume(i, val, m)

                slider.add_event_cb(on_val, lv.EVENT.VALUE_CHANGED, None)
                slider.add_event_cb(on_rel, lv.EVENT.RELEASED, None)
            else:
                slider.add_state(lv.STATE.DISABLED)
                mbtn.add_state(lv.STATE.DISABLED)

            y += 86

    def _render_queue(self):
        t = self.theme
        self.queue_list.clean()
        q = self.mpd.queue
        total = len(q)
        max_page = max(0, (total - 1) // PAGE_SIZE)
        if self.queue_page > max_page:
            self.queue_page = max_page

        if total == 0:
            self.lbl_queue_info.set_text("Queue (empty)")
            _make_label(
                self.queue_list,
                "Queue is empty. Browse Library to add tracks."
                if self.mpd.connection_state == "connected"
                else ("MPD: " + self.mpd.status_message),
                12, 16, t["secondary"], lv.font_montserrat_18, w=960,
            )
            return

        start = self.queue_page * PAGE_SIZE
        end = min(total, start + PAGE_SIZE)
        self.lbl_queue_info.set_text("Queue (%d-%d of %d)" % (start + 1, end, total))
        cur_pos = self.mpd.player_state["song_pos"]

        y = 4
        for entry in q[start:end]:
            pos = entry["pos"]
            song = entry["song"]
            is_playing = (pos == cur_pos)
            row = lv.obj(self.queue_list)
            row.set_pos(0, y)
            row.set_size(SCREEN_W - 36, 56)
            _style_box(
                row, bg=t["bar_bg"] if is_playing else t["surface"],
                radius=8, border_w=2 if is_playing else 0,
                border_c=t["accent"] if is_playing else None,
            )
            row.remove_flag(lv.obj.FLAG.SCROLLABLE)

            # Tappable play area
            play_btn = lv.button(row)
            play_btn.set_pos(4, 4)
            play_btn.set_size(790, 48)
            _style_box(play_btn, bg=None, radius=6)
            play_btn.set_style_shadow_width(0, 0)
            play_btn.add_event_cb(lambda e, p=pos: self.mpd.play(p), lv.EVENT.CLICKED, None)

            prefix = (lv.SYMBOL.PLAY + " ") if is_playing else ("%d. " % (pos + 1))
            _make_label(
                play_btn, prefix + song["display_title"], 8, 4,
                t["accent"] if is_playing else t["foreground"],
                lv.font_montserrat_18, w=770,
            )
            sub = " — ".join([x for x in (song["artist"], song["album"]) if x])
            if sub:
                _make_label(play_btn, sub, 8, 28, t["secondary"], lv.font_montserrat_12, w=770)

            if pos > 0:
                _make_btn(row, lv.SYMBOL.UP, 804, 8, 52, 40, t["bar_bg"], t["foreground"], lv.font_montserrat_18, cb=lambda e, p=pos: self.mpd.move(p, p - 1), radius=6)
            if pos < total - 1:
                _make_btn(row, lv.SYMBOL.DOWN, 862, 8, 52, 40, t["bar_bg"], t["foreground"], lv.font_montserrat_18, cb=lambda e, p=pos: self.mpd.move(p, p + 1), radius=6)
            _make_btn(row, lv.SYMBOL.TRASH, 920, 8, 56, 40, t["volume_muted"], t["on_accent"], lv.font_montserrat_18, cb=lambda e, p=pos: self.mpd.delete(p), radius=6)

            y += 62

    def _render_library(self):
        t = self.theme
        self.lib_list.clean()
        path = self.mpd.library_path
        self.lbl_lib_path.set_text("/" + path if path else "/")

        entries = self.mpd.library_entries
        total = len(entries)
        max_page = max(0, (total - 1) // PAGE_SIZE)
        if self.lib_page > max_page:
            self.lib_page = max_page

        if total == 0:
            _make_label(
                self.lib_list,
                "Folder is empty."
                if self.mpd.connection_state == "connected"
                else ("MPD: " + self.mpd.status_message),
                12, 16, t["secondary"], lv.font_montserrat_18, w=960,
            )
            return

        start = self.lib_page * PAGE_SIZE
        end = min(total, start + PAGE_SIZE)
        y = 4
        for item in entries[start:end]:
            is_dir = item["is_dir"]
            item_path = item["path"]
            in_queue = (not is_dir) and (item_path in self.mpd.queue_files)

            row = lv.obj(self.lib_list)
            row.set_pos(0, y)
            row.set_size(SCREEN_W - 36, 52)
            _style_box(row, bg=t["surface"], radius=8)
            row.remove_flag(lv.obj.FLAG.SCROLLABLE)

            main_btn = lv.button(row)
            main_btn.set_pos(4, 4)
            main_btn.set_size(878, 44)
            _style_box(main_btn, bg=None, radius=6)
            main_btn.set_style_shadow_width(0, 0)

            if is_dir:
                def on_dir(e, p=item_path):
                    self.lib_page = 0
                    self.mpd.browse(p)
                main_btn.add_event_cb(on_dir, lv.EVENT.CLICKED, None)
                _make_label(main_btn, lv.SYMBOL.DIRECTORY + "  " + item["name"], 10, 10, t["accent"], lv.font_montserrat_18, w=850)
            else:
                main_btn.add_event_cb(lambda e, p=item_path: self.mpd.add(p), lv.EVENT.CLICKED, None)
                song = item["song"]
                icon = (lv.SYMBOL.OK + "  ") if in_queue else (lv.SYMBOL.AUDIO + "  ")
                title = song["display_title"] if song else item["name"]
                if song and song["artist"]:
                    title = title + "  —  " + song["artist"]
                _make_label(
                    main_btn, icon + title, 10, 10,
                    t["accent"] if in_queue else t["foreground"],
                    lv.font_montserrat_18, w=850,
                )

            _make_btn(
                row, lv.SYMBOL.PLUS, 892, 6, 84, 40,
                t["accent"] if not in_queue else t["bar_bg"],
                t["on_accent"] if not in_queue else t["accent"],
                lv.font_montserrat_18,
                cb=lambda e, p=item_path: self.mpd.add(p),
                radius=6,
            )

            y += 58

    def _render_radio(self):
        t = self.theme
        self.radio_list.clean()
        stations = self.mpd.radio_stations
        total = len(stations)
        max_page = max(0, (total - 1) // PAGE_SIZE)
        if self.radio_page > max_page:
            self.radio_page = max_page

        if total == 0:
            self.lbl_radio_info.set_text("Radio (0 stations)")
            _make_label(
                self.radio_list,
                "No radio stations found. Add 'radio: <Name>' playlists in ghac."
                if self.mpd.connection_state == "connected"
                else ("MPD: " + self.mpd.status_message),
                12, 16, t["secondary"], lv.font_montserrat_18, w=960,
            )
            return

        start = self.radio_page * PAGE_SIZE
        end = min(total, start + PAGE_SIZE)
        self.lbl_radio_info.set_text("Radio (%d-%d of %d)" % (start + 1, end, total))
        cur_url = self.mpd.player_state["song"].get("file", "")

        y = 4
        for st in stations[start:end]:
            pl_name = st["playlist_name"]
            url = st["url"]
            is_playing = bool(url) and (url == cur_url)

            row = lv.obj(self.radio_list)
            row.set_pos(0, y)
            row.set_size(SCREEN_W - 36, 60)
            _style_box(
                row, bg=t["bar_bg"] if is_playing else t["surface"],
                radius=8, border_w=2 if is_playing else 0,
                border_c=t["accent"] if is_playing else None,
            )
            row.remove_flag(lv.obj.FLAG.SCROLLABLE)

            main_btn = lv.button(row)
            main_btn.set_pos(4, 4)
            main_btn.set_size(844, 52)
            _style_box(main_btn, bg=None, radius=6)
            main_btn.set_style_shadow_width(0, 0)
            main_btn.add_event_cb(
                lambda e, p=pl_name: self.mpd.play_radio_station(p),
                lv.EVENT.CLICKED, None,
            )

            prefix = (lv.SYMBOL.PLAY + "  ") if is_playing else ""
            _make_label(
                main_btn, prefix + st["name"], 10, 4,
                t["accent"] if is_playing else t["foreground"],
                lv.font_montserrat_18, w=820,
            )
            if url:
                _make_label(main_btn, url, 10, 30, t["secondary"], lv.font_montserrat_12, w=820)

            _make_btn(
                row,
                (lv.SYMBOL.VOLUME_MAX + " Live") if is_playing else (lv.SYMBOL.PLAY + " Play"),
                858, 10, 118, 40,
                t["accent"] if is_playing else t["bar_bg"],
                t["on_accent"] if is_playing else t["foreground"],
                lv.font_montserrat_18,
                cb=lambda e, p=pl_name: self.mpd.play_radio_station(p),
                radius=6,
            )

            y += 66

    # ── Cleanup ──────────────────────────────────────────────────────────────

    def on_quit(self, screen=None):
        self._closed = True
        tulip.frame_callback()
        self.mpd.close()
        self.snap.close()
