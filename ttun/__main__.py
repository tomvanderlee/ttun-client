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
        print(
            "Please set the server hostname with --server, TTUN_SERVER_HOSTNAME "
            f"or in {config_file}",
            file=sys.stderr,
        )
        sys.exit(1)  # Generic error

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
