# Deploying ZAQ

This guide covers prerequisites, database initialization, Secrets, installation,
and initial application setup. For Rancher-specific steps, see
[Rancher installation](rancher.md). For all settings, see the
[values reference](values.md).

## Prerequisites

ZAQ uses its image defaults for the User Portal and LiteLLM URLs; the chart no
longer overrides them. Before upgrading from an older chart, remove
`app.userPortalBaseUrl` and `app.litellmBaseUrl` from saved values files: these
removed settings are rejected by the schema, even if empty. When upgrading with
Helm, use a reviewed current values file rather than `--reuse-values` retaining
the removed keys.

### Cluster and tooling

- Helm **3.18.6** is the validation baseline; Helm v3 is required.
- Kubernetes **1.31 or newer**. Manifest schemas are checked against 1.31–1.34;
  CI performs real installation tests on Kind/Kubernetes 1.34.0. This is not a
  guarantee of compatibility with every future Kubernetes version.
- A namespace and permission to create Deployments, Services, ServiceAccounts,
  PVCs, and optionally Ingresses there. Enabling preflight also requires the
  Helm/Rancher installer to manage Jobs in that namespace.
- Linux AMD64 or ARM64 nodes and access to `ghcr.io/www-zaq-ai/zaq` or a mirror.
- An existing StorageClass, cluster default, or compatible existing PVC; see
  [storage requirements](storage.md).
- The applicable credential Secrets below, created **before installation**.
- For external access: an Ingress controller, DNS, and a TLS certificate Secret
  or certificate-management integration. See [networking](operations.md#networking).

### PostgreSQL

- PostgreSQL **16+** with **pgvector >= 0.7.0**, including `halfvec`, installed
  on the server. CI uses PostgreSQL 17 with pgvector 0.8.1.
- ParadeDB is optional; its `pg_search` capability is selected by the upstream
  bootstrap implementation.
- Network access from the ZAQ Pod to PostgreSQL, using a direct primary endpoint.
- Distinct database, application-owner, and reader identities per instance.

Automatic provisioning requires a **PostgreSQL superuser DBA**. Many managed
database providers cannot grant the necessary rights: use DBA/provider-managed
provisioning and set `database.provisioning.enabled: false` instead. Extension
packages must already be installed on the server; the init container cannot
install server-side operating-system packages.

Read the upstream
[deployment](https://github.com/www-zaq-ai/zaq/blob/v0.19.1/docs/operations/deployment.md)
and [database bootstrap](https://github.com/www-zaq-ai/zaq/blob/v0.19.1/docs/database-setup.md)
contracts. This chart does not deploy a PostgreSQL server, create credentials,
create StorageClasses, or implement billing or Customer Portal integration.

## Database provisioning and startup

The optional `provision-db` **terminating init container** uses the same image as
ZAQ and runs its existing `provision-db --automatic` command. It creates or
validates the database, owner login, reader login, extensions, and permissions.
The chart does not duplicate ZAQ's SQL.

After initialization succeeds, the application constructs its database URL
using the supplied owner password, runs migrations, then starts on HTTP port
`4000`. Credentials containing URI punctuation are encoded by ZAQ's entrypoint.
The owner needs DDL privileges for migrations and runtime operations. The reader
has read-only privileges, including default grants for future owner-created
tables; it is not the application's runtime account.

A PostgreSQL bootstrap receipt makes subsequent Pod creation validation-only;
it does not reset passwords. The init container is stateless and does not mount
application storage. Application-container restarts in the same Pod do not
normally rerun an already completed init container.

An existing migrated database without a matching receipt requires the upstream
explicit adoption/repair procedure or provisioning-disabled deployment. Do not
delete receipts or migration ledgers to force bootstrap.

### Owner privilege scope

**ZAQ v0.19.1 and later require `CREATEROLE` for the application owner.**
**This permission is cluster-wide, not confined to the ZAQ database.**
Treat its credentials as role-administration credentials, not a
schema-isolated account. Separate ZAQ
databases/logins on a shared server do not sandbox this capability. Obtain
database-operator approval and evaluate the server's trust boundary before
deploying; the chart does not provision a separate PostgreSQL server.

The owner remains `NOSUPERUSER`, `NOCREATEDB`, `NOREPLICATION`, `NOBYPASSRLS`,
and `NOINHERIT`. The reader also remains `NOCREATEROLE`. v0.19.1 permits the
owner's ADMIN-only memberships in non-administrative roles without inheritance
or SET ROLE access; those validation checks detect drift, not arbitrary owner
SQL. See the [upstream privilege contract](https://github.com/www-zaq-ai/zaq/blob/v0.19.1/docs/database-setup.md#owner-managed-logins-and-schema-access).
v0.18.0 instead uses an owner with `NOCREATEROLE`.

### Upgrading the v0.18.0 owner contract

An existing v0.18.0 owner normally has `NOCREATEROLE`. v0.19.1's receipt check
refuses that state before migrations; restarting/bootstrap does not silently
repair it. Provisioning-disabled deployments need the same reviewed privileges
prepared externally, not a bypass of the application contract.

Before upgrading, back up, stop ZAQ and migrators, and have the DBA follow
the [upstream existing-deployment procedure](https://github.com/www-zaq-ai/zaq/blob/v0.19.1/docs/database-setup.md#enable-owner-managed-logins-on-an-existing-deployment):
review the correct owner and explicitly grant it `CREATEROLE`. With `pg_search`
installed, the DBA must also review/grant `pdb` schema USAGE with grant option.
Then deploy the new image and let the normal provisioning validation and
migrations run. These maintenance steps stay external to Helm and do not rotate
passwords, delete ledgers, reset receipts, or re-bootstrap a migrated database.
Read-only preflight checks connectivity, not this privilege contract.

### Identity and replica safety

Empty `database.name`, `database.owner`, and `database.reader` derive stable
identities from namespace/release plus a hash, avoiding truncation collisions.
Set explicit identities in production (see
[`examples/production.yaml`](../examples/production.yaml)) and keep them stable.
PostgreSQL roles are cluster-wide: never reuse role names for different instances.

Default: one replica, `Recreate` strategy. Automatic provisioning requires both.
To scale, provision externally, coordinate migrations separately, and use RWX
storage or disable persistence. The chart cannot coordinate application-level
multi-node behavior; validate it with ZAQ before scaling. Recreate causes upgrade
downtime but avoids overlapping first-run provisioning and RWO volume attachment.

### Database transport limitation

**ZAQ v0.19.1 and later support verified application database TLS.** Enable
`database.tls.enabled` for verified
certificate-chain and hostname checks. With no CA Secret selected, the image
uses system trust. TLS remains opt-in; without it, use an appropriately
isolated/trusted database network.

The same switch enables TLS for the init container's libpq connections and
preflight. They share `database.tls.libpqMode`, default `verify-full`; `verify-ca`
and `require` are available for less strict libpq verification without weakening
the application. With TLS off, all clients use plaintext, not opportunistic TLS.
Remove old per-client `sslMode` keys when upgrading saved values.
Use a direct primary endpoint: poolers/load-balanced replicas can violate ZAQ's
bootstrap server identity checks.

See [database TLS](database-tls.md) for version requirements, verified connections,
and CA-only projection from an existing DBA Secret.

## Pre-existing Secrets

All Secrets must be in the release namespace. Names and key mappings are
configurable; only references go into Helm values and release records.
Do not pass credentials through `--set`, `--set-file`, or values files.

### DBA Secret

Default name: `zaq-dba`. Required only when provisioning is enabled.

- `username`: DBA login.
- `password`: DBA password.

Only the init container receives these keys. The same DBA Secret can be selected
by multiple releases in one namespace. External automation must synchronize it
into each namespace if needed; Kubernetes cannot reference it cross-namespace.

### Deployment Secret

Default name: `zaq-runtime`. Use a **dedicated Secret per deployment**.

- `owner-password`: raw application-owner password, supplied to both containers.
- `reader-password`: raw reader password, supplied only to the init container;
  unnecessary when provisioning is disabled.
- `secret-key-base`: Phoenix key, supplied only to the application; use a strong
  value of at least 64 bytes/characters as accepted by Phoenix.
- `encryption-key`: configuration encryption key, supplied only to the
  application; must represent exactly **32 bytes**. Base64 is recommended.

Use stable, independently managed values. Never regenerate the encryption key
on an existing installation: encrypted configuration requires its original key.
Secret selection does not grant application code Kubernetes API access; token
automounting is disabled. Nevertheless, users able to edit Pods or Secrets can
access credentials, including a completed init container's configured references.
Enforce RBAC and Kubernetes Secret encryption at rest.

### Creation example

Prefer a secret-management system or external Kubernetes API automation. For
manual creation, read values from protected files, not command-line literals:

```sh
kubectl create namespace customer-a
kubectl -n customer-a create secret generic postgres-dba \
  --from-file=username=/secure/dba-username \
  --from-file=password=/secure/dba-password
kubectl -n customer-a create secret generic customer-a-runtime \
  --from-file=owner-password=/secure/owner-password \
  --from-file=reader-password=/secure/reader-password \
  --from-file=secret-key-base=/secure/secret-key-base \
  --from-file=encryption-key=/secure/encryption-key
```

Files must contain exact values, without unintended trailing newlines. Do not
commit them, print Secret objects, or enable shell tracing while preparing them.
Missing Secrets/keys block startup; offline rendering does not query the cluster.
No Secret resources or installation helper are included in the chart.

## Install from a checkout

An optional [prerequisite preflight](operations.md#optional-prerequisite-preflight)
can check required Secret references and read-only PostgreSQL authentication
before install/upgrade. It is bounded and off by default, and never replaces
bootstrap, migrations, or application-key validation.

Run these commands from the repository root. Review the [values reference](values.md)
and adapt [`examples/production.yaml`](../examples/production.yaml).
The example selects the existing `longhorn` StorageClass, `postgres-dba` Secret,
and `customer-a-runtime` Secret; replace these names with your resources.

```sh
helm lint --strict charts/zaq
helm upgrade --install customer-a ./charts/zaq \
  --namespace customer-a \
  --values your-values.yaml \
  --wait --timeout 20m
```

For a prepared database and existing PVC, see
[`examples/existing-database-pvc.yaml`](../examples/existing-database-pvc.yaml).
Supply the existing owner credentials and disable provisioning; no DBA/reader
credentials or bootstrap receipt are required by the application itself.

## Install from GHCR

After chart 0.1.0 has been published:

```sh
helm upgrade --install customer-a oci://ghcr.io/www-zaq-ai/charts/zaq \
  --version 0.1.0 --namespace customer-a \
  --values your-values.yaml \
  --wait --timeout 20m
```

If package access requires authentication, use `helm registry login ghcr.io`
with your normal protected credential flow. The chart does not require a registry
token when the package is publicly readable. See [release availability](releases.md)
and [temporary test releases](releases.md#manual-test-releases-from-main).

### Waiting for startup

**Always use `--wait` and an adequate timeout.** Helm rendering/API submission
alone is not proof of successful initialization or migration. No migration hook
is needed because ZAQ runs migrations before serving. Startup failures prevent
readiness; Helm waiting reports failure rather than a successful installation.
Do not assume `--atomic` can undo a database schema change.

## Optional commercial gateway

Set `commercialGateway.image` to a full container image reference to add the
gateway to each ZAQ Pod. Leaving it empty disables the sidecar and its related
setup. The gateway image must include `/usr/local/bin/gateway-init`, support
all four environment variables below, and implement the managed TLS contract.
Helm accepts the gateway alongside any supported ZAQ image. The default ZAQ
v0.19.2 image runs alongside the gateway without connecting. To use the gateway
from ZAQ, select a ZAQ image that implements the matching managed TLS contract.

Before installing or upgrading with the gateway enabled, populate the
ConfigMap in the **release namespace** with all four required entries. Each
entry is a JSON object stored as a string, mapping signer IDs to unpadded
base64url-encoded ML-DSA-65 public keys. Use the Portal's public keys for each
purpose. Delivery and recovery keys must be distinct from one another and
from the binding and license signing keys. To leave session recovery disabled,
keep the recovery entry present with the string `"{}"`. Add any missing entries
and select a compatible gateway image before upgrading.

```yaml
apiVersion: v1
kind: ConfigMap
metadata:
  name: portal-binding-keys
data:
  GATEWAY_PORTAL_BINDING_KEYS: '{"binding-2026-01":"<binding-public-key>"}'
  GATEWAY_LICENSE_KEYS: '{"license-2026-01":"<license-signing-public-key>"}'
  GATEWAY_LICENSE_DELIVERY_KEYS: '{"delivery-2026-01":"<license-delivery-public-key>"}'
  GATEWAY_LICENSE_RECOVERY_KEYS: '{"recovery-2026-01":"<license-recovery-public-key>"}'
```

Reference the ConfigMap in your installation values alongside the database and
storage settings. Replace the placeholder image with your gateway image:

```yaml
commercialGateway:
  image: registry.example.com/commercial-gateway:matched-build
  imagePullSecret: gateway-registry
  portalBindingKeys:
    existingConfigMap: portal-binding-keys
```

For CLI installs, pass the name with
`--set-string commercialGateway.portalBindingKeys.existingConfigMap=portal-binding-keys`.
Override `commercialGateway.portalBindingKeys.key`,
`commercialGateway.licenseKeys.key`, `commercialGateway.licenseDeliveryKeys.key`,
or `commercialGateway.licenseRecoveryKeys.key` if you use different data entry
names. The chart references each entry in the same ConfigMap. A missing
ConfigMap or entry prevents the sidecar from starting; the gateway validates
the configuration at startup.

Gateway-enabled releases in one namespace can share a ConfigMap. Across
namespaces, distribute the same ConfigMap to each release namespace. After
updating the data, restart each gateway-enabled Deployment so its Pods receive
the new keys (for example, `kubectl -n customer-a rollout restart deployment/customer-a-zaq`).
A Helm upgrade that leaves the Pod template unchanged does not refresh the
environment variables.

Prefer digest-pinned images. For a private registry, provision pull credentials
externally in the release namespace before installation, typically in a
`kubernetes.io/dockerconfigjson` Secret. Set `commercialGateway.imagePullSecret`
to its name, or leave it empty when no additional pull Secret is needed.
Kubernetes applies pull Secret references to the whole Pod. Use `imagePullSecrets`
for any additional references needed by the ZAQ image. Helm receives Secret
names only and neither creates nor reads registry credentials.
For CLI installs, the image and pull Secret settings also accept `--set-string`.

The gateway and ZAQ share a pod-local directory with owner-only permissions.
Both use UID `1000` and the chart requires `podSecurityContext.fsGroup: 1000`
for volume preparation. The gateway publishes its manifest, certificates, and
Unix socket at runtime; ZAQ mounts the directory read-only. No gateway TCP port,
Service, or Ingress is needed. Gateway-enabled Pods use DNS for service discovery;
Kubernetes service-link environment variables are disabled because the gateway
rejects unknown `GATEWAY_*` variables. See
[gateway operations](operations.md#commercial-gateway) for checking the
connection and recovering from an unclean restart.

## First login

ZAQ's migrations seed an `admin` Back Office account with initial password
`admin` and force a password/email change. This is upstream behavior, not a
chart-generated credential. **Restrict ingress to trusted operators until first
login is completed.** Existing accounts are not overwritten.

Configure AI providers/model settings, an enabled conversational agent, and Disk
data sources in Back Office. A mounted PVC does not automatically expose its root
or create a `documents` data source. See the upstream deployment guide.

## Application compatibility

The default image is **v0.19.2**. The integration suite covers fresh installation
and verifies refusal of a v0.18.0 owner until the documented DBA maintenance,
then tests migration with persisted database rows and files. This does not
validate every populated production database: back up
first and test against a disposable restored copy. Never bypass bootstrap
receipts or migration ledgers to force an upgrade; Helm rollback does not
reverse database migrations.

Minimum ZAQ version: **0.19.1**, annotated in `Chart.yaml`. No maximum is imposed.
`v0.19.1` and `0.19.1` compare identically, but the actual tag is not rewritten.
Older images, including custom/digest declarations below this minimum, are
rejected. Existing older deployments must upgrade the application with the chart;
v0.18.0 owners still require the approved external DBA maintenance described above.
Prereleases below the stable minimum are rejected; later semantic prereleases
are permitted but not claimed tested. Build metadata does not change ordering.

For a non-semantic tag or digest, supply `image.appVersion` as an explicit full
semantic version. Digest selection takes precedence over tag selection. This is
an operator assertion, not inspection of the image's contents. Prefer immutable
digests in production. The chart rejects a conflicting version declaration when
a semantic tag is used without a digest. Chart and application versions remain
independent; see [chart releases](releases.md).
