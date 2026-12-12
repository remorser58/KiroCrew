"""The host checks a private desktop must pass before it starts (``private_desktop_host``).

Every system path is a file under ``tmp_path``. "Root-owned chain" is the module's
``secure_chain``, replaced by a predicate that refuses the paths a test marks unsafe,
because a test cannot make a root-owned file. The platform, the uid, the supervisor's
pidfd probe and the sandbox predicates are patched per test, so the rows run on any
host; the folder rows read POSIX mode bits and are skipped on Windows, where the
private desktop does not exist.
"""

from __future__ import annotations

import importlib
import os
import sys
from pathlib import Path

import pytest

from kiro_crew import (
    platform_compat,
    sandbox_spawn,
    sandbox_tiers,
    sandbox_unavailable,
    supervised_tree,
)
from kiro_crew.computer_use import backend as backend_mod
from kiro_crew.computer_use.types import PLATFORM_LINUX, PLATFORM_MACOS
from kiro_crew.testing.ids import UNALLOCATABLE_PID

_POSIX_ONLY = pytest.mark.skipif(
    sys.platform == "win32", reason="the folder check reads POSIX mode bits and owners"
)

STOCK_A11Y_CONFIG = """<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-BUS Bus Configuration 1.0//EN"
 "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<busconfig>
  <type>accessibility</type>
  <servicedir>{servicedir}</servicedir>
  <auth>EXTERNAL</auth>
  <listen>unix:dir=/tmp</listen>
  <policy context="default">
    <allow user="root"/>
    <allow send_destination="*"/>
    <allow own="*"/>
  </policy>
  <limit name="max_incoming_bytes">1000000000</limit>
</busconfig>
"""

AL2023 = 'NAME="Amazon Linux"\nVERSION="2023"\nID="amzn"\nID_LIKE="fedora"\nVERSION_ID="2023"\n'
AL2 = 'NAME="Amazon Linux"\nVERSION="2"\nID="amzn"\nID_LIKE="centos rhel fedora"\nVERSION_ID="2"\n'
UBUNTU = 'NAME="Ubuntu"\nID=ubuntu\nID_LIKE=debian\nVERSION_ID="24.04"\n'
MINT = "NAME=Mint\nID=linuxmint\nID_LIKE='ubuntu debian'\n"
ALPINE = "NAME=Alpine\nID=alpine\n"


class FakeHost:
    """A ready host under *root*: every program, the schemas, both a11y configs."""

    def __init__(self, host, root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.host = host
        self.root = root
        self.unsafe: set[str] = set()
        self.bin = root / "usr/bin"
        self.bin.mkdir(parents=True)
        self.libexec = root / "usr/libexec"
        self.libexec.mkdir(parents=True)
        self.servicedir = root / "usr/share/dbus-1/accessibility-services"
        self.servicedir.mkdir(parents=True)
        self.xvfb = self._exe(self.bin / "Xvfb")
        self.dbus = self._exe(self.bin / "dbus-daemon")
        self.launcher = self._exe(self.libexec / "at-spi-bus-launcher")
        self.schemas = root / "usr/share/glib-2.0/schemas/gschemas.compiled"
        self.schemas.parent.mkdir(parents=True)
        self.schemas.write_bytes(b"GVariant")
        self.etc_config = root / "etc/at-spi2/accessibility.conf"
        self.share_config = root / "usr/share/defaults/at-spi2/accessibility.conf"
        self.share_config.parent.mkdir(parents=True)
        self.share_config.write_text(STOCK_A11Y_CONFIG.format(servicedir=self.servicedir))
        self.os_release = root / "etc/os-release"
        self.os_release.parent.mkdir(parents=True)
        self.os_release.write_text(AL2023)
        self.home = root / "crew"
        self.home.mkdir(mode=0o700)
        self.leaf = self.home / host.LEAF
        self.leaf.mkdir(mode=0o700)
        self.pids_seen: list[list[int]] = []
        self.unconfined: "int | None" = None

        def trusted(name: str) -> "str | None":
            path = self.bin / name
            return str(path) if path.exists() else None

        def unconfined_pid(pids) -> "int | None":
            self.pids_seen.append(list(pids))
            return self.unconfined

        monkeypatch.setattr(backend_mod, "platform_id_for_current_os", lambda: PLATFORM_LINUX)
        monkeypatch.setattr(host, "secure_chain", self._secure)
        monkeypatch.setattr(host, "LAUNCHER_CANDIDATES", (str(self.launcher),))
        monkeypatch.setattr(
            host, "A11Y_CONFIG_CANDIDATES", (str(self.etc_config), str(self.share_config))
        )
        monkeypatch.setattr(host, "SCHEMAS_COMPILED", str(self.schemas))
        monkeypatch.setattr(host, "OS_RELEASE", str(self.os_release))
        # A temp folder path is longer than the real budget; the budget has its own test.
        monkeypatch.setattr(host, "MAX_SOCKET_PATH_BYTES", 4096)
        monkeypatch.setattr(platform_compat, "trusted_system_bin_quiet", trusted)
        monkeypatch.setattr(platform_compat, "effective_uid", lambda: os.getuid())
        monkeypatch.setattr(supervised_tree, "can_stop_a_tree", lambda: True)
        monkeypatch.setattr(host, "_sandbox_in_effect", lambda: True)
        monkeypatch.setattr(sandbox_spawn, "unconfined_live_agent_pid", unconfined_pid)
        monkeypatch.setenv("KIROCREW_HOME", str(self.home))

    @staticmethod
    def _exe(path: Path) -> Path:
        path.write_bytes(b"#!/bin/sh\n")
        path.chmod(0o755)
        return path

    def _secure(self, path: Path) -> bool:
        text = os.path.realpath(path)
        unsafe = {os.path.realpath(bad) for bad in self.unsafe}
        return not any(text == bad or text.startswith(bad + os.sep) for bad in unsafe)

    def identity(self) -> "tuple[int, int]":
        identity = self.host.read_leaf_identity(self.leaf)
        assert identity is not None
        return identity

    def check(self, **kwargs):
        if "leaf_identity" not in kwargs:
            kwargs["leaf_identity"] = self.identity()
        return self.host.availability(**kwargs)


@pytest.fixture(name="host")
def host_fixture():
    """The module under test, imported here so a tree without it fails each test."""
    return importlib.import_module("kiro_crew.computer_use.private_desktop_host")


@pytest.fixture(name="fake")
def fake_fixture(host, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> FakeHost:
    if sys.platform == "win32":
        pytest.skip("the folder check reads POSIX mode bits and owners")
    return FakeHost(host, tmp_path / "sys", monkeypatch)


# ── A ready host ──────────────────────────────────────────────────────────────


def test_a_ready_host_starts_with_the_resolved_programs(host, fake: FakeHost) -> None:
    result = fake.check(live_pids=[UNALLOCATABLE_PID])
    assert result.ok and result.refusal == "" and not result.permanent
    assert result.missing == () and result.install_hint == ""
    assert result.programs == host.Programs(
        xvfb=os.path.realpath(fake.xvfb),
        dbus_daemon=os.path.realpath(fake.dbus),
        launcher=os.path.realpath(fake.launcher),
        a11y_config=str(fake.share_config),
    )
    assert fake.pids_seen == [[UNALLOCATABLE_PID]]


def test_the_launcher_prefers_the_etc_config_when_both_pass(fake: FakeHost) -> None:
    fake.etc_config.parent.mkdir(parents=True)
    fake.etc_config.write_text(STOCK_A11Y_CONFIG.format(servicedir=fake.servicedir))
    result = fake.check()
    assert result.ok and result.programs is not None
    assert result.programs.a11y_config == str(fake.etc_config)


# ── Refusals that need the owner to change the host or the gateway ────────────


@pytest.mark.parametrize("uid", [0, None])
def test_root_or_no_uid_is_refused_with_the_next_step(
    host, fake: FakeHost, monkeypatch, uid
) -> None:
    identity = fake.identity()
    monkeypatch.setattr(platform_compat, "effective_uid", lambda: uid)
    result = fake.check(leaf_identity=identity)
    assert (result.ok, result.refusal, result.permanent) == (False, host.REFUSED_ROOT, True)
    assert "regular user" in result.reason


def test_a_host_off_linux_is_refused(host, fake: FakeHost, monkeypatch) -> None:
    monkeypatch.setattr(backend_mod, "platform_id_for_current_os", lambda: PLATFORM_MACOS)
    result = fake.check()
    assert (result.refusal, result.permanent) == (host.REFUSED_NOT_LINUX, True)


def test_a_kernel_without_pidfd_is_refused(host, fake: FakeHost, monkeypatch) -> None:
    monkeypatch.setattr(supervised_tree, "can_stop_a_tree", lambda: False)
    assert fake.check().refusal == host.REFUSED_NO_PIDFD


def test_the_sandbox_out_of_effect_is_refused(host, fake: FakeHost, monkeypatch) -> None:
    monkeypatch.setattr(host, "_sandbox_in_effect", lambda: False)
    result = fake.check()
    assert (result.refusal, result.permanent) == (host.REFUSED_NO_SANDBOX, True)
    assert "agent.sandbox" in result.reason


@pytest.mark.parametrize("which", ["xvfb", "dbus", "launcher", "schemas"])
def test_a_program_others_could_replace_is_refused(host, fake: FakeHost, which: str) -> None:
    fake.unsafe.add(str(getattr(fake, which)))
    result = fake.check()
    assert (result.refusal, result.permanent) == (host.REFUSED_UNSAFE_PROGRAM, True)
    assert str(getattr(fake, which)) in result.reason


def test_a_linked_program_is_judged_by_its_target(host, fake: FakeHost, monkeypatch) -> None:
    elsewhere = fake.root / "home/user/bin"
    elsewhere.mkdir(parents=True)
    target = fake._exe(elsewhere / "Xvfb")
    fake.xvfb.unlink()
    fake.xvfb.symlink_to(target)
    fake.unsafe.add(str(elsewhere))
    assert fake.check().refusal == host.REFUSED_UNSAFE_PROGRAM


def test_a_too_long_data_home_is_refused_and_one_byte_less_is_not(
    host, fake: FakeHost, monkeypatch
) -> None:
    monkeypatch.setattr(host, "MAX_SOCKET_PATH_BYTES", 100)

    def leaf_of(total: int) -> Path:
        stem = total - len("/" + host.LEAF + "/" + host.LONGEST_SOCKET_TAIL)
        return Path("/" + "h" * (stem - 1)) / host.LEAF

    monkeypatch.setattr(host, "leaf_path", lambda: leaf_of(host.MAX_SOCKET_PATH_BYTES + 1))
    result = fake.check()
    assert (result.refusal, result.permanent) == (host.REFUSED_PATH_TOO_LONG, True)
    assert "101 of 100 bytes" in result.reason

    monkeypatch.setattr(host, "leaf_path", lambda: leaf_of(host.MAX_SOCKET_PATH_BYTES))
    # The budget passes; the folder that is not this one is what refuses now.
    assert fake.check().refusal == host.REFUSED_FOLDER_CHANGED


# ── The accessibility bus config ──────────────────────────────────────────────


@pytest.mark.parametrize(
    "extra,detail",
    [
        ("<include>/home/user/extra.conf</include>", "<include>"),
        ("<includedir>/home/user/conf.d</includedir>", "<includedir>"),
        ("<standard_session_servicedirs/>", "<standard_session_servicedirs>"),
        ('<policy context="default"><include>x.conf</include></policy>', "<include>"),
        ("<servicedir></servicedir>", "empty <servicedir>"),
        ("<servicedir>/no/such/folder</servicedir>", "not on a root-owned chain"),
    ],
    ids=["include", "includedir", "session_servicedirs", "nested", "empty", "absent_dir"],
)
def test_each_refused_element_refuses_the_config(
    host, fake: FakeHost, extra: str, detail: str
) -> None:
    text = STOCK_A11Y_CONFIG.format(servicedir=fake.servicedir)
    fake.share_config.write_text(text.replace("</busconfig>", extra + "\n</busconfig>"))
    assert detail in host.scan_a11y_config(str(fake.share_config))
    result = fake.check()
    assert (result.refusal, result.permanent) == (host.REFUSED_UNSAFE_A11Y_CONFIG, True)
    assert str(fake.share_config) in result.reason


def test_a_service_folder_others_could_change_refuses(host, fake: FakeHost) -> None:
    fake.unsafe.add(str(fake.servicedir))
    assert "not on a root-owned chain" in host.scan_a11y_config(str(fake.share_config))


def test_a_relative_service_folder_is_read_beside_the_config(host, fake: FakeHost) -> None:
    beside = fake.share_config.parent / "services"
    beside.mkdir()
    fake.share_config.write_text(STOCK_A11Y_CONFIG.format(servicedir="services"))
    assert host.scan_a11y_config(str(fake.share_config)) == ""
    fake.unsafe.add(str(beside))
    assert "not on a root-owned chain" in host.scan_a11y_config(str(fake.share_config))


@pytest.mark.parametrize(
    "body,detail",
    [
        ("<busconfig><type>accessibility", "not a valid bus config"),
        ("<config><type>accessibility</type></config>", "not a bus config"),
        ("<busconfig>" + " " * (64 * 1024) + "</busconfig>", "larger than"),
        (
            '<!DOCTYPE busconfig [<!ENTITY a "x">]><busconfig>&a;</busconfig>',
            "not a valid bus config",
        ),
    ],
    ids=["unparsable", "other_root", "oversize", "entity"],
)
def test_a_config_that_is_not_a_small_bus_config_refuses(
    host, fake: FakeHost, body: str, detail: str
) -> None:
    fake.share_config.write_text(body)
    assert detail in host.scan_a11y_config(str(fake.share_config))


def test_a_config_others_could_change_refuses(host, fake: FakeHost) -> None:
    fake.unsafe.add(str(fake.share_config))
    assert "not owned by root" in host.scan_a11y_config(str(fake.share_config))


def test_every_present_candidate_is_scanned(host, fake: FakeHost) -> None:
    """The launcher picks between the two itself, so a bad one refuses even beside a good one."""
    fake.etc_config.parent.mkdir(parents=True)
    fake.etc_config.write_text("<busconfig><include>/tmp/x.conf</include></busconfig>")
    assert fake.check().refusal == host.REFUSED_UNSAFE_A11Y_CONFIG
    fake.etc_config.write_text(STOCK_A11Y_CONFIG.format(servicedir=fake.servicedir))
    fake.share_config.write_text("<busconfig><includedir>/tmp/d</includedir></busconfig>")
    result = fake.check()
    assert result.refusal == host.REFUSED_UNSAFE_A11Y_CONFIG
    assert str(fake.share_config) in result.reason


# ── Refusals that clear after an install or on their own ──────────────────────


@pytest.mark.parametrize(
    "which,program,package",
    [
        ("xvfb", "Xvfb", "xorg-x11-server-Xvfb"),
        ("dbus", "dbus-daemon", "dbus-daemon"),
        ("launcher", "at-spi-bus-launcher", "at-spi2-core"),
        ("schemas", "GSettings schemas", "gsettings-desktop-schemas"),
    ],
)
def test_a_missing_program_names_it_and_its_package(
    host, fake: FakeHost, which: str, program: str, package: str
) -> None:
    getattr(fake, which).unlink()
    result = fake.check()
    assert (result.refusal, result.permanent) == (host.REFUSED_MISSING, False)
    assert result.missing == (program,)
    assert program in result.reason
    assert f"sudo dnf install -y {package} " in result.install_hint


def test_no_a11y_config_at_all_is_missing(host, fake: FakeHost) -> None:
    fake.share_config.unlink()
    result = fake.check()
    assert result.refusal == host.REFUSED_MISSING
    assert "accessibility bus config" in result.reason


def test_the_missing_programs_are_reported_under_any_refusal(
    host, fake: FakeHost, monkeypatch
) -> None:
    fake.xvfb.unlink()
    identity = fake.identity()
    monkeypatch.setattr(platform_compat, "effective_uid", lambda: 0)
    result = fake.check(leaf_identity=identity)
    assert result.refusal == host.REFUSED_ROOT
    assert result.missing == ("Xvfb",)
    assert "xorg-x11-server-Xvfb" in result.install_hint


# ── A launcher a start found keeping its bus outside the folder ───────────────


def test_a_launcher_whose_bus_was_outside_is_refused_for_good(host, fake: FakeHost) -> None:
    seen = host.file_identity(str(fake.launcher))
    assert seen and fake.check(refused_launcher="").ok
    result = fake.check(refused_launcher=seen)
    assert (result.ok, result.refusal, result.permanent) == (
        False,
        host.REFUSED_A11Y_BUS_OUTSIDE,
        True,
    )
    assert result.reason == host.ERR_A11Y_BUS_OUTSIDE.format(path=os.path.realpath(fake.launcher))


def test_the_refusal_outranks_one_that_clears(host, fake: FakeHost) -> None:
    fake.unconfined = UNALLOCATABLE_PID
    seen = host.file_identity(str(fake.launcher))
    result = fake.check(live_pids=[UNALLOCATABLE_PID], refused_launcher=seen)
    assert result.refusal == host.REFUSED_A11Y_BUS_OUTSIDE


def test_a_launcher_replaced_since_is_checked_again(host, fake: FakeHost) -> None:
    seen = host.file_identity(str(fake.launcher))
    fake.launcher.write_bytes(b"#!/bin/sh\n# a newer release\n")
    assert host.file_identity(str(fake.launcher)) != seen
    assert fake.check(refused_launcher=seen).ok


def test_a_file_that_cannot_be_read_has_no_identity(host, tmp_path: Path) -> None:
    assert host.file_identity(str(tmp_path / "gone")) == ""


def test_an_unconfined_live_session_is_refused(host, fake: FakeHost) -> None:
    fake.unconfined = UNALLOCATABLE_PID
    result = fake.check(live_pids=[UNALLOCATABLE_PID])
    assert (result.refusal, result.permanent) == (host.REFUSED_UNCONFINED_SESSION, False)


def test_an_unreadable_session_counts_as_unconfined(host, fake: FakeHost, monkeypatch) -> None:
    def boom(_pids):
        raise OSError("unreadable")

    monkeypatch.setattr(sandbox_spawn, "unconfined_live_agent_pid", boom)
    assert fake.check(live_pids=[UNALLOCATABLE_PID]).refusal == host.REFUSED_UNCONFINED_SESSION


def test_no_live_session_asks_nothing(fake: FakeHost) -> None:
    assert fake.check(live_pids=[]).ok
    assert fake.pids_seen == []


@_POSIX_ONLY
def test_a_folder_that_is_not_the_registered_one_is_refused(host, fake: FakeHost) -> None:
    identity = fake.identity()
    assert fake.check(leaf_identity=None).refusal == host.REFUSED_FOLDER_CHANGED
    fake.leaf.rename(fake.home / "moved-away")
    fake.leaf.mkdir(mode=0o700)
    replaced = fake.check(leaf_identity=identity)
    assert replaced.refusal == host.REFUSED_FOLDER_CHANGED
    assert not replaced.permanent
    assert str(fake.leaf) in replaced.reason


@_POSIX_ONLY
@pytest.mark.parametrize("shape", ["link", "open_mode", "file"])
def test_the_folder_must_be_this_accounts_private_directory(
    host, fake: FakeHost, tmp_path: Path, shape: str
) -> None:
    fake.leaf.rmdir()
    if shape == "link":
        real = tmp_path / "elsewhere"
        real.mkdir(mode=0o700)
        fake.leaf.symlink_to(real, target_is_directory=True)
    elif shape == "open_mode":
        fake.leaf.mkdir()
        fake.leaf.chmod(0o750)
    else:
        fake.leaf.write_text("")
    assert host.read_leaf_identity(fake.leaf) is None


# ── The sandbox predicate ─────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "mask,delegated,unsandboxed,expected",
    [
        (True, False, False, True),
        (False, False, False, False),
        (True, True, False, False),
        (True, False, True, False),
    ],
)
def test_the_sandbox_is_in_effect_only_with_the_mask_and_no_fallback(
    host, monkeypatch, mask, delegated, unsandboxed, expected
) -> None:
    modes: list[str] = []

    def applies(mode: str) -> bool:
        modes.append(mode)
        return mask

    monkeypatch.setattr(sandbox_tiers, "configured_sandbox_mode", lambda: "standard")
    monkeypatch.setattr(sandbox_spawn, "credential_mask_applies", applies)
    monkeypatch.setattr(sandbox_spawn, "spawn_delegates_masking", lambda: delegated)
    monkeypatch.setattr(sandbox_unavailable, "_allow_unsandboxed_exec", lambda: unsandboxed)
    assert host._sandbox_in_effect() is expected
    assert modes == ["standard"]


def test_an_unreadable_sandbox_state_is_not_in_effect(host, monkeypatch) -> None:
    def boom(_mode: str) -> bool:
        raise RuntimeError("probe failed")

    monkeypatch.setattr(sandbox_spawn, "credential_mask_applies", boom)
    assert host._sandbox_in_effect() is False


# ── The install hint ──────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "os_release,expected",
    [
        (AL2023, "sudo dnf install -y xorg-x11-server-Xvfb at-spi2-core "),
        (UBUNTU, "sudo apt install -y xvfb at-spi2-core "),
        (MINT, "sudo apt install -y xvfb at-spi2-core "),
        (AL2, "Install these programs with your system's package manager: Xvfb, "),
        (ALPINE, "Install these programs with your system's package manager: Xvfb, "),
        ("", "Install these programs with your system's package manager: Xvfb, "),
    ],
    ids=["al2023", "ubuntu", "ubuntu_like", "al2", "alpine", "absent"],
)
def test_the_hint_follows_the_os_release(host, os_release: str, expected: str) -> None:
    missing = (host.REQUIRED[0], host.REQUIRED[2])
    hint = host.install_hint(missing, os_release)
    assert expected in hint
    assert len(hint) <= 300


def test_the_hint_names_the_recommended_packages_too(host) -> None:
    assert "also recommended: at-spi2-atk dejavu-sans-fonts" in host.install_hint(
        host.REQUIRED, AL2023
    )
    assert "also recommended: libatk-adaptor fonts-dejavu-core" in host.install_hint(
        host.REQUIRED, UBUNTU
    )


def test_nothing_missing_needs_no_hint(host) -> None:
    assert host.install_hint((), AL2023) == ""


def test_the_longest_hint_fits_the_setup_field(host) -> None:
    for text in (AL2023, UBUNTU, ALPINE):
        assert len(host.install_hint(host.REQUIRED, text)) <= 300
