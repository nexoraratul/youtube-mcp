# Security Policy

## Reporting a vulnerability

Please report security issues privately via GitHub Security Advisories on this repository (Security tab -> Report a vulnerability). Do not open a public issue for vulnerabilities, and never include real API keys, tokens, or client secrets in a report.

## Good practices for operators

- Treat `MCP_ACCESS_TOKEN` and `CONNECT_SECRET` like passwords; never share them with end users (they create their own API keys).
- Rotate `CONNECT_SECRET` if you suspect a leak — this disconnects all stored connections.
- Revoke compromised user API keys from the home page; revocation takes effect immediately.
- Keep your Google OAuth client secret only in Vercel environment variables.
