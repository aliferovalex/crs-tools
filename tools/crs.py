"""Repository JSON CLI, usable from any working directory."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from crs_tools.runtime.tool_version import require_python

if sys.argv[1:2] != ['doctor']:
    require_python()

from crs_tools.agent.cli import main

if __name__ == '__main__':
    if sys.argv[1:3] == ['auth', 'session']:
        from crs_tools.agent import auth as agent_auth
        sys.exit(agent_auth.main(sys.argv[3:]))
    if sys.argv[1:2] == ['doctor']:
        from crs_tools.onboarding import doctor as agent_doctor
        sys.exit(agent_doctor.main(sys.argv[2:]))
    if sys.argv[1:2] == ['setup']:
        from crs_tools.onboarding import setup as agent_setup
        sys.exit(agent_setup.main(sys.argv[2:]))
    if sys.argv[1:3] == ['workspace', 'bootstrap']:
        from crs_tools.onboarding import bootstrap as agent_bootstrap
        sys.exit(agent_bootstrap.main(sys.argv[3:]))
    sys.exit(main())
