# Contributing

## Development requirements

- Python 3.10+
- Windows, macOS, or Linux for the cross-platform Python test suite
- macOS native-resource checks additionally require zsh, osacompile, and Swift

## Before submitting a change

Run from the repository root:

~~~bash
python 02_Development/setup.py
python -m compileall -q 02_Development
python -m unittest discover -s 02_Development -p "test_*.py" -v
~~~

On macOS, also run:

~~~zsh
for script in scripts/macos/*.sh; do zsh -n "$script"; done
osacompile -o /tmp/approval-dialog.scpt 02_Development/approval_dialog.applescript
swiftc -typecheck scripts/macos/keychain-helper.swift
~~~

## Contribution rules

- Add platform-specific tests for OS-dependent behavior.
- Preserve fail-closed approval behavior.
- Do not weaken workspace path validation or device-token isolation.
- Do not add credentials, tunnel profiles, customer projects, runtime databases, or logs.
- Do not bundle third-party executables unless their license and redistribution terms have been reviewed.
- Keep the Relay loopback-only by default.
