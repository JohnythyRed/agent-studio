import sys
from pathlib import Path

# The tester package lives next to this folder (tester/tester).
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
