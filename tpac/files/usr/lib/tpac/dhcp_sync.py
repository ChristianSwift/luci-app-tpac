"""Manage only TPAC-owned dnsmasq options and DHCP match sections."""
import fcntl
import ipaddress
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

STATE = Path(os.environ.get("TPAC_STATE_DIR", "/etc/tpac"))
OWNED = STATE / "dhcp-managed.json"  # Preserve the original section|key|value format.
DNSMASQ = "/etc/init.d/dnsmasq"
# dnsmasq hex patterns match a prefix. Reject longer vendor strings too.
# The b suffix encodes 138 as one byte in option 55's list of option codes.
MATCHES = {
    "tpac_vendor": "60,54:50:2d:4c:49:4e:4b",
    "tpac_longer": "60,54:50:2d:4c:49:4e:4b:*",
    "tpac_capwap": "55,138b",
}
TAGS = "tag:tpac_vendor,tag:!tpac_longer,tag:tpac_capwap,"
SECTION = re.compile(r"[A-Za-z0-9_]+|@dhcp\[[0-9]+\]")


def uci(*args, optional=False, stage=None):
    cmd = ["uci", "-q", "-d", "\n"]
    if stage:
        cmd.extend(["-t", stage])
    res = subprocess.run([*cmd, *args], text=True, capture_output=True, timeout=5)
    if res.returncode and not optional:
        raise ValueError("DHCP configuration update failed")
    return res.stdout.rstrip("\n") if not res.returncode else ""


def get(key, default=""):
    return uci("get", key, optional=True) or default


def enabled(key):
    return get("tpac.main." + key, "1").lower() in ("1", "true", "yes", "on")


def controller_ip():
    override = get("tpac.main.controller_ip")
    if override:
        return override
    interface = get("tpac.main.interface", "br-lan")
    res = subprocess.run(["ip", "-4", "-o", "addr", "show", "dev", interface],
                         text=True, capture_output=True, timeout=4)
    match = re.search(r"\binet ([0-9.]+)/", res.stdout)
    return match[1] if match else ""


def read_owned():
    if not OWNED.exists():
        return {}
    result = {}
    for line in OWNED.read_text().splitlines():
        fields = line.split("|", 2)
        if len(fields) != 3:
            raise ValueError("Invalid DHCP ownership record")
        section, key, value = fields
        if not ((section == "@match" and MATCHES.get(key) == value)
                or (SECTION.fullmatch(section) and key in ("60", "138")
                    and value.removeprefix(TAGS).startswith(key + ","))):
            raise ValueError("Invalid DHCP ownership record")
        result[section, key] = value
    return result


def write_owned(values):
    if not values:
        OWNED.unlink(missing_ok=True)
        return
    with tempfile.NamedTemporaryFile("w", dir=STATE, delete=False) as f:
        for (section, key), value in sorted(values.items()):
            f.write(f"{section}|{key}|{value}\n")
    os.replace(f.name, OWNED)


def desired(scope, networks, ip, vendor):
    if scope not in ("tag", "network"):
        raise ValueError("Invalid DHCP scope")
    try:
        ipaddress.IPv4Address(ip)
    except ValueError as exc:
        raise ValueError("controller IP unresolved") from exc
    if not re.fullmatch(r"[A-Za-z0-9_. -]{1,64}", vendor):
        raise ValueError("Invalid DHCP vendor class")
    target = {}
    if scope == "tag":
        target.update({("@match", k): v for k, v in MATCHES.items()})
    for name in networks:
        prefix = TAGS if scope == "tag" else ""
        target[name, "138"] = prefix + "138," + ip
        target[name, "60"] = prefix + "60," + vendor
    return target


def option_code(value):
    tokens = value.split(",")
    while tokens and tokens[0].startswith(("tag:", "net:")):
        tokens.pop(0)
    if not tokens:
        return ""
    code = tokens[0].strip().removeprefix("option:")
    return {"vendor-class": "60", "capwap-ac": "138"}.get(code, code)


def plan(old, target, current, forced, matches, globals_=()):
    """Preflight all sections before touching UCI. Never adopt a foreign value."""
    operations, owned = [], {}
    tagged = ("@match", "tpac_vendor") in target
    for key, rule in MATCHES.items():
        ref = ("@match", key)
        if ref not in target and ref not in old:
            continue
        existing = matches.get(key)
        if existing is not None and (ref not in old or existing != rule):
            raise ValueError("DHCP tag name already in use")
        if ref in target:
            if existing is None:
                operations.extend([("set", f"dhcp.{key}=match"),
                                   ("set", f"dhcp.{key}.networkid={key}"),
                                   ("set", f"dhcp.{key}.match={rule}")])
            owned[ref] = rule
        elif existing is not None:
            operations.append(("delete", "dhcp." + key))

    for name, values in current.items():
        for key in ("138", "60"):
            ref = (name, key)
            wanted, before = target.get(ref), old.get(ref)
            if wanted:
                for value in [*values, *forced.get(name, []), *globals_]:
                    if option_code(value) != key:
                        continue
                    if value == before and value in values and value not in forced.get(name, []) and value not in globals_:
                        continue
                    if tagged and value != wanted:
                        raise ValueError("Conflicting DHCP options prevent AP-only delivery")
                    if key == "138" and value != wanted:
                        raise ValueError(f"refusing to overwrite foreign dhcp option 138 in section {name}")
            if before and before != wanted and before in values:
                operations.append(("del_list", f"dhcp.{name}.dhcp_option={before}"))
            if wanted:
                if wanted not in values:
                    operations.append(("add_list", f"dhcp.{name}.dhcp_option={wanted}"))
                if wanted not in values or before == wanted:
                    owned[ref] = wanted
    return operations, owned


def sync(action):
    old = read_owned()
    assist = enabled("dhcp_assist")
    scope = get("tpac.main.dhcp_scope", "network")
    ip = controller_ip()
    vendor = "TP-LINK" if scope == "tag" else get("tpac.main.dhcp_vendor_class", "TP-LINK")
    networks = list(dict.fromkeys(get("tpac.main.dhcp_network", "lan").splitlines()))
    active = action != "cleanup" and assist
    if active and any(not SECTION.fullmatch(n) for n in networks):
        raise ValueError("Invalid DHCP network")
    names = sorted(set(networks if active or action == "status" else []) |
                   {s for s, k in old if s != "@match"})
    current, forced = {}, {}
    for n in names:
        if not SECTION.fullmatch(n) or get("dhcp." + n) != "dhcp":
            if active and n in networks and action != "status":
                raise ValueError("Invalid DHCP network")
            continue
        current[n] = get(f"dhcp.{n}.dhcp_option").splitlines()
        forced[n] = get(f"dhcp.{n}.dhcp_option_force").splitlines()
    matches = {}
    for k in MATCHES:
        kind = get(f"dhcp.{k}")
        if kind:
            keys = {line.split("=", 1)[0] for line in uci("show", "dhcp." + k).splitlines()}
            valid = (kind == "match" and get(f"dhcp.{k}.networkid") == k and
                     keys == {f"dhcp.{k}", f"dhcp.{k}.networkid", f"dhcp.{k}.match"})
            matches[k] = get(f"dhcp.{k}.match") if valid else ""
    target = desired(scope, networks, ip, vendor) if active else {}
    if uci("changes", "dhcp"):
        raise ValueError("Apply pending DHCP changes first")
    globals_ = []
    if active:
        for line in uci("show", "dhcp").splitlines():
            name, _, value = line.partition("=")
            if value == "dnsmasq":
                for opt in ("dhcp_option", "dhcp_option_force"):
                    globals_.extend(get(name + "." + opt).splitlines())
            if scope == "tag" and name.endswith(".networkid") and value.strip("'") in MATCHES:
                if name != "dhcp." + value.strip("'") + ".networkid":
                    raise ValueError("DHCP tag name already in use")
    operations, owned = plan(old, target, current, forced, matches, globals_)
    if action == "status":
        managed = [dict(section=s, key=k, value=v) for (s, k), v in old.items() if s != "@match"]
        applied = (assist and not operations and all(n in current for n in networks)
                   and not (STATE / ".dhcp-reload-pending").exists())
        print(json.dumps(dict(ok=True, dhcp_assist=assist, scope=scope, vendor_class=vendor,
                              applied=applied,
                              controller_ip=ip, managed=managed,
                              networks=[dict(section=n, dhcp_option=current.get(n, [])) for n in networks])))
        return
    if operations:
        # A failed operation cannot leak partially staged changes into LuCI.
        with tempfile.TemporaryDirectory(prefix="tpac-dhcp-") as stage:
            for op in operations:
                uci(*op, stage=stage)
            if uci("changes", "dhcp"):
                raise ValueError("Apply pending DHCP changes first")
            expected = uci("export", "dhcp", stage=stage)
            uci("commit", "dhcp", stage=stage)
            if uci("export", "dhcp") != expected:
                raise ValueError("DHCP configuration update failed")
    if owned != old:
        write_owned(owned)
    retry = STATE / ".dhcp-reload-pending"
    if (operations or retry.exists()) and Path(DNSMASQ).exists():
        retry.touch(mode=0o600)
        if subprocess.call([DNSMASQ, "reload"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL):
            raise ValueError("dnsmasq reload/restart failed")
        retry.unlink(missing_ok=True)
    print("synced " + scope if active else "owned options revoked")


def main():
    action = sys.argv[1] if len(sys.argv) > 1 else "sync"
    if action not in ("sync", "cleanup", "status"):
        raise ValueError("usage: tpac-dhcp-sync [sync|cleanup|status]")
    STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (STATE / ".dhcp-sync.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        sync(action)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        sys.exit(str(exc))
