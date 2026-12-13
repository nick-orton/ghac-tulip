"""Tulip entrypoint for ghac-tulip. Run with: tulip.run('ghac')"""

import sys

# Ensure /user is on sys.path so ghac_tulip package is found
if "/user" not in sys.path:
    sys.path.append("/user")

from ghac_tulip.ui import GhacTulipApp

_app = None


def run(screen):
    global _app
    _app = GhacTulipApp(screen)
    screen.present()
    _app.on_activate()
