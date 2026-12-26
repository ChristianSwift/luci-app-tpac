"""Resolve an rpcd login without keeping the session ID in TPAC state."""
from dataclasses import dataclass
import json
import re
import subprocess


@dataclass(frozen=True)
class Login:
    operator: str


def fields(origin):
    if isinstance(origin, Login):
        return dict(source="luci", operator=origin.operator)
    # A bearer token authenticates a service, not a named user.
    return dict(source=origin, operator=origin)


def origin(data):
    sid = data.get("ubus_rpc_session")
    if not isinstance(sid, str) or not re.fullmatch("[a-f0-9]{32}", sid) or not int(sid, 16):
        return "isapi"
    try:
        args = json.dumps(dict(ubus_rpc_session=sid, keys=["username"]))
        result = subprocess.run(["/bin/ubus", "-S", "call", "session", "get", args],
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=2, check=True)
        username = json.loads(result.stdout)["values"]["username"]
        if (isinstance(username, str) and 0 < len(username) <= 64 and username.isprintable()
                and username.strip() == username and sid not in username):
            return Login(username)
    except (OSError, subprocess.SubprocessError, KeyError, ValueError, TypeError):
        pass
    return "isapi"
