# Changelog

## [0.3.0](https://github.com/www-zaq-ai/zaq-helm-chart/compare/chart-v0.2.0...chart-v0.3.0) (2026-12-25)


### Features

* **chart:** configure Gateway license keys and ZAQ version ([#17](https://github.com/www-zaq-ai/zaq-helm-chart/issues/17)) ([5c7e51e](https://github.com/www-zaq-ai/zaq-helm-chart/commit/5c7e51ef110a34edb9c90d388ed079a3b3fe566b))

## [0.2.0](https://github.com/www-zaq-ai/zaq-helm-chart/compare/chart-v0.1.0...chart-v0.2.0) (2026-12-06)


### Features

* **chart:** add optional commercial gateway sidecar ([#13](https://github.com/www-zaq-ai/zaq-helm-chart/issues/13)) ([b44ef10](https://github.com/www-zaq-ai/zaq-helm-chart/commit/b44ef10a7b2fc828dd5ae427667a959ef9d97a72))
* **chart:** load gateway Portal binding keys from a ConfigMap ([#16](https://github.com/www-zaq-ai/zaq-helm-chart/issues/16)) ([bfa2e91](https://github.com/www-zaq-ai/zaq-helm-chart/commit/bfa2e910df8c0a0f35ad2e75bdf88ddd43295b9e))
* commercial gateway sidecar resources ([#15](https://github.com/www-zaq-ai/zaq-helm-chart/issues/15)) ([4aa1413](https://github.com/www-zaq-ai/zaq-helm-chart/commit/4aa14137ec02e68e2371a6b473682a64e2dc23ca))

## 0.1.0 (2026-11-21)


### ⚠ BREAKING CHANGES

* unify database TLS settings and require ZAQ v0.19.1 ([#11](https://github.com/www-zaq-ai/zaq-helm-chart/issues/11))

### Features

* add custom environment variables and upgrade to ZAQ v0.19.0 ([#8](https://github.com/www-zaq-ai/zaq-helm-chart/issues/8)) ([5679ed7](https://github.com/www-zaq-ai/zaq-helm-chart/commit/5679ed71a7adf8d4b9596a7aab95ac5329f9b1f6))
* add deployable ZAQ Helm chart ([7d9efba](https://github.com/www-zaq-ai/zaq-helm-chart/commit/7d9efbaeced2a0d59eab8c35720f17f02a51d879))
* add deployable ZAQ Helm chart ([6faf177](https://github.com/www-zaq-ai/zaq-helm-chart/commit/6faf17714d8f618dc783a80cebf4c18e6467b8c8))
* add optional PostgreSQL preflight and Rancher chart guidance ([#5](https://github.com/www-zaq-ai/zaq-helm-chart/issues/5)) ([c43a8c1](https://github.com/www-zaq-ai/zaq-helm-chart/commit/c43a8c13e125c136a1829b271bd0bcda0ba451fe))
* add verified application database TLS support ([#9](https://github.com/www-zaq-ai/zaq-helm-chart/issues/9)) ([910b21a](https://github.com/www-zaq-ai/zaq-helm-chart/commit/910b21a4a956858708e9038b28a38a1fbd6ff4ca))
* unify database TLS settings and require ZAQ v0.19.1 ([#11](https://github.com/www-zaq-ai/zaq-helm-chart/issues/11)) ([c784ac6](https://github.com/www-zaq-ai/zaq-helm-chart/commit/c784ac62c3ac6f251f017645c6316f18f135da8b))


### Bug Fixes

* adjust ingress defaults and remove URL overrides ([#7](https://github.com/www-zaq-ai/zaq-helm-chart/issues/7)) ([0228492](https://github.com/www-zaq-ai/zaq-helm-chart/commit/022849268dfba6c50ddb49a4b943b6ea5c27d03d))
* questions adjustments for rancher deployment ([#6](https://github.com/www-zaq-ai/zaq-helm-chart/issues/6)) ([3adc234](https://github.com/www-zaq-ai/zaq-helm-chart/commit/3adc234af5d785f187324c870f84854bdbcf8419))
* support custom Service ports for ingress routing ([#10](https://github.com/www-zaq-ai/zaq-helm-chart/issues/10)) ([5352dfc](https://github.com/www-zaq-ai/zaq-helm-chart/commit/5352dfcaddfb46553d1c05a8d96cbdbb3edfe5c2))
