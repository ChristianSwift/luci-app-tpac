import sys
from pathlib import Path
from components import ID, extract
extract(ID, Path(sys.argv[1]))
