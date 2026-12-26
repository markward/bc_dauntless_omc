"""Static checks on the web page; no browser runs it here."""

from pathlib import Path

import pytest

import openmodcatalogue
from openmodcatalogue.feedback import REACTIONS

PAGE = Path(openmodcatalogue.__file__).parent / "web" / "index.html"


def test_the_page_offers_the_best_liked_sort():
    assert '<option value="liked">Best liked</option>' in PAGE.read_text("utf-8")


@pytest.mark.parametrize("key", REACTIONS)
def test_the_page_knows_every_reaction(key):
    assert f'["{key}", "' in PAGE.read_text("utf-8")
