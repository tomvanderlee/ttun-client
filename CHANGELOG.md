# Changelog

## 3.0.1 (unreleased)

- `--to` accepts IPv6 addresses without brackets, for example `--to ::1`.

## 3.0.0 (unreleased)

### Added

- Optional sign-in when the server asks for it. `ttun` opens your browser the first time you
  connect, signs in at the server's OpenID Connect provider, and keeps the login. It refreshes
  the login before it connects, and several terminals that share one login do not get in each
  other's way. Logins are stored per server in `authentication.ini`.
- Machine login for containers and CI without a browser: set `TTUN_CLIENT_ID` and
  `TTUN_CLIENT_SECRET` (client credentials). Nothing is stored on disk.
- The first time you run `ttun` in a terminal without a server set, it asks for the server
  hostname and saves it in `config.ini`.
- Clear messages when a tunnel cannot be opened or drops: access denied, identity provider not
  reachable, client too old, server too old. `ttun` exits with code 1 when the tunnel drops.

### Changed

- A 3.x client needs a 3.x server and the other way around (the major version is checked).
- `config.ini` is no longer created at start-up, and a missing or read-only config directory
  is fine.
- `TTUN_SERVER_USING_SSL` accepts `True` and `true` alike.

## 2.4.1 (2026-06-30)

- The request inspector can filter on subdomain.

## 2.4.0 (2026-06-10)

- One session can open several subdomains (repeat `-s`).

## 2.3.0 (2026-04-03)

- Upgraded the libraries.

## 2.2.0 (2025-10-17)

- The inspector shows a JSON view of encoded parameters.

## 2.1.0 – 2.1.1 (2024-08-30 – 2024-09-04)

- WebSocket traffic can be proxied through a tunnel, and the inspector has a new interface.
- Updated the libraries.

## 2.0.0 – 2.0.2 (2023-06-08 – 2024-02-20)

- Faster proxying, and removed leftover debug output.
- Fixed the content length.

## 1.6.0 (2022-12-19)

- Added `-H` / `--header` to send headers with each request to the proxied server.

## 1.5.0 – 1.5.2 (2022-11-18 – 2022-12-14)

- Added `--to` to proxy to another host, and a lost connection is handled gracefully.
- Fixed resending a request.

## 1.4.0 – 1.4.1 (2022-02-16 – 2022-05-06)

- The inspector shows a timestamp for each request.
- Fixed an encoding problem.

## 1.3.0 – 1.3.3 (2022-02-12)

- Search and filter requests in the inspector, including by HTTP method.

## 1.2.0 – 1.2.3 (2022-01-25 – 2022-02-08)

- A new inspector interface with a dark mode.
- Headers are sent as a list of pairs, so repeated headers are kept.
- Fixed the JSON viewer and the rendering of content.

## 1.1.0 – 1.1.1 (2022-01-18 – 2022-01-20)

- The inspector shows the earlier requests of the session when it loads.
- Redirects are no longer followed.

## 1.0.0 – 1.0.1 (2022-01-11)

- First release.
- Fixed the headers tab in the inspector not being clickable.
