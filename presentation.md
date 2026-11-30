# Weekly Engineering Summary: Multi-Cluster Platform Modernization & Reliability Hardening

## Executive Introduction

Over the past week, we focused on transforming our multi-cluster sandbox platform from an ad-hoc, procedurally managed infrastructure into an **enterprise-grade, Kubernetes-native, and highly available architecture**.

Previously, the platform relied heavily on host-level OS cron jobs, manual bash configurations, and a monolithic deployment model where the primary hub represented a single point of failure (SPOF). Our core objectives this week were:
1. **Eliminate Single Points of Failure** across ingress and cluster management.
2. **Standardize all clusters (Hubs, Cortex, and Spokes) onto declarative Helm releases**.
3. **Automate end-to-end multi-cluster provisioning** into a reliable "single-command" setup.
4. **Harden security boundaries** against metadata credential leakage from untrusted workloads.

---

## 1. Decoupled Ingress Gateway with Active-Standby Failover

* **Why We Made the Change:**
  Previously, Envoy Gateway ran as an ad-hoc Docker container directly on the PrimaryHub EC2 host (`docker run --name envoy-gateway`). If PrimaryHub experienced hardware failure, OS kernel panic, or required maintenance, the gateway died with it—completely severing ingress traffic to the platform, even if SecondaryHub was healthy.
* **What Was Implemented:**
  Packaged Envoy Gateway into an independent, containerized Helm subchart ([`codeInspector/charts/envoy-gateway/`](file:///home/berrybytes/Desktop/Kamal/01-Sandbox/codeInspector/charts/envoy-gateway/)) deployed onto the dedicated **Cortex observability cluster**. Configured Layer 7 priority routing with automated failover: PrimaryHub (Priority 0) and SecondaryHub (Priority 1) over the encrypted cross-region WireGuard mesh.
* **Advantage over Previous Setup:**
  * **Zero Ingress SPOF:** Ingress lives independently of the application hubs.
  * **Seamless High Availability:** If PrimaryHub goes offline, traffic instantly reroutes to SecondaryHub without DNS updates or manual administrator intervention.

---

## 2. Standardized Spoke Clusters via Declarative Helm (`values-spoke.yaml`)

* **Why We Made the Change:**
  Historically, Spoke clusters (workload runners) were configured using fragmented bash scripts and raw YAML snippets. Attempting to run our root Helm chart on Spokes failed because the chart was tightly coupled with Hub-only dependencies (CloudNativePG databases, RabbitMQ, OpenSandbox server APIs, and hub-specific OCM namespaces).
* **What Was Implemented:**
  * Authored a cluster-agnostic profile: [`codeInspector/values-spoke.yaml`](file:///home/berrybytes/Desktop/Kamal/01-Sandbox/codeInspector/values-spoke.yaml).
  * Stripped all Hub bloat while enabling essential spoke workload requirements: `nodeNetworkAgent` (WireGuard mesh), `sealed-secrets`, `RuntimeClass` definitions (`gvisor` & `kata-fc`), and lightweight `prometheus` scraping with remote-write to Cortex.
  * Added template guards in subcharts to prevent referencing Hub-only CRDs or namespaces.
  * Live-verified Helm rollouts across **Spoke1 (eu-central-1 / Frankfurt)** and **Spoke2 (ap-south-1 / Mumbai)**.
* **Advantage over Previous Setup:**
  * **Declarative Consistency:** All clusters in the fleet are now version-controlled Helm releases (`helm list -A`).
  * **Horizontal Scalability:** Adding `spoke3`, `spoke4`, or `spokeN` in any AWS region requires zero code changes—the exact same `values-spoke.yaml` applies uniformly.
  * **Auditability & Rollback:** Spoke configurations can now be tracked, diffed, upgraded, or rolled back using standard Helm revision history.

---

## 3. Kubernetes-Native WireGuard Mesh (`node-network-agent` & CRDs)

* **Why We Made the Change:**
  The cross-cluster encrypted network previously relied on a root host cron job (`/etc/cron.d/wireguard-sync`) running every minute via bash. Host cron offered zero Kubernetes observability, had no self-healing mechanisms if a process hung, and required manual SSH access to diagnose mesh issues.
* **What Was Implemented:**
  * Created a Kubernetes Custom Resource Definition: [`WireGuardPeer`](file:///home/berrybytes/Desktop/Kamal/01-Sandbox/codeInspector/crds/wireguard-peer-crd.yaml) (`networking.opensandbox.io/v1alpha1`).
  * Built the `nodeNetworkAgent` DaemonSet ([`codeInspector/templates/node-network-agent.yaml`](file:///home/berrybytes/Desktop/Kamal/01-Sandbox/codeInspector/templates/node-network-agent.yaml)) which continuously discovers topology from AWS Systems Manager (`/sandbox/clusters`), applies kernel `wg syncconf`, and updates CR status.
* **Advantage over Previous Setup:**
  * **Full Kubernetes Observability:** Engineers can view mesh connectivity, handshakes, and IPs directly via standard tooling: `kubectl get wireguardpeers -o wide`.
  * **Eliminated Host Crons:** No background OS-level cron dependencies to maintain or debug.
  * **Self-Healing:** If an EC2 instance reboots or IP changes, the DaemonSet reconciles the interface in seconds.

---

## 4. Script Codebase Deduplication & 1-Shot Multi-Cluster Provisioning

* **Why We Made the Change:**
  The provisioning script directory ([`script/prod-docker-multi-script/`](file:///home/berrybytes/Desktop/Kamal/01-Sandbox/script/prod-docker-multi-script/)) had accumulated nearly 500 lines of shadowed, duplicate bash functions across multiple library files. Crucially, the `cortex` cluster and spoke Helm steps were not wired into the main flow, meaning setting up a cluster required manual multi-step intervention.
* **What Was Implemented:**
  * Removed 478 lines of redundant/dead code from `lib/network.sh`, `lib/ocm.sh`, and `lib/clusters.sh`.
  * Integrated Cortex deployment (`phase_12c`) and Spoke Helm rollouts (`phase_18`) directly into [`lib/main.sh`](file:///home/berrybytes/Desktop/Kamal/01-Sandbox/script/prod-docker-multi-script/lib/main.sh).
  * Standardized instance targets in [`prod.env`](file:///home/berrybytes/Desktop/Kamal/01-Sandbox/script/prod-docker-multi-script/prod.env).
* **Advantage over Previous Setup:**
  * **Zero-Touch Provisioning:** Entering fresh EC2 instance IDs and private IPs into `prod.env` allows `./docker-multi-cluster.sh` to build all 5 clusters (PrimaryHub, SecondaryHub, Cortex, Spoke1, Spoke2) end-to-end in a single run.
  * **Maintainability:** Cleaner, deduplicated codebase with clear phase gates and idempotency checks.

---

## 5. Workload Security: EC2 IMDSv2 Hop Limit Hardening

* **Why We Made the Change:**
  KinD container pods run on worker nodes using container runtimes that share the host network bridge. Previously, the AWS EC2 instance metadata token hop limit was set to `3`. This allowed any container running on the node to reach `http://169.254.169.254/latest/meta-data/` and steal AWS IAM instance credentials.
* **What Was Implemented:**
  Enforced an AWS EC2 metadata token hop limit of `1` (`--http-put-response-hop-limit 1`) across all fleet instances.
* **Advantage over Previous Setup:**
  * **Workload Isolation:** When a container attempts to call the link-local metadata IP, the packet's TTL expires at the host network boundary and is dropped immediately.
  * **Zero Operational Disruption:** Host-level daemons (such as AWS Systems Manager Agent and CloudWatch) continue to function normally.

---

## Architecture Summary: Before vs. After

| Capability | Previous State (Before) | Current State (After) | Advantage |
| :--- | :--- | :--- | :--- |
| **Ingress High Availability** | Ad-hoc Docker container on PrimaryHub host. (Downtime if PrimaryHub fails) | Dedicated subchart on Cortex cluster with L7 priority failover (Primary 0, Secondary 1). | Ingress survives complete PrimaryHub failure without manual intervention. |
| **Spoke Configuration** | Procedural bash scripts & unmanaged YAML manifests. | Declarative Helm release via generic [`values-spoke.yaml`](file:///home/berrybytes/Desktop/Kamal/01-Sandbox/codeInspector/values-spoke.yaml). | Versioned, auditable, and instantly scalable to $N$ spoke clusters. |
| **Mesh Networking** | Host-level OS root cron job (`/etc/cron.d/wireguard-sync`). | Kubernetes-native DaemonSet (`nodeNetworkAgent`) with `WireGuardPeer` CRDs. | Self-healing, zero host cron dependencies, and visible via `kubectl get wireguardpeers`. |
| **Fleet Provisioning** | Multi-step fragmented manual execution; ~500 lines of dead/duplicate code. | Fully automated 18-phase pipeline in [`docker-multi-cluster.sh`](file:///home/berrybytes/Desktop/Kamal/01-Sandbox/script/prod-docker-multi-script/docker-multi-cluster.sh). | True "one-shot" bootstrap from clean EC2 instances to fully running fleet. |
| **EC2 Metadata Security** | Hop limit = 3. Containers inside pods could query AWS IAM metadata. | Hop limit = 1. Packets dropped before entering container namespaces. | Prevents untrusted sandbox code from compromising AWS IAM roles. |
