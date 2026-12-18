"""The console entry point: serve one loopback dashboard for the installed features.

`python -m dashboard` is the checkout's own form and keeps its fixed host/port. This is the installed form, where
the port and the workspace come from a launcher rather than a source constant: a second instance on one host needs
its own port, and `DASHBOARD_WORKSPACE` already selects its data root.
"""
from __future__ import annotations

import argparse
import os

from ..constants import HOST, PORT


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(prog='detergent-dashboard')
    parser.add_argument('--host', default=os.environ.get('DASHBOARD_HOST', HOST))
    parser.add_argument('--port', type=int, default=int(os.environ.get('DASHBOARD_PORT', PORT)))
    parser.add_argument('--features', default=os.environ.get('DASHBOARD_FEATURES', ''),
                        help='comma-separated feature names to load; default every installed feature')
    arguments = parser.parse_args(argv)
    # Before the app module is imported: it builds one application at import time, and that is the one served.
    # Building a second here put two coordinators in one process -- two completion hooks and two analysis queues
    # over one database, each blind to the other's workers -- so a finished run was analysed twice: two attempts
    # were minted with the same directory, the slower worker then lost the run's lock, its failure was written over
    # the winner's record, and the kinds behind it were never queued.
    os.environ['DASHBOARD_FEATURES'] = arguments.features
    # Before the app module is imported: fill any missing tool entries from this environment's search path once.
    # The file it writes is the editable workspace/config/tools.json; an entry already there is never replaced.
    from ..execution import tools
    tools.ensure_declared_tools()
    from ..app import app
    app.run(host=arguments.host, port=arguments.port, debug=False)


if __name__ == '__main__':
    main()
