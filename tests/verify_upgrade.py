"""Offline 0.3 state round trip using local release tags and synthetic APs."""
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import zipfile


ROOT = Path(__file__).resolve().parents[1]


def exercise(tag):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        archive = subprocess.check_output([
            "git", "archive", "--format=zip", "refs/tags/" + tag,
            "tests/test_regressions.py", "tests/test_radio.py", "tpac/files/usr/lib/tpac"
        ], cwd=ROOT)
        with zipfile.ZipFile(io.BytesIO(archive)) as source:
            source.extractall(root / "old")
        # A separate interpreter for each phase avoids sharing imports or
        # cached objects between versions. All writes are inside tmp.
        for phase in ("seed", "upgrade", "rollback", "restore"):
            tree = root / "old" if phase in ("seed", "rollback") else ROOT
            subprocess.run([sys.executable, "-I", "-B", __file__, phase, str(tree)],
                           cwd=root, check=True)
        # Exercise features that cannot be represented by the old readers
        # separately. An old reader must not silently open a protected WLAN.
        subprocess.run([sys.executable, "-I", "-B", __file__, "extended", str(ROOT)],
                       cwd=root, check=True)
        subprocess.run([sys.executable, "-I", "-B", __file__, "reject", str(root / "old")],
                       cwd=root, check=True)
        print(tag, "upgrade, rollback and restore OK", "(including protected WLAN rejection)")


def check(phase, tree):
    sys.path.insert(0, str(Path(tree) / "tests"))
    from test_radio import RadioTrials
    from test_regressions import make_controller
    from tpac import controller

    assert Path(tree).resolve() in Path(controller.__file__).resolve().parents
    live, snapshot = Path("live"), Path("snapshot")
    key = RadioTrials.key
    if phase == "seed":
        fixture = RadioTrials()
        fixture.setUp()
        try:
            c = fixture.c
            c._ap_aliases[key] = "验收 AP"
            c.profiles.save("Lab", fixture.pair)
            c._device_profile[key] = ["Lab"]
            c._port_vlans[key] = [208, 0, 0, 0]
            c.radios.good[key] = {1: {"channel": 6}, 2: {"channel": 44, "power": 17}}
            c._led_desired[key] = False
            c._save_state()
            shutil.copytree(fixture.state, snapshot)
            shutil.copytree(snapshot, live)
        finally:
            fixture.doCleanups()
        return

    if phase == "reject":
        # The new feature must never be silently dropped by an old daemon.
        try:
            make_controller(live)
        except ValueError as exc:
            assert "unsupported wlan fields" in str(exc)
        else:
            raise AssertionError("Old controller silently consumed a protected WLAN")
        restored = make_controller(snapshot)
        assert restored._device_networks[key]["radio1_wlan3"].vlan == 208
        return
    c = make_controller(live)
    assert c._ap_aliases[key] == "验收 AP" and c._device_profile[key] == ["Lab"]
    assert c._port_vlans[key] == [208, 0, 0, 0] and c._led_desired[key] is False
    assert c._device_networks[key]["radio1_wlan3"].vlan == 208
    assert c.radios.config(key)[1]["channel"] == 6 and c.radios.config(key)[2]["power"] == 17
    assert c.radios.config(key)[2]["channel"] == 44 and len(c.profiles.get("Lab")) == 3
    path = live / "tpac-state.json"
    original = (snapshot / path.name).read_bytes()
    if phase == "extended":
        from tpac import wifi_profile as wp, migration
        assert not migration.inspect(live)["review"]
        assert not migration.inspect(live)["rewrite_required"]
        defaults = {"radio1_wlan1": dict(encoding="utf-8", mac_mode="off", mac_list=[])}
        assert migration.report({"default": defaults}, {}, {}, {})["rewrite_required"]
        extra = migration.report({}, {"example": {"radio1_wlan8": {}}},
                                 {"good": {"example": {"1": {"channel": 0}}}}, {"timers": {"example": {}}})
        assert extra["pending"] and extra["review"] == ["local_channel", "slot8"]
        mac = "02:00:00:00:00:01"
        wlans = {"radio1_wlan3": wp.WifiNetwork("访客", "test-wifi", encoding="gbk",
                                               mac_mode="allow", mac_list=(mac,)),
                 "radio2_wlan2": wp.WifiNetwork("private", "test-wifi", mac_list=(mac,))}
        c.profiles.save("Review", wlans)
        c._device_networks[key] = wlans
        c._save_state()
        report = migration.inspect(live)
        assert report["review"] == ["admission", "encoding"]
        cli = subprocess.run([sys.executable, "-I", "-B", migration.__file__, str(live)], capture_output=True)
        assert cli.returncode == 1 and json.loads(cli.stdout) == report
        assert mac not in json.dumps(report) and "test-wifi" not in json.dumps(report)
        again = make_controller(live)
        assert again.profiles.get("Review") == again._device_networks[key] == wlans
        assert not again._device_networks[key]["radio1_wlan3"].permits("02:00:00:00:00:02")
        return
    if phase == "upgrade":
        from tpac import migration
        before = {f.name:f.read_bytes() for f in snapshot.glob("*.json")}
        assert not migration.inspect(snapshot)["review"]
        cli = subprocess.check_output([sys.executable, "-I", "-B", migration.__file__, str(snapshot)])
        assert json.loads(cli) == migration.inspect(snapshot)
        assert before == {f.name:f.read_bytes() for f in snapshot.glob("*.json")}
        assert (live / "tpac-profiles.json").read_bytes() == before["tpac-profiles.json"]
        assert not c.operations._error and c.operations.rev == 0
        preview = c.operations.request("preview", dict(revision=0))
        assert not preview["rows"][0]["steps"]
        c.operations.tick()
        assert not c.operations.state["jobs"] and path.read_bytes() == original
        group = dict(kind="groups", id="lab", value=dict(name="Test", members=[key]))
        plan = c.operations.request("preview", dict(revision=0, changes=[group]))
        c.operations.request("save", dict(preview=plan["id"]))
        assert c.operations.rev == 1
        shutil.copytree(live, "backup04")
    elif phase == "rollback":
        assert "operations_v1" in json.loads(path.read_bytes())
    elif phase == "restore":
        assert c.operations.rev == 0
        restored = make_controller(Path("backup04"))
        assert restored.operations.rev == 1
        assert restored.operations.cfg["groups"]["lab"]["members"] == [key]
    c._save_state()
    now = json.loads(path.read_bytes())
    for field, value in json.loads(original).items():
        assert field in now and now[field] == value, field
    assert (live / "tpac-profiles.json").read_bytes() == (snapshot / "tpac-profiles.json").read_bytes()
    if phase == "rollback":
        assert "operations_v1" not in now


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run the upgrade checks with Python assertions enabled")
    if len(sys.argv) == 1:
        for release in ("v0.3.1", "v0.3.4"):
            exercise(release)
    elif len(sys.argv) == 3 and sys.argv[1] in ("seed", "upgrade", "rollback", "restore", "extended", "reject"):
        check(*sys.argv[1:])
    else:
        raise SystemExit("Run without arguments from a clone with local 0.3 release tags.")
