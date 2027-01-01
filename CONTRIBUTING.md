# Contributing

This standalone project is an early release candidate. When it is published, maintainers welcome reproducible issues and small, focused pull requests. Use generated or legally shareable audio only. Never include a real recording, student data, credentials or private deployment information.

1. Reproduce the problem with a short synthetic fixture and include platform, Python version, model identifier and expected result.
2. Run `python -m unittest -v test_export`. If changing inference or the API, also run the real-model smoke test described in README.
3. Keep the public API and original transcript preservation compatible, or document any breaking change.
4. Report security issues privately; see SECURITY.md.

Do not claim recognition accuracy without reporting the dataset, method and limitations.
