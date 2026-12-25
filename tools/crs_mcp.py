"""Start the CRS Tools MCP stdio server."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from crs_tools.runtime.tool_version import require_python

require_python()

from crs_tools.agent.mcp import main

if __name__ == '__main__':
    sys.exit(main())
