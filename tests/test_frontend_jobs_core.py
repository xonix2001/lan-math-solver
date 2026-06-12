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


def test_jobs_history_css_uses_shrinkable_desktop_layout():
    project_root = Path(__file__).resolve().parents[1]
    css = (project_root / "app" / "static" / "styles.css").read_text(encoding="utf-8")

    assert "minmax(680px, 1.26fr)" not in css
    assert "grid-template-columns: minmax(300px, 420px) minmax(0, 1fr);" in css
    assert ".history-panel-minimal,\n.detail-panel-minimal {\n  min-width: 0;" in css
    assert ".history-list-minimal {\n  max-height: none;" in css


def test_jobs_upload_css_keeps_page_scoped_to_viewport():
    project_root = Path(__file__).resolve().parents[1]
    css = (project_root / "app" / "static" / "styles.css").read_text(encoding="utf-8")

    assert ".jobs-body {\n  overflow-x: hidden;" in css
    assert ".compact-upload-view.view-active {\n    display: grid;" in css
    assert ".upload-panel-only {\n    max-height: 100%;" in css
    assert ".compact-drop-zone {\n    min-height: clamp(140px, 24dvh, 220px);" in css
