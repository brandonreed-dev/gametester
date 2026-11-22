"""device-check: adb discovery without a fresh PATH, target parsing, readiness."""
from __future__ import annotations

import json
from types import SimpleNamespace

from testerd import cli
from testerd.device.probe import Adb, Check, DeviceTarget, ProbeReport, find_adb, find_emulator, probe


def _fake(outputs):
    def run(command, **_kwargs):
        key = tuple(command[1:])
        code, out, err = outputs.get(key, (1, "", f"unexpected: {key}"))
        return SimpleNamespace(returncode=code, stdout=out, stderr=err)

    return run


def test_find_adb_prefers_path_then_sdk_then_winget(tmp_path):
    assert find_adb(env={}, which=lambda _name: "C:/tools/adb.exe") == "C:/tools/adb.exe"

    sdk = tmp_path / "sdk"
    target = sdk / "platform-tools" / "adb.exe"
    target.parent.mkdir(parents=True)
    target.write_text("", encoding="utf-8")
    env = {"ANDROID_HOME": str(sdk), "USERPROFILE": str(tmp_path / "home")}
    assert find_adb(env=env, which=lambda _name: None) == str(target)

    winget = tmp_path / "local" / "Microsoft" / "WinGet" / "Packages"
    package = winget / "Google.PlatformTools_Microsoft.Winget.Source_8wekyb3d8bbwe" / "platform-tools"
    package.mkdir(parents=True)
    binary = package / "adb.exe"
    binary.write_text("", encoding="utf-8")
    env = {"LOCALAPPDATA": str(tmp_path / "local"), "USERPROFILE": str(tmp_path / "home")}
    assert find_adb(env=env, which=lambda _name: None) == str(binary)

    assert find_adb(env={"USERPROFILE": str(tmp_path / "home")}, which=lambda _name: None) is None


def test_find_emulator_uses_the_sdk_layout(tmp_path):
    sdk = tmp_path / "sdk"
    target = sdk / "emulator" / "emulator.exe"
    target.parent.mkdir(parents=True)
    target.write_text("", encoding="utf-8")
    env = {"ANDROID_SDK_ROOT": str(sdk), "USERPROFILE": str(tmp_path)}
    assert find_emulator(env=env, which=lambda _name: None) == str(target)


def test_adb_parses_version_and_device_states(tmp_path):
    fake = _fake(
        {
            ("version",): (0, "Android Debug Bridge version 1.0.41\nVersion 37.0.1-15733141\n", ""),
            ("devices", "-l"): (
                0,
                "List of devices attached\n"
                "emulator-5554\tdevice product:sdk model:Pixel_7\n"
                "R58M12345\tunauthorized\n"
                "\n",
                "",
            ),
        }
    )
    adb = Adb("adb", run=fake)

    version, problem = adb.version()
    assert version == "37.0.1-15733141"
    assert problem == ""
    targets = adb.devices()
    assert [target.serial for target in targets] == ["emulator-5554", "R58M12345"]
    assert targets[0].online is True
    assert targets[1].online is False


def _online_probe(tmp_path, *, opener=lambda _host, _port: True):
    fake = _fake(
        {
            ("version",): (0, "Android Debug Bridge version 1.0.41\nVersion 37.0.1\n", ""),
            ("devices", "-l"): (
                0,
                "List of devices attached\nemulator-5554\tdevice product:sdk model:Pixel\n\n",
                "",
            ),
            ("-s", "emulator-5554", "shell", "getprop", "ro.build.version.sdk"): (0, "34\n", ""),
            ("-s", "emulator-5554", "shell", "getprop", "ro.build.version.release"): (
                0,
                "14\n",
                "",
            ),
        }
    )
    return probe(adb=Adb("adb", run=fake), env={"USERPROFILE": str(tmp_path)}, opener=opener)


def test_online_device_and_open_endpoint_is_ready(tmp_path):
    report = _online_probe(tmp_path)

    assert report.ready is True
    assert report.adb_version == "37.0.1"
    assert [target.serial for target in report.online] == ["emulator-5554"]
    assert "API 34" in report.render()
    assert "RESULT: READY" in report.render()


def test_refused_endpoint_is_not_ready_but_names_the_flag(tmp_path):
    report = _online_probe(tmp_path, opener=lambda _host, _port: False)

    assert report.ready is False
    assert "-grpc 8554" in report.render()


def test_unauthorized_target_gets_the_rsa_hint(tmp_path):
    fake = _fake(
        {
            ("version",): (0, "Android Debug Bridge version 1.0.41\nVersion 37.0.1\n", ""),
            ("devices", "-l"): (0, "List of devices attached\nR58M12345\tunauthorized\n\n", ""),
        }
    )

    report = probe(adb=Adb("adb", run=fake), env={"USERPROFILE": str(tmp_path)}, opener=lambda *_: False)

    assert report.ready is False
    assert "RSA" in report.render()
    assert "API" not in report.render()


def test_missing_adb_reports_every_layer_and_stops(tmp_path):
    report = probe(env={"USERPROFILE": str(tmp_path)}, opener=lambda *_: False)

    assert report.ready is False
    names = [check.name for check in report.checks]
    assert names == ["adb", "device", "gRPC endpoint"]
    assert "WinGet" in report.render()


def test_cli_device_check_exits_by_readiness(monkeypatch, capsys):
    ready = ProbeReport(
        adb_path="adb",
        adb_version="37.0.1",
        emulator_path=None,
        avds=(),
        targets=(DeviceTarget("emulator-5554", "device"),),
        checks=[Check("adb", True, "37.0.1"), Check("device", True, "1 online")],
    )
    monkeypatch.setattr(cli, "probe_device", lambda **_kwargs: ready)
    assert cli.main(["device-check", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ready"] is True
    assert payload["targets"][0]["serial"] == "emulator-5554"

    idle = ProbeReport(
        adb_path="adb",
        adb_version="37.0.1",
        emulator_path=None,
        avds=(),
        targets=(),
        checks=[Check("adb", True, "37.0.1"), Check("device", False, "no devices")],
    )
    monkeypatch.setattr(cli, "probe_device", lambda **_kwargs: idle)
    assert cli.main(["device-check"]) == 1
    assert "RESULT: NOT READY" in capsys.readouterr().out
