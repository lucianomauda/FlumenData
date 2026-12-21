# Host setup

FlumenData runs on Docker Engine with the Compose plugin and uses [`just`](https://github.com/casey/just) as its command runner. `scripts/bootstrap-host.sh` prepares a Linux host with the exact versions pinned in `versions.env`, so every host runs the same toolchain. It works the same way on WSL2, on Linux installed directly on a PC and on a headless server on your local network.

## Supported hosts and minimum hardware

| Item | Supported |
|---|---|
| Distribution | Ubuntu 24.04 (noble), Ubuntu 26.04 (resolute), Debian 12 (bookworm), Debian 13 (trixie) |
| Architecture | x86_64 (amd64), aarch64 (arm64) |
| Init system | systemd running as PID 1 |
| cgroups | cgroup v2 (unified hierarchy) |
| Kind of host | WSL2 on Windows, bare-metal Linux, headless Linux server on the LAN |

### Memory and profiles {#memory-and-profiles}

The script measures the memory available to Linux and prints its class. On WSL2 this is the memory of the WSL VM, not of the whole PC (see [WSL2](#wsl2)). What fits, from the [memory budget](../roadmap/v2-plan.md#41-services-profiles-and-memory-budget) of the 2.0 plan:

| Memory class | What to run |
|---|---|
| Below 16 GB | Not recommended: the core alone has limits of about 12 GiB, and the machine used about 8.9 GiB while the smoke tests ran before JupyterLab joined the core (about 10.5 GiB with `scale`) |
| 16 GB | The core plus one of `orchestration`, `sql` or `bi` (`bi` starts Trino too, so it includes `sql`); keep `scale` off. On 16 GB, `just test -m "not large"` fits with `sql` up (measured with the full suite, which is heavier) and with `bi` up (CI runs it on a 16 GB runner; see the note below the table); as a safety margin, run the `large` module with `sql` and `bi` stopped. An engine-lab round (`just bench`) uses the core plus `sql`, and `orchestration` only on the DAG path, without `bi` and `scale` ([Methodology](../benchmark/methodology.md#scenarios)) |
| 24 GB or more | Everything, including `bi` and `scale` (Spark worker 2) |

The core plus `sql` and `bi` adds up to about 16 GiB of limits (12288 + 3072 + 1024 MiB), or about 16.1 GiB with `caddy`. That sum takes the core at 12 GiB, JupyterLab included. `just up bi` starts Trino too, so core + `bi` is the same 16 GiB (the 768 MiB `superset-init` one-shot has exited by the time the tests run). `just test` adds 2 GiB for the tests container, so core + `sql` + tests is 17 GiB of limits and core + `bi` + tests is 18 GiB. The measured use is far lower (the table below), and core + `bi` fits a 16 GB host: CI starts it on a 16 GB runner with the default limits and runs the example pipeline and `just test -m "not large"` (green since 2026-12-16, at most 9588 of the runner's 15983 MiB in use (sampled) and no swap; that entry skips the `large` module and the example notebooks). By limits nothing is left for `orchestration` or `scale`, so do not add either next to `bi` on such a host. Core + `orchestration` adds up to about 13.6 GiB of limits (the 12 GiB core plus 1.5 GiB for `airflow` and 64 MiB for `docker-socket-proxy`; the 768 MiB `airflow-init` one-shot has exited by the time the tests run), or 15.6 GiB with the tests container, and the measured peak (the table below) fits a 16 GB host as well.

The kernel keeps part of the RAM for itself, so a 16 GB host reports about 15.5 GiB; the script allows for that when it picks the class. The limits come from the plan; the real use was measured on WSL2 (`scripts/ci/measure-memory.sh`), before JupyterLab joined the core (it adds about 0.25 GiB during `just test` and about 0.8 GiB while the example notebooks run):

| Stack | At rest (the stack's working set) | During `just test` (the whole WSL VM) | Limits added up |
|---|---|---|---|
| Core (one Spark worker) | about 2.2–2.5 GiB | about 8.9 GiB used by the WSL VM: the stack about 7.2 GiB plus about 1.7 GiB of VM baseline | 12 GiB (+ 2 GiB for the tests container while it runs) |
| Core + `scale` (two workers) | about 2.5 GiB | about 10.5 GiB used by the WSL VM: the stack about 8.7 GiB plus about 1.8 GiB of VM baseline | 16.5 GiB (+ 2 GiB for the tests container) |
| Core + `bi` (one Spark worker, with Trino, JupyterLab running) | about 4.6–5.2 GiB (4717–5334 MiB) | about 12.4 GiB used by the WSL VM (12669 MiB, the highest sample of three full runs on 2026-12-16); the sum of the per-service peaks was at most 12760 MiB, tests container included | 16 GiB (+ 2 GiB for the tests container) |
| Core + `orchestration` (one Spark worker, with Airflow, JupyterLab running) | not measured as the stack's working set; the whole WSL VM used 4607 MiB at rest | about 10.5 GiB used by the WSL VM (10778 MiB, the highest sample of one full run on 2026-12-16, `large` module included, Airflow 3.4.0, 24 GiB VM); no restart, no OOM kill | 13.6 GiB (12 GiB + 1.5 GiB for `airflow` + 64 MiB for the proxy; + 2 GiB for the tests container) |

The limits are caps, not reservations. Spark Connect (2.75 GiB limit) grows to about 80% of its limit under load and keeps that memory. A Spark worker reaches about 55–70% of its limit while executors run and drops back when dynamic allocation releases them. The `large` module of `just test` takes it to the limit: one of its tests caches more data than the executor can hold, and Spark writes the rest to disk. Process memory then reaches 89% of the limit (swap included), and most of the rest is file cache, which the kernel can take back. Size the host for the "During `just test`" column, not for the rest figure. The rows for the core and for core + `scale` were measured before that test existed; with it, the full `just test` on the core used at most 9433 of the 15701 MiB of a 16 GB CI runner (sampled), plus 553 MiB of swap (2026-12-16); on another host, add its own operating-system use to the stack figure. Per-service numbers: [memory budget](../roadmap/v2-plan.md#41-services-profiles-and-memory-budget).

### CPU and disk

These are recommendations; the script does not check them.

| Resource | Minimum | Recommended |
|---|---|---|
| Logical CPUs | 4 | 8 or more (for the `scale` profile) |
| Free disk | 30 GB | 50 GB or more (images, Delta tables and TPC-H data grow quickly) |

The free space that matters is on the filesystem that holds the repository and Docker's data (`/var/lib/docker`). On WSL2, `df` inside the distro shows the size of the distro's virtual disk (VHDX), not the real free space: what counts is the free space on the Windows drive that holds the VHDX.

## What the script does

1. **Checks the host**: distribution and architecture, the versions file, systemd as PID 1, cgroup v2 and the memory class, plus WSL2-specific checks.
2. **Installs missing prerequisites** from the distribution's own repositories: `ca-certificates`, `curl` and `gpg` (and `apparmor` when the kernel enforces AppArmor but its tools are missing).
3. **Removes conflicting distribution packages** (`docker.io`, `docker-doc`, `docker-compose`, `docker-compose-v2`, `docker-buildx`, `podman-docker`, `containerd`, `runc`) if they are installed. It first shows the `Inst`/`Remv` lines of an apt simulation, then asks for confirmation. Images, containers and volumes in `/var/lib/docker` are kept.
4. **Offers to remove unused packages from Docker's repository** (`docker-ce-rootless-extras`, `docker-model-plugin`) if they are installed: FlumenData does not use them, and they would keep following the repository while the engine stays held.
5. **Adds Docker's official apt repository**. It downloads Docker's signing key, checks that its only primary key has the fingerprint built into the script, and installs a minimal export of exactly that key as `/etc/apt/keyrings/docker.gpg`. It then writes `/etc/apt/sources.list.d/docker.sources`, a file the script manages.
6. **Installs the pinned Docker packages** `docker-ce`, `docker-ce-cli`, `containerd.io`, `docker-buildx-plugin` and `docker-compose-plugin`. For each one, `apt-cache madison` must list exactly one version in Docker's repository that matches the pin. The script shows the apt simulation, installs exactly those versions without recommended packages (so nothing unpinned comes from Docker's repository) and holds them with `apt-mark hold`.
7. **Enables and starts** `docker.service`.
8. **Adds your user to the `docker` group**, the user who ran `sudo`, after confirmation (see the [security note](#security-note-the-docker-group)).
9. **Installs `just`** from its GitHub release. It downloads the archive for your architecture, verifies its SHA-256 checksum before extracting it and installs the binary as `/usr/local/bin/just`.
10. **Prints a verification**: `docker version`, `docker compose version`, `docker buildx version`, `just --version` and the cgroup driver and version reported by `docker info`.

The script never runs a container, never pulls an image and never changes files on the Windows side.

### What stops the script

These conditions stop the script **immediately**, even with `--dry-run`:

- an unsupported distribution, release or architecture (or a dpkg architecture that does not match the kernel);
- a versions file that is missing, unreadable or not in the required format, or a required variable that is missing, empty or malformed;
- running without root and without `--dry-run`;
- when running as root (also with `sudo … --dry-run`): `/tmp` is not root-owned with the sticky bit.

These stop a real run. `--dry-run` lists them as blockers at the end and exits with status 1:

- systemd is not PID 1;
- cgroup v2 is missing;
- another apt source points to `download.docker.com`;
- a pinned Docker version matches more than one version in Docker's repository;
- the apt simulation fails, or would remove or downgrade a package the script does not manage;
- the apt simulation would change a package that is on hold (`apt-mark hold`) and is not one of the Docker packages: the script never overrides an administrator's hold.

These can only happen in a real run:

- the downloaded key does not have the expected fingerprint;
- `apt-get update` fails;
- a pinned Docker version is not in Docker's repository for your release (a dry run only notes it, because the host's apt lists may not include Docker's repository yet);
- the `just` checksum does not match;
- the installed versions are not the pinned ones after the install;
- `docker version` fails at the end;
- you decline removing conflicting packages, changing installed Docker versions or replacing a different `just`;
- a required confirmation is needed and there is no terminal and no `--yes`.

These only print warnings:

- memory below the 16 GB class;
- the repository under `/mnt/<drive>` on WSL2;
- Docker Desktop's WSL integration enabled for the distro;
- Docker's key found in the legacy apt keyrings;
- another `just` in `PATH`;
- the `docker` group being root-equivalent;
- Docker reporting a cgroup version other than 2, or versions other than the pinned ones.

Declining to add your user to the `docker` group or to remove the unused Docker packages is not an error: the step is skipped. Without a terminal and without `--yes`, the optional removal of the unused Docker packages counts as declined: they are kept, with a warning.

### Pinned versions and the Docker key

The script reads these variables from `versions.env`, the single source of versions for the project:

| Variable | Used for |
|---|---|
| `DOCKER_CE_VERSION` | `docker-ce` and `docker-ce-cli` |
| `CONTAINERD_IO_VERSION` | `containerd.io` |
| `DOCKER_BUILDX_PLUGIN_VERSION` | `docker-buildx-plugin` |
| `DOCKER_COMPOSE_PLUGIN_VERSION` | `docker-compose-plugin` (the Compose version pinned in `versions.env`) |
| `JUST_VERSION` | `just` release |
| `JUST_SHA256_X86_64`, `JUST_SHA256_AARCH64` | SHA-256 of the `just` archive for each architecture |

Docker versions use the format `X.Y.Z-N`: the upstream version plus the Debian revision, without the epoch (`5:`) and without the distribution suffix (`~ubuntu.24.04~noble`). For example, `X.Y.Z-N` matches the apt version `5:X.Y.Z-N~ubuntu.24.04~noble`, and only that one. The file is read as plain `KEY=VALUE` lines; it is never executed, and any line in another format stops the script.

The fingerprint of Docker's signing key (`9DC8 5822 9FC7 DD38 854A E2D8 8D81 803C 0EBF CD88`) is **not** in `versions.env`: it is a constant in the script. It is the trust anchor that decides which key apt accepts for Docker's repository, so a routine version update must not be able to change it. Docker printed this fingerprint in its install docs until 2021; the script's source cites that record and the date it was last checked against the key Docker serves.

## Running the script

### Before you start

You need a user that can run `sudo`. A minimal Debian installation may not have it. As root (`su -`):

```bash
apt-get install -y sudo
usermod -aG sudo <user>
```

Then log in again as `<user>`. Install `git` if it is missing (`sudo apt-get install -y git`) and clone the repository on the Linux host:

```bash
git clone https://github.com/lucianomauda/FlumenData.git
cd FlumenData

# 1. Preview: needs no root, changes nothing, uses no network
scripts/bootstrap-host.sh --dry-run

# 2. Apply
sudo scripts/bootstrap-host.sh
```

### Options

| Option | Effect |
|---|---|
| `--dry-run` | Prints every action without changing anything; does not need root. Platform and versions-file errors stop the preview immediately; other problems are listed as blockers at the end, with exit status 1. |
| `-y`, `--yes` | Answers yes to every confirmation: removing conflicting packages, removing unused Docker packages, changing installed Docker versions, replacing a different `just` and adding your user to the `docker` group. Without a terminal (for example in automation), a required confirmation stops the script unless `--yes` is given, and the optional removal of unused Docker packages is skipped. |
| `--no-docker-group` | Does not add any user to the `docker` group and does not ask about it. |
| `--versions-file PATH` | Reads another versions file instead of `versions.env` at the repository root. |
| `-h`, `--help` | Shows the help. |

The script is idempotent: steps that are already in the desired state are skipped, so you can run it again at any time. If an installed version differs from the pinned one (for example after a `git pull` that changes `versions.env`), it shows the current and the pinned version and changes it only after you confirm (or with `--yes`).

### After the script

If you were added to the `docker` group, start a new login session (see the notes for your host below). Then check as your normal user, without `sudo`:

```bash
docker compose version
docker buildx version
just --version
docker info --format '{{.CgroupDriver}} / cgroup v{{.CgroupVersion}}'
```

## Notes per host

### WSL2

**Enable systemd.** Docker runs as a systemd service. Inside the distro, `/etc/wsl.conf` must contain:

```ini
[boot]
systemd=true
```

Then run `wsl --shutdown` from Windows (PowerShell or cmd) and reopen the distro. `ps -p 1 -o comm=` must print `systemd`.

**Give WSL enough memory.** The memory and CPUs Linux sees are set on the Windows side, in `%UserProfile%\.wslconfig` (create the file if it does not exist):

```ini
[wsl2]
memory=24GB
processors=8
swap=8GB
```

- `memory`: the maximum memory of the WSL VM; this is what the memory check measures. Leave enough for Windows itself (for example, `24GB` on a 32 GB PC).
- `processors`: the number of logical CPUs given to the VM.
- `swap`: the size of the VM's swap file; it helps absorb peaks but is much slower than RAM.

Run `wsl --shutdown` after editing the file, then check inside the distro with `free -h` and `nproc`. The script never edits Windows files.

**Keep data on the Linux filesystem.** Clone the repository and keep all FlumenData data inside the distro (for example `~/FlumenData`), never under `/mnt/c` or another `/mnt/<drive>`: Windows drives are much slower from WSL and do not keep Linux permissions. From Windows, you can still open the files at `\\wsl.localhost\<distro>\home\<user>\FlumenData`. Keep enough free space on the Windows drive that holds the distro's virtual disk (see [CPU and disk](#cpu-and-disk)).

**Docker Desktop.** If Docker Desktop is installed, turn off its WSL integration for this distro (Docker Desktop > Settings > Resources > WSL integration), so that only the Docker Engine installed by the script is used.

**After the `docker` group change**, start a new session: close every terminal and every VS Code window connected to the distro, or run `wsl --terminate <distro>` (or `wsl --shutdown`) from Windows, then reopen it.

### Bare-metal Linux

On Linux installed directly on the PC, the supported distributions already use systemd and cgroup v2, and the memory check uses the machine's RAM. After the `docker` group change, log out and back in (or reboot).

### Headless server on the LAN

Run everything over SSH from another computer:

```bash
ssh <user>@<server>
git clone https://github.com/lucianomauda/FlumenData.git
cd FlumenData
scripts/bootstrap-host.sh --dry-run
sudo scripts/bootstrap-host.sh
exit   # reconnect so the docker group applies
```

FlumenData publishes its ports on `127.0.0.1` by default, so nothing is reachable from the network. Several endpoints (Spark Connect, the Spark UIs) have no authentication of their own, so they stay on the loopback interface and reach the network only through the authenticated TLS gateway ([Remote Access](remote-access.md#gateway), `just gateway-on`). Without the gateway, keep the default and reach each service through an SSH tunnel from your computer:

```bash
ssh -N -L 127.0.0.1:<port>:127.0.0.1:<port> <user>@<server>
```

Loopback is per host, not per user: any local account or process on the server can reach those endpoints, so use this setup only on a server whose users you trust.

Then open `http://localhost:<port>` on your computer. [Remote Access](remote-access.md) lists the ports, the tunnel command for the whole stack, the gateway and the four variables that control exposure.

## Security note: the `docker` group

Members of the `docker` group control the Docker daemon, which runs as root. In practice they are **root on the host**: they can start privileged containers and mount any host directory, including `/`.

- The script asks before adding the user who ran `sudo`. `--yes` accepts; `--no-docker-group` skips the step without asking. `--dry-run` shows what it would decide.
- If there is no `sudo` user (you ran the script from a root login or with `su`), nobody is added; the script prints the `usermod -aG docker <user>` command to run for the intended user.
- Without the group, run Docker commands with `sudo` (for example `sudo docker compose version`).
- To remove a user: `sudo gpasswd -d <user> docker`, then start a new login session.

## Troubleshooting

### "... is not in Docker's apt repository"

The pinned version was not found by `apt-cache madison` for your distribution and architecture, or it matched more than one entry ("matches more than one version"). Compare the two:

```bash
apt-cache madison docker-ce
grep -E '^(DOCKER_CE|CONTAINERD_IO|DOCKER_BUILDX_PLUGIN|DOCKER_COMPOSE_PLUGIN)_VERSION=' versions.env
```

The exact `X.Y.Z-N` must appear in `apt-cache madison` for your release (for example `5:X.Y.Z-N~ubuntu.26.04~resolute`). Docker sometimes publishes for a new distribution release later. `versions.env` is maintained with the project: if a pinned version is missing for a supported release, open an issue.

### Held packages and security updates

The Docker packages are held on purpose, so `apt upgrade` lists them as "kept back" and does not move them away from the pinned versions. See the holds with `apt-mark showhold`. This also means that **Docker security updates do not arrive through `apt upgrade`**: they arrive only when the project updates `versions.env`. To get them, update the repository (`git pull`) and run the script again; it asks before changing an installed version. Avoid `apt-mark unhold`: Docker would then follow whatever the repository publishes next.

### "systemd is not running as PID 1"

On WSL2, enable systemd in `/etc/wsl.conf` as shown in [WSL2](#wsl2), run `wsl --shutdown` from Windows and reopen the distro. Inside containers, chroots or systems with another init, use a regular systemd-based installation of a supported distribution.

### "cgroup v2 not found"

On WSL2, update WSL with `wsl --update` from Windows and run `wsl --shutdown`. On other hosts, remove `systemd.unified_cgroup_hierarchy=0` from the kernel command line (for example in `/etc/default/grub`, then `sudo update-grub`) and reboot.

### "other apt sources for download.docker.com conflict"

Another apt source still points to Docker's repository, for example a `docker.list` from an earlier install. apt refuses two entries with different keys ("Conflicting values set for option Signed-By"). The script stops, lists each file with the matching lines and prints the command to fix it. Typically that is `sudo rm -- /etc/apt/sources.list.d/<file>` when the file only lists Docker's repository; otherwise edit the file and delete those lines. Then run the script again.

### Docker's key in the legacy apt keyrings

A warning that Docker's key is in `/etc/apt/trusted.gpg` or `/etc/apt/trusted.gpg.d/` means an old installation (with `apt-key`) trusts it for **every** repository, not only Docker's. Find the files:

```bash
for f in /etc/apt/trusted.gpg /etc/apt/trusted.gpg.d/*; do
  if [ -f "$f" ] && gpg --show-keys --with-colons "$f" 2>/dev/null | grep -q 9DC858229FC7DD38854AE2D88D81803C0EBFCD88; then echo "$f"; fi
done
```

A file under `/etc/apt/trusted.gpg.d/` that holds only Docker's key can be deleted (`sudo rm -- <file>`). From the shared `/etc/apt/trusted.gpg`, delete only Docker's key:

```bash
sudo gpg --no-default-keyring --keyring /etc/apt/trusted.gpg --batch --yes --delete-keys 9DC858229FC7DD38854AE2D88D81803C0EBFCD88
```

gpg keeps a backup as `/etc/apt/trusted.gpg~`, which apt ignores. The script's own keyring, `/etc/apt/keyrings/docker.gpg`, is used only for Docker's repository.

### "Docker's apt key fingerprint mismatch"

The downloaded key is not Docker's signing key. Do not bypass the check: make sure nothing (a proxy or TLS inspection) rewrites traffic to `download.docker.com`, then try again.

### "apt would also change packages this script does not manage"

The apt simulation shows that installing or removing the Docker packages would also remove, downgrade or change other packages, including packages on hold (listed in the message, with the `Remv`, `DOWNGRADE` and `HELD` lines above it). The script stops before this step changes anything. Decide what to do with those packages yourself, then run it again.

### "permission denied while trying to connect to the Docker daemon socket"

Your session does not have the `docker` group yet. Start a new login session (on WSL2: close every terminal and VS Code window connected to the distro, or run `wsl --terminate <distro>`), then check with `id -nG`. If you chose not to join the group, use `sudo docker ...`.

## Next steps {#next-steps}

With the host ready, install FlumenData itself: follow [Installation](installation.md), then open your first session in the [Quick Start](quickstart.md). If you are moving from a 1.x install, read [Upgrading from 1.x](upgrade-from-1x.md) first.
