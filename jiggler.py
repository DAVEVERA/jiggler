"""
jiggler.py — voorkomt slaapstand, schermuitschakeling en sessietime-out.

Drie lagen van bescherming:
  1. SetThreadExecutionState  — vertelt Windows: geen slaapstand, scherm aan.
  2. Muisbeweging              — kleine cirkel, terug naar beginpositie.
  3. Toetsenbord-ping          — F15 indrukken/loslaten (onzichtbaar, doet niets
                                  in vrijwel alle apps), houdt RDP/Citrix-sessies actief.
"""

import ctypes
import ctypes.wintypes
import logging
import math
import signal
import sys
import time
import argparse
from datetime import datetime

# ---------------------------------------------------------------------------
# Windows constanten
# ---------------------------------------------------------------------------
ES_CONTINUOUS       = 0x80000000
ES_SYSTEM_REQUIRED  = 0x00000001   # voorkomt slaapstand
ES_DISPLAY_REQUIRED = 0x00000002   # voorkomt schermuitschakeling

KEYEVENTF_KEYUP     = 0x0002
VK_F15              = 0x7E         # F15 — doet niets zichtbaars in apps

# ---------------------------------------------------------------------------
# Defaults
# ---------------------------------------------------------------------------
DEFAULT_INTERVAL = 55   # iets minder dan 60 s — vangt time-outs van 1 minuut op
DEFAULT_RADIUS   = 4
CIRCLE_STEPS     = 24

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger("jiggler")


# ---------------------------------------------------------------------------
# Windows-structuren voor SendInput
# ---------------------------------------------------------------------------
class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx",          ctypes.c_long),
        ("dy",          ctypes.c_long),
        ("mouseData",   ctypes.c_ulong),
        ("dwFlags",     ctypes.c_ulong),
        ("time",        ctypes.c_ulong),
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
    ]

class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk",         ctypes.c_ushort),
        ("wScan",       ctypes.c_ushort),
        ("dwFlags",     ctypes.c_ulong),
        ("time",        ctypes.c_ulong),
        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
    ]

class _INPUT_UNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT)]

class INPUT(ctypes.Structure):
    _fields_ = [("type", ctypes.c_ulong), ("_input", _INPUT_UNION)]

INPUT_KEYBOARD = 1


# ---------------------------------------------------------------------------
# Hulpfuncties
# ---------------------------------------------------------------------------

def set_execution_state() -> bool:
    """Vertel Windows: systeem en scherm mogen NIET slaap gaan."""
    flags = ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED
    result = ctypes.windll.kernel32.SetThreadExecutionState(flags)
    return result != 0


def clear_execution_state() -> None:
    """Geef Windows toestemming terug om normaal slaapstandbeleid toe te passen."""
    ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS)


def get_cursor_pos() -> tuple[int, int]:
    pt = ctypes.wintypes.POINT()
    ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
    return pt.x, pt.y


def move_mouse(x: int, y: int) -> None:
    ctypes.windll.user32.SetCursorPos(x, y)


def press_f15() -> None:
    """Druk F15 in en los hem direct weer los — onzichtbaar voor de gebruiker."""
    key_down = INPUT(type=INPUT_KEYBOARD,
                     _input=_INPUT_UNION(ki=KEYBDINPUT(wVk=VK_F15)))
    key_up   = INPUT(type=INPUT_KEYBOARD,
                     _input=_INPUT_UNION(ki=KEYBDINPUT(wVk=VK_F15,
                                                        dwFlags=KEYEVENTF_KEYUP)))
    ctypes.windll.user32.SendInput(1, ctypes.byref(key_down), ctypes.sizeof(INPUT))
    time.sleep(0.05)
    ctypes.windll.user32.SendInput(1, ctypes.byref(key_up),   ctypes.sizeof(INPUT))


def jiggle_mouse(radius: int) -> None:
    """Beweeg cursor in een kleine cirkel en keer terug naar de startpositie."""
    ox, oy = get_cursor_pos()
    for i in range(CIRCLE_STEPS + 1):
        angle = 2 * math.pi * i / CIRCLE_STEPS
        move_mouse(ox + int(radius * math.cos(angle)),
                   oy + int(radius * math.sin(angle)))
        time.sleep(0.02)
    move_mouse(ox, oy)


def do_keepalive(radius: int, tick: int) -> None:
    """Voer één keepalive-ronde uit: muis + toets + ExecutionState vernieuwen."""
    # Vernieuw ExecutionState elke ronde (sommige drivers resetten dit na verloop)
    if not set_execution_state():
        log.warning("SetThreadExecutionState mislukt — mogelijk beperkte rechten.")

    jiggle_mouse(radius)
    press_f15()
    log.info("Keepalive #%d uitgevoerd — scherm en sessie actief gehouden.", tick)


# ---------------------------------------------------------------------------
# Hoofdlus
# ---------------------------------------------------------------------------

def main() -> None:
    if sys.platform != "win32":
        log.error("Dit script vereist Windows (SetThreadExecutionState / SendInput).")
        sys.exit(1)

    parser = argparse.ArgumentParser(
        description="Houdt scherm, systeem en (thin-client) sessie actief.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("-i", "--interval", type=int, default=DEFAULT_INTERVAL,
                        help="Seconden tussen keepalive-acties")
    parser.add_argument("-r", "--radius",   type=int, default=DEFAULT_RADIUS,
                        help="Pixels straal van de muisbeweging")
    args = parser.parse_args()

    # Zet ExecutionState direct bij opstart
    if set_execution_state():
        log.info("SetThreadExecutionState actief — slaapstand en schermuitschakeling geblokkeerd.")
    else:
        log.warning("SetThreadExecutionState mislukt bij opstart.")

    def _shutdown(signum, frame):
        log.info("Signaal ontvangen — ExecutionState hersteld, jiggler gestopt.")
        clear_execution_state()
        sys.exit(0)

    signal.signal(signal.SIGINT,  _shutdown)
    signal.signal(signal.SIGTERM, _shutdown)

    log.info("Jiggler gestart — interval: %ds, straal: %dpx. Ctrl+C om te stoppen.",
             args.interval, args.radius)

    tick = 0
    while True:
        try:
            tick += 1
            do_keepalive(args.radius, tick)
        except Exception as exc:
            log.error("Fout bij keepalive: %s — doorgaan...", exc)

        # Slaap in kleine stukjes zodat Ctrl+C snel reageert
        deadline = time.monotonic() + args.interval
        while time.monotonic() < deadline:
            time.sleep(1)


if __name__ == "__main__":
    main()
