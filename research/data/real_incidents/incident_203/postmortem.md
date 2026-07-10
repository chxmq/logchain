# NRE Labs: December 4, 2018 Outage Post-Mortem
Root Cause: etcd liveness probe misbehavior. The kubeadm-generated etcd static pod carried an exec liveness probe (`etcdctl ... get foo`, timeoutSeconds 15, failureThreshold 8) that kept failing (~every 2 minutes) even though etcd itself served requests normally; the kubelet dutifully killed and restarted etcd each time, taking the API server and the rest of the control plane down with it.
Evidence: `kubectl get pods -n=kube-system` shows etcd/apiserver RESTARTS at 183 over 58d; etcd log ends with `pkg/osutil: received terminated signal, shutting down...`; kubelet journal: `Container {Name:etcd...} is dead, but RestartPolicy says that we should restart it.`; intermittent `connection to the server 1.2.3.4:6443 was refused`.
Remediation: rebuilt control plane; removed/adjusted the etcd liveness probe.
Source: https://keepingitclassless.net/2018/12/december-4-nre-labs-outage-post-mortem/ (now oswalt.dev)
