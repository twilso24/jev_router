"""Framework path adapter for private installation state outside plugin source."""
from pathlib import Path

from helpers.files import get_abs_path

DATA_DIR = Path(get_abs_path('usr', 'jev_router'))
