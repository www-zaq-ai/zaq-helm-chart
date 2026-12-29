# Development

Run commands from the repository root. Read [AGENTS.md](../AGENTS.md) for
repository boundaries, security contracts, and pre-commit checks.

## Tooling and local checks

```sh
INSTALL_DIR="$HOME/.local/zaq-chart-tools" bash tests/install-tools.sh
export PATH="$HOME/.local/zaq-chart-tools:$PATH"
python3 -m venv .venv
.venv/bin/pip install -r tests/requirements.txt
.venv/bin/python tests/validate.py
npx --yes markdownlint-cli2@0.18.1 README.md AGENTS.md \
  docs/*.md charts/zaq/README.md
.venv/bin/python -u tests/integration.py
helm package charts/zaq --destination .artifacts
```

The installer downloads checksum-verified, pinned Helm, Kind, kubectl,
kubeconform, and actionlint binaries. Offline tests need no cluster or real
Secrets (kubeconform fetches public schemas). Integration requires Docker and
creates/deletes its **own Kind cluster and kubeconfig**, never using your current
cluster. Allow adequate memory, disk, image-download access, and time.

To validate an already packaged chart with integration tests, set
`ZAQ_CHART_PATH` to its absolute archive path. The default is `charts/zaq`.
The test-release workflow uses this to test its packaged prerelease.

## Test coverage

Unit tests cover rendering, schema failures, identity isolation, Secret wiring,
probes, storage, security, versions, and release tags. The schema matrix covers
default, advanced-list and Rancher-form TLS Ingress, custom environment/Secret
references, custom, and
existing-database/PVC configurations and Rancher-injected `global.cattle`
metadata across Kubernetes 1.31–1.34. The `global` exception accepts only objects;
unknown root/application fields remain rejected and metadata does not change
rendered resources.

Integration separately tests a mock deployment and real ZAQ with disposable
PostgreSQL, ephemeral Secrets, ACLs/default grants, restart validation, credential
and migration failures, upgrades, PVC reuse, and uninstall retention. Mock
readiness alone is not proof that ZAQ deploys successfully.
Real ZAQ tests use the pinned v0.19.2 image and separately upgrade a pinned
v0.18.0 deployment, preserving database rows, password hashes, migration ledgers,
bootstrap receipts, and PVC files. Tests explicitly expect owner `CREATEROLE`
in the current image while denying other administrative flags and keeping the
reader restricted. The upgrade test first verifies old-owner refusal, then performs
the upstream DBA maintenance only in its disposable database before retrying.
The old deployment uses a checksum-verified historical chart pinned to source
commit `5352dfcaddfb46553d1c05a8d96cbdbb3edfe5c2`; the upgrade uses the current
chart, including its v0.19.1 minimum and Rancher metadata. Tests do not weaken
the current minimum or bypass receipts. No repair logic is shipped in Helm.
Environment tests check application-only
delivery, Secret-key injection without values in Helm records, missing custom
keys blocking startup, and a rollout when a non-sensitive value changes.
Ingress integration checks API-accepted annotations/TLS configuration, removing
TLS on upgrade, and resource cleanup. It installs no Ingress controller or
cert-manager, so it does not verify certificate issuance or end-to-end HTTPS.

Database TLS additionally has an opt-in **real application** Kind suite:

```sh
python -u tests/integration_tls.py
```

It uses the pinned published v0.19.2 image in its own cluster and tests
SSL-required external PostgreSQL, real migrations/readiness, CA-only projection
from the DBA Secret, receipt restart, shared TLS switch/modes, missing keys/deadlines,
rejected trust and
hostname/plaintext/expired-certificate cases, and a test-only system trust store.
It exercises shared `require`/`verify-ca` modes and proves a weaker preflight
does not disable application hostname verification.
Optionally set `ZAQ_TLS_TEST_IMAGE=your-local-image:tag` for a locally loaded
TLS-capable image implementing at least v0.19.1. The suite changes no application
code and publishes nothing. See [TLS validation](database-tls.md#validation).
The ordinary `tests/integration.py` remains the non-TLS compatibility and upgrade
suite; run the TLS suite separately to validate verified TLS.

The commercial gateway has a separate real-image Kind scenario. Run it manually
in a private environment; public CI only validates chart rendering with
placeholder images and must never access the gateway. Make matched images
available in local Docker, then run:

```sh
fixtures=/path/to/gateway/tests/fixtures
binding_keys=$(jq -c .portal_binding_keys \
  "$fixtures/portal-enrollment-v1.json")
license_keys=$(jq -c '{issuer: .public_keys.issuer}' \
  "$fixtures/license-v1.json")
delivery_keys=$(jq -c '{delivery: .public_keys.delivery}' \
  "$fixtures/license-v1.json")
recovery_keys=$(jq -c '{recovery: .public_keys.recovery}' \
  "$fixtures/license-v1.json")
python -u tests/integration_gateway.py \
  --zaq-image zaq-managed-tls:matched-build --zaq-version 0.19.2 \
  --gateway-image commercial-gateway:matched-build \
  --tools-image gateway-tools:matched-build \
  --portal-binding-keys "$binding_keys" \
  --license-keys "$license_keys" \
  --license-delivery-keys "$delivery_keys" \
  --license-recovery-keys "$recovery_keys"
```

Use the semantic version implemented by the test ZAQ build and build the gateway
`production` and `tools` Docker targets from the same revision supporting all
four public-key environment variables. Pass separate JSON objects of test
public keys, such as those from the gateway fixtures above. The test creates a
ConfigMap in the disposable release namespace, loads the local images, and
verifies `gateway-init` completion, volume permissions, and managed TLS health
over the Unix socket.
It runs `arithmetic.add` through `gatewayctl` in a test-only ephemeral
container, both at startup and after individual container restarts and Pod
replacement. It also checks stale-socket recovery by Pod replacement and PVC
retention after disabling the gateway.

Release-automation tests cover source-SHA pinning, test namespace isolation,
retention boundaries, pagination, dry runs, and deletion guards without
publishing or deleting live GitHub/GHCR artifacts. Never use live publication
or deletion merely to validate workflow changes.

## Choosing checks

- Every change: inspect the intended diff, check for credentials/unrelated
  changes, and run `git diff --check`. Include new files in the review.
- Documentation-only: run Markdown lint and check local links/anchors. No
  application build or Kubernetes installation is required.
- Chart changes: run `tests/validate.py`; also run integration for provisioning,
  startup, migration, networking, security, or storage changes.
- Workflow/release changes: run workflow lint and relevant automation tests;
  verify permissions, pinned actions/tools, trigger scope, and packaging.

Keep docs consistent with implemented behavior. Avoid duplicating detailed
guidance in the [README](../README.md); it is the overview and quick start.
CI already lints `docs/*.md` and `charts/zaq/README.md`, so new guides and the
packaged chart details are covered. Chart tests also verify packaged README/form
inclusion and question defaults/types against values/schema. Preflight changes
require real Kind coverage, including cross-namespace PostgreSQL, bounded
missing-Secret/key failures, read-only behavior, and credential-safe diagnostics.

See [release maintenance](releases.md) for versioning and publishing, and the
[initial implementation report](implementation-report.md) for the original
validation snapshot and production constraints.
