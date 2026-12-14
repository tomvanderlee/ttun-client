# TTUN Client

[![Deploy](https://github.com/tomvanderlee/ttun-client/actions/workflows/python-publish.yml/badge.svg)](https://github.com/tomvanderlee/ttun-client/actions/workflows/python-publish.yml)

Expose a local port to the internet via your selfhosted
[TTUN Server](https://github.com/tomvanderlee/ttun-server).

## Installing

```sh
pip install ttun
```

Needs Python 3.10 or newer, and a TTUN server to connect to.

## Running

Expose a local port, for example an app on port 8000:

```sh
ttun 8000
```

The first time, ttun asks for your server's hostname and saves it in
`~/.config/ttun-client/config.ini`, so you only enter it once. Use the
server's hostname, not its IP address.

ttun prints the public URL, and the address of the request inspector
(`http://localhost:4040`). Handy options:

- `-s my-demo` picks the subdomain, so the URL stays the same.
- `-t other-host` forwards to another host than your own machine.
- `--help` lists the rest.

To set the server without being asked, for example in a container or a CI job,
use the `TTUN_SERVER_HOSTNAME` environment variable or `--server`.

## Logging in

If your server asks for a login, ttun opens your browser the first time you
connect. After that it remembers you. The identity provider's OIDC client must
be a _public_ client that allows `http://127.0.0.1:<port>/callback` as a
redirect URI. The server admin sets that up.

If the server does not ask for a login, nothing changes: just run `ttun`.

## Running without a browser

On a machine with no browser, such as a CI job or a container, ttun can log in
with a client ID and client secret instead (the OAuth client credentials flow).
Ask the server admin for them, and set:

```sh
TTUN_CLIENT_ID=<client id>
TTUN_CLIENT_SECRET=<client secret>
```

ttun then needs no browser and stores nothing on disk. Treat the secret like a
password.

## Developing

```sh
uv sync
yarn install
yarn build
uv run python -m ttun <port>
```

Check your changes with `pre-commit run --all-files` and `yarn typecheck`.
