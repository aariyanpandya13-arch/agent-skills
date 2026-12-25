# Order-capable plugin boundary audit

**Source review status:** I independently verified the historical citations and source-level findings below against the local archive exported from `/tmp/agent-skills-audit` `FETCH_HEAD` commit `bf5a8563532da8d8651caef2ae04765821b3e31e` (`Draft: add offline docs/BROKER_DATA.md`). This is static review of that snapshot only—not verification of a deployed runtime, active workflows, installed plugin, credentials/scopes, account state, or network controls. No credentials were read; no broker requests or orders were made, and no runtime controls were changed.

**Current-worktree correction:** the standalone `bot.py` in this worktree has since been changed to offline-only: it has no broker transport and makes no broker reads or writes. The GET/read-only behavior and line-number citations below describe the cited historical archive, not current `bot.py`. This correction does not change the separate plugin's order-capable instructions or establish plugin/runtime containment.

## Outcome

The Python target bot in this snapshot has no broker write call: it reads demo positions/orders with `GET`, and its non-dry-run branch records a blocked intent and exits before sending an order (`bot.py:138-180`). That protection is local to that program. A distinct Trading 212 skill plugin is explicitly order-capable in its instructions, covers both demo and live hosts, and documents direct order-create and cancel requests. It is not routed through the Python bot, its dry-run check, its risk modules, or its state ledger. If an agent running the plugin can reach the broker and obtain a trading-capable credential, it can make those requests without those bot checks.

**Do not treat the plugin's “skills-only” label, an environment variable, prompt/policy text, the bot's code flag, or the offline test suite as a runtime write barrier.** Deployment identity, plugin installation and tool permissions, available credentials, broker-side scopes, and network policy are not established by this repository snapshot.

## Source evidence and write surfaces

| Evidence | What the draft says/does | Boundary implication |
| --- | --- | --- |
| `plugins/trading212-api/skills/trading212-api/SKILL.md:3` | Skill trigger description explicitly includes “place a trade”, buy/sell, market/limit/pending order, and cancel order. | This is a separate agent capability surface, not merely portfolio-reading guidance. |
| `.../SKILL.md:18-21, 66, 117-122, 178-198` | Documents Demo and Live base hosts; says ask which environment, but its request-resolution instructions accept configured headers/base URL or credentials, and derive the ordinary base URL as `https://${T212_ENV:-live}.trading212.com`. It also presents explicit live credential setup. | A user confirmation or `T212_ENV` convention is instruction/configuration, not an enforced broker boundary. Missing `T212_ENV` can mean Live in these plugin instructions. Existing agent-visible credentials may be reused. |
| `.../SKILL.md:324-345` | `POST /api/v0/equity/orders/market`, with positive BUY and negative SELL examples. | Direct market-order create route. |
| `.../SKILL.md:380-389` | `POST /api/v0/equity/orders/limit`. | Direct limit-order create route. |
| `.../SKILL.md:400-428` | `POST /api/v0/equity/orders/stop` and `/stop_limit`. | Direct stop and stop-limit order create routes. These are not proof of atomic entry protection. |
| `.../SKILL.md:461-470` | `DELETE /api/v0/equity/orders/{id}`. | Direct order-cancel route. |
| `.../SKILL.md:931-947` | `POST /api/v0/equity/history/exports`. | Non-trading write side effect: request creation for an export. Include it in a strict “no broker writes” boundary, even though it is not an order. |
| `clawdbot.plugin.json:1-10`; `plugins/trading212-api/.claude-plugin/plugin.json:1-9`; `.claude-plugin/marketplace.json:9-15`; `package.json:26-30` | Plugin metadata points to the skill directory and registers `./index.ts`. | The skill is independently installable/advertised as a plugin. |
| `index.ts:1-6` | Registers only a logger message; no broker client, auth gate, request interceptor, or order permission check appears here. | “Skills-only” means no broker implementation in this entry point; it does not constrain actions the agent can take using general shell/network tools. |
| `README.md:5-16` | Describes the package as teaching agents to retrieve data and place/manage orders, and supports Demo and Live. | The high-level project positioning confirms this is not a read-only plugin. |

The scan found no distinct `PUT`, `PATCH`, or documented order-replace endpoint in this snapshot. The skill does mention `REPLACING`/`REPLACED` statuses (`.../SKILL.md:291, 296-297`), but those statuses alone do not establish a replace route. That absence is not proof that other API versions, remote services, or deployment-specific tools lack one.

## Historical standalone-bot behavior in the cited archive (not current code)

- `bot.py:20, 48-64` hard-codes the demo URL and rejects `T212_ENV` values other than `demo`; `bot.py:133-135, 149, 157` makes only `session.get` calls for positions and active orders.
- `bot.py:167-177` computes a prospective payload, reports it in dry-run, and in non-dry-run records `blocked_before_submission` then returns without a broker POST. This blocks this code path only; the plugin's shell/API instructions never call `bot.py`.
- `bot.py:143-147` consults local `SafetyState`. `BOT_SETUP.md:10-12` itself warns that the state is advisory, local, can be bypassed/replaced, and is not shared/tamper-proof. It cannot govern another process.
- `docs/SAFETY_GATES.md:11-17, 34-39` already describes alternate write paths and calls out unknown deployed runtime; it is a threat-model requirement, not evidence that controls have been deployed. Its explicit user-app separation at line 7 is consistent with preserving manual trading.
- The research/risk/reconciliation modules and their tests are Python-side logic; the plugin is not wired through them in the reviewed entry point. No shared authorization broker or mandatory approval service appears in this snapshot.

## Plugin containment plan (recommended; not applied)

1. **Preserve manual trading.** Make no change to the user's Trading 212 app, account, existing sessions, or manual demo activity. Contain only the plugin/automation worker. Keep the manual app on the user's separate, normally controlled device/session; do not put its cookies, keychain, or trading credential in the plugin worker. Manual app use remains independent of this repository's bot.
2. **Remove the plugin worker's write authority at the boundary.** Prefer no broker credentials and default-deny network egress from the plugin process and every child process. Apply OS/container/VM network policy outside the agent (including IPv4/IPv6, DNS, proxy and redirect routes); do not rely on prompts, shell aliases, environment flags, or disabling the bot. If an agent tool can call a remote helper with credentials or broker access, remove that route too. A process with neither credential nor route cannot send a broker request from that boundary.
3. **If read-only broker data is later required**, use a separate, least-privilege credential restricted by the broker to read-only scopes and verify the granted scopes at the broker/account configuration; do not assume a key, `demo` hostname, or UI convention is read-only. The older `BOT_SETUP.md` in the cited archive listed portfolio and `orders:read` for bot reads; that advice is obsolete for the current offline-only bot, which has no broker-data requirement. Never expose a user's trading key or derived `T212_AUTH_HEADER` to the plugin. If genuinely write-denying scopes cannot be verified, use offline fixtures or keep the worker without broker access.
4. **Keep network allowlisting in its proper role.** A host allowlist, demo-only DNS name, or proxy may reduce destinations, but it does not distinguish GET from POST/DELETE to the same host, and hostname rules do not prove which account a credential controls. Do not present network filtering alone as an account-level write prohibition. For a no-write guarantee, combine no trading credentials / verified broker-side read-only authority with a mandatory external policy that the plugin cannot override.
5. **Keep layers independent.** Maintain the Python bot's offline-only/no-order behavior, but regard it as one local program, not the enforcement point for the plugin. Keep any offline research and static checks labelled as source checks; do not authorize autonomous orders from passing tests.

## Verification before claiming containment

- Identify the actual installed plugin version/hash, agent host and tool policy; enumerate every process/child, credential provider, secret mount, environment inheritance, proxy, remote tool, and broker route available to that worker. Compare the deployed artifact to the reviewed commit.
- Verify externally enforced network denial for the worker and child processes against Trading 212 endpoints across IPv4/IPv6, DNS, redirects, proxy settings, and alternate HTTP clients. Verify the denial in the deployed isolation layer's logs/configuration, without attempting a broker request. If any route is retained for reads, verify broker-side read-only scopes independently; a static test cannot demonstrate account permissions.
- Verify manual trading remains available from the separate user app/session; do not disable or alter it as part of this containment work.
- Record the exact deployed policy, artifact/version, credential-scope evidence, and test evidence. Re-audit on plugin or agent-tool updates. Never infer runtime safety from this document or mocked tests.

## Offline/legacy/deployment notes and limits

- In the archived tree, the only workflow file is `.github/workflows/trade.yml:1-20`: it is `workflow_dispatch` only, read-only repository permission, installs `requests`, and runs mocked unit tests. No scheduled trigger, credential reference, or bot invocation appears there. `BOT_SETUP.md:13` likewise characterizes it as mocked/network-disabled.
- This is a repository-only observation. It does not reveal active GitHub Actions runs, repository/org secrets, deployed cron/systemd jobs, local processes, an already installed plugin, cloud agent configuration, or other repositories. Those remain **unknown** and need deployment-owner verification. No credential values were inspected.
- No live or demo API calls, order submissions, cancellations, export requests, app actions, or configuration changes were made. No runtime protection claim is made.
