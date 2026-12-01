# Sandbox CPU, RAM and GPU

Open a project's **Project settings → Sandbox compute**. Set its CPU ceiling,
RAM ceiling in GiB, and optional NVIDIA GPU access, then click **Apply sandbox resources**.
The limits belong to the project container and are shared by all its agents.
They persist across controller restarts. Other projects keep their own settings.
The displayed capacity is the container engine's total capacity, not currently free memory.
On Docker Desktop it is bounded by the resources assigned to Docker Desktop.

CPU/RAM increases apply to existing containers without restarting commands.
Reducing either limit or changing GPU access requires all project commands to finish.
The operation refuses a busy project; it does not stop jobs automatically.
Changing GPU access recreates an idle container. The workspace, its virtual environment,
command logs and project history are preserved. Failed startup restores the previous
container. THELAB checks CUDA initialization inside the replacement before accepting GPU access.

For a machine with 24 logical CPUs and 64 GB RAM, 16 CPUs / 32 GiB is a reasonable
starting ceiling for one demanding project. These are ceilings, not reservations;
several projects can compete for the same resources. Portable defaults remain 2 CPUs /
4 GiB unless `LAB_CPUS` / `LAB_MEMORY_MB` are configured. Those environment values
are defaults for unconfigured projects, not live updates to existing containers.

## GPU prerequisites

The host needs its NVIDIA driver and the
[NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html).
Install/configure these as the machine's administrator, outside the agent sandbox.
THELAB does not install system drivers, change SELinux policy or restart the container engine.

- **Docker Engine on Linux:** configure the NVIDIA runtime using the official toolkit
  installation guide. THELAB requests GPU devices through Docker's DeviceRequests API.
- **Podman on Linux:** configure
  [NVIDIA CDI](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/cdi-support.html).
  THELAB requests `nvidia.com/gpu=all` using a CDI DeviceRequest through the compatible API (Podman 5.4+). Keep CDI specifications
  refreshed after driver/device changes. On SELinux hosts, device access must be allowed
  by the host policy. THELAB does not silently disable SELinux to make a GPU test pass.
- **Docker Desktop on Windows:** NVIDIA GPU access to Linux containers requires the
  [WSL2 backend and supported drivers](https://docs.docker.com/desktop/features/gpu/).
- **macOS:** this NVIDIA option does not expose an Apple GPU to a Linux container.
  A host inference service can use Metal, but that is distinct from sandbox GPU computation.

GPU activation checks the CUDA driver, not the presence of training libraries.
Agents must install a compatible PyTorch/CUDA build (or their chosen framework) in the
project environment. A CPU-only PyTorch installation will not become GPU-enabled merely
because a device is visible. Project storage limits still apply to downloaded packages.

The GPU is shared with other applications, including a local language model. GPU access
is not a VRAM quota or reservation. A large local model may leave little room for training;
using a cloud model or unloading an idle local model frees that capacity.

## Isolation

The sandbox keeps its existing non-root user, read-only root filesystem, dropped
capabilities, no-new-privileges policy, process limit and bridge network. The change
adds no host shell, home-directory mount or container-engine socket to agent containers.
GPU libraries/devices are injected by the trusted container runtime. Exposing a GPU
necessarily exposes its driver interface; it does not make containers equivalent to a VM.
Only the human-facing configuration API changes resource limits; agents have no resource
administration tool. Existing outbound network access is unchanged.

## Fedora / Podman: one-time administrator setup

For an NVIDIA machine where the driver already works, install the CDI tooling from
NVIDIA's production repository. The base package is sufficient for CDI and avoids
installing the legacy OCI hook. Run these yourself in a host terminal:

```bash
curl -fsSL https://nvidia.github.io/libnvidia-container/stable/rpm/nvidia-container-toolkit.repo -o /tmp/nvidia-container-toolkit.repo
sudo install -m 0644 /tmp/nvidia-container-toolkit.repo /etc/yum.repos.d/nvidia-container-toolkit.repo
sudo dnf install nvidia-container-toolkit-base
sudo systemctl enable --now nvidia-cdi-refresh.path
sudo systemctl restart nvidia-cdi-refresh.service
nvidia-ctk cdi list
```

The list should contain `nvidia.com/gpu=all`. Then enable NVIDIA GPU in the project's
settings while its commands are idle. THELAB will test CUDA in the sandbox. A driver,
CDI or SELinux permission failure leaves the old sandbox intact and reports the error.
Do not disable SELinux or enable privileged containers to bypass that check.

### Fedora: devices present but CUDA returns error 100

If `libcuda.so.1` loads but `cuInit` returns 100, inspect device permissions before
reinstalling CUDA. With rootless Podman and SELinux, NVIDIA device nodes can exist
inside the container while opening them returns `Permission denied`. `nvidia-smi`
may report `Insufficient Permissions` in the same container.

Check the host's policy setting:

```bash
getsebool container_use_devices
```

[Podman documents](https://docs.podman.io/en/stable/markdown/podman-run.1.html#device-host-device-container-device-permissions)
this boolean for access to device labels in rootless containers. An administrator
can temporarily enable it, then retry GPU activation in THELAB:

```bash
sudo setsebool container_use_devices on
```

This keeps SELinux enforcing and containers unprivileged. Its scope is **all
containers on the host**, not just THELAB. It permits device-label access but does
not itself mount devices, personal directories or the container-engine socket.
For installations that require narrower scope, have the administrator define a
specific SELinux policy instead. THELAB never changes this setting automatically.

After a successful test, persist it with `sudo setsebool -P container_use_devices on`.
Restore the original disabled setting with `sudo setsebool -P container_use_devices off`.
