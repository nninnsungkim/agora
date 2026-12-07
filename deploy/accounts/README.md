# Account server on your own host

Build the frontend from the source distribution using the root README. The included Caddy and systemd examples expect Linux and one dedicated Agora worker. Use HTTPS, a stable hostname, a dedicated service identity and persistent volumes for the family store and separate operations database.

Keep credentials and deployment values in the service environment. Set the origin and provide the support, privacy and corresponding-source links via the settings in `../../.env.example`. Give the service account access to its own Codex CLI and provider credentials. Keep the reverse proxy boundary, recovery journal and spending limits in place. To check the configured account paths without a model turn, use `python scripts/start-account-app.py --check`.

Use test families first. Before opening registration, verify consent and provider handling for your deployment, back up the store, and practice restoring into an isolated volume. Run signed desktop release checks on the target platforms. A source checkout contains no production credentials, install signing material or approved public service configuration.
