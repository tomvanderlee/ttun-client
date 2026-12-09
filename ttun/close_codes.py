from websockets.exceptions import ConnectionClosed

POLICY_VIOLATION = 1008
TRY_AGAIN_LATER = 1013
CLIENT_TOO_OLD = 4000
CLIENT_TOO_NEW = 4001


class TunnelClosedError(Exception):
    """The tunnel was closed; the message is meant to be shown to the user."""


def describe_close(e: ConnectionClosed) -> str:
    # rcvd is None when the connection dropped without a close frame
    if e.rcvd is None:
        return "Connection to the server was lost."

    code, reason = e.rcvd.code, e.rcvd.reason

    if code == CLIENT_TOO_OLD:
        return (
            "Your ttun client is too old for this server. "
            "Upgrade it: pip install -U ttun"
        )
    if code == CLIENT_TOO_NEW:
        return (
            "This server is older than your ttun client. "
            "Upgrade the server to the same major version."
        )
    if code == POLICY_VIOLATION:
        return "Access denied. Your stored login was removed."
    if code == TRY_AGAIN_LATER:
        return "The server could not verify your access right now. Try again later."

    return f"Tunnel closed by the server (code {code}: {reason or 'no reason given'})."
