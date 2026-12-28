"""Clinic views package. Split by domain for maintainability; imports stay backward compatible."""

from .common import *  # noqa: F401,F403
from .drapp import *  # noqa: F401,F403
from .statistics import *  # noqa: F401,F403
from .agenda import *  # noqa: F401,F403
from .patients import *  # noqa: F401,F403
from .review import *  # noqa: F401,F403
from .encounters import *  # noqa: F401,F403
from .telegram import *  # noqa: F401,F403
