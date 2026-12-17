"""Repository JSON CLI, usable from any working directory."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from agent_cli import main

if __name__ == '__main__':
    if sys.argv[1:2] == ['doctor']:
        import agent_doctor
        sys.exit(agent_doctor.main(sys.argv[2:]))
    if sys.argv[1:2] == ['setup']:
        import agent_setup
        sys.exit(agent_setup.main(sys.argv[2:]))
    if sys.argv[1:3] == ['workspace', 'bootstrap']:
        import agent_bootstrap
        sys.exit(agent_bootstrap.main(sys.argv[3:]))
    sys.exit(main())
