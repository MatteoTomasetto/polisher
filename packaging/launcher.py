"""Entry point for the standalone (PyInstaller) build: `Polisher` runs the app, and
`Polisher trigger menu`, `Polisher doctor`, ... work like the `polisher` command."""
from polisher.cli import main

if __name__ == "__main__":
    main()
