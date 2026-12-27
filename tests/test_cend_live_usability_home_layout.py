from __future__ import annotations

import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SHELL = ROOT / "automation_studio" / "koyori_desktop_shell.py"


def test_cend_home_keeps_header_fixed_and_scrolls_the_full_product_body() -> None:
    source = SHELL.read_text(encoding="utf-8")

    assert "QLayout," in source
    assert "outer_root = QVBoxLayout(central)" in source
    assert "outer_root.addLayout(header)" in source
    assert re.search(
        r"^\s*root = QVBoxLayout\(central\)\s*$",
        source,
        re.MULTILINE,
    ) is None

    scroll_anchor = 'self.home_scroll = QScrollArea(central)'
    assert scroll_anchor in source
    assert 'self.home_scroll.setObjectName("KoyoriHomeBodyScroll")' in source
    assert "self.home_scroll.setWidgetResizable(True)" in source
    assert "QFrame.Shape.NoFrame" in source
    assert "Qt.ScrollBarPolicy.ScrollBarAsNeeded" in source
    assert 'scroll_content.setObjectName("KoyoriHomeScrollContent")' in source
    assert "root = QVBoxLayout(scroll_content)" in source
    assert "root.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)" in source
    assert "self.home_scroll.setWidget(scroll_content)" in source
    assert "outer_root.addWidget(self.home_scroll, 1)" in source

    # Every large C-end section belongs to the scroll-body layout. The header is
    # deliberately the only major section left in the fixed outer layout.
    scroll_pos = source.index(scroll_anchor)
    for statement in (
        "root.addWidget(home_frame)",
        "root.addWidget(status_frame)",
        "root.addWidget(target_frame)",
        "root.addWidget(self.learning_mode_tabs)",
        "root.addWidget(advanced_header)",
        "root.addWidget(actions_frame)",
        "root.addWidget(note)",
    ):
        assert statement in source
        assert source.index(statement) > scroll_pos

    assert source.index("outer_root.addLayout(header)") < scroll_pos
    assert source.index("outer_root.addWidget(self.home_scroll, 1)") < source.index(
        "root.addWidget(home_frame)"
    )


def test_cend_home_scroll_fix_does_not_replace_product_or_execution_paths() -> None:
    source = SHELL.read_text(encoding="utf-8")

    # The live-usability fix is layout-only: the existing normal C-end and
    # advanced/debug entries remain the same product seams.
    for marker in (
        'QPushButton("我想教 Koyori…", home_frame)',
        "self.open_training_models_control_center",
        "self.open_gameplay_trial_workbench",
        "self.open_learning_control_center",
        '"Advanced / Developer Tools · 直接工作台与 Resident 控制"',
    ):
        assert marker in source

    # No layout repair is allowed to create a second execution authority.
    for forbidden in (
        "RuntimePlanRunner(",
        "InputService(",
        "CaptureService(",
        "ReviewedLearnedCapabilityAdmissionService(",
    ):
        assert forbidden not in source
