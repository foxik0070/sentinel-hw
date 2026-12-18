"""Version of Sentinel HW, read from the VERSION file next to the code (calendar versioning, as the other components)."""
import os


def _read():
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'VERSION'), encoding='utf-8') as f:
            return f.read().strip() or 'unknown'
    except OSError:
        return 'unknown'


VERSION = _read()
