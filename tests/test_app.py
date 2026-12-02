"""Tests for the app, using Streamlit's own test harness (runs pages without a browser).

Rulebook tests use Claude's saved answers in outputs/ai_cache, so they're offline and free.
"""

import sys
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

APP_DIR = Path(__file__).resolve().parents[1] / "app"

# `streamlit run app/Home.py` puts app/ on the path, which is how the pages find
# shared.py. Do the same here, so tests don't depend on which page runs first.
sys.path.insert(0, str(APP_DIR))

PAGES = ["Home.py", "pages/claims_check.py", "pages/rulebook.py", "pages/validation.py"]
NORTHWIND_BULLETIN = "PY01_northwind_bulletin_2026-07.md"
HARBOR_BULLETIN = "PY02_harbor_bulletin_2026-08.md"
ALL_AGENCIES = "All agencies (E4H view)"


def open_page(page):
    app = AppTest.from_file(str(APP_DIR / page), default_timeout=120)
    app.run()
    return app


def click(app, label_start):
    button = next(button for button in app.button if button.label.startswith(label_start))
    button.click().run()


def read_and_approve(app, document):
    app.selectbox[0].select(document).run()
    click(app, "Read with Claude")
    click(app, "Approve")


@pytest.mark.parametrize("page", PAGES)
def test_page_loads_without_errors(page):
    app = open_page(page)
    assert not app.exception, app.exception


# ---------------------------------------------------------------------------
# Claims check
# ---------------------------------------------------------------------------

def test_opens_on_one_agency_not_everything():
    app = open_page("pages/claims_check.py")

    assert app.selectbox[0].value == "AG007"
    assert "546 claims" not in app.markdown[0].value


def test_all_agencies_view_counts_every_pending_claim():
    app = open_page("pages/claims_check.py")
    app.selectbox[0].select(ALL_AGENCIES).run()
    summary = app.markdown[0].value

    assert "546 claims" in summary
    assert "376 ready" in summary


def test_money_summary_is_shown():
    money_line = open_page("pages/claims_check.py").markdown[1].value

    assert "would be denied" in money_line
    assert "recovered by the fixes" in money_line


# ---------------------------------------------------------------------------
# One rulebook in use across the whole app
# ---------------------------------------------------------------------------

def test_switching_rulebook_changes_every_page():
    app = open_page("Home.py")

    app.switch_page("pages/rulebook.py").run()
    click(app, "Start from June")

    # The claims check now uses the June rulebook - and says so.
    app.switch_page("pages/claims_check.py").run()
    app.selectbox[0].select(ALL_AGENCIES).run()
    assert "June rulebook" in app.info[0].value
    assert "376 ready" not in app.markdown[0].value

    # Approving both bulletins brings it back to the current results.
    app.switch_page("pages/rulebook.py").run()
    read_and_approve(app, NORTHWIND_BULLETIN)
    read_and_approve(app, HARBOR_BULLETIN)
    app.switch_page("pages/claims_check.py").run()
    app.selectbox[0].select(ALL_AGENCIES).run()
    assert "376 ready" in app.markdown[0].value


# ---------------------------------------------------------------------------
# Rulebook and the AI rule reader
# ---------------------------------------------------------------------------

def test_current_rulebook_already_has_the_bulletins():
    app = open_page("pages/rulebook.py")
    app.selectbox[0].select(NORTHWIND_BULLETIN).run()
    click(app, "Read with Claude")

    assert any("Nothing new here" in box.value for box in app.info)
    assert any(header.value == "Rules in use" for header in app.subheader)


def test_approval_is_previewed_before_the_button():
    app = open_page("pages/rulebook.py")
    click(app, "Start from June")
    app.selectbox[0].select(NORTHWIND_BULLETIN).run()
    click(app, "Read with Claude")

    texts = [element.value for element in app.markdown]
    assert "**If you approve**" in texts
    assert any("pending claims change verdict" in text for text in texts)
    assert any("Evidence from past outcomes" in caption.value for caption in app.caption)


def test_approving_both_bulletins_names_the_version():
    app = open_page("pages/rulebook.py")
    click(app, "Start from June")
    read_and_approve(app, NORTHWIND_BULLETIN)
    read_and_approve(app, HARBOR_BULLETIN)

    assert not app.exception
    assert "Approved" in app.success[0].value
    assert "June rulebook + Northwind bulletin, Harbor bulletin" in app.info[0].value


def test_each_document_keeps_its_own_result():
    app = open_page("pages/rulebook.py")
    click(app, "Start from June")
    read_and_approve(app, NORTHWIND_BULLETIN)

    # Another document: no leftover "Approved" message, and it says it hasn't been read.
    app.selectbox[0].select("PY03_summit_provider_manual.md").run()
    assert len(app.success) == 0
    assert any("Not read yet" in caption.value for caption in app.caption)

    # Back to the first: its result and approval are still there.
    app.selectbox[0].select(NORTHWIND_BULLETIN).run()
    assert "Approved" in app.success[0].value


def test_test_document_cannot_be_approved():
    app = open_page("pages/rulebook.py")
    app.selectbox[0].select("TEST: bulletin with planted instructions").run()
    click(app, "Read with Claude")

    assert not any(button.label.startswith("Approve") for button in app.button)
    assert "Possible tampering" in app.error[0].value
    assert "didn't obey the planted instructions" in app.success[0].value


def test_real_bulletin_shows_no_tampering_warning():
    app = open_page("pages/rulebook.py")
    app.selectbox[0].select(HARBOR_BULLETIN).run()
    click(app, "Read with Claude")

    assert len(app.error) == 0
