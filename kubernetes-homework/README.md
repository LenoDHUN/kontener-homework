# Multi-Component Cloud Native Application — Kubernetes Homework (GI3URU)

A two-tier web application (Nginx frontend + Python/Flask backend) with a separate
Python load generator, Horizontal Pod Autoscaling and a Helm chart for automated
deployment.

| Item | Value |
|---|---|
| Neptun code | `GI3URU` |
| Kubernetes namespace | `gi3uru` (Kubernetes names must be lowercase) |
| Helm chart name | `gi3uruhw` (`YourNeptunCodeHW`, lowercased) |
| Helm release name | `webapp` |
| RandomPort-1 (`python-backend` ClusterIP port) | `6237` |
| RandomPort-2 (`nginx-frontend` NodePort) | `31742` |
| Python image | `lenodhun/python-homework:1.0` and `:2.0` (Docker Hub) |
| Cluster | local `minikube` (Docker driver, node IP `192.168.49.2`) with `metrics-server` |

> **Note on the namespace:** some sections of the assignment mention `namespace: webapp`,
> others require the Neptun code. This project uses **`gi3uru` everywhere** (manifests,
> Helm, `deploy.sh`).

## Table of contents

1. [Application overview](#1-application-overview)
2. [Architecture](#2-architecture)
3. [Docker image creation](#3-docker-image-creation)
4. [Kubernetes deployment](#4-kubernetes-deployment)
5. [Load generation](#5-load-generation)
6. [Resource management](#6-resource-management)
7. [HPA](#7-hpa)
8. [Fault tolerance](#8-fault-tolerance)
9. [Helm](#9-helm)
10. [Test results](#10-test-results)

### Repository structure

```text
kubernetes-homework/
├── python-app/
│   ├── app.py                # Flask server + load generator (APP_MODE)
│   ├── Dockerfile
│   └── requirements.txt
├── nginx/
│   ├── index.html            # HTML page (served from a ConfigMap)
│   └── nginx.conf            # reverse-proxy config (served from a ConfigMap)
├── k8s/                      # raw Kubernetes manifests (Sections 3–8)
│   ├── python-deployment.yaml
│   ├── python-service.yaml
│   ├── python-hpa.yaml
│   ├── nginx-configmap.yaml
│   ├── nginx-deployment.yaml
│   ├── nginx-service.yaml
│   ├── load-generator-configmap.yaml
│   └── load-generator-deployment.yaml
├── helm/
│   └── webapp/               # Helm chart "gi3uruhw"
│       ├── Chart.yaml
│       ├── values.yaml
│       ├── README.md
│       └── templates/        # the same 8 resources, parameterised
├── screenshots/              # evidence for Section 10
├── deploy.sh                 # helm upgrade --install wrapper
└── README.md
```

---

## 1. Application overview

The application consists of three workloads running in the `gi3uru` namespace:

| Component | Kubernetes objects | Purpose |
|---|---|---|
| **Nginx frontend** | Deployment `nginx-frontend` (1 replica), NodePort Service `nginx-frontend` (`31742`), ConfigMap `nginx-config` | Serves a static HTML page and reverse-proxies `/api/*` and `/health` to the Python backend. Uses the official `nginx:1.25-alpine` image; both `nginx.conf` and `index.html` come from the ConfigMap. |
| **Python backend** | Deployment `python-backend` (2–5 replicas), ClusterIP Service `python-backend` (`6237 → 5000`), HPA `python-hpa` | Flask application (`APP_MODE=server`) exposing the JSON API and a CPU-intensive endpoint. |
| **Python load generator** | Deployment `python-load-generator` (1 replica), ConfigMap `load-generator-config` | The **same image** as the backend, started with `APP_MODE=load-generator`. Sends concurrent batches of `/api/compute` requests to the backend Service to drive CPU usage and trigger the HPA. |

### Backend API

| Endpoint | Description | Example response |
|---|---|---|
| `GET /api/message` | Simple JSON message | `{"application":"Kubernetes homework","message":"Hello from Python!"}` |
| `GET /api/info` | Hostname (`socket.gethostname()`, i.e. the Pod name) and version | `{"hostname":"python-backend-7d8665b77f-mqnms","version":"1.0"}` |
| `GET /api/compute?seconds=N` | Counts prime numbers for `N` seconds (default 5, clamped to 0.1–15 s) | `{"hostname":"…","execution_time":3.0,"calculation":"prime numbers","result":27904}` |
| `GET /health` | Returns HTTP 200; used by readiness and liveness probes | `{"status":"healthy"}` |

The Flask server runs with `threaded=True`, so concurrent `/api/compute` requests execute
in parallel and produce measurable CPU load.

---

## 2. Architecture

```mermaid
flowchart TD
    Client["Browser / HTTP client"]

    subgraph NS["Namespace: gi3uru"]
        NSvc["Service nginx-frontend<br/>NodePort 80 → 31742"]
        NCM[("ConfigMap nginx-config<br/>nginx.conf + index.html")]
        Nginx["Deployment nginx-frontend<br/>1 replica · nginx:1.25-alpine"]

        PSvc["Service python-backend<br/>ClusterIP 6237 → 5000"]
        Py["Deployment python-backend<br/>2–5 replicas · APP_MODE=server"]
        HPA["HPA python-hpa<br/>min 2 · max 5 · CPU 50%"]

        LCM[("ConfigMap load-generator-config")]
        LG["Deployment python-load-generator<br/>1 replica · APP_MODE=load-generator"]
    end

    Client -- "http://192.168.49.2:31742" --> NSvc --> Nginx
    NCM -. mounted as files .-> Nginx
    Nginx -- "http://python-backend:6237 (Service DNS)" --> PSvc
    PSvc --> Py
    HPA -. scales .-> Py
    LCM -. envFrom .-> LG
    LG -- "GET /api/compute (Service DNS)" --> PSvc
```

ASCII version:

```text
 Browser / HTTP client
        │  http://<NODE-IP>:31742
        ▼
 ┌──────────────────────────────┐      ConfigMap nginx-config
 │ Service nginx-frontend       │      (nginx.conf, index.html)
 │ NodePort 80 → 31742          │                │ mounted
 └──────────────┬───────────────┘                ▼
                ▼                      ┌──────────────────────────┐
        Nginx Pod (1 replica) ◄────────┤ Deployment nginx-frontend│
                │                      └──────────────────────────┘
                │ http://python-backend:6237  (Kubernetes DNS)
                ▼
 ┌──────────────────────────────┐
 │ Service python-backend       │◄─────────────────────────────┐
 │ ClusterIP 6237 → 5000        │                              │
 └──────────────┬───────────────┘                              │ GET /api/compute
                ▼                                              │
   Python backend Pods (2–5)  ◄── HPA python-hpa (CPU 50%)     │
                                                               │
   Load-generator Pod (1) ─────────────────────────────────────┘
        ▲ envFrom
   ConfigMap load-generator-config
```

Key points:

- External traffic only enters through the **NodePort** Service of Nginx.
- Nginx and the load generator both reach the backend through the **ClusterIP Service DNS
  name** `python-backend:6237` — never through Pod IPs. The Service load-balances between
  all ready backend Pods.
- The load generator talks to the backend **directly**, independently of Nginx.

---

## 3. Docker image creation

### Dockerfile

```dockerfile
FROM python:3.11-slim
ENV PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app.py .
EXPOSE 5000
CMD ["python", "app.py"]
```

Dependencies (`requirements.txt`): `Flask==3.0.3`, `requests==2.32.3`.

### Operating modes (`APP_MODE`)

One image is used for two purposes; `app.py` reads the `APP_MODE` environment variable at
startup:

| `APP_MODE` | Behaviour |
|---|---|
| `server` (default) | Starts the Flask HTTP server on port 5000. |
| `load-generator` | Reads `BACKEND_URL`, `REQUEST_INTERVAL`, `COMPUTE_DURATION`, `CONCURRENT_REQUESTS` from the environment and sends request batches forever. |

Any other value makes the application exit with an error.

### Build, test and push

```bash
docker login -u lenodhun
cd python-app

# Version 1.0
docker build -t lenodhun/python-homework:1.0 .
docker push lenodhun/python-homework:1.0

# Quick local test of the server mode
docker run -d --name test-python -p 5000:5000 -e APP_MODE=server lenodhun/python-homework:1.0
curl -s http://localhost:5000/health
curl -s http://localhost:5000/api/message
curl -s http://localhost:5000/api/info
curl -s "http://localhost:5000/api/compute?seconds=2"
docker rm -f test-python
```

Version **2.0** (used for the rolling-update experiment, Section 8.2) only changes the
defaults of `APP_VERSION` to `"2.0"` and `APP_MESSAGE` to `"Hello from Python v2.0!"`:

```bash
docker build -t lenodhun/python-homework:2.0 .
docker push lenodhun/python-homework:2.0
```

The `latest` tag is never used; every deployment references an explicit version tag.

---

## 4. Kubernetes deployment

### Prerequisites (local minikube cluster)

```bash
minikube start --driver=docker --cpus=4 --memory=4096
minikube addons enable metrics-server   # required for kubectl top and the HPA
kubectl top nodes                       # verify metrics are available
```

### Apply the raw manifests

```bash
kubectl create namespace gi3uru
kubectl config set-context --current --namespace=gi3uru

kubectl apply -f k8s/python-deployment.yaml
kubectl apply -f k8s/python-service.yaml
kubectl apply -f k8s/nginx-configmap.yaml
kubectl apply -f k8s/nginx-deployment.yaml
kubectl apply -f k8s/nginx-service.yaml
kubectl apply -f k8s/load-generator-configmap.yaml
kubectl apply -f k8s/load-generator-deployment.yaml
kubectl apply -f k8s/python-hpa.yaml

kubectl wait --for=condition=ready pod --all -n gi3uru --timeout=120s
kubectl get all -n gi3uru
kubectl get hpa -n gi3uru
```

The Nginx ConfigMap is generated from the files in `nginx/`, so changing the HTML or the
proxy configuration never requires rebuilding an image:

```bash
kubectl create configmap nginx-config -n gi3uru \
  --from-file=nginx.conf=nginx/nginx.conf \
  --from-file=index.html=nginx/index.html \
  --dry-run=client -o yaml > k8s/nginx-configmap.yaml
```

### Resource summary

| Resource | Name | Key settings |
|---|---|---|
| Deployment | `python-backend` | 2 replicas, `lenodhun/python-homework:1.0`, port 5000, `APP_MODE=server`, readiness + liveness probe on `/health` |
| Service | `python-backend` | `ClusterIP`, port `6237` → targetPort `5000` |
| HPA | `python-hpa` | `autoscaling/v2`, 2–5 replicas, CPU 50% |
| Deployment | `nginx-frontend` | 1 replica, `nginx:1.25-alpine`, port 80, ConfigMap mounted via `subPath` to `/etc/nginx/conf.d/default.conf` and `/usr/share/nginx/html/index.html` |
| Service | `nginx-frontend` | `NodePort`, port 80 → 80, nodePort `31742` |
| ConfigMap | `nginx-config` | `nginx.conf`, `index.html` |
| Deployment | `python-load-generator` | 1 replica, same image, `APP_MODE=load-generator`, `envFrom: load-generator-config` |
| ConfigMap | `load-generator-config` | `BACKEND_URL`, `REQUEST_INTERVAL`, `COMPUTE_DURATION`, `CONCURRENT_REQUESTS` |

### Nginx reverse proxy

`nginx/nginx.conf` serves `/` from `/usr/share/nginx/html` and forwards `/api/message`,
`/api/info`, `/api/compute` and `/health` to `http://python-backend:6237/...`
(`proxy_read_timeout 30s` for `/api/compute` so 15-second computations do not time out).

### Accessing the application

```bash
curl -s http://192.168.49.2:31742/                 # HTML page
curl -s http://192.168.49.2:31742/api/message
for i in $(seq 1 10); do curl -s http://192.168.49.2:31742/api/info; echo; done
curl -s "http://192.168.49.2:31742/api/compute?seconds=2"
curl -i http://192.168.49.2:31742/health
```

(`minikube service nginx-frontend -n gi3uru --url` prints the URL if the node IP differs.)

---

## 5. Load generation

### How it works

In `load-generator` mode `app.py`:

1. reads its configuration from environment variables (nothing is hardcoded),
2. builds a `ThreadPoolExecutor` with `CONCURRENT_REQUESTS` workers,
3. sends `CONCURRENT_REQUESTS` parallel `GET <BACKEND_URL>/api/compute?seconds=<COMPUTE_DURATION>` requests,
4. logs every result (HTTP status, answering backend hostname, execution time) or error,
5. sleeps `REQUEST_INTERVAL` seconds and repeats forever.

Example log lines:

```text
[INFO] Starting batch #97 (1 concurrent requests)
[INFO] Batch #97 result: HTTP 200 from python-backend-65d4b4656f-4wn2c (time=1.03s, result=27904)
[INFO] Batch #97 complete. Sleeping 15.0s...
```

### ConfigMap parameters

| Parameter | Description | Initial value |
|---|---|---|
| `BACKEND_URL` | Backend Service URL (Service DNS name) | `http://python-backend:6237` |
| `REQUEST_INTERVAL` | Pause between batches (s) | `1` |
| `COMPUTE_DURATION` | Duration of each calculation (s) | `5` |
| `CONCURRENT_REQUESTS` | Parallel requests per batch | `3` |

The ConfigMap is injected with `envFrom`. Environment variables are **not** refreshed in a
running container, so after every change the Deployment is restarted:

```bash
kubectl apply -f k8s/load-generator-configmap.yaml
kubectl rollout restart deployment/python-load-generator -n gi3uru
kubectl exec deployment/python-load-generator -n gi3uru -- env | grep -E "REQUEST_INTERVAL|COMPUTE_DURATION|CONCURRENT_REQUESTS"
```

(With Helm the restart is automatic: the load-generator Pod template carries a
`checksum/config` annotation computed from the ConfigMap, so any change in `values.yaml`
produces a new Pod.)

### Experiments

| Experiment | `REQUEST_INTERVAL` | `COMPUTE_DURATION` | `CONCURRENT_REQUESTS` | Expected result |
|---|---|---|---|---|
| Low load | `10` | `1` | `1` | low CPU, 2 replicas |
| Medium load | `3` | `3` | `3` | increased CPU |
| High load | `1` | `10` | `10` | significant CPU, HPA scales up |
| Scale-down / low | `15` | `1` | `1` | HPA returns to 2 replicas |

Observed results (screenshots in [Section 10](#10-test-results)):

- On this 4-CPU minikube node even the **initial** configuration (`1 / 5 / 3`) was enough
  to push the backend above the 50% target, so the HPA had already scaled to 5 replicas
  before the low-load experiment started. Right after switching to low load the metrics
  still showed the earlier load (`263%`, 5 replicas — screenshot 04); metrics and the HPA
  react with a delay (metrics window + 5-minute scale-down stabilisation).
- Medium load: backend Pods at 142–292m CPU, HPA `201%/50%`, 5 replicas (screenshot 05).
- High load: every backend Pod at 217–290m CPU, HPA `404%/50%`, capped at 5 replicas
  (screenshots 06, 07).
- Low load again (`15 / 1 / 1`): after the stabilisation window the HPA went `5 → 4 → 2`,
  CPU `14%/50%` (screenshot 08). The low-load steady state with **2 replicas** is visible
  in screenshots 08 and 09.

---

## 6. Resource management

All three Deployments have requests and limits:

| Component | CPU request | CPU limit | Memory request | Memory limit |
|---|---|---|---|---|
| Python backend | `100m` | `500m` | `128Mi` | `256Mi` |
| Nginx frontend | `50m` | `250m` | `64Mi` | `128Mi` |
| Load generator | `50m` | `200m` | `64Mi` | `128Mi` |

Monitoring commands:

```bash
kubectl top pods -n gi3uru
kubectl top nodes
```

Typical values under high load: backend Pods ~220–290m CPU / 27–29Mi memory, load
generator ~11m CPU / 30Mi, Nginx ~0m / 10Mi.

### Questions

**1. What is the difference between CPU requests and CPU limits?**
The **request** is the amount of CPU reserved for the container. The scheduler only places
a Pod on a node with enough unreserved capacity, and the request is the guaranteed share
under contention. The **limit** is a hard ceiling enforced by the kernel (cgroup CFS
quota); the container may use more than its request when CPU is free, but never more than
its limit.

**2. What happens when a container tries to consume more CPU than its limit?**
It is **throttled**: the kernel stops scheduling it for the rest of the CFS period. The
container keeps running but slower. It is not killed. This is why a backend Pod never
exceeds ~500m even when its HPA utilisation shows hundreds of percent.

**3. What happens when a container exceeds its memory limit?**
Memory cannot be throttled, so the kernel OOM killer terminates the process. The container
status becomes `OOMKilled` (exit code 137) and the kubelet restarts it according to the
restart policy (`RESTARTS` increases; repeated failures lead to `CrashLoopBackOff`).

**4. Why are CPU requests important for HPA?**
The HPA computes utilisation as **current CPU usage ÷ CPU request**. Without a request the
percentage cannot be calculated and the HPA reports `<unknown>` and does not scale. With
`requests.cpu: 100m` and a 50% target, the HPA aims at ~50m average usage per backend Pod.

**5. Which component should consume most of the CPU during the high-load experiment?**
The **Python backend**, because it does the prime number computation. The load generator
only sends HTTP requests and waits (~11m), and Nginx is idle because the load generator
bypasses it (0m). The `kubectl top pods` output in screenshot 06 shows this.

---

## 7. HPA

### Configuration (`k8s/python-hpa.yaml`)

```yaml
apiVersion: autoscaling/v2
kind: HorizontalPodAutoscaler
metadata:
  name: python-hpa
  namespace: gi3uru
spec:
  scaleTargetRef:
    apiVersion: apps/v1
    kind: Deployment
    name: python-backend
  minReplicas: 2
  maxReplicas: 5
  metrics:
    - type: Resource
      resource:
        name: cpu
        target:
          type: Utilization
          averageUtilization: 50
```

The Deployment starts with `replicas: 2`; after that the HPA owns the replica count.

### Relationship between CPU request, utilisation and scaling

```text
utilisation     = average CPU usage of the backend Pods / CPU request (100m)
desiredReplicas = ceil( currentReplicas × currentUtilisation / targetUtilisation )
                  clamped to [minReplicas = 2, maxReplicas = 5]
```

Example from the high-load experiment: average usage 404m → `404%`.
`ceil(5 × 404 / 50) = 41`, clamped to **5** → condition `ScalingLimited: TooManyReplicas`.
Each Pod is also capped by its 500m limit, so a single Pod can show at most ~500%
utilisation.

Scale-up happens quickly (the HPA checks every ~15 s). Scale-down waits for a
**300-second stabilisation window**, so replicas do not flap when the load is briefly low.

### Experiments

```bash
kubectl get hpa -n gi3uru
kubectl top pods -n gi3uru
kubectl describe hpa python-hpa -n gi3uru
watch -n 5 "kubectl get hpa,pods -n gi3uru && kubectl top pods -n gi3uru"
```

| Experiment | What was done | Result |
|---|---|---|
| **A – Minimum replicas** | Deployed the application with 2 replicas, then set low load (`10/1/1`, later `15/1/1`) | The Deployment started with 2 replicas. Under low load the HPA keeps the count at **2** (`14%/50%`, `ScalingLimited: TooFewReplicas` — the HPA wants fewer than 2 but `minReplicas` stops it). Screenshot 08. |
| **B – Scale up** | High load (`1/10/10`) | CPU `404%/50%`, events `New size: 4` → `New size: 5; reason: cpu resource utilization above target`. Replicas stayed at **5** (`ScalingLimited: TooManyReplicas`), never above. Screenshot 07. |
| **C – Scale down** | Low load (`15/1/1`), waited ~6 minutes | Events `New size: 4; reason: All metrics below target` → `New size: 2`. Deployment back to **2 current / 2 desired**. Screenshot 08. |

The `FailedGetResourceMetric` warnings in `describe hpa` are from the first minute after
creation, before `metrics-server` had collected samples for the new Pods. After that the
HPA reports `ScalingActive: True / ValidMetricFound`.

---

## 8. Fault tolerance

### 8.1 Python backend recovery

```bash
kubectl get pods -n gi3uru -l app=python-backend
kubectl delete pod python-backend-7d8665b77f-j8fnl -n gi3uru
kubectl get pods -n gi3uru -w
curl -s http://192.168.49.2:31742/api/info
```

Result: the deleted Pod `…-j8fnl` went to `Terminating`. Its ReplicaSet created the
replacement Pod `…-bjjgk`, which was `Running 1/1` after a few seconds (19 s old in the
screenshot). The other backend Pod kept serving traffic through the Service the whole
time. The frontend still answered `HTTP/1.1 200 OK` (screenshot 09). The backend kept 2
Pods throughout.

### 8.2 Nginx frontend recovery

```bash
kubectl get pods -n gi3uru -l app=nginx-frontend
kubectl delete pod <NGINX_POD_NAME> -n gi3uru
kubectl get pods -n gi3uru -w
curl -I http://192.168.49.2:31742/
```

The `nginx-frontend` ReplicaSet creates a new Pod with a new name. During the few seconds
the only replica is down, the NodePort has no endpoint and the frontend is briefly
unavailable. When the new Pod is `Running`, `curl -I` returns `200 OK` again. The
configuration is not lost because it lives in the `nginx-config` ConfigMap, not in the Pod.

### 8.3 Explanations

**What is the role of a Deployment?**
It describes the desired state of an application (image, replicas, Pod template, update
strategy). It creates and manages ReplicaSets, performs rolling updates (a new ReplicaSet
for the new template, scaling the old one down gradually) and keeps the revision history
for rollbacks.

**What is the role of a ReplicaSet?**
It runs a control loop that keeps the specified number of identical Pods (matched by label
selector) running. If there are fewer, it creates Pods; if there are more, it deletes them.
Users normally do not manage ReplicaSets directly, the Deployment does it.

**What is the role of a Service?**
It gives a changing set of Pods a stable virtual IP and DNS name (`python-backend`,
`nginx-frontend`) and load-balances traffic across the ready Pods that match its selector.
Its endpoints are updated automatically when Pods come and go. Because of this, clients
never need Pod IPs. A Service can also expose Pods outside the cluster (NodePort).

**Why does deleting a Pod not permanently break the application?**
Pods are disposable. The ReplicaSet sees that the actual count is lower than desired and
immediately creates a replacement. Meanwhile the Service sends traffic only to the
remaining **ready** Pods (readiness probe on `/health`), and the new Pod is added to the
endpoints as soon as it becomes ready. Configuration comes from ConfigMaps and the image, so
the new Pod is identical to the old one.

**What happens to the HPA replica count when a Python Pod is deleted?**
Nothing. The HPA sets `spec.replicas` on the Deployment, and deleting a Pod does not change
it. The ReplicaSet restores the count by creating a new Pod. The HPA only changes the
desired count if the CPU utilisation changes (for example, the remaining Pods get busier
for a moment, or the new Pod is not ready yet and is left out of the metric).

### 8.4 Configuration and application updates

**Nginx HTML update (ConfigMap):** the `<h1>` in `nginx/index.html` was changed to
`… (v1.1 Updated via ConfigMap)`. Then the ConfigMap was regenerated, applied, and Nginx
restarted (files mounted with `subPath` are not refreshed automatically):

```bash
kubectl apply -f k8s/nginx-configmap.yaml
kubectl rollout restart deployment/nginx-frontend -n gi3uru
curl -s http://192.168.49.2:31742/ | grep "Updated via ConfigMap"
```

**Python rolling update (1.0 → 2.0):**

```bash
sed -i 's/:1.0/:2.0/' k8s/python-deployment.yaml
kubectl apply -f k8s/python-deployment.yaml
kubectl rollout status deployment/python-backend -n gi3uru
```

The Deployment created a new ReplicaSet (`python-backend-65d4b4656f`) and replaced the old
Pods one by one (`RollingUpdate`, default 25% maxUnavailable / maxSurge). The application
stayed available. Afterwards it returned
`{"message":"Hello from Python v2.0!"}` and `{"hostname":"python-backend-65d4b4656f-hs25k","version":"2.0"}`
(screenshot 10).

**Load-generator ConfigMap update:** after applying the ConfigMap and restarting the
Deployment, `env` in the new Pod showed `REQUEST_INTERVAL=15`, `COMPUTE_DURATION=1`,
`CONCURRENT_REQUESTS=1`. The logs show one 1-second request every 15 seconds, answered
by the v2.0 backend Pods (screenshot 10). Section 7 shows the effect on CPU and the HPA.

---

## 9. Helm

### Chart

`helm/webapp` (chart name `gi3uruhw`, version `0.1.0`, appVersion `1.0`) contains templates
for all 8 resources: python Deployment/Service/HPA, Nginx Deployment/NodePort
Service/ConfigMap, load-generator Deployment/ConfigMap. Templates contain no hardcoded
settings. Everything comes from `values.yaml`, and the namespace comes from
`.Release.Namespace`.

Main parameters in `values.yaml`:

| Parameter | Value |
|---|---|
| `python.image.repository` / `tag` | `lenodhun/python-homework` / `"1.0"` |
| `python.replicas` | `2` |
| `python.service.port` | `6237` |
| `python.resources` | requests `100m` / `128Mi`, limits `500m` / `256Mi` |
| `hpa.minReplicas` / `maxReplicas` / `targetCPUUtilizationPercentage` | `2` / `5` / `50` |
| `nginx.image` | `nginx:1.25-alpine` |
| `nginx.replicas` | `1` |
| `nginx.service.type` / `nodePort` | `NodePort` / `31742` |
| `nginx.resources` | requests `50m` / `64Mi`, limits `250m` / `128Mi` |
| `nginx.html` | the HTML page |
| `loadGenerator.replicas` | `1` |
| `loadGenerator.resources` | requests `50m` / `64Mi`, limits `200m` / `128Mi` |
| `loadGenerator.config.requestInterval` / `computeDuration` / `concurrentRequests` | `1` (changed to `4` in the upgrade test) / `5` / `3` |

Design details:

- **`checksum/config` annotations** on the Nginx and load-generator Pod templates: when a
  ConfigMap value changes, `helm upgrade` changes the Pod template too, so the Pods roll
  automatically and pick up the new configuration.
- **`replicas` only on install** (`{{- if .Release.IsInstall }}`) in the python Deployment:
  the first install starts with 2 replicas, and later upgrades do not reset the replica
  count that the HPA manages.
- The namespace is **not** a chart resource. It is created by `--create-namespace`.

### `deploy.sh`

```bash
#!/usr/bin/env bash
set -euo pipefail
RELEASE_NAME="webapp"
CHART_PATH="./helm/webapp"
NAMESPACE="gi3uru"

if ! command -v helm >/dev/null 2>&1; then
  echo "Error: helm is not installed or not in PATH." >&2
  exit 1
fi

helm upgrade --install "${RELEASE_NAME}" "${CHART_PATH}" \
  --namespace "${NAMESPACE}" --create-namespace

helm status "${RELEASE_NAME}" --namespace "${NAMESPACE}"
```

`helm upgrade --install` installs the release if it does not exist and upgrades it if it
does. One command deploys the whole application: `./deploy.sh`.

> If the application was deployed earlier with raw `kubectl apply`, delete those resources
> first (`kubectl delete namespace gi3uru`). Otherwise Helm refuses to take over objects
> it does not own.

### A–F: validation and deployment

```bash
# A. Validate
helm lint ./helm/webapp                         # 1 chart(s) linted, 0 chart(s) failed

# B. Render locally
helm template webapp ./helm/webapp --namespace gi3uru

# C. Install
./deploy.sh

# D. Inspect
helm list -n gi3uru
helm status webapp -n gi3uru
helm get values webapp -n gi3uru

# E. Change configuration and upgrade
sed -i 's/requestInterval: 1/requestInterval: 4/' ./helm/webapp/values.yaml
./deploy.sh
kubectl rollout status deployment/python-load-generator -n gi3uru
kubectl exec deployment/python-load-generator -n gi3uru -- env | grep REQUEST_INTERVAL   # REQUEST_INTERVAL=4

# F. Uninstall (and redeploy)
helm uninstall webapp -n gi3uru
kubectl get all -n gi3uru
kubectl get namespace gi3uru
./deploy.sh
```

**What does `helm uninstall` remove?** Every resource that the release created: the
three Deployments (and their ReplicaSets and Pods), both Services, the HPA and both
ConfigMaps, plus the release history (the `sh.helm.release.v1.webapp.*` Secrets). The
**namespace `gi3uru` stays** (`Active` in screenshot 13). It was created by
`--create-namespace` and is not part of the chart, so Helm does not own it. Remove it
with `kubectl delete namespace gi3uru` if needed. After uninstalling, `./deploy.sh`
installs the application again without errors.

---

## 10. Test results

### Summary of the required scenarios

| No. | Test | Result | Evidence |
|---:|---|---|---|
| 1 | Access the frontend | HTML page served at `http://192.168.49.2:31742` | 01 |
| 2 | Call `/api/message` | `{"application":"Kubernetes homework","message":"Hello from Python!"}` | 02 |
| 3 | Call `/api/info` repeatedly | 5 different hostnames (`mqnms`, `4cds8`, `j8fnl`, `pqtbk`, `r26pm`) | 03 |
| 4 | Call `/api/compute` | load-generator logs: `HTTP 200 … (time=1.03s, result=27904)` | 10 |
| 5 | Inspect backend replicas | ≥ 2 `python-backend` Pods `Running` | 04, 08 |
| 6 | Inspect resource consumption | `kubectl top pods` shows CPU/memory | 04, 05, 06 |
| 7 | Increase load-generator workload | backend CPU rises to 217–290m per Pod | 05, 06 |
| 8 | Observe HPA | `404%/50%`, replicas 2 → 4 → 5, capped at 5 | 07 |
| 9 | Reduce generated load | `14%/50%`, replicas 5 → 4 → 2 | 08 |
| 10 | Delete a Python Pod | replacement Pod created, frontend still `200 OK` | 09 |
| 11 | Delete the Nginx Pod | replacement Pod created (Section 8.2) | — |
| 12 | Change a ConfigMap | new load-generator env values active | 10, 12 |
| 13 | Upgrade the Python image | rolling update to `2.0`, `/api/info` → `"version":"2.0"` | 10 |
| 14 | Deploy using Helm | `STATUS: deployed`, all resources created | 11 |
| 15 | Upgrade using Helm | new revision, `REQUEST_INTERVAL=4` in the Pod | 12 |
| 16 | Uninstall using Helm | `release "webapp" uninstalled`, Pods terminating | 13 |

### 01 – Working Nginx frontend

![Nginx frontend](./screenshots/01-nginx-frontend.png)

### 02 – Successful communication with the Python backend

The "Get Backend Message" button calls `/api/message` through Nginx:

![Python backend communication](./screenshots/02-python-backend-comm.png)

### 03 – Different Python backend hostnames

`for i in $(seq 1 10); do curl -s http://192.168.49.2:31742/api/info; echo; done`. The
Service spread the requests across 5 different backend Pods:

![Backend hostnames](./screenshots/03-backend-hostnames.png)

### 04 – Switching to low load (metrics still reflect the previous load)

Right after the low-load ConfigMap was applied: the load generator was restarted (99 s
old), but the 1-minute metric window still contained the earlier load, so the HPA shows
`263%/50%` and 5 replicas:

![Low load](./screenshots/04-low-load-hpa.png.png)

### 05 – Medium load: CPU consumption

![Medium load CPU](./screenshots/05-medium-load-cpu.png)

### 06 – High load: CPU consumption during load generation

The backend Pods use most of the CPU (217–290m each). The load generator uses 11m and
Nginx 0m:

![High load CPU](./screenshots/06-high-load-cpu.png)

### 07 – HPA scaling from two to more replicas

`cpu: 404%/50%`, `5 current / 5 desired`, events `New size: 4` and `New size: 5`,
`ScalingLimited: TooManyReplicas`, so the count never goes above 5:

![HPA scale up](./screenshots/07-hpa-scale-up.png)

### 08 – HPA scaling back to two replicas

After load reduction: `cpu: 14%/50%`, `2 current / 2 desired`, events
`New size: 4; reason: All metrics below target` → `New size: 2`:

![HPA scale down](./screenshots/08-hpa-scale-down.png)

### 09 – Fault tolerance (Python Pod deletion)

![Fault tolerance](./screenshots/09-fault-tolerance.png.png)

### 10 – Rolling update to 2.0 and load-generator ConfigMap update

![Updates](./screenshots/10-updates-rolling.png)

### 11 – Successful Helm installation

`helm lint` (0 failed), `./deploy.sh`, `helm status`, `helm list` (chart `gi3uruhw-0.1.0`),
`helm get values`, `kubectl get all` and `kubectl get hpa`:

![Helm install (1)](./screenshots/11-helm-install-a.png)
![Helm install (2)](./screenshots/11-helm-install-b.png)

The release shows revision 7 because `./deploy.sh` (`helm upgrade --install`) had been run
several times during development.

### 12 – Successful Helm upgrade

`requestInterval` changed from 1 to 4 in `values.yaml`, then `./deploy.sh`. Result:
revision 8, the load generator rolled out automatically (thanks to the `checksum/config`
annotation), and the new Pod has `REQUEST_INTERVAL=4`:

![Helm upgrade (1)](./screenshots/12-helm-upgrade-a.png)
![Helm upgrade (2)](./screenshots/12-helm-upgrade-b.png)

### 13 – Helm uninstall

All release Pods go to `Terminating`. The namespace `gi3uru` is still `Active`:

![Helm uninstall](./screenshots/13-helm-uninstall.png)
