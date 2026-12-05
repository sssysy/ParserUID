from gsuid_core.sv import Plugins

Plugins(
    name="ParserUID",
    force_prefix=["psr"],
    allow_empty_prefix=False,
)

from .integrations.backup import register_backup_hints  # noqa: E402

register_backup_hints()

from . import help as help  # noqa: E402
from .core import runtime as runtime  # noqa: E402
from .media import cache as cache  # noqa: E402
from .integrations import (  # noqa: E402
    status as status,
    ai_runtime as ai_runtime,
    webconsole as webconsole,
    access_commands as access_commands,
)
