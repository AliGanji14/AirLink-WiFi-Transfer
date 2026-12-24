"""Authentication/authorization dependencies for API routes.

Security model:
- Requests arriving from the host machine (127.0.0.1 / ::1) are trusted as
  the local dashboard and need no token.
- LAN requests must present a valid session token (Bearer header, `token`
  query parameter, or the `airlink_token` cookie). This covers Safari
  downloads that cannot attach an Authorization header.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Optional

from fastapi import Depends, HTTPException, Request, status

from ..deps import Managers, get_managers

LOCAL_HOSTS = {"127.0.0.1", "::1", "localhost", "testclient"}


@dataclass
class AuthContext:
    device_id: Optional[int]
    is_local: bool
    ip_address: str


def client_ip(request: Request) -> str:
    if request.client and request.client.host:
        return request.client.host
    return ""


def is_local_request(request: Request) -> bool:
    return client_ip(request) in LOCAL_HOSTS


def extract_token(request: Request) -> Optional[str]:
    auth_header = request.headers.get("authorization")
    if auth_header and auth_header.lower().startswith("bearer "):
        return auth_header[7:].strip()
    query_token = request.query_params.get("token")
    if query_token:
        return query_token
    cookie_token = request.cookies.get("airlink_token")
    if cookie_token:
        return cookie_token
    return None


def require_auth(
    request: Request,
    mgrs: Annotated[Managers, Depends(get_managers)],
) -> AuthContext:
    """Authorize a request as local dashboard or paired LAN device."""
    ip = client_ip(request)
    if is_local_request(request):
        # Local dashboard may still carry a token; associate if valid.
        token = extract_token(request)
        device_id = mgrs.auth.verify_session_token(token) if token else None
        return AuthContext(device_id=device_id, is_local=True, ip_address=ip)

    token = extract_token(request)
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required. Pair this device first.",
        )
    device_id = mgrs.auth.verify_session_token(token)
    if device_id is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired session token",
        )
    mgrs.auth.record_seen(device_id, ip)
    return AuthContext(device_id=device_id, is_local=False, ip_address=ip)


def require_local(
    request: Request,
    mgrs: Annotated[Managers, Depends(get_managers)],
) -> AuthContext:
    """Only allow requests from the host machine itself."""
    if not is_local_request(request):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This endpoint is only available on the host machine",
        )
    return AuthContext(device_id=None, is_local=True, ip_address=client_ip(request))
