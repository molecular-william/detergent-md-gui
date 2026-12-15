"""The pdc stage directories a run prepared before the numbered layout may hold at its root.

`dashboard.cli.migrate_run_layout` reads this through the feature registry (`Feature.legacy_stages`), so the engine
does not carry a table of one feature's stage names. These are the pre-numbering spellings, in the order the migration
moves them; `layout.STAGE_DIRECTORIES` names the numbered spelling each one resolves to.
"""

from .layout import STAGE_DIRECTORIES

#: The stage directories a legacy pdc run leaves at its root, named as that run's manifest named them.
LEGACY_STAGES = tuple(directories[1] for directories in STAGE_DIRECTORIES.values() if len(directories) > 1)
