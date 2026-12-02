import sys


def test_ccxt_found_after_install_in_same_process(tmp_path, monkeypatch):
    """Regression: the lib folder does not exist until the first install. A check made before
    the install must not stop the running dashboard from importing CCXT afterwards."""
    from strat.adapters import ccxt_connector as cc

    lib = tmp_path / "lib"
    monkeypatch.setattr(cc, "lib_dir", lambda: lib)
    monkeypatch.delitem(sys.modules, "ccxt", raising=False)
    monkeypatch.setattr(sys, "path", list(sys.path))
    assert cc.ccxt_available() is False          # folder missing: Python caches that
    (lib / "ccxt").mkdir(parents=True)           # "pip install" happens
    (lib / "ccxt" / "__init__.py").write_text("__version__ = 'test'\n")
    assert cc.ccxt_available() is True           # must be visible without a restart
    sys.modules.pop("ccxt", None)
