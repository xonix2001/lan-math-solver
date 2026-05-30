import subprocess
from pathlib import Path


def test_frontend_jobs_core_node_tests_pass():
    project_root = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        ["node", "--test", str(project_root / "tests" / "frontend_jobs_core.test.mjs")],
        cwd=project_root,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stdout + "\n" + result.stderr
