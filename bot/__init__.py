"""NEXUS bot package bootstrap.

Register the Games Raid Finder command group with the existing per-guild
module command templates. The normal main.py startup then publishes it only
through the same module-command sync path as the other Games commands.
"""

from . import server_management as _management
from . import raid_finder as _raid_finder

_raid_finder_group = _raid_finder.install(_management.bot, _management)
if _raid_finder_group not in _management._module_command_templates:
    _management._module_command_templates.append(_raid_finder_group)
