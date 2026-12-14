import asyncio
import logging
import os
import re
import sys
from argparse import ArgumentDefaultsHelpFormatter
from argparse import ArgumentParser
from argparse import BooleanOptionalAction
from asyncio import FIRST_EXCEPTION
from asyncio.exceptions import CancelledError
from asyncio.exceptions import TimeoutError
from typing import Tuple

from ttun.auth import AuthenticationError
from ttun.client import Client
from ttun.close_codes import TunnelClosedError
from ttun.inspect_server import Server
from ttun.settings import config_file
from ttun.settings import save_server
from ttun.settings import SERVER_HOSTNAME
from ttun.settings import SERVER_USING_SSL

logging.basicConfig(encoding="utf-8")
logging.getLogger("asyncio").setLevel(os.environ.get("LOGGING_LEVEL", "NOTSET"))
logging.getLogger("websockets").setLevel(os.environ.get("LOGGING_LEVEL", "NOTSET"))

inspect_queue = asyncio.Queue()


header_regex = re.compile(r"(?P<header>\w+)")


def header(v) -> Tuple[str, str]:
    name, *value = v.split(":")
    return name.strip(), ":".join(value).strip()


def ask_server(default_ssl: bool) -> Tuple[str, bool]:
    """Ask for the ttun server and save it, so later runs do not ask again."""
    print(f"No ttun server is set yet. It will be saved in {config_file}.")

    while True:
        answer = input("TTUN server hostname: ").strip()
        scheme, separator, rest = answer.partition("://")
        hostname = (rest if separator else answer).split("/")[0]
        if hostname:
            break

    if scheme in ("http", "https") and separator:
        using_ssl = scheme == "https"
    else:
        reply = input(f"Use SSL? [{'Y/n' if default_ssl else 'y/N'}] ").strip().lower()
        using_ssl = reply in ("y", "yes") if reply else default_ssl

    try:
        save_server(hostname, using_ssl)
    except OSError as e:
        print(
            f"Could not save to {config_file}: {e}. Using it for this run only.",
            file=sys.stderr,
        )

    return hostname, using_ssl


def main():
    parser = ArgumentParser(prog="ttun", formatter_class=ArgumentDefaultsHelpFormatter)
    parser.add_argument("port", help="The local port to expose")
    parser.add_argument(
        "--server",
        # default=f'{"wss" if SERVER_USING_SSL else "ws"}://{SERVER_HOSTNAME}',
        default=os.environ.get('TTUN_SERVER', SERVER_HOSTNAME),
        help="The hostname of the ttun server",
    )
    parser.add_argument('--server-using-ssl', default=SERVER_USING_SSL, action=BooleanOptionalAction)
    parser.add_argument(
        "-s",
        "--subdomain",
        default=None,
        help="The subdomain of the ttun tunnel",
        action="append",
    )
    parser.add_argument(
        "-t",
        "--to",
        default="127.0.0.1",
        help="The host to proxy the request to",
    )
    parser.add_argument(
        "--https",
        help="Use this if the proxied server uses https",
        action=BooleanOptionalAction,
        default=False,
    )

    parser.add_argument(
        "-H",
        "--header",
        help='A header to send with each request to the proxied server. Should be in the format of "<header>: <value>" You can add multiple.',
        action="append",
        type=header,
    )

    args = parser.parse_args()

    if not args.server:
        if not sys.stdin.isatty():
            print(
                "Please set the server hostname with --server, TTUN_SERVER_HOSTNAME "
                f"or in {config_file}",
                file=sys.stderr,
            )
            sys.exit(1)  # Generic error

        try:
            args.server, args.server_using_ssl = ask_server(args.server_using_ssl)
        except EOFError:
            print()
            sys.exit(1)  # Generic error
        except KeyboardInterrupt:
            print()
            sys.exit(130)  # 128 + SIGINT (2)

    client = Client(
        port=args.port,
        subdomains=args.subdomain,
        server=args.server,
        using_ssl=args.server_using_ssl,
        to=args.to,
        https=args.https,
        headers=args.header,
    )

    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)

    try:
        loop.run_until_complete(client.connect())
    except (AuthenticationError, TunnelClosedError) as e:
        print(e, file=sys.stderr)
        sys.exit(1)  # Generic error
    except KeyboardInterrupt:
        sys.exit(130)  # 128 + SIGINT (2)

    def print_info(server: Server):
        print("Tunnel created:")

        for url in client.config["urls"]:
            print(f"{url} -> {client.proxy_origin}")

        print("")
        print(f"Inspect requests:")
        print(f"http://localhost:{server.port}")

    server = Server(
        config=client.config,
        on_resend=client.resend,
        on_started=print_info,
    )

    tasks = {loop.create_task(client.handle_messages()), loop.create_task(server.run())}

    try:
        done, pending = loop.run_until_complete(
            asyncio.wait(tasks, return_when=FIRST_EXCEPTION)
        )
        for task in pending:
            task.cancel()
        loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))

        for task in done:
            if task.exception() is not None:
                print(task.exception(), file=sys.stderr)
        sys.exit(1)
    except (CancelledError, TimeoutError) as e:
        print(e)
        for task in tasks:
            task.cancel()
        loop.close()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
