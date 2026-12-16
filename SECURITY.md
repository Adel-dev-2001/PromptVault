# Security Policy

## Supported versions

Fixes are applied to the `main` branch and the current `1.0.x` release.

## Reporting a vulnerability

If you find a security issue in PromptVault, please do not open a public GitHub issue with exploit details. Instead, report it privately through GitHub Security Advisories on the repository (`Security` -> `Advisories` -> `Report a vulnerability`), or contact the maintainer via [GitHub](https://github.com/Adel-dev-2001).

Include the steps to reproduce, the affected route or file, and the Python/Flask environment if relevant.

## Scope and threat model

PromptVault is designed as a single-user local tool. For optional authentication (`APP_PASSWORD`) and what is protected, see the [Security section of README.md](README.md#security).

The following are out of scope by design:

- Multi-user accounts, session isolation, or per-user permissions.
- Built-in rate limiting or brute-force throttling (handle this at a reverse proxy if exposed outside localhost).
- Malware scanning of uploaded image files beyond Pillow decoding and format/frame validation.

## Content Security Policy and dependency audits

The Flask server sets HTTP `Content-Security-Policy` headers (`script-src 'self'`, `img-src 'self' data: blob:`, no `'unsafe-inline'`, allowing external stylesheets and fonts only from `fonts.googleapis.com`, `fonts.gstatic.com`, and `cdnjs.cloudflare.com`), along with `X-Content-Type-Options: nosniff`, `X-Frame-Options: SAMEORIGIN`, `Referrer-Policy`, `Permissions-Policy`, and `Strict-Transport-Security` over HTTPS.

The hosted static demo (`index.html` and `404.html` on GitHub Pages) cannot send custom HTTP response headers, so it applies an equivalent `<meta http-equiv="Content-Security-Policy">` tag. Directives such as `frame-ancestors` and HSTS require HTTP headers and are not enforced by `<meta>` tags.

Runtime dependencies in `requirements.txt` are audited with `pip-audit` on every CI run and checked weekly by Dependabot. As of 2026-12-16, the direct packages pinned in `requirements.txt` and `requirements-dev.txt` had 0 known vulnerabilities reported via OSV (with full transitive checks handled by `pip-audit` in CI).
