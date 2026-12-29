"""Rendering and validation for the optional managed-TLS gateway."""

import unittest

from test_chart import DEFAULTS, documents, env, pod, render, resource


IMAGE = "registry.example.com/commercial-gateway@sha256:" + "a" * 64
MATCHED_APP = {"repository": "registry.example.com/zaq-managed-tls", "tag": "matched", "appVersion": "0.19.2"}
KEYS_ENV = {
    "portalBindingKeys": "GATEWAY_PORTAL_BINDING_KEYS",
    "licenseKeys": "GATEWAY_LICENSE_KEYS",
    "licenseDeliveryKeys": "GATEWAY_LICENSE_DELIVERY_KEYS",
    "licenseRecoveryKeys": "GATEWAY_LICENSE_RECOVERY_KEYS",
}
KEYS_CONFIGMAP = "portal-binding-keys"
GATEWAY = {"image": IMAGE, "portalBindingKeys": {"existingConfigMap": KEYS_CONFIGMAP}}


class CommercialGatewayTests(unittest.TestCase):
    def test_empty_image_leaves_render_unchanged_even_with_gateway_references(self):
        baseline = documents(render({"imagePullSecrets": [{"name": "app-registry"}]}))
        self.assertNotIn("enableServiceLinks", pod(baseline))
        for gateway in (
            None,
            {
                "imagePullSecret": "gateway-registry",
                "portalBindingKeys": GATEWAY["portalBindingKeys"],
                "licenseKeys": {"key": "license-public.json"},
                "licenseDeliveryKeys": {"key": "delivery-public.json"},
                "licenseRecoveryKeys": {"key": "recovery-public.json"},
            },
        ):
            with self.subTest(gateway=gateway):
                values = {"imagePullSecrets": [{"name": "app-registry"}], "commercialGateway": gateway}
                self.assertEqual(documents(render(values)), baseline)

    def test_init_and_sidecar_share_exact_image_and_private_volume(self):
        for provisioning in (True, False):
            with self.subTest(provisioning=provisioning):
                docs = documents(render({
                    "image": MATCHED_APP,
                    "database": {"provisioning": {"enabled": provisioning}},
                    "commercialGateway": dict(GATEWAY, pullPolicy="Always"),
                }))
                spec = pod(docs)
                self.assertIs(spec["enableServiceLinks"], False)
                init, *other_init = spec["initContainers"]
                app, gateway = spec["containers"]
                self.assertEqual(init["name"], "gateway-init")
                self.assertEqual(gateway["name"], "commercial-gateway")
                self.assertEqual([item["name"] for item in other_init], ["provision-db"] if provisioning else [])
                self.assertEqual(init["command"], ["/usr/local/bin/gateway-init"])
                self.assertNotIn("command", gateway)
                self.assertNotIn("args", gateway)
                self.assertNotIn("ports", gateway)
                self.assertEqual(spec["securityContext"]["runAsUser"], 1000)
                self.assertEqual(spec["securityContext"]["fsGroup"], 1000)
                mount = {"name": "gateway-shared", "mountPath": "/run/gateway"}
                for container in (init, gateway):
                    self.assertEqual(container["image"], IMAGE)
                    self.assertEqual(container["imagePullPolicy"], "Always")
                    self.assertEqual(container["securityContext"], {
                        "runAsNonRoot": True, "runAsUser": 1000, "allowPrivilegeEscalation": False,
                        "capabilities": {"drop": ["ALL"]}, "readOnlyRootFilesystem": True,
                    })
                    self.assertEqual(env(container)["GATEWAY_SHARED_ROOT"]["value"], "/run/gateway/shared")
                    self.assertNotIn("envFrom", container)
                    self.assertEqual(container["volumeMounts"], [mount])
                self.assertEqual(set(env(init)), {"GATEWAY_SHARED_ROOT"})
                self.assertEqual(set(env(gateway)), {"GATEWAY_SHARED_ROOT", *KEYS_ENV.values()})
                for variable in KEYS_ENV.values():
                    self.assertEqual(env(gateway)[variable], {
                        "name": variable,
                        "valueFrom": {"configMapKeyRef": {"name": KEYS_CONFIGMAP, "key": variable}},
                    })
                for container in (app, *other_init):
                    self.assertTrue(set(KEYS_ENV.values()).isdisjoint(env(container)))
                self.assertIn(dict(mount, readOnly=True), app["volumeMounts"])
                self.assertEqual(env(app)["ZAQ_EXTENSION_SHARED_ROOT"]["value"], "/run/gateway/shared")
                self.assertIn({"name": "gateway-shared", "emptyDir": {}}, spec["volumes"])
                self.assertTrue(all("gateway-shared" not in str(item) for item in other_init))
                self.assertFalse(any(doc["kind"] in {"Secret", "ConfigMap"} for doc in docs))

    def test_public_key_configmap_entries_can_be_overridden(self):
        values = dict(GATEWAY, portalBindingKeys=dict(GATEWAY["portalBindingKeys"]))
        for field in KEYS_ENV:
            values.setdefault(field, {})["key"] = f"{field}.json"
        docs = documents(render({"commercialGateway": values, "preflight": {"enabled": True}}))
        gateway = pod(docs)["containers"][1]
        for field, variable in KEYS_ENV.items():
            self.assertEqual(env(gateway)[variable]["valueFrom"], {
                "configMapKeyRef": {"name": KEYS_CONFIGMAP, "key": f"{field}.json"},
            })
            self.assertNotIn(variable, str(resource(docs, "Job")))

    def test_enabled_gateway_requires_binding_keys_configmap(self):
        for binding_keys in ({}, {"existingConfigMap": ""}, None):
            with self.subTest(binding_keys=binding_keys):
                failure = render({"commercialGateway": {"image": IMAGE, "portalBindingKeys": binding_keys}})
                self.assertNotEqual(failure.returncode, 0)
                self.assertIn("commercialGateway.portalBindingKeys.existingConfigMap is required", failure.stderr)

    def test_init_and_sidecar_share_default_and_overridden_resources(self):
        defaults = {
            "requests": {"cpu": "100m", "memory": "64Mi"},
            "limits": {"cpu": "500m", "memory": "256Mi"},
        }
        overridden = {
            "requests": {"cpu": "100m", "memory": "96Mi"},
            "limits": {"cpu": "250m", "memory": "256Mi"},
        }
        for resources, expected in (
            ({}, defaults),
            ({"resources": {}}, defaults),
            ({"resources": {"requests": {"memory": "96Mi"}, "limits": {"cpu": "250m"}}}, overridden),
        ):
            with self.subTest(resources=resources):
                spec = pod(documents(render({"commercialGateway": dict(GATEWAY, **resources)})))
                self.assertEqual(spec["initContainers"][0]["resources"], expected)
                self.assertEqual(spec["containers"][1]["resources"], expected)

    def test_pull_secret_merges_only_into_deployment(self):
        for existing in ([], [{"name": "gateway-registry"}]):
            with self.subTest(existing=existing):
                refs = [{"name": "app-registry"}, *existing]
                docs = documents(render({
                    "image": MATCHED_APP,
                    "commercialGateway": dict(GATEWAY, imagePullSecret="gateway-registry"),
                    "imagePullSecrets": refs, "preflight": {"enabled": True},
                }))
                self.assertEqual(pod(docs)["imagePullSecrets"], [
                    {"name": "app-registry"}, {"name": "gateway-registry"},
                ])
                self.assertEqual(resource(docs, "Job")["spec"]["template"]["spec"]["imagePullSecrets"], refs)

    def test_gateway_can_run_with_default_zaq_image(self):
        spec = pod(documents(render({"commercialGateway": GATEWAY})))
        app, gateway = spec["containers"]
        image = DEFAULTS["image"]
        self.assertEqual(app["image"], f"{image['repository']}:{image['tag']}")
        self.assertEqual(gateway["image"], IMAGE)

    def test_gateway_still_requires_the_general_zaq_minimum(self):
        failure = render({"image": {"tag": "v0.19.0"}, "commercialGateway": GATEWAY})
        self.assertNotEqual(failure.returncode, 0)
        self.assertIn("below minimum 0.19.1", failure.stderr)

    def test_incompatible_security_settings_fail(self):
        cases = [
            ({"podSecurityContext": {"runAsUser": 1001}}, "ZAQ to run as UID 1000"),
            ({"securityContext": {"runAsUser": 0}}, "ZAQ to run as UID 1000"),
            ({"podSecurityContext": {"fsGroup": 1001}}, "podSecurityContext.fsGroup=1000"),
        ]
        base = {"image": MATCHED_APP, "commercialGateway": GATEWAY}
        for values, message in cases:
            with self.subTest(values=values):
                failure = render(dict(base, **values))
                self.assertNotEqual(failure.returncode, 0)
                self.assertIn(message, failure.stderr)

        docs = documents(render(dict(base, podSecurityContext={"runAsUser": 2000},
                                     securityContext={"runAsUser": 1000})))
        self.assertEqual(pod(docs)["containers"][0]["securityContext"]["runAsUser"], 1000)

    def test_invalid_gateway_values_fail_schema_validation(self):
        for gateway in (
            {"image": True}, {"image": " gateway"}, {"image": "https://registry.example.com/gateway"},
            {"imagePullSecret": "namespace/secret"}, {"pullPolicy": "Sometimes"},
            {"enabled": True}, {"resources": "none"},
            {"portalBindingKeys": {"existingConfigMap": "namespace/config"}},
            {"portalBindingKeys": {"existingConfigMap": "portal..keys"}},
        ):
            with self.subTest(gateway=gateway):
                failure = render({"commercialGateway": gateway})
                self.assertNotEqual(failure.returncode, 0)
                self.assertIn("commercialGateway", failure.stderr)

        for field in KEYS_ENV:
            for value in ("{}", {"value": "{}"}, {"key": False}, {"key": ""},
                          {"key": "data/keys"}, {"key": "..keys"}, {"key": "a" * 254}):
                with self.subTest(field=field, value=value):
                    failure = render({"commercialGateway": {field: value}})
                    self.assertNotEqual(failure.returncode, 0)
                    self.assertRegex(failure.stderr, rf"commercialGateway[./]{field}\b")
