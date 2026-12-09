# Agora

Agora helps families plan an inquiry, talk through it together, and look back on what their child thought through. In the project studio, children can build and revisit small web projects. The interface is available in English and Korean.

This repository includes the account server, parent app, live coaching, Codex workbench, Windows and macOS desktop build source, developer tests, and the full bilingual session catalog.

## Run a local preview

Use Python 3.11 or newer and Node 22 or newer. Run these commands from the repository root on Windows, macOS, or Linux:

```sh
python -m pip install -r requirements-family.txt -r requirements-voice.txt
npm --prefix companion-web ci
npm --prefix companion-web run build
python scripts/start-account-app.py --local --offline
```

Open [Agora on this computer](http://localhost:18076/account). Create a local parent account using test details, set up your family, then choose and save a plan. Use only test information in a development instance. Local provider calls are disabled by this command. Real microphone transcription, generated coaching and Codex builds require your own provider configuration and authorization.

## Work on Agora

- The account gateway and application behavior are in `src/`.
- The parent planning, live guidance and project studio views are built from `companion-web/` and `web/`.
- The Electron wrapper in `desktop/` opens the application at a configured origin. Use the [desktop build notes](desktop/README.md) for local builds.
- Read the [editorial guide](docs/Editorial_Voice.md) before changing wording or generation instructions.

```sh
python scripts/check-public-preview.py
node --test "web/*.test.mjs" "tests/*.test.mjs"
```

## License and hosting

Agora's original software and lessons are available under [AGPL-3.0-only](LICENSE). [Third-party notices](THIRD_PARTY.md) cover assets, lesson credits and dependencies with their own terms. Some archived evaluation checks require locally obtained source records. The public preview, bilingual catalog check and JavaScript tests run with the files in this repository.

If you host Agora with modifications, provide users with the corresponding source for the version they use, as required by section 13 of the license. Set `AGORA_ACCOUNT_SOURCE_URL` to the HTTPS download or release address for that source, including the build materials. The link appears in installation and help. Use the [public environment reference](.env.example) for configuration names.

See [CONTRIBUTING.md](CONTRIBUTING.md) for changes and [SECURITY.md](SECURITY.md) to report a security issue privately. This preview provides no hosted account, signing certificate, API credits, or provider data agreement.
