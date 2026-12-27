"""The installed `brotty` command: alone it serves the page; `brotty board ...` is board.py, and `brotty password` sets one."""
import runpy, sys
from pathlib import Path


def main():
    here = Path(__file__).parent
    sys.path.insert(0, str(here))  # these files import each other by name, because they also run straight from the repo
    script = {"board": "board.py", "password": "login.py"}.get(sys.argv[1]) if sys.argv[1:] else "server.py"
    if not script:
        sys.exit("usage: brotty [board ... | password]")
    del sys.argv[1:2]
    runpy.run_path(str(here / script), run_name="__main__")


if __name__ == "__main__":
    main()
