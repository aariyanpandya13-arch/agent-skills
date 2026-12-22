# Standalone bot source-boundary tripwires

The `tests/test_source_boundary.py` checks a narrow, reviewable property of the current `bot.py` source:

- its imports remain exactly the reviewed allowlist, including aliases and duplicate/grouped import nodes (any import change requires review/update);
- its sole direct call on the injected `session` is `session.get(...)` inside `_get_list`; and
- it has no direct AST calls using common write/raw-transport method names (`post`, `put`, `patch`, `delete`, `request`, `send`, `urlopen`, `urlretrieve`).

Run with `python -m unittest discover -s tests -v`. The non-dry-run behavior is also exercised independently of these AST checks by `tests/test_bot_run_safety.py::TestBlockedRun::test_non_dry_run_is_blocked_without_post_and_persists_halt`: it invokes `bot.run` with `T212_DRY_RUN=false` and a fake session, then checks the blocked return and no fake POST. The source checks use Python's AST, not text/regex matching, so ordinary formatting and comments do not affect them.

## Important limit

This is a source-review tripwire, **not a security guarantee or deployment containment**. It only checks `bot.py`'s parsed syntax against a finite list of direct call/import shapes. Aliasing, dynamic imports/code, indirect libraries, child processes, other files, installed artifacts, secrets, agent tools, proxies, remote helpers, network reachability, broker scopes, and deployed runtime configuration are not established by these tests. They do not constrain the separate order-capable skill/plugin, which can bypass the standalone bot entirely. Passing tests must not be cited as proof that the plugin or account cannot write.

For actual plugin containment, verify the deployed worker boundary outside this repository: remove trading credentials or prove broker-side read-only scopes, and enforce default-deny egress for the worker and its children (including alternate routes and remote helpers). Keep manual Trading 212 app/demo activity separate and available; this source-only change does not alter it, runtime settings, or services. Do not enable orders based on these tests.
