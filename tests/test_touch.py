"""Lenovo Clock Touch: installed into Kiosk Satellite after Casting Helper, from its GitHub repository through
Kiosk Satellite's own repository install, so Kiosk Satellite takes the newest release and offers its updates.
Kiosk Satellite is allowed root in Magisk first: the plugin's root helper runs su from it."""
from __future__ import annotations

import shlex

import pytest

from lck import touch
from lck.kiosk import PKG
from lck.plugin import PREFS as PREFS_PATH
from lck.runner import Result
from tests.fakes import FakeRunner, FakeUI
from tests.test_clock_tool import ctx_for
from tests.test_plugin import PREFS, _Resp

IP = "10.0.0.9"
TARGET = f"{IP}:5555"
UID = 10071
MANIFEST = {"id": "lenovo-clock-touch", "name": "Lenovo Clock Touch", "version": "0.3.1"}
SELECT = f'magisk --sqlite "SELECT policy FROM policies WHERE uid={UID}"'


@pytest.fixture(autouse=True)
def _clock_answers(monkeypatch):
    monkeypatch.setattr(touch.clock, "require_clock", lambda ctx: None)


def _su(command):
    return ("-s", TARGET, "shell", "su", "-c", shlex.quote(command))


class _Http:
    """Kiosk Satellite's remote API, faked."""

    def __init__(self, installed=(), api_down=False, preview=None):
        self.installed, self.api_down = list(installed), api_down
        self.preview = preview if preview is not None else {"previewId": "tok", "manifest": MANIFEST,
                                                            "repository": touch.REPO.lower()}
        self.calls = []

    def get(self, url, **kw):
        raise AssertionError("nothing is downloaded on the computer")

    def post(self, url, json=None, headers=None, timeout=None):
        self.calls.append((url.rsplit("/", 1)[-1], json))
        if self.api_down:
            raise OSError("connection refused")
        name = url.rsplit("/", 1)[-1]
        if name == "listPlugins":
            return _Resp(200, {"ok": True, "data": self.installed})
        if name == "previewPluginRepository":
            return _Resp(200, {"ok": True, "data": self.preview})
        if name == "installPluginRepository":
            self.installed = [dict(MANIFEST, enabled=False)]
        if name == "enablePlugin":
            self.installed = [dict(MANIFEST, enabled=True)]
        return _Resp(200, {"ok": True, "data": self.installed})

    def names(self):
        return [n for n, _ in self.calls]


def _ctx(tmp_path, http, policy=("", f"policy=2\n"), uid=f"{UID}\n"):
    runner = FakeRunner({
        ("-s", TARGET, "shell", "su", "-c", f"'cat {PREFS_PATH}'"): Result(0, PREFS),
        _su(f"stat -c %u /data/data/{PKG}"): Result(0, uid),
        _su(SELECT): [Result(0, p) for p in policy],
    })
    return ctx_for(tmp_path, runner=runner, ui=FakeUI(), ip=IP, http=http)


def _inserts(c):
    return [call for call in c.runner.calls if "INSERT OR REPLACE INTO policies" in " ".join(call)]


def test_installed_from_its_repository_trusted_and_switched_on(tmp_path):
    http = _Http()
    c = _ctx(tmp_path, http)
    touch.TouchStep().run(c)
    assert http.names() == ["listPlugins", "setPluginsEnabled", "previewPluginRepository",
                            "installPluginRepository", "enablePlugin"]
    calls = dict(http.calls)
    assert calls["previewPluginRepository"] == {"url": "https://github.com/TRusselo/lenovo-clock-touch"}
    assert calls["installPluginRepository"] == {"previewId": "tok", "trusted": True}
    assert calls["enablePlugin"] == {"id": "lenovo-clock-touch"}
    assert any(l.startswith("[ok]") and "Lenovo Clock Touch 0.3.1" in l for l in c.ui.lines)
    assert not any("isn't allowed root" in l for l in c.ui.lines)


def test_kiosk_satellite_is_allowed_root_in_magisk_for_good(tmp_path):
    c = _ctx(tmp_path, _Http())
    touch.TouchStep().run(c)
    (insert,) = _inserts(c)
    assert insert[-1] == shlex.quote('magisk --sqlite "INSERT OR REPLACE INTO policies '
                                     '(uid,policy,until,logging,notification) VALUES(10071,2,0,1,1)"')


def test_root_already_allowed_is_left_alone(tmp_path):
    c = _ctx(tmp_path, _Http(), policy=("policy=2\n",))
    touch.TouchStep().run(c)
    assert not _inserts(c)


def test_root_that_wont_stick_says_how_and_the_plugin_still_goes_in(tmp_path):
    http = _Http()
    c = _ctx(tmp_path, http, policy=("",))
    touch.TouchStep().run(c)
    assert "installPluginRepository" in http.names()
    assert any("isn't allowed root" in l and "Superuser" in l for l in c.ui.lines)


def test_no_uid_means_no_insert(tmp_path):
    c = _ctx(tmp_path, _Http(), uid="stat: No such file\n")
    touch.TouchStep().run(c)
    assert not _inserts(c)


def test_already_installed_and_on_is_left_to_kiosk_satellites_updates(tmp_path):
    http = _Http(installed=[dict(MANIFEST, enabled=True)])
    c = _ctx(tmp_path, http)
    touch.TouchStep().run(c)
    assert http.names() == ["listPlugins"]
    assert any("already in Kiosk Satellite" in l for l in c.ui.lines)


def test_installed_but_off_is_switched_on_not_installed_again(tmp_path):
    http = _Http(installed=[dict(MANIFEST, enabled=False)])
    c = _ctx(tmp_path, http)
    touch.TouchStep().run(c)
    assert http.names() == ["listPlugins", "setPluginsEnabled", "enablePlugin"]


@pytest.mark.parametrize("http", [_Http(api_down=True), _Http(preview={"previewId": "t", "manifest": {"id": "x"}})])
def test_an_install_that_fails_gives_the_link_and_setup_goes_on(tmp_path, http):
    c = _ctx(tmp_path, http)
    touch.TouchStep().run(c)                      # no exception: setup carries on
    said = [l for l in c.ui.lines if "Lenovo Clock Touch" in l and not l.startswith("[busy]")]
    assert len(said) == 1 and touch.LINK in said[0]
    assert "installPluginRepository" not in http.names()


def test_the_secret_and_token_stay_off_command_lines(tmp_path):
    c = _ctx(tmp_path, _Http())
    touch.TouchStep().run(c)
    assert not any("c2VjcmV0" in " ".join(call) or "Bearer" in " ".join(call) for call in c.runner.calls)


def test_the_step_comes_after_casting_helper():
    from lck import plan
    names = [s.name for s in plan.setup_steps()]
    assert names.index("clock-touch") == names.index("casting-helper") + 1
    assert names[-1] == "verify"
