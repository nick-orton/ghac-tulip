"""Dark colour themes ported directly from ghac-droid's Theme.kt."""

THEMES = {
    "Turquoise": {
        "background": 0x121212,
        "surface": 0x1C1C1C,
        "bar_bg": 0x3A3A3A,
        "foreground": 0xEEEEEE,
        "secondary": 0x8A8A8A,
        "accent": 0x00CDCD,
        "on_accent": 0x000000,
        "progress_empty": 0x585858,
        "volume_unmuted": 0x00CDCD,
        "volume_muted": 0xE5786D,
    },
    "Nord": {
        "background": 0x2E3440,
        "surface": 0x3B4252,
        "bar_bg": 0x434C5E,
        "foreground": 0xECEFF4,
        "secondary": 0xA3ABBA,
        "accent": 0x88C0D0,
        "on_accent": 0x000000,
        "progress_empty": 0x4C566A,
        "volume_unmuted": 0x88C0D0,
        "volume_muted": 0xBF616A,
    },
    "Gruvbox": {
        "background": 0x1D2021,
        "surface": 0x282828,
        "bar_bg": 0x3C3836,
        "foreground": 0xEBDBB2,
        "secondary": 0xA89984,
        "accent": 0xFABD2F,
        "on_accent": 0x000000,
        "progress_empty": 0x504945,
        "volume_unmuted": 0xFABD2F,
        "volume_muted": 0xFB4934,
    },
    "Dracula": {
        "background": 0x21222C,
        "surface": 0x282A36,
        "bar_bg": 0x44475A,
        "foreground": 0xF8F8F2,
        "secondary": 0xA4A9C9,
        "accent": 0xBD93F9,
        "on_accent": 0x000000,
        "progress_empty": 0x565A73,
        "volume_unmuted": 0xBD93F9,
        "volume_muted": 0xFF6E6E,
    },
    "Solarized": {
        "background": 0x002B36,
        "surface": 0x073642,
        "bar_bg": 0x0B4452,
        "foreground": 0xEEE8D5,
        "secondary": 0x93A1A1,
        "accent": 0x268BD2,
        "on_accent": 0xFDF6E3,
        "progress_empty": 0x3E5F68,
        "volume_unmuted": 0x268BD2,
        "volume_muted": 0xDC322F,
    },
    "Catppuccin": {
        "background": 0x11111B,
        "surface": 0x1E1E2E,
        "bar_bg": 0x313244,
        "foreground": 0xCDD6F4,
        "secondary": 0xA6ADC8,
        "accent": 0xA6E3A1,
        "on_accent": 0x000000,
        "progress_empty": 0x45475A,
        "volume_unmuted": 0xA6E3A1,
        "volume_muted": 0xF38BA8,
    },
    "Monochrome": {
        "background": 0x0E0E0E,
        "surface": 0x1A1A1A,
        "bar_bg": 0x2E2E2E,
        "foreground": 0xF0F0F0,
        "secondary": 0x9A9A9A,
        "accent": 0xE0E0E0,
        "on_accent": 0x000000,
        "progress_empty": 0x444444,
        "volume_unmuted": 0xE0E0E0,
        "volume_muted": 0x777777,
    },
}

THEME_ORDER = [
    "Turquoise",
    "Nord",
    "Gruvbox",
    "Dracula",
    "Solarized",
    "Catppuccin",
    "Monochrome",
]

DEFAULT_THEME = "Turquoise"


def get_theme(name):
    return THEMES.get(name, THEMES[DEFAULT_THEME])
