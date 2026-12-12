# Venus Browser

Isolated multi-profile desktop browser with per-profile fingerprint protection, proxy routing, session recovery, and built-in GitHub auto-updates for **macOS** and **Windows**.

## Features
- **Isolated Browser Profiles:** Separate cookies, local storage, proxies, and hardware fingerprints per profile.
- **OS & Hardware Guard:** Spoofs matching `navigator.platform` (`macOS` / `Windows`), `userAgentData`, WebGL vendor/renderer, Canvas, and AudioContext entropy.
- **Session Tab Recovery:** Automatically saves open tabs when closing a profile window and restores them on relaunch.
- **Multi-Tab Network Stability:** Configured with `--disable-quic`, IPv6 leak prevention, and 2 GB shared memory per container.

## Download
Download the latest macOS (`.dmg` / `.zip`) and Windows (`.exe`) installers from the [Releases page](https://github.com).

## Local Development & Build
- **macOS:** `./build_mac.sh`
- **Windows:** `windows\build_windows.bat`
- **Automated Releases:** Pushing a version tag (`git tag v1.1.6 && git push origin v1.1.6`) triggers GitHub Actions to build and publish both macOS and Windows installers.
