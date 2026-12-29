"""Test managed TLS and gateway-to-ZAQ Action execution in a disposable Kind cluster."""

import argparse
import json
import time

from integration import DATABASE_NAMESPACE, main as kind_integration, run


DIAGNOSTICS = "gateway-diagnostics"
GATEWAY_VOLUME = "/run/gateway"
CONTROL_SOCKET = f"{GATEWAY_VOLUME}/shared/gateway.control.sock"
KEYS_CONFIGMAP = "portal-binding-keys"


def until(description, ready, timeout=180):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = ready()
        if result:
            return result
        time.sleep(2)
    raise AssertionError(f"Timed out waiting for {description}")


def load_diagnostics_image(images, cluster):
    # The shell-free tools image supplies gatewayctl; ZAQ supplies a sleep command
    # so the same diagnostic container can reattach after application restarts.
    image = f"{cluster}/{DIAGNOSTICS}:test"
    dockerfile = """\
ARG TOOLS_IMAGE
ARG ZAQ_IMAGE
FROM ${TOOLS_IMAGE} AS tools
FROM ${ZAQ_IMAGE}
COPY --from=tools /usr/local/bin/gatewayctl /usr/local/bin/gatewayctl
"""
    run(["docker", "build", "--build-arg", f"TOOLS_IMAGE={images.tools_image}",
         "--build-arg", f"ZAQ_IMAGE={images.zaq_image}", "--tag", image, "-"], dockerfile)
    try:
        run(["kind", "load", "docker-image", image, "--name", cluster])
    finally:
        run(["docker", "image", "rm", image], check=False)
    return image


def exercise(images, cluster, kubectl, install, get, health):
    release = "gateway"
    deployment = release + "-zaq"
    repository, tag = images.zaq_image.rsplit(":", 1)
    values = {
        "image": {"repository": repository, "tag": tag, "appVersion": images.zaq_version, "pullPolicy": "Never"},
        "commercialGateway": {
            "image": images.gateway_image, "pullPolicy": "Never",
            "portalBindingKeys": {"existingConfigMap": KEYS_CONFIGMAP},
        },
        "database": {"host": f"postgresql.{DATABASE_NAMESPACE}.svc.cluster.local"},
        "persistence": {"size": "1Gi", "retain": False},
    }
    for image in (images.zaq_image, images.gateway_image):
        run(["kind", "load", "docker-image", image, "--name", cluster])
    diagnostics_image = load_diagnostics_image(images, cluster)

    def deployment_pod():
        return next(pod for pod in get("pods")["items"]
                    if pod["metadata"]["labels"].get("app.kubernetes.io/instance") == release)

    def status(container):
        return next((item for item in deployment_pod()["status"].get("containerStatuses", [])
                     if item["name"] == container), {})

    def app_exec(*command, check=True):
        return run(kubectl + ["exec", f"deployment/{deployment}", "-c", "zaq", "--", *command], check=check)

    def gateway_health():
        result = app_exec("/app/bin/zaq", "rpc", "IO.puts(Zaq.Engine.Extension.snapshot().status)", check=False)
        return result.stdout.strip() if result.returncode == 0 else ""

    def verify_gateway_init(pod):
        statuses = pod["status"].get("initContainerStatuses", [])
        init = next((item for item in statuses if item["name"] == "gateway-init"), {})
        assert init.get("state", {}).get("terminated", {}).get("exitCode") == 0, (
            f"gateway-init did not complete successfully in {pod['metadata']['name']}"
        )

    def start_diagnostics(pod):
        pod_name = pod["metadata"]["name"]
        # Attach only to the live test Pod, leaving the Helm-rendered deployment intact.
        ephemeral = {
            "name": DIAGNOSTICS,
            "image": diagnostics_image,
            "imagePullPolicy": "Never",
            "command": ["/bin/sleep", "infinity"],
            "securityContext": {
                "runAsNonRoot": True, "runAsUser": 1000, "allowPrivilegeEscalation": False,
                "capabilities": {"drop": ["ALL"]}, "readOnlyRootFilesystem": True,
            },
            "volumeMounts": [{"name": "gateway-shared", "mountPath": GATEWAY_VOLUME, "readOnly": True}],
        }
        patch = {"spec": {"ephemeralContainers": [ephemeral]}}
        run(kubectl + ["patch", "pod", pod_name, "--subresource=ephemeralcontainers", "--type=strategic",
                       "--patch", json.dumps(patch)])
        started = f'{{.status.ephemeralContainerStatuses[?(@.name=="{DIAGNOSTICS}")].state.running.startedAt}}'
        run(kubectl + ["wait", f"--for=jsonpath={started}", f"pod/{pod_name}", "--timeout=60s"])

    def verify_add(pod, previous_session=None):
        pod_name = pod["metadata"]["name"]
        cli = [pod_name, "-c", DIAGNOSTICS, "--", "/usr/local/bin/gatewayctl", "--socket", CONTROL_SOCKET]

        def active_session():
            result = run(kubectl + ["exec"] + cli + ["sessions"])
            active = [session["id"] for session in json.loads(result.stdout)["sessions"]
                      if session["state"] == "active"]
            if len(active) == 1 and active[0] != previous_session:
                return active[0]

        session = until("one current Action-capable session", active_session)
        # Feed the arguments directly to the CLI without writing to either Pod volume.
        result = run(kubectl + ["exec", "-i"] + cli + [
            "actions", "execute", "arithmetic.add", "--session", session, "--args", "/dev/stdin", "--mode", "sync",
        ], json.dumps({"value": 2.0, "amount": 3.0}))
        assert json.loads(result.stdout) == {"result": 5.0}, "arithmetic.add did not return the expected sum"
        return session

    def verify_shared_volume():
        # Read metadata and the public manifest only. Never print credential files.
        script = """
import errno, json, os, stat
from pathlib import Path

root = Path(os.environ['ZAQ_EXTENSION_SHARED_ROOT'])
assert root == Path('/run/gateway/shared')
assert os.geteuid() == 1000
manifest = root / 'current/manifest'
paths = json.loads(manifest.read_text())
socket = root / paths['socket_path']
for directory in {root, socket.parent, manifest.parent, (root / paths['client_cert_path']).parent}:
    status = directory.stat()
    assert status.st_uid == 1000 and stat.S_IMODE(status.st_mode) == 0o700, directory
assert socket.is_socket()
for file in (manifest, socket, *(root / value for value in (
        paths['client_cert_path'], paths['client_private_key_path'], *paths['ca_cert_paths']))):
    status = file.stat()
    assert status.st_uid == 1000 and stat.S_IMODE(status.st_mode) == 0o600, file
try:
    (root / 'zaq-must-not-write').touch()
except OSError as error:
    assert error.errno == errno.EROFS, error
else:
    raise AssertionError('ZAQ wrote to the gateway volume')
print(paths['credential_generation'])
"""
        return app_exec("python3", "-c", script).stdout.strip()

    def container_id(container):
        return status(container)["containerID"].removeprefix("containerd://")

    def restart_gracefully(container):
        previous = container_id(container)
        run(["docker", "exec", node, "crictl", "stop", "--timeout", "60", previous])
        until(f"{container} restart", lambda: (
            status(container).get("ready") and container_id(container) != previous))
        until("ZAQ managed gateway health", lambda: gateway_health() == "healthy")

    public_key_maps = {
        "GATEWAY_PORTAL_BINDING_KEYS": images.portal_binding_keys,
        "GATEWAY_LICENSE_KEYS": images.license_keys,
        "GATEWAY_LICENSE_DELIVERY_KEYS": images.license_delivery_keys,
        "GATEWAY_LICENSE_RECOVERY_KEYS": images.license_recovery_keys,
    }
    print("Testing real ZAQ and gateway managed TLS over UDS", flush=True)
    run(kubectl + ["create", "-f", "-"], json.dumps({
        "apiVersion": "v1", "kind": "ConfigMap", "metadata": {"name": KEYS_CONFIGMAP},
        "data": public_key_maps,
    }))
    install(release, values)
    health(release)
    pod = deployment_pod()
    verify_gateway_init(pod)
    start_diagnostics(pod)
    node = pod["spec"]["nodeName"]
    assert node in run(["kind", "get", "nodes", "--name", cluster]).stdout.splitlines()
    uid = pod["metadata"]["uid"]
    pvc_uid = get("pvc", deployment)["metadata"]["uid"]
    app_exec("python3", "-c", "from pathlib import Path; Path('/zaq/volumes/gateway-test').touch()")
    until("ZAQ managed gateway health", lambda: gateway_health() == "healthy")
    generation = verify_shared_volume()
    print("Testing gateway-to-ZAQ arithmetic.add", flush=True)
    session = verify_add(pod)

    print("Testing ZAQ and graceful gateway restarts within the same pod", flush=True)
    restart_gracefully("zaq")
    assert deployment_pod()["metadata"]["uid"] == uid
    assert verify_shared_volume() == generation
    session = verify_add(pod, session)
    restart_gracefully("commercial-gateway")
    assert deployment_pod()["metadata"]["uid"] == uid
    restarted_generation = verify_shared_volume()
    assert restarted_generation != generation
    session = verify_add(pod, session)

    print("Testing stale-socket refusal and pod replacement", flush=True)
    # The shell-free image cannot signal its PID from kubectl exec. Signal only
    # the real gateway process identified by CRI on this disposable Kind node.
    container = container_id("commercial-gateway")
    inspected = json.loads(run(["docker", "exec", node, "crictl", "inspect", container]).stdout)
    pid = inspected["info"]["pid"]
    assert inspected["status"]["id"] == container and type(pid) is int and pid > 1
    run(["docker", "exec", node, "kill", "-KILL", str(pid)])
    until("gateway refusal to replace a stale socket", lambda: (
        status("commercial-gateway").get("state", {}).get("waiting", {}).get("reason") == "CrashLoopBackOff"))
    until("ZAQ notices the gateway disconnect", lambda: gateway_health() in {"checking", "unreachable", "error"})
    assert deployment_pod()["metadata"]["uid"] == uid
    assert verify_shared_volume() == restarted_generation
    run(kubectl + ["rollout", "restart", f"deployment/{deployment}"])
    run(kubectl + ["rollout", "status", f"deployment/{deployment}", "--timeout=600s"])
    until("ZAQ managed gateway health after pod replacement", lambda: gateway_health() == "healthy")
    pod = deployment_pod()
    assert pod["metadata"]["uid"] != uid
    verify_gateway_init(pod)
    assert verify_shared_volume() != restarted_generation
    start_diagnostics(pod)
    verify_add(pod, session)

    print("Testing that disabling the gateway preserves ZAQ storage", flush=True)
    values["commercialGateway"]["image"] = ""
    install(release, values, upgrade=True)
    health(release)
    until("unconfigured ZAQ gateway state", lambda: gateway_health() == "unconfigured")
    assert {item["name"] for item in deployment_pod()["spec"]["containers"]} == {"zaq"}
    assert "gateway-shared" not in {item["name"] for item in deployment_pod()["spec"]["volumes"]}
    assert get("pvc", deployment)["metadata"]["uid"] == pvc_uid
    assert get("configmap", KEYS_CONFIGMAP)["data"] == public_key_maps
    app_exec("test", "-f", "/zaq/volumes/gateway-test")
    print("Gateway Kind integration passed", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--zaq-image", required=True, help="Locally available matched ZAQ image, as repository:tag")
    parser.add_argument("--zaq-version", required=True, help="Full semantic version implemented by the ZAQ image")
    parser.add_argument("--gateway-image", required=True, help="Locally available gateway image with gateway-init")
    parser.add_argument("--tools-image", required=True, help="Locally available matching gateway tools image with gatewayctl")
    parser.add_argument("--portal-binding-keys", required=True, help="JSON object of test Portal binding public keys")
    parser.add_argument("--license-keys", required=True, help="JSON object of test license signing public keys")
    parser.add_argument("--license-delivery-keys", required=True, help="JSON object of test Portal delivery public keys")
    parser.add_argument("--license-recovery-keys", required=True, help="JSON object of test Portal recovery public keys")
    args = parser.parse_args()
    if "@" in args.zaq_image or ":" not in args.zaq_image.rsplit("/", 1)[-1]:
        parser.error("--zaq-image must include an explicit tag; tag digest-pinned images locally first")
    kind_integration(lambda *context: exercise(args, *context))
