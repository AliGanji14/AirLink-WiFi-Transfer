"""Entry point for the packaged AirLink launcher executable.

PyInstaller bundles this file as the script; the tkinter UI boots from here.
"""

from airlink.launcher.app import main

if __name__ == "__main__":
    main()
