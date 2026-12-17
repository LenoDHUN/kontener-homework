# gi3uruhw Helm Chart

Helm chart deploying the two-tier Python backend, Nginx frontend, HPA, and load generator into the `gi3uru` namespace.

## Usage

```bash
helm upgrade --install webapp ./helm/webapp --namespace gi3uru --create-namespace
exit
cat <<'EOF' > /home/bajnok/Egyetem/5.félév/Kontener/megajanlott/kubernetes-homework/helm/webapp/README.md
# gi3uruhw Helm Chart

Helm chart deploying the two-tier Python backend, Nginx frontend, HPA, and load generator into the `gi3uru` namespace.

## Usage

```bash
helm upgrade --install webapp ./helm/webapp --namespace gi3uru --create-namespace
```

See `values.yaml` for all configurable parameters (replicas, image tags, CPU/memory requests & limits, HPA thresholds, NodePort, and load-generator settings).
