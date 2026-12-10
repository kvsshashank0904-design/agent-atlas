"""Allows ``python -m atlas ...`` (same as the ``atlas`` command)."""

from atlas.cli import main

raise SystemExit(main())
