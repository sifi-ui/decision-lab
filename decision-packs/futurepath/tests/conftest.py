"""Make ``futurepath_lib`` (shipped inside the Docker image) importable in tests."""
import sys
from pathlib import Path

DOCKER: Path = Path(__file__).resolve().parent.parent / "docker"
if str(DOCKER) not in sys.path:
    sys.path.insert(0, str(DOCKER))
