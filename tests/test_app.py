import pytest
from streamlit.testing.v1 import AppTest


def page(name):
    import app

    getattr(app, name)()


@pytest.mark.parametrize("name", ["monitor", "clients", "quality", "routing"])
def test_page_runs(world, monkeypatch, name):
    monkeypatch.setenv("DESKLAB_DB", str(world["db"]))
    at = AppTest.from_function(page, args=(name,), default_timeout=120).run()
    assert not at.exception
    assert len(at.dataframe) >= 1
