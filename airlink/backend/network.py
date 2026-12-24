"""Network manager: LAN IP detection and network-related helpers.

AirLink binds to the LAN interface only. It never opens ports to the public
internet. The detected IPv4 address is the one reachable on the local Wi-Fi
router (the same subnet as the iPhone).
"""

from __future__ import annotations

import socket
from typing import Optional


def get_lan_ipv4() -> str:
    """Return the best-guess LAN IPv4 address of this machine.

    Strategy:
    1. Open a UDP socket to a public (but unreachable) address and read the
       local interface address the OS selects. This gives the address used
       to reach the local network.
    2. Fall back to the hostname's resolved address.
    3. Fall back to 127.0.0.1 if nothing else works.
    """
    candidate: Optional[str] = None
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            # 10.255.255.255 is not routable but forces a local interface pick.
            s.connect(("10.255.255.255", 1))
            candidate = s.getsockname()[0]
    except OSError:
        candidate = None

    if candidate and not candidate.startswith("127."):
        return candidate

    try:
        fallback = socket.gethostbyname(socket.gethostname())
        if fallback and not fallback.startswith("127."):
            return fallback
    except OSError:
        pass

    return "127.0.0.1"


def is_private_ipv4(ip: str) -> bool:
    """Return True if ``ip`` is a RFC1918 private address."""
    return (
        ip.startswith("10.")
        or ip.startswith("172.16.")
        or ip.startswith("192.168.")
        or ip == "127.0.0.1"
    )


def is_port_available(host: str, port: int) -> bool:
    """Return True if ``port`` is free on ``host``."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(1)
            return s.connect_ex((host, port)) != 0
    except OSError:
        return False


WINDOWS_FIREWALL_INSTRUCTIONS = """
AirLink Windows Firewall Setup
==============================
AirLink listens on your local Wi-Fi network only. Windows may block inbound
connections from other devices (such as an iPhone) unless the port is allowed.

1. Open "Windows Defender Firewall with Advanced Security".
2. Select "Inbound Rules" -> "New Rule...".
3. Choose "Port" -> "TCP" -> specific local ports: <PORT>.
4. Allow the connection.
5. Apply to: Domain, Private, and Public profiles (restrict to Private if you
   only use trusted home Wi-Fi).
6. Name the rule "AirLink" and finish.

Alternatively, allow the Python executable (python.exe) through the firewall
under "Allow an app through Windows Firewall".

Note: AirLink binds to 0.0.0.0 so devices on the same LAN can connect, but it
does NOT expose anything to the public internet. Your router's NAT provides
the primary boundary.
"""
