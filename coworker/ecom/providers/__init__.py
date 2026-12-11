"""EcomClaw adapters that extend the base runtime without editing its logic."""

from . import declared  # noqa: F401 - registers the gateway-declared capability source
from . import pi_registry  # noqa: F401 - registers the Pi catalog capability source
