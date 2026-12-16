# Contributing

Contributions and constructive feedback are welcome. Homelab Sentinel starts with one Linux server and a local-only default; avoid making optional cloud or privileged components mandatory.

## Development

1. Open an issue or discussion with the problem and proposed scope, using synthetic identifiers and data. For vulnerabilities, follow [SECURITY.md](SECURITY.md) instead.
2. Fork the repository and create a focused branch. Keep unrelated changes separate.
3. Add regression tests and update documentation for behavior changes.
4. Run the tests below and describe results and untested environments in your pull request.

From the repository root, with Python 3.11+ and Node.js 22+:

```sh
python3 -m unittest discover -s tests -v
node --test worker/test.mjs
```

The Python collector itself requires Linux. The full HTTPS integration test needs a fresh Linux snapshot and OpenSSL; see [Worker tests](worker/README.md). Never exercise the installer or privileged helper against an existing production deployment during development.

## Privacy and licensing

Use reserved example domains, synthetic host identifiers, and generated test credentials. Do not attach real tokens, addresses, configuration, logs or screenshots containing personal infrastructure information. Keep changes to trust boundaries explicit.

Submit only material you have the right to contribute under the project's [MIT license](LICENSE). Separately licensed third-party material must retain its notices and compatible terms. Disclose relevant external code and AI-assisted development so reviewers can assess provenance; contributors remain responsible for their submissions.
