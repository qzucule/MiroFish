import os
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
for var in ("LLM_API_KEY", "LLM_BASE_URL", "LLM_MODEL_NAME", "LLM_PROVIDER"):
    os.environ.pop(var, None)

from mirofish.core import Core  # noqa: E402

SAMPLE = ROOT / "mirofish" / "static" / "examples" / "cenario-exemplo.md"
REQUIREMENT = (
    "Como vão reagir os assinantes, a concorrência, o regulador e a imprensa ao aumento de 18% "
    "no preço do pacote Básico da SatVision Moçambique nas próximas duas semanas?"
)


@pytest.fixture()
def core(tmp_path):
    c = Core(tmp_path / "home")
    c.settings.update({"provider": "demo", "max_rounds": 4, "max_agents": 10, "crowd_agents": 4, "concurrency": 2})
    return c


def wait_job(core, job_id, timeout=120):
    t0 = time.time()
    while time.time() - t0 < timeout:
        j = core.jobs.get(job_id)
        if j["status"] in ("done", "error", "cancelled", "interrupted"):
            assert j["status"] == "done", j.get("error")
            return j
        time.sleep(0.1)
    raise AssertionError(f"tarefa {job_id} não terminou")
