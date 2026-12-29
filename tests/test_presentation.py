import copy
from pathlib import Path
import subprocess
import tarfile
import tempfile
import unittest

import jsonschema
import yaml

from test_chart import CHART, DEFAULTS, HELM, SCHEMA, documents, pod, render


def lookup(data, name):
    for part in name.split("."):
        data = data[part]
    return data


def question_schema(name):
    node = SCHEMA
    for part in name.split("."):
        if "$ref" in node:
            node = SCHEMA["definitions"][node["$ref"].split("/")[-1]]
        node = node.get("properties", {}).get(part, node.get("additionalProperties"))
        if node is None or not isinstance(node, dict):
            raise KeyError(name)
    if "$ref" in node:
        node = SCHEMA["definitions"][node["$ref"].split("/")[-1]]
    return node


def visible(question, values):
    for condition in question.get("show_if", "").split("&&"):
        if not condition:
            continue
        path, wanted = condition.split("=", 1)
        actual = lookup(values, path)
        if wanted == "":
            if actual not in (None, ""):
                return False
        elif wanted in {"true", "false"}:
            if actual is not (wanted == "true"):
                return False
        elif actual != wanted:
            return False
    return True


class PresentationTests(unittest.TestCase):
    def setUp(self):
        self.questions = yaml.safe_load((CHART / "questions.yaml").read_text())["questions"]

    def test_question_paths_types_defaults_and_enum_options(self):
        names = [q["variable"] for q in self.questions]
        self.assertEqual(len(names), len(set(names)))
        for q in self.questions:
            with self.subTest(variable=q["variable"]):
                expected = lookup(DEFAULTS, q["variable"])
                self.assertEqual(q["default"], expected)
                self.assertIs(type(q["default"]), type(expected))
                field = question_schema(q["variable"])
                jsonschema.validate(q["default"], dict(field, definitions=SCHEMA["definitions"]))
                types = {"boolean": bool, "int": int, "string": str, "enum": str,
                         "secret": str, "hostname": str, "pvc": str, "array[string]": list,
                         "map[string]": dict}
                if q["type"] == "storageclass":
                    self.assertIsNone(expected)
                else:
                    self.assertIsInstance(expected, types[q["type"]])
                if q["type"] == "enum":
                    self.assertEqual(q["options"], field["enum"])
                for key in ["min", "max"]:
                    if key in q:
                        self.assertEqual(q[key], field["minimum" if key == "min" else "maximum"])

    def test_only_secret_names_and_key_mappings_not_credentials(self):
        selectors = {q["variable"] for q in self.questions if q["type"] == "secret"}
        self.assertEqual(selectors, {"secrets.existingSecret", "database.provisioning.existingSecret",
                                     "database.tls.ca.existingSecret", "commercialGateway.imagePullSecret"})
        self.assertFalse(any(q["type"] == "password" for q in self.questions))
        self.assertFalse(any(q["type"] == "yaml" for q in self.questions))  # Rancher 2.10 emits text, not typed arrays.
        for q in self.questions:
            if "password" in q["variable"].lower() or q["variable"].endswith(("secretKeyBase", "encryptionKey")):
                self.assertIn(".keys.", q["variable"])
                self.assertEqual(q["type"], "string")

    def test_conditional_fields_match_configuration(self):
        app_only = copy.deepcopy(DEFAULTS)
        app_only["database"]["provisioning"]["enabled"] = False
        enabled = copy.deepcopy(DEFAULTS)
        enabled["preflight"]["enabled"] = True
        enabled["ingress"]["enabled"] = True
        for q in self.questions:
            visible(q, DEFAULTS)  # Every conditional path must resolve in actual values.
            if q["variable"].startswith("database.provisioning.") and q["variable"] != "database.provisioning.enabled":
                self.assertTrue(visible(q, DEFAULTS))
                self.assertFalse(visible(q, app_only))
            if q["variable"] == "secrets.keys.readerPassword":
                self.assertFalse(visible(q, app_only))
            if ((q["variable"].startswith("preflight.") and q["variable"] != "preflight.enabled")
                    or (q["variable"].startswith("ingress.") and q["variable"] not in {"ingress.enabled", "ingress.tlsSecretName"})):
                self.assertFalse(visible(q, DEFAULTS))
                self.assertTrue(visible(q, enabled))
        reuse = copy.deepcopy(DEFAULTS)
        reuse["persistence"]["existingClaim"] = "data"
        for q in self.questions:
            if q["variable"] in {"persistence.storageClass", "persistence.size", "persistence.retain"}:
                self.assertFalse(visible(q, reuse))
        # Form defaults and representative typed answers must still render offline.
        documents(render())
        documents(render({"persistence": {"existingClaim": "data"},
                          "database": {"provisioning": {"enabled": False}},
                          "preflight": {"enabled": True}}))

    def test_database_tls_has_one_switch_and_conditional_shared_mode(self):
        questions = {q["variable"]: q for q in self.questions}
        self.assertNotIn("database.provisioning.sslMode", questions)
        self.assertNotIn("preflight.sslMode", questions)
        self.assertEqual(questions["database.tls.libpqMode"]["options"], ["require", "verify-ca", "verify-full"])
        enabled = copy.deepcopy(DEFAULTS)
        enabled["database"]["tls"]["enabled"] = True
        for name in ["database.tls.libpqMode", "database.tls.ca.existingSecret", "database.tls.ca.key"]:
            self.assertFalse(visible(questions[name], DEFAULTS))
            self.assertTrue(visible(questions[name], enabled))

    def test_zaq_version_text_field_uses_helm_image_validation(self):
        question = next(q for q in self.questions if q["variable"] == "image.tag")
        self.assertEqual(question["type"], "string")
        self.assertIs(question["required"], True)
        self.assertNotIn("options", question)

        for tag in ("v0.19.1", "v0.20.2", "1.0.0"):
            with self.subTest(tag=tag):
                spec = pod(documents(render({"image": {"tag": tag}})))
                self.assertEqual(spec["containers"][0]["image"], f'{DEFAULTS["image"]["repository"]}:{tag}')

        for tag, error in (("v0.19.0", "below minimum"), ("v0.20", "non-semantic tags"),
                           ("latest", "non-semantic tags")):
            with self.subTest(tag=tag):
                result = render({"image": {"tag": tag}})
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(error, result.stderr)

    def test_commercial_gateway_form_uses_image_and_configmap_and_secret_references(self):
        questions = {q["variable"]: q for q in self.questions}
        image = questions["commercialGateway.image"]
        pull_secret = questions["commercialGateway.imagePullSecret"]
        self.assertEqual(image["type"], "string")
        self.assertFalse(image.get("required", False))
        self.assertEqual(pull_secret["type"], "secret")
        self.assertFalse(pull_secret.get("required", False))
        # Rancher 2.10 evaluates `if` as a Jexl expression.
        self.assertEqual(pull_secret["if"], "!!commercialGateway.image")
        gateway_fields = {
            "portalBindingKeys.existingConfigMap": "",
            "portalBindingKeys.key": "GATEWAY_PORTAL_BINDING_KEYS",
            "licenseKeys.key": "GATEWAY_LICENSE_KEYS",
            "licenseDeliveryKeys.key": "GATEWAY_LICENSE_DELIVERY_KEYS",
            "licenseRecoveryKeys.key": "GATEWAY_LICENSE_RECOVERY_KEYS",
        }
        for field, default in gateway_fields.items():
            question = questions[f"commercialGateway.{field}"]
            self.assertEqual(question["type"], "string")
            self.assertEqual(question["default"], default)
            self.assertEqual(question["if"], "!!commercialGateway.image")
            self.assertEqual(question.get("required", False), field.endswith(".existingConfigMap"))
        for kind in ("requests", "limits"):
            for quantity in ("cpu", "memory"):
                question = questions[f"commercialGateway.resources.{kind}.{quantity}"]
                self.assertEqual(question["type"], "string")
                self.assertEqual(question["if"], "!!commercialGateway.image")
        documents(render({"database": {"tls": {"enabled": True, "libpqMode": "verify-ca"}},
                          "preflight": {"enabled": True}}))

    def test_ingress_form_tls_visibility_and_typed_answers(self):
        questions = {q["variable"]: q for q in self.questions}
        self.assertEqual(questions["ingress.annotations"]["type"], "map[string]")
        self.assertEqual(questions["ingress.tlsEnabled"]["type"], "boolean")
        self.assertEqual(questions["ingress.tlsSecretName"]["type"], "string")
        self.assertTrue(questions["ingress.tlsSecretName"]["required"])
        values = copy.deepcopy(DEFAULTS)
        for ingress_enabled, tls_enabled, expected in [(False, False, False), (False, True, False),
                                                        (True, False, False), (True, True, True)]:
            values["ingress"].update(enabled=ingress_enabled, tlsEnabled=tls_enabled)
            self.assertEqual(visible(questions["ingress.tlsSecretName"], values), expected)
        values["ingress"].update({"host": "form.example.org", "tlsSecretName": "future-tls"})
        values["ingress"]["annotations"].update({"cert-manager.io/cluster-issuer": "letsencrypt-prod",
                                                "nginx.ingress.kubernetes.io/proxy-send-timeout": "7200"})
        values["app"]["host"] = "form.example.org"
        jsonschema.validate(values, SCHEMA)
        docs = documents(render(values))
        ingress = next(d for d in docs if d["kind"] == "Ingress")
        self.assertEqual(ingress["metadata"]["annotations"], values["ingress"]["annotations"])
        self.assertEqual(ingress["spec"]["tls"], [{"secretName": "future-tls", "hosts": ["form.example.org"]}])

    def test_chart_archive_includes_documentation_and_form(self):
        with tempfile.TemporaryDirectory() as directory:
            subprocess.run([HELM, "package", str(CHART), "--destination", directory],
                           capture_output=True, text=True, check=True)
            archive = next(Path(directory).glob("*.tgz"))
            with tarfile.open(archive) as package:
                files = set(package.getnames())
                self.assertIn("zaq/README.md", files)
                self.assertIn("zaq/questions.yaml", files)
                readme = package.extractfile("zaq/README.md").read().decode()
                self.assertIn("secretKeyRef", (CHART / "templates/_helpers.tpl").read_text())
                self.assertIn("v0.19.2 image includes verified application TLS", readme)
                self.assertIn("global.cattle", readme)
                self.assertIn("https://github.com/www-zaq-ai/zaq-helm-chart/blob/main/docs/", readme)
                self.assertEqual(yaml.safe_load(package.extractfile("zaq/questions.yaml"))["questions"], self.questions)

    def test_icon_is_pinned_official_asset_and_default_application_version(self):
        chart = yaml.safe_load((CHART / "Chart.yaml").read_text())
        self.assertRegex(chart["icon"], r"^https://raw\.githubusercontent\.com/www-zaq-ai/zaq/[a-f0-9]{40}/priv/static/images/zaq\.png$")
        self.assertEqual(chart["appVersion"], "0.19.2")
        self.assertIn("agents", chart["keywords"])
