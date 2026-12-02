"""FrameTrigger - a timing assistant for The Seven Deadly Sins: Origin.

Supported by Yeezko. Not affiliated with or endorsed by Netmarble.
"""

APP_NAME = "FrameTrigger"
VERSION = "0.3.0"
CREDIT = "Supported by Yeezko"
DISCLAIMER = "Not affiliated with or endorsed by Netmarble."

try:  # release builds (GitHub) stamp their real version here
    from frametrigger._build_info import VERSION  # noqa: F811
except ImportError:
    pass
