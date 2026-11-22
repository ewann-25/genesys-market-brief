"""Allows `python -m brief [--test | --preview] ...`."""
import sys

from brief.main import main

sys.exit(main())
