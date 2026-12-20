"""What differs between macOS and Linux on the desktop: opening a terminal window and the browser."""
import os
import shutil
import subprocess
import sys

# Linux terminals, tried in this order, each with its option for running a command. The first is the
# distribution's own choice on Debian and Ubuntu.
TERMINALS = (("x-terminal-emulator", "-e"), ("gnome-terminal", "--"), ("konsole", "-e"), ("xfce4-terminal", "-x"),
             ("alacritty", "-e"), ("xterm", "-e"))

def _graphical():
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))

def _start(*command):
    """On Linux some of these programs only return when their window closes: do not wait."""
    subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)

def open_terminal(script):
    """Run a script in a new window. False if no terminal can be opened."""
    if sys.platform == "darwin":
        subprocess.run(["open", "-a", "Terminal", str(script)], check=True)
        return True
    if _graphical():
        for program, option in TERMINALS:
            found = shutil.which(program)
            if found:
                _start(found, option, str(script))
                return True
    return False

def open_browser(url):
    """Best effort: the address is printed in any case."""
    if sys.platform == "darwin":
        subprocess.run(["open", url], check=False)
    elif _graphical() and shutil.which("xdg-open"):  # without a display it could start a text browser here
        _start("xdg-open", url)
